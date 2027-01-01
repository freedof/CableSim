#include "dynamics_solver/time/semi_implicit_euler.h"

#include "dynamics_solver/model/mass_properties.h"

namespace dynamics_solver {

StepResult SemiImplicitEulerIntegrator::step(
    const SolverCase& cfg,
    SimulationState& state,
    const ForceBuffer& explicit_forces,
    InternalModel& internal_model,
    double dt) {
    ForceBuffer total_forces;
    total_forces.resize(state.nodeCount());
    for (std::size_t i = 0; i < state.nodeCount(); ++i) {
        total_forces.values[i] = explicit_forces.values[i];
    }

    internal_model.addExplicitInternalForces(cfg, state, total_forces);
    refreshNodeMassMatrices(cfg, state);

    for (std::size_t i = 0; i < state.nodeCount(); ++i) {
        if (state.constrained[i] != 0 || state.active[i] == 0) {
            continue;
        }
        state.acceleration[i] = applyInverseMass(state, i, total_forces.values[i]);
        state.velocity[i] += state.acceleration[i] * dt;
        state.position[i] += state.velocity[i] * dt;
    }
    state.force = total_forces.values;
    state.markKinematicsDirty();
    return StepResult::accepted(dt);
}

}  // namespace dynamics_solver
