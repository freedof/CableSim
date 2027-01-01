#pragma once

#include "dynamics_solver/core/diagnostics.h"
#include "dynamics_solver/core/force_buffer.h"
#include "dynamics_solver/core/simulation_state.h"
#include "dynamics_solver/core/solver_case.h"
#include "dynamics_solver/model/internal_model.h"

namespace dynamics_solver {

class TimeIntegrator {
public:
    virtual ~TimeIntegrator() = default;

    virtual StepResult step(
        const SolverCase& cfg,
        SimulationState& state,
        const ForceBuffer& explicit_forces,
        InternalModel& internal_model,
        double dt) = 0;
};

}  // namespace dynamics_solver
