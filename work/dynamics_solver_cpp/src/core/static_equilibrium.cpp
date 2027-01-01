#include "dynamics_solver/core/static_equilibrium.h"
#include "dynamics_solver/time/block_tridiagonal_solver.h"

#include <algorithm>
#include <array>
#include <cmath>
#include <sstream>
#include <stdexcept>

namespace dynamics_solver {
namespace {
using Points = std::vector<Vec3>;
using Bands = std::vector<std::array<Mat3, 5>>;

double measure(const StaticForces& f, EquilibriumDiagnostics& d) {
    Vec3 resultant;
    double merit = 0.;
    d.max_residual_N = 0.;
    d.support_reaction = -1. * f.total.front();
    for (std::size_t i = 0; i < f.total.size(); ++i) {
        resultant += f.external[i];
        if (!std::isfinite(f.total[i].norm2()))
            throw std::runtime_error("static equilibrium: non-finite force at dof=" + std::to_string(i));
        if (i == 0) continue;
        merit += f.total[i].norm2();
        if (i == 1 || f.total[i].norm() > d.max_residual_N) {
            d.max_residual_N = f.total[i].norm();
            d.worst_dof = static_cast<int>(i);
        }
    }
    d.balance_error_N = (resultant + d.support_reaction).norm();
    if (!std::isfinite(merit + d.balance_error_N))
        throw std::runtime_error("static equilibrium: non-finite resultant");
    return merit;
}

// A slack line has no transverse tangent. Use the downstream loads to
// estimate directions only, never to set a tension or a natural length.
Points predict(const Points& x, const std::vector<double>& s, const Points& loads) {
    Points next(x.size());
    Vec3 downstream;
    for (std::size_t i = x.size() - 1; i > 0; --i) {
        downstream += loads[i];
        const Vec3 edge = x[i] - x[i-1];
        next[i] = edge;
        if (downstream.norm() < 1e-12) continue;
        const Vec3 dir = normalized(downstream);
        const Vec3 blend = normalized(edge) + dir;
        next[i] = (blend.norm() < 1e-8 ? dir : normalized(blend)) * std::max(edge.norm(), s[i]-s[i-1]);
    }
    next[0] = x[0];
    for (std::size_t i = 1; i < x.size(); ++i) next[i] += next[i-1];
    return next;
}

// Adjacent hinges and quadratic spans couple at most five points. Perturb
// disjoint stencils together: at most 30 assemblies per tangent, O(N) storage.
Bands tangent(const Points& x, const Points& force, const std::vector<double>& s,
              const StaticAssembly& evaluate) {
    const std::size_t n = x.size();
    Bands a(n);
    for (std::size_t start = 1; start <= 5 && start < n; ++start) {
        for (int axis = 0; axis < 3; ++axis) {
            const Vec3 unit{double(axis==0), double(axis==1), double(axis==2)};
            auto shifted = [&](double sign) {
                Points trial = x;
                for (std::size_t j = start; j < n; j += 5)
                    trial[j] += unit * (sign * 1e-7 * (s[j]-s[j-1]));
                try {
                    return evaluate(trial).total;
                } catch (const std::out_of_range&) {
                    return Points{}; // One-sided derivatives at material or terrain limits.
                }
            };
            const Points plus = shifted(1.), minus = shifted(-1.);
            if (plus.empty() && minus.empty())
                throw std::runtime_error("static equilibrium: no admissible tangent within material or terrain bounds");
            for (std::size_t j = start; j < n; j += 5) {
                const double h = (s[j]-s[j-1]) * 1e-7 * (plus.empty() || minus.empty() ? 1. : 2.);
                for (std::size_t i = j > 2 ? j-2 : 1; i < n && i <= j+2; ++i) {
                    const Vec3 col = ((minus.empty() ? force[i] : minus[i]) -
                                      (plus.empty() ? force[i] : plus[i])) * (1./h);
                    auto& m = a[i][j+2-i];
                    m.v[0][axis] = col.x;
                    m.v[1][axis] = col.y;
                    m.v[2][axis] = col.z;
                }
            }
        }
    }
    return a;
}

// Block elimination on the two lower and two upper diagonals. Point zero
// is prescribed. A positive shift limits motion in poorly constrained modes.
Points correction(Bands a, Points rhs, double shift) {
    const std::size_t n = a.size();
    rhs[0] = {};
    for (std::size_t i = 1; i < n; ++i) {
        const Mat3 inv = inverse(a[i][2] + Mat3::identity(shift));
        rhs[i] = inv * rhs[i];
        for (std::size_t k = 1; k <= 2 && i+k < n; ++k)
            a[i][2+k] = inv * a[i][2+k];
        for (std::size_t j = 1; j <= 2 && i+j < n; ++j) {
            const auto below = a[i+j][2-j];
            rhs[i+j] -= below * rhs[i];
            for (std::size_t k = 1; k <= 2 && i+k < n; ++k)
                a[i+j][2+k-j] -= below * a[i][2+k];
        }
    }
    for (std::size_t i = n-1; i > 0; --i)
        for (std::size_t k = 1; k <= 2 && i+k < n; ++k)
            rhs[i] -= a[i][2+k] * rhs[i+k];
    return rhs;
}

double maxChange(const Points& a, const Points& b) {
    double value = 0.;
    for (std::size_t i = 1; i < a.size(); ++i)
        value = std::max(value, (a[i]-b[i]).norm());
    return value;
}
}  // namespace

EquilibriumDiagnostics solveStaticEquilibrium(
    const StaticInitialization& opt, Points& positions, const std::vector<double>& stations,
    const StaticAssembly& evaluate, bool use_load_predictor) {
    if (opt.max_iterations < 1 || opt.max_iterations > 10000 ||
        !(opt.force_tolerance_N > 0. && opt.position_tolerance_m > 0.) ||
        !std::isfinite(opt.force_tolerance_N + opt.position_tolerance_m))
        throw std::invalid_argument("static equilibrium: require positive tolerances and max_iterations in [1,10000]");
    Points x = positions;
    if (x.size() < 2 || x.size() != stations.size())
        throw std::invalid_argument("static equilibrium: invalid point count");
    for (std::size_t i = 1; i < x.size(); ++i)
        if (!(stations[i] > stations[i-1]))
            throw std::invalid_argument("static equilibrium: invalid material spacing");

    EquilibriumDiagnostics d;
    StaticForces f = evaluate(x);
    double merit = measure(f, d);
    const auto balanced = [&](const EquilibriumDiagnostics& check) {
        return check.max_residual_N <= opt.force_tolerance_N && check.balance_error_N <= opt.force_tolerance_N;
    };
    const char* reason = "iteration limit";
    while (true) {
        if (balanced(d) && d.max_update_m <= opt.position_tolerance_m) {
            positions = std::move(x);
            return d;
        }
        if (d.iterations >= opt.max_iterations) break;
        ++d.iterations;
        if (use_load_predictor && d.iterations <= 28 && !balanced(d)) {
            Points trial = predict(x, stations, f.external);
            const double move = maxChange(x, trial);
            if (move > opt.position_tolerance_m) {
                try {
                    f = evaluate(trial);
                    merit = measure(f, d);
                    d.max_update_m = move;
                    x = std::move(trial);
                    continue;
                } catch (const std::out_of_range&) {
                    // Keep the previous admissible state for the damped solve.
                }
            }
            use_load_predictor = false;
        }
        const Bands a = tangent(x, f.total, stations, evaluate);
        bool accepted = false;
        for (double shift : {0., 1e-4, 0.01, 1., 100., 10000.}) {
            Points step;
            try {
                step = correction(a, f.total, shift);
            } catch (const std::runtime_error&) {
                continue;
            }
            for (double scale = 1.; scale >= 1./4096.; scale *= .5) {
                Points trial = x;
                for (std::size_t i = 1; i < x.size(); ++i) trial[i] += scale * step[i];
                auto check = d;
                check.max_update_m = maxChange(x, trial);
                StaticForces candidate;
                try {
                    candidate = evaluate(trial);
                } catch (const std::out_of_range&) {
                    continue;
                }
                const double next = measure(candidate, check);
                if (next < merit || (balanced(check) && check.max_update_m <= opt.position_tolerance_m)) {
                    d = check;
                    f = std::move(candidate);
                    x = std::move(trial);
                    merit = next;
                    accepted = true;
                    break;
                }
            }
            if (accepted) break;
        }
        if (!accepted) {
            reason = "stalled or outside material/terrain bounds";
            break;
        }
    }
    std::ostringstream msg;
    msg << "static equilibrium: " << reason << " iterations=" << d.iterations
        << " worst_dof=" << d.worst_dof << " residual_N=" << d.max_residual_N
        << " balance_error_N=" << d.balance_error_N << " update_m=" << d.max_update_m;
    throw std::runtime_error(msg.str());
}

}  // namespace dynamics_solver
