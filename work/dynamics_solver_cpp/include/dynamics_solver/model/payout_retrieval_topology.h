#pragma once

#include "dynamics_solver/model/line_topology.h"

namespace dynamics_solver {

class PayoutRetrievalTopology final : public LineTopology {
public:
    double recommendedStepSize(
        const SolverCase& cfg,
        const SimulationState& state,
        double proposed_dt) const override;

    bool updateActiveSet(
        const SolverCase& cfg,
        SimulationState& state,
        double dt) override;

    bool finalizeStep(
        const SolverCase& cfg,
        SimulationState& state,
        double end_time) override;

    bool eventRefinementActive() const override;
    bool stageStartEvent(const SolverCase&, const SimulationState&, double) override;
    TopologyEventKind pendingEventKind() const override;

private:
    enum class PendingEvent {
        None,
        Release,
        Retrieval
    };

    PendingEvent pending_event_ = PendingEvent::None;
    double refinement_remaining_ = 0.0;
};

SimulationState makePayoutRetrievalInitialState(const SolverCase& cfg);

double payoutNominalFirstEdgeLength(const SolverCase& cfg);
double payoutResolvedMinFirstEdgeLength(const SolverCase& cfg, double nominal_first_edge_length);
double payoutEventWaveTime(const SolverCase& cfg);
double payoutEventStepSize(const SolverCase& cfg);

}  // namespace dynamics_solver
