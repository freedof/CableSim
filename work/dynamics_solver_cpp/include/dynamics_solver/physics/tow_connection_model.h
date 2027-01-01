#pragma once

#include "dynamics_solver/core/force_buffer.h"
#include "dynamics_solver/core/simulation_state.h"
#include "dynamics_solver/core/solver_case.h"

namespace dynamics_solver {

struct TowConnectionDiagnostics {
    Vec3 applied_moment{};
    Vec3 effective_bending_moment{};
    Vec3 recovered_moment{};
    double moment_error = 0.0;
    double equivalent_force_norm = 0.0;
};

const char* toString(TowConnectionKind value);

void validateTowConnection(const SolverCase& cfg, const SimulationState& state);

TowConnectionDiagnostics computeTowConnectionDiagnostics(
    const SolverCase& cfg,
    const SimulationState& state);

void addTowConnectionForces(
    const SolverCase& cfg,
    const SimulationState& state,
    ForceBuffer& forces);

}  // namespace dynamics_solver
