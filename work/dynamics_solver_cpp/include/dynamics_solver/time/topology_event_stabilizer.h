#pragma once

#include "dynamics_solver/core/diagnostics.h"
#include "dynamics_solver/core/force_buffer.h"
#include "dynamics_solver/core/simulation_state.h"
#include "dynamics_solver/core/solver_case.h"

namespace dynamics_solver {

class TopologyEventStabilizer {
public:
    void begin(
        const SolverCase& cfg,
        const SimulationState& state,
        const ForceBuffer& assembled_forces,
        double event_time,
        SolverDiagnostics& diagnostics);

    void addForces(
        const SimulationState& state,
        double time,
        double dt,
        ForceBuffer& forces,
        SolverDiagnostics& diagnostics);

    bool active(double time) const;

private:
    ForceBuffer initial_correction_;
    double start_time_ = 0.0;
    double duration_ = 0.0;
    double cumulative_impulse_ = 0.0;
    double cumulative_work_ = 0.0;
};

}  // namespace dynamics_solver
