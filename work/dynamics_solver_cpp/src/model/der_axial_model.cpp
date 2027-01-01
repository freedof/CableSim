#include "dynamics_solver/model/der_axial_model.h"
#include "dynamics_solver/model/straight_axial.h"

#include <algorithm>

namespace dynamics_solver {

double axialTension(CompressionMode compression,double ea,double strain) {
    if(compression==CompressionMode::Bilinear) throw std::invalid_argument("bilinear axial force needs a compression ratio");
    return signedAxialForce(ea,strain,compression==CompressionMode::TensionOnly?0.:1.);
}

void DerAxialModel::ensureKinematics(SimulationState& state) {
    if (!state.kinematics_dirty && state.kinematics_version == state.state_version) {
        return;
    }

    for (std::size_t e = 0; e < state.edgeCount(); ++e) {
        const auto i = static_cast<std::size_t>(state.edge_i[e]);
        const auto j = static_cast<std::size_t>(state.edge_j[e]);
        const Vec3 d = state.position[j] - state.position[i];
        const double length = d.norm();
        state.edge_length[e] = length;
        state.edge_tangent[e] = normalized(d);
        const double rest = std::max(state.rest_length[e], 1e-12);
        state.strain[e] = (length - rest) / rest;
    }

    state.curvature.assign(state.nodeCount(), 0.0);
    state.kinematics_dirty = false;
    state.kinematics_version = state.state_version;
    recompute_count_ += 1;
}

void DerAxialModel::addExplicitInternalForces(
    const SolverCase& cfg,
    SimulationState& state,
    ForceBuffer& forces) {
    ensureKinematics(state);
    updateStraightAxial(cfg, state, &forces);
}

void DerAxialModel::solveImplicitPart(SimulationState&, double) {}

void DerAxialModel::updateDiagnostics(
    const SolverCase& cfg,
    SimulationState& state,
    SolverDiagnostics& diagnostics) {
    ensureKinematics(state);
    updateStraightAxial(cfg, state);
    diagnostics.kinematics_recompute_count = recompute_count_;
}

void DerAxialModel::assembleAxialImplicitBlocks(
    const SolverCase& cfg,
    SimulationState& state,
    std::vector<AxialImplicitBlock>& blocks) {
    ensureKinematics(state);
    assembleStraightAxialBlocks(cfg, state, blocks);
}

void assembleStraightAxialBlocks(const SolverCase& cfg, const SimulationState& state,
                                 std::vector<AxialImplicitBlock>& blocks) {
    blocks.clear();

    for (std::size_t e = 0; e < state.edgeCount(); ++e) {
        const double rest = std::max(state.rest_length[e], 1e-12);
        const auto response = edgeAxialResponse(cfg, state, e);
        const double stiffness = response.tangent / rest;
        if (stiffness <= 0.0) {
            continue;
        }

        AxialImplicitBlock block;
        block.node_i = state.edge_i[e];
        block.node_j = state.edge_j[e];
        block.stiffness = stiffness;
        block.geometric_stiffness = response.force / std::max(state.edge_length[e], 1e-12);
        block.direction = state.edge_tangent[e];
        blocks.push_back(block);
    }
}

}  // namespace dynamics_solver
