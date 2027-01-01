#include "dynamics_solver/model/mass_properties.h"

#include <algorithm>
#include <cmath>

#include "dynamics_solver/time/block_tridiagonal_solver.h"

namespace dynamics_solver {

namespace {

constexpr double kPi = 3.14159265358979323846264338327950288;

double component(const Vec3& value, int index) {
    if (index == 0) {
        return value.x;
    }
    if (index == 1) {
        return value.y;
    }
    return value.z;
}

bool nonzeroMatrix(const Mat3& value) {
    for (int r = 0; r < 3; ++r) {
        for (int c = 0; c < 3; ++c) {
            if (std::abs(value.v[r][c]) > 0.0) {
                return true;
            }
        }
    }
    return false;
}

double trace(const Mat3& value) {
    return value.v[0][0] + value.v[1][1] + value.v[2][2];
}

double edgeAverage(const std::vector<double>& values, const SimulationState& state, std::size_t node, double fallback) {
    double sum = 0.0;
    int count = 0;
    if (node > 0 && node - 1 < values.size()) {
        sum += values[node - 1];
        count += 1;
    }
    if (node < state.edgeCount() && node < values.size()) {
        sum += values[node];
        count += 1;
    }
    return count > 0 ? sum / static_cast<double>(count) : fallback;
}

Vec3 tangentAtNode(const SimulationState& state, std::size_t node) {
    Vec3 tangent{};
    if (node > 0 && node - 1 < state.edge_tangent.size()) {
        tangent += state.edge_tangent[node - 1];
    }
    if (node < state.edge_tangent.size()) {
        tangent += state.edge_tangent[node];
    }
    const Vec3 out = normalized(tangent);
    if (out.norm2() > 0.0) {
        return out;
    }
    return {1.0, 0.0, 0.0};
}

Mat3 zeroInverseForConstrained(const SimulationState& state, std::size_t node, const Mat3& mass) {
    if (node < state.inverse_mass.size() && state.inverse_mass[node] <= 0.0) {
        return {};
    }
    return inverse(mass);
}

}  // namespace

Mat3 directionalAddedMass(const Vec3& t, double normal_mass, double tangential_mass) {
    const Mat3 tt = outerProduct(t,t);
    return (Mat3::identity()-tt)*normal_mass + tt*tangential_mass;
}

void refreshNodeMassMatrices(const SolverCase& cfg, SimulationState& state) {
    const std::size_t n = state.nodeCount();
    if (state.mass_matrix.size() != n) {
        state.mass_matrix.assign(n, {});
    }
    if (state.inverse_mass_matrix.size() != n) {
        state.inverse_mass_matrix.assign(n, {});
    }
    if (state.added_mass_normal.size() != n) {
        state.added_mass_normal.assign(n, 0.0);
    }
    if (state.added_mass_tangential.size() != n) {
        state.added_mass_tangential.assign(n, 0.0);
    }

    for (std::size_t i = 0; i < n; ++i) {
        const double structural_mass =
            i < state.mass_inertia.size() ? std::max(0.0, state.mass_inertia[i]) : 0.0;
        const double diameter = edgeAverage(state.edge_diameter, state, i, cfg.line.diameter);
        const double ca_n = edgeAverage(state.edge_Ca_n, state, i, cfg.line.added_mass_enabled ? cfg.line.Ca_n : 0.0);
        const double ca_t = edgeAverage(state.edge_Ca_t, state, i, cfg.line.added_mass_enabled ? cfg.line.Ca_t : 0.0);
        const double length = i < state.representative_length.size() ? state.representative_length[i] : 0.0;
        const double displaced_mass = cfg.rho_water * kPi * diameter * diameter * 0.25 * length;
        double added_n = displaced_mass * std::max(0.0, ca_n);
        double added_t = displaced_mass * std::max(0.0, ca_t);
        if (!state.edge_mass_per_length.empty() && i>0 && i<state.edgeCount() &&
            (state.edge_diameter[i-1]!=state.edge_diameter[i] || state.edge_Ca_n[i-1]!=state.edge_Ca_n[i] ||
             state.edge_Ca_t[i-1]!=state.edge_Ca_t[i])) {
            added_n = added_t = 0.0;
            for (std::size_t e=i-1; e<=i; ++e) {
                const double d = state.edge_diameter[e];
                const double half = cfg.rho_water*kPi*d*d*state.rest_length[e]/8.0;
                added_n += half*state.edge_Ca_n[e];
                added_t += half*state.edge_Ca_t[e];
            }
        }

        state.added_mass_normal[i] = added_n;
        state.added_mass_tangential[i] = added_t;

        Mat3 mass = Mat3::identity(structural_mass);
        if (added_n > 0.0 || added_t > 0.0) {
            mass += directionalAddedMass(tangentAtNode(state,i), added_n, added_t);
        }

        state.mass_matrix[i] = mass;
        if (trace(mass) > 0.0) {
            state.inverse_mass_matrix[i] = zeroInverseForConstrained(state, i, mass);
        } else {
            state.inverse_mass_matrix[i] = {};
        }

        if (i < state.inverse_mass.size() && state.inverse_mass[i] > 0.0) {
            const double scalar_mass = effectiveScalarMassForConstraints(state, i);
            state.inverse_mass[i] = scalar_mass > 0.0 ? 1.0 / scalar_mass : 0.0;
        }
    }
}

Vec3 applyMass(const SimulationState& state, std::size_t node, const Vec3& acceleration) {
    if (node < state.mass_matrix.size() && nonzeroMatrix(state.mass_matrix[node])) {
        return state.mass_matrix[node] * acceleration;
    }
    if (node < state.mass_inertia.size()) {
        return acceleration * state.mass_inertia[node];
    }
    return {};
}

Vec3 applyInverseMass(const SimulationState& state, std::size_t node, const Vec3& force) {
    if (node < state.inverse_mass_matrix.size() && nonzeroMatrix(state.inverse_mass_matrix[node])) {
        return state.inverse_mass_matrix[node] * force;
    }
    if (node < state.inverse_mass.size() && state.inverse_mass[node] > 0.0) {
        return force * state.inverse_mass[node];
    }
    if (node < state.mass_inertia.size() && state.mass_inertia[node] > 0.0) {
        return force * (1.0 / state.mass_inertia[node]);
    }
    return {};
}

double effectiveScalarMassForConstraints(const SimulationState& state, std::size_t node) {
    if (node < state.mass_matrix.size() && nonzeroMatrix(state.mass_matrix[node])) {
        return trace(state.mass_matrix[node]) / 3.0;
    }
    if (node < state.inverse_mass.size() && state.inverse_mass[node] > 0.0) {
        return 1.0 / state.inverse_mass[node];
    }
    if (node < state.mass_inertia.size()) {
        return state.mass_inertia[node];
    }
    return 0.0;
}

double maxNodeAddedMass(const SimulationState& state) {
    double value = 0.0;
    for (std::size_t i = 0; i < state.nodeCount(); ++i) {
        const double normal = i < state.added_mass_normal.size() ? state.added_mass_normal[i] : 0.0;
        const double tangential = i < state.added_mass_tangential.size() ? state.added_mass_tangential[i] : 0.0;
        value = std::max(value, std::max(normal, tangential));
    }
    return value;
}

}  // namespace dynamics_solver
