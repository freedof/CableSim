#pragma once

#include "dynamics_solver/core/diagnostics.h"
#include "dynamics_solver/core/force_buffer.h"
#include "dynamics_solver/core/simulation_state.h"
#include "dynamics_solver/core/solver_case.h"

namespace dynamics_solver {

class InternalModel {
public:
    virtual ~InternalModel() = default;

    virtual void ensureKinematics(SimulationState& state) = 0;
    virtual void addExplicitInternalForces(
        const SolverCase& cfg,
        SimulationState& state,
        ForceBuffer& forces) = 0;
    virtual void solveImplicitPart(SimulationState& state, double dt) = 0;
    virtual void updateDiagnostics(
        const SolverCase& cfg,
        SimulationState& state,
        SolverDiagnostics& diagnostics) = 0;
};

}  // namespace dynamics_solver
