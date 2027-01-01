#pragma once

#include <optional>

#include "dynamics_solver/model/payout_retrieval_topology.h"

namespace dynamics_solver::detail {

struct ArcMerge {
    double cut = 0.0;
    Vec3 position, velocity, acceleration;
};

// Propose a split of the A-D material patch; does not select or apply an event.
// A fixed material cut evaluates one candidate; production uses the default search.
const char* proposeLocalArc(const SolverCase&, const SimulationState&, double time, ArcMerge&,
                            std::optional<double> fixed_cut = std::nullopt);

}  // namespace dynamics_solver::detail
