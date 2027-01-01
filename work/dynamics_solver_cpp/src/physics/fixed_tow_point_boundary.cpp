#include "dynamics_solver/physics/fixed_tow_point_boundary.h"

namespace dynamics_solver {

FixedTowPointBoundary::FixedTowPointBoundary(Vec3 position) : position_(position) {}

void FixedTowPointBoundary::markConstrainedDofs(SimulationState& state) {
    if (state.nodeCount() == 0) {
        return;
    }
    state.constrained[0] = 1;
    state.inverse_mass[0] = 0.0;
}

bool FixedTowPointBoundary::syncKnownDofs(SimulationState& state, double) {
    if (state.nodeCount() == 0) {
        return false;
    }
    const bool changed = !nearlyEqual(state.position[0], position_) ||
                         !nearlyEqual(state.velocity[0], Vec3{});
    state.position[0] = position_;
    state.velocity[0] = {};
    state.acceleration[0] = {};
    return changed;
}

void FixedTowPointBoundary::collectReaction(const SimulationState&, SolverDiagnostics&) {}

}  // namespace dynamics_solver
