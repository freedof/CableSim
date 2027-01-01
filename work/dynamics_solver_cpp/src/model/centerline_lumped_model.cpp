#include "dynamics_solver/model/centerline_lumped_model.h"
#include "dynamics_solver/model/straight_axial.h"

#include <algorithm>

namespace dynamics_solver {

void CenterlineLumpedModel::ensureKinematics(SimulationState& state) {
    if (!state.kinematics_dirty && state.kinematics_version == state.state_version) {
        return;
    }

    for (std::size_t e = 0; e < state.edgeCount(); ++e) {
        const int i = state.edge_i[e];
        const int j = state.edge_j[e];
        const Vec3 d = state.position[static_cast<std::size_t>(j)] -
                       state.position[static_cast<std::size_t>(i)];
        const double length = d.norm();
        state.edge_length[e] = length;
        state.edge_tangent[e] = normalized(d);
        const double rest = std::max(state.rest_length[e], 1e-12);
        state.strain[e] = (length - rest) / rest;
    }

    state.curvature.assign(state.nodeCount(), 0.0);
    for (std::size_t i = 1; i + 1 < state.nodeCount(); ++i) {
        const Vec3 t0 = normalized(state.position[i] - state.position[i - 1]);
        const Vec3 t1 = normalized(state.position[i + 1] - state.position[i]);
        const double ds = 0.5 * (state.rest_length[i - 1] + state.rest_length[i]);
        state.curvature[i] = (t1 - t0).norm() / std::max(ds, 1e-12);
    }

    state.kinematics_dirty = false;
    state.kinematics_version = state.state_version;
    recompute_count_ += 1;
}

void CenterlineLumpedModel::addExplicitInternalForces(
    const SolverCase& cfg,
    SimulationState& state,
    ForceBuffer& forces) {
    ensureKinematics(state);
    updateStraightAxial(cfg, state, &forces);
}

void CenterlineLumpedModel::solveImplicitPart(SimulationState&, double) {}

void CenterlineLumpedModel::assembleAxialImplicitBlocks(const SolverCase& cfg, SimulationState& state,
                                                        std::vector<AxialImplicitBlock>& blocks) {
    ensureKinematics(state);
    assembleStraightAxialBlocks(cfg, state, blocks);
}

void CenterlineLumpedModel::updateDiagnostics(
    const SolverCase& cfg,
    SimulationState& state,
    SolverDiagnostics& diagnostics) {
    ensureKinematics(state);
    updateStraightAxial(cfg, state);
    diagnostics.kinematics_recompute_count = recompute_count_;
}

}  // namespace dynamics_solver
