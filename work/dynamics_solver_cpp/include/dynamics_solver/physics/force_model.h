#pragma once

#include "dynamics_solver/core/force_buffer.h"
#include "dynamics_solver/core/simulation_state.h"
#include "dynamics_solver/core/solver_case.h"
#include "dynamics_solver/physics/environment_field.h"

namespace dynamics_solver {

class ForceModel {
public:
    virtual ~ForceModel() = default;

    virtual void addForces(
        const SolverCase& cfg,
        const SimulationState& state,
        const EnvironmentField& environment,
        ForceBuffer& forces) = 0;
};

}  // namespace dynamics_solver
