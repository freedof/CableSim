#pragma once

#include "dynamics_solver/time/time_integrator.h"

namespace dynamics_solver {

class SemiImplicitEulerIntegrator final : public TimeIntegrator {
public:
    StepResult step(
        const SolverCase& cfg,
        SimulationState& state,
        const ForceBuffer& explicit_forces,
        InternalModel& internal_model,
        double dt) override;
};

}  // namespace dynamics_solver
