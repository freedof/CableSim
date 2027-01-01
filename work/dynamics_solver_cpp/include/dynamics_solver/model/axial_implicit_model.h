#pragma once

#include <vector>

#include "dynamics_solver/core/math_types.h"
#include "dynamics_solver/core/simulation_state.h"
#include "dynamics_solver/core/solver_case.h"

namespace dynamics_solver {

struct AxialImplicitBlock {
    int node_i = 0;
    int node_j = 0;
    double stiffness = 0.0;
    double geometric_stiffness = 0.0;
    Vec3 direction{};
};

class AxialImplicitModel {
public:
    virtual ~AxialImplicitModel() = default;

    virtual void assembleAxialImplicitBlocks(
        const SolverCase& cfg,
        SimulationState& state,
        std::vector<AxialImplicitBlock>& blocks) = 0;
};

void assembleStraightAxialBlocks(const SolverCase&, const SimulationState&,
                                 std::vector<AxialImplicitBlock>&);

}  // namespace dynamics_solver
