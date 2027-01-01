#pragma once

#include <cstddef>

#include "dynamics_solver/core/simulation_state.h"
#include "dynamics_solver/core/solver_case.h"

namespace dynamics_solver {

Mat3 directionalAddedMass(const Vec3& unit_tangent, double normal_mass, double tangential_mass);
void refreshNodeMassMatrices(const SolverCase& cfg, SimulationState& state);

Vec3 applyMass(const SimulationState& state, std::size_t node, const Vec3& acceleration);

Vec3 applyInverseMass(const SimulationState& state, std::size_t node, const Vec3& force);

double effectiveScalarMassForConstraints(const SimulationState& state, std::size_t node);

double maxNodeAddedMass(const SimulationState& state);

}  // namespace dynamics_solver
