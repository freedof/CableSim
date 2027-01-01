#include "dynamics_solver/physics/tow_connection_model.h"

#include <algorithm>
#include <stdexcept>
#include <string>

namespace dynamics_solver {

namespace {

constexpr double kSmall = 1e-12;

bool hasAppliedMoment(const SolverCase& cfg) {
    return cfg.tow_applied_moment.norm() > kSmall;
}

bool supportsEndpointBendingMoment(const SolverCase& cfg) {
    return cfg.element_model == ElementModelKind::DerAxialBending &&
           cfg.integrator == IntegratorKind::ImexAxial;
}

Vec3 firstSpan(const SimulationState& state) {
    if (state.nodeCount() < 2) {
        return {};
    }
    return state.position[1] - state.position[0];
}

void requireUsableFirstSpan(const SimulationState& state) {
    if (state.nodeCount() < 2) {
        throw std::invalid_argument("AppliedBendingMoment requires at least two cable nodes");
    }
    if (firstSpan(state).norm2() <= kSmall * kSmall) {
        throw std::invalid_argument("AppliedBendingMoment requires a nonzero first span");
    }
}

Vec3 bendingComponent(const Vec3& moment, const Vec3& span) {
    const Vec3 tangent = normalized(span);
    return moment - tangent * dot(moment, tangent);
}

Vec3 equivalentForceAtNode1(const Vec3& bending_moment, const Vec3& span) {
    const double r2 = std::max(span.norm2(), kSmall);
    return cross(span, bending_moment) * (-1.0 / r2);
}

}  // namespace

const char* toString(TowConnectionKind value) {
    switch (value) {
    case TowConnectionKind::Pinned:
        return "Pinned";
    case TowConnectionKind::AppliedBendingMoment:
        return "AppliedBendingMoment";
    case TowConnectionKind::ClampedTangent:
        return "ClampedTangent";
    case TowConnectionKind::FairleadPulley:
        return "FairleadPulley";
    }
    return "Pinned";
}

void validateTowConnection(const SolverCase& cfg, const SimulationState& state) {
    switch (cfg.tow_connection) {
    case TowConnectionKind::Pinned:
        if (hasAppliedMoment(cfg)) {
            throw std::invalid_argument(
                "tow_applied_moment is nonzero but TowConnectionKind::Pinned does not transmit bending moment");
        }
        return;
    case TowConnectionKind::AppliedBendingMoment:
        if (!supportsEndpointBendingMoment(cfg)) {
            throw std::invalid_argument(
                "TowConnectionKind::AppliedBendingMoment requires "
                "ElementModelKind::DerAxialBending with IntegratorKind::ImexAxial");
        }
        requireUsableFirstSpan(state);
        return;
    case TowConnectionKind::ClampedTangent:
        throw std::invalid_argument("TowConnectionKind::ClampedTangent is reserved and not implemented");
    case TowConnectionKind::FairleadPulley:
        throw std::invalid_argument("TowConnectionKind::FairleadPulley is reserved and not implemented");
    }
}

TowConnectionDiagnostics computeTowConnectionDiagnostics(
    const SolverCase& cfg,
    const SimulationState& state) {
    TowConnectionDiagnostics diagnostics;
    diagnostics.applied_moment = cfg.tow_applied_moment;

    if (cfg.tow_connection != TowConnectionKind::AppliedBendingMoment || state.nodeCount() < 2) {
        return diagnostics;
    }

    const Vec3 span = firstSpan(state);
    if (span.norm2() <= kSmall * kSmall) {
        return diagnostics;
    }

    diagnostics.effective_bending_moment = bendingComponent(cfg.tow_applied_moment, span);
    const Vec3 force_node_1 = equivalentForceAtNode1(diagnostics.effective_bending_moment, span);
    diagnostics.recovered_moment = cross(span, force_node_1);
    diagnostics.moment_error = (diagnostics.recovered_moment - diagnostics.effective_bending_moment).norm();
    diagnostics.equivalent_force_norm = force_node_1.norm();
    return diagnostics;
}

void addTowConnectionForces(
    const SolverCase& cfg,
    const SimulationState& state,
    ForceBuffer& forces) {
    if (cfg.tow_connection != TowConnectionKind::AppliedBendingMoment || state.nodeCount() < 2 ||
        forces.size() < 2) {
        return;
    }

    const Vec3 span = firstSpan(state);
    if (span.norm2() <= kSmall * kSmall) {
        return;
    }

    const Vec3 bending_moment = bendingComponent(cfg.tow_applied_moment, span);
    const Vec3 force_node_1 = equivalentForceAtNode1(bending_moment, span);
    forces.values[0] -= force_node_1;
    forces.values[1] += force_node_1;
}

}  // namespace dynamics_solver
