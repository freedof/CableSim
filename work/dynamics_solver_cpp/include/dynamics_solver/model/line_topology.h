#pragma once

#include "dynamics_solver/core/diagnostics.h"
#include "dynamics_solver/core/simulation_state.h"
#include "dynamics_solver/core/solver_case.h"

namespace dynamics_solver {

class LineTopology {
public:
    virtual ~LineTopology() = default;

    virtual double recommendedStepSize(
        const SolverCase&,
        const SimulationState&,
        double proposed_dt) const {
        return proposed_dt;
    }

    virtual bool updateActiveSet(
        const SolverCase& cfg,
        SimulationState& state,
        double dt) = 0;

    virtual bool stageStartEvent(const SolverCase&, const SimulationState&, double) { return false; }

    virtual bool finalizeStep(
        const SolverCase&,
        SimulationState&,
        double) {
        return false;
    }

    virtual bool eventRefinementActive() const {
        return false;
    }

    virtual TopologyEventKind pendingEventKind() const {
        return TopologyEventKind::None;
    }
};

}  // namespace dynamics_solver
