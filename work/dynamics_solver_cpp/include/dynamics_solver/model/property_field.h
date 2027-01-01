#pragma once

#include "dynamics_solver/core/simulation_state.h"
#include "dynamics_solver/core/solver_case.h"

namespace dynamics_solver {

class PropertyField {
public:
    virtual ~PropertyField() = default;

    virtual bool updateEdgeProperties(const SolverCase& cfg, SimulationState& state) = 0;
};

}  // namespace dynamics_solver
