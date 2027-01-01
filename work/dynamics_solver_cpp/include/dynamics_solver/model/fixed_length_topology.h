#pragma once

#include "dynamics_solver/model/line_topology.h"

namespace dynamics_solver {

class FixedLengthTopology final : public LineTopology {
public:
    bool updateActiveSet(
        const SolverCase& cfg,
        SimulationState& state,
        double dt) override;
};

SimulationState makeFixedLengthInitialState(const SolverCase& cfg);

}  // namespace dynamics_solver
