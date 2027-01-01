#include "dynamics_solver/time/imex_axial.h"

#include <algorithm>
#include <cmath>
#include <iomanip>
#include <limits>
#include <sstream>
#include <stdexcept>
#include <vector>

#include "dynamics_solver/model/axial_implicit_model.h"
#include "dynamics_solver/model/mass_properties.h"
#include "dynamics_solver/model/line_inertia.h"
#include "dynamics_solver/model/straight_axial.h"
#include "dynamics_solver/time/block_tridiagonal_solver.h"

namespace dynamics_solver {

namespace {

bool isFreeNode(const SimulationState& state, std::size_t i) {
    return state.active[i] != 0 && state.constrained[i] == 0;
}

void addOffDiagonal(
    std::vector<Mat3>& lower,
    std::vector<Mat3>& upper,
    std::size_t row,
    std::size_t column,
    const Mat3& value) {
    if (column + 1 == row) {
        lower[row] += value;
    } else if (row + 1 == column) {
        upper[row] += value;
    } else {
        throw std::runtime_error("ImexAxial requires adjacent edge connectivity");
    }
}

StepResult nonlinearAxialStep(const SolverCase& cfg, SimulationState& state,
                             const ForceBuffer& external, InternalModel& internal,
                             AxialImplicitModel& axial, double dt) {
    refreshNodeMassMatrices(cfg, state);
    const auto inertia = assembleLineInertia(cfg, state, state.time + 0.5 * dt);
    const std::size_t n = state.nodeCount();
    const double inv_dt = 1.0 / dt;
    const double inv_dt2 = inv_dt * inv_dt;
    // Solve for the correction to inertial motion, not absolute coordinates.
    // This avoids subtracting large positions and amplifying roundoff by 1/dt^2.
    std::vector<Vec3> base(n), correction(n);
    const Vec3 origin = n ? state.position[0] : Vec3{};
    double roundoff_scale = 1.0;
    for (std::size_t i = 0; i < n; ++i) {
        base[i] = state.position[i] - origin;
        if (!isFreeNode(state, i)) {
            const Vec3 displacement = state.constrained[i] ? state.constrained_displacement[i] : Vec3{};
            correction[i] = displacement - state.velocity[i] * dt;
        }
        roundoff_scale = std::max({roundoff_scale, external.values[i].norm(), inertia.transport[i].norm()});
    }
    for (std::size_t e = 0; e < state.edgeCount(); ++e) {
        const double local_extent = std::max(base[state.edge_i[e]].norm(), base[state.edge_j[e]].norm());
        // Scale by the local material, not a possibly very stiff distant part of the table.
        const auto* curve = edgeAxialCurve(cfg,state,e);
        const double tangent = curve
            ? curve->sample(std::max(0., state.strain[e])).response.tangent
            : state.edge_EA[e];
        roundoff_scale = std::max(roundoff_scale,
            tangent * (1.0 + local_extent / state.rest_length[e]));
    }
    const double tolerance = 1e-8 +
        64.0 * std::numeric_limits<double>::epsilon() * roundoff_scale;
    if (!std::isfinite(tolerance) && hasAxialCurve(cfg))
        throw std::runtime_error("line.EA curve: non-finite axial tolerance");
    SimulationState trial = state;
    auto residual = [&](const std::vector<Vec3>& q, SimulationState& x, std::vector<Vec3>& r) {
        for (std::size_t i = 0; i < n; ++i) x.position[i] = base[i] + state.velocity[i] * dt + q[i];
        x.markKinematicsDirty();
        ForceBuffer force = external;
        internal.addExplicitInternalForces(cfg,x,force);
        std::vector<Vec3> a(n);
        for (std::size_t i=0; i<n; ++i) {
            a[i] = isFreeNode(state,i) ? q[i]*inv_dt2 :
                (state.constrained[i] ? state.constrained_step_acceleration[i] : Vec3{});
        }
        const auto ma = inertia.apply(a);
        r.resize(n);
        double norm = 0.0;
        for (std::size_t i=0; i<n; ++i) {
            r[i] = isFreeNode(state,i) ? ma[i]+inertia.transport[i]-force.values[i] : Vec3{};
            if (!std::isfinite(r[i].norm())) return std::numeric_limits<double>::infinity();
            norm = std::max(norm,r[i].norm());
        }
        return norm;
    };
    std::vector<Vec3> r;
    int range_rejections = 0;
    std::string range_error;
    auto tryResidual = [&](const std::vector<Vec3>& q, SimulationState& x, std::vector<Vec3>& values) {
        range_error.clear();
        try {
            return residual(q, x, values);
        } catch (const EdgeStrainOutOfRange& ex) {
            ++range_rejections;
            range_error = ex.what();
            return std::numeric_limits<double>::infinity();
        }
    };
    double norm = tryResidual(correction, trial, r);
    if (!range_error.empty()) {
        // An inertial prediction can overshoot even when the implicit solution is in range.
        for (std::size_t i=0; i<n; ++i)
            if (isFreeNode(state,i)) correction[i] = state.velocity[i] * (-dt);
        norm = tryResidual(correction, trial, r);
    }
    constexpr int max_corrections = 100;
    int iteration = 0;
    for (; norm >= tolerance && iteration < max_corrections; ++iteration) {
        if (!range_error.empty()) break;
        auto lower = inertia.lower, diag = inertia.diagonal, upper = inertia.upper;
        for (std::size_t i=0; i<n; ++i) {
            lower[i] = lower[i]*inv_dt2; diag[i] = diag[i]*inv_dt2; upper[i] = upper[i]*inv_dt2;
        }
        std::vector<AxialImplicitBlock> blocks;
        axial.assembleAxialImplicitBlocks(cfg,trial,blocks);
        for (const auto& b : blocks) {
            const auto i=static_cast<std::size_t>(b.node_i), j=static_cast<std::size_t>(b.node_j);
            const Mat3 k = outerProduct(b.direction,b.direction,b.stiffness-b.geometric_stiffness) +
                           Mat3::identity(b.geometric_stiffness);
            diag[i] += k; diag[j] += k;
            addOffDiagonal(lower,upper,i,j,k*-1.0); addOffDiagonal(lower,upper,j,i,k*-1.0);
        }
        std::vector<Vec3> rhs(n);
        for (std::size_t i=0; i<n; ++i) {
            rhs[i]=r[i]*-1.0;
            if (!isFreeNode(state,i)) { lower[i]={}; upper[i]={}; diag[i]=Mat3::identity(); rhs[i]={}; }
        }
        std::vector<Vec3> dx;
        try {
            dx = solveBlockTridiagonal(lower, diag, upper, rhs);
        } catch (const std::exception& ex) {
            StepResult failed;
            failed.status = SolverStatus::Failed;
            failed.dt = dt;
            failed.message = ex.what();
            return failed;
        }
        bool accepted = false;
        double scale = 1.0;
        for (int search=0; search<20; ++search) {
            auto next = trial;
            auto next_correction = correction;
            for (std::size_t i=0; i<n; ++i) next_correction[i] += dx[i]*scale;
            std::vector<Vec3> nr;
            const double new_norm = tryResidual(next_correction,next,nr);
            if (new_norm < norm || new_norm < tolerance) {
                correction=std::move(next_correction);
                trial=std::move(next); r=std::move(nr); norm=new_norm; accepted=true; break;
            }
            scale *= 0.5;
        }
        if (!accepted) break;
    }
    // Decide from the final residual, including the last permitted correction.
    if (norm < tolerance) {
        for (std::size_t i=0; i<n; ++i) {
            if (isFreeNode(state,i)) {
                state.position[i] += state.velocity[i]*dt + correction[i];
                state.velocity[i] += correction[i]*inv_dt;
                state.acceleration[i] = correction[i]*inv_dt2;
            } else if (state.constrained[i]) {
                state.acceleration[i] = state.constrained_step_acceleration[i];
            }
        }
        const auto ma = inertia.apply(state.acceleration);
        for (std::size_t i=0; i<n; ++i) state.force[i] = ma[i]+inertia.transport[i];
        state.markKinematicsDirty();
        auto result = StepResult::accepted(dt);
        result.axial = {norm, tolerance, iteration, range_rejections};
        return result;
    }
    StepResult failed;
    failed.status=SolverStatus::Failed; failed.dt=dt;
    std::ostringstream message;
    message << std::scientific << std::setprecision(16)
            << "nonlinear axial IMEX did not converge; residual_N=" << norm
            << " tolerance_N=" << tolerance << " iterations=" << std::min(iteration+1,max_corrections)
            << " reason=" << (!range_error.empty() ? "curve_range" :
                               iteration == max_corrections ? "iteration_limit" : "line_search");
    if (hasAxialCurve(cfg)) {
        message << " trial_time_s=" << state.time + dt << " range_rejections=" << range_rejections;
        if (!range_error.empty()) message << " " << range_error;
    }
    failed.message=message.str();
    return failed;
}

}  // namespace

StepResult ImexAxialIntegrator::step(
    const SolverCase& cfg,
    SimulationState& state,
    const ForceBuffer& explicit_forces,
    InternalModel& internal_model,
    double dt) {
    auto* axial_model = dynamic_cast<AxialImplicitModel*>(&internal_model);
    if (axial_model == nullptr) {
        StepResult failed;
        failed.status = SolverStatus::Failed;
        failed.dt = dt;
        failed.message = "ImexAxialIntegrator requires an AxialImplicitModel";
        return failed;
    }
    if (cfg.imex_axial_nonlinear_enabled || cfg.payout_material_transport_enabled) {
        return nonlinearAxialStep(cfg,state,explicit_forces,internal_model,*axial_model,dt);
    }

    const std::size_t n = state.nodeCount();
    ForceBuffer total_forces;
    total_forces.resize(n);
    for (std::size_t i = 0; i < n; ++i) {
        total_forces.values[i] = explicit_forces.values[i];
    }
    internal_model.addExplicitInternalForces(cfg, state, total_forces);
    refreshNodeMassMatrices(cfg, state);
    const LineInertia inertia = assembleLineInertia(cfg, state, state.time + 0.5 * dt);
    const auto momentum = inertia.apply(state.velocity);

    std::vector<Mat3> lower(n);
    std::vector<Mat3> diagonal(n);
    std::vector<Mat3> upper(n);
    std::vector<Vec3> rhs(n);

    const double inv_dt = 1.0 / dt;
    const double inv_dt2 = inv_dt * inv_dt;
    for (std::size_t i = 0; i < n; ++i) {
        if (!isFreeNode(state, i)) {
            diagonal[i] = Mat3::identity();
            if (state.constrained[i] != 0 && i < state.constrained_displacement.size()) {
                rhs[i] = state.constrained_displacement[i];
            } else {
                rhs[i] = {};
            }
            continue;
        }

        diagonal[i] = inertia.diagonal[i] * inv_dt2;
        lower[i] = inertia.lower[i] * inv_dt2;
        upper[i] = inertia.upper[i] * inv_dt2;
        rhs[i] = momentum[i] * inv_dt + total_forces.values[i] - inertia.transport[i];
        // Eliminate known acceleration from M_fc*a_c independently of the
        // geometric displacement used by the axial stiffness blocks below.
        auto eliminateKnownInertia = [&](std::size_t j, const Mat3& mass, Mat3& entry) {
            if (!isFreeNode(state,j)) {
                const Vec3 known_acceleration = state.constrained[j]
                    ? state.constrained_step_acceleration[j] : Vec3{};
                rhs[i] -= mass * (state.velocity[j]*inv_dt + known_acceleration);
                entry = {};
            }
        };
        if (i > 0) eliminateKnownInertia(i-1, inertia.lower[i], lower[i]);
        if (i+1 < n) eliminateKnownInertia(i+1, inertia.upper[i], upper[i]);
    }

    std::vector<AxialImplicitBlock> blocks;
    axial_model->assembleAxialImplicitBlocks(cfg, state, blocks);
    for (const AxialImplicitBlock& block : blocks) {
        const auto i = static_cast<std::size_t>(block.node_i);
        const auto j = static_cast<std::size_t>(block.node_j);
        const Mat3 stiffness = outerProduct(block.direction, block.direction, block.stiffness);
        const Mat3 negative_stiffness = stiffness * -1.0;

        if (isFreeNode(state, i)) {
            diagonal[i] += stiffness;
            addOffDiagonal(lower, upper, i, j, negative_stiffness);
        }
        if (isFreeNode(state, j)) {
            diagonal[j] += stiffness;
            addOffDiagonal(lower, upper, j, i, negative_stiffness);
        }
    }

    std::vector<Vec3> delta;
    try {
        delta = solveBlockTridiagonal(lower, diagonal, upper, rhs);
    } catch (const std::exception& ex) {
        StepResult failed;
        failed.status = SolverStatus::Failed;
        failed.dt = dt;
        failed.message = ex.what();
        return failed;
    }

    const std::vector<Vec3> old_velocity = state.velocity;
    for (std::size_t i = 0; i < n; ++i) {
        if (!isFreeNode(state, i)) {
            state.acceleration[i] = usesConsistentMass(cfg) && state.constrained[i] ?
                state.constrained_step_acceleration[i] : Vec3{};
            state.force[i] = {};
            continue;
        }

        state.position[i] += delta[i];
        state.velocity[i] = delta[i] * inv_dt;
        state.acceleration[i] = (state.velocity[i] - old_velocity[i]) * inv_dt;
        state.force[i] = applyMass(state, i, state.acceleration[i]);
    }

    if (usesConsistentMass(cfg)) {
        const auto inertial_force = inertia.apply(state.acceleration);
        for (std::size_t i = 0; i < n; ++i) {
            if (isFreeNode(state, i)) state.force[i] = inertial_force[i] + inertia.transport[i];
        }
    }

    state.markKinematicsDirty();

    ForceBuffer diagnostic_forces;
    diagnostic_forces.resize(n);
    internal_model.addExplicitInternalForces(cfg, state, diagnostic_forces);
    return StepResult::accepted(dt);
}

}  // namespace dynamics_solver
