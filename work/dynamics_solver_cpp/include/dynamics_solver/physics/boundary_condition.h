#pragma once

#include "dynamics_solver/core/diagnostics.h"
#include "dynamics_solver/core/simulation_state.h"

namespace dynamics_solver {

class BoundaryCondition {
public:
    virtual ~BoundaryCondition() = default;

    virtual void markConstrainedDofs(SimulationState& state) = 0;
    virtual bool syncKnownDofs(SimulationState& state, double time) = 0;
    virtual void prepareStepKnownDofs(SimulationState& state, double time, double dt) {
        (void)time;
        (void)dt;
        state.constrained_displacement.assign(state.nodeCount(), {});
        state.constrained_step_acceleration = state.acceleration;
    }
    virtual void collectReaction(const SimulationState& state, SolverDiagnostics& diagnostics) = 0;
};

}  // namespace dynamics_solver
