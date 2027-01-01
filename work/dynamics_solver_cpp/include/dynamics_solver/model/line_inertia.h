#pragma once

#include "dynamics_solver/core/simulation_state.h"
#include "dynamics_solver/core/solver_case.h"

namespace dynamics_solver {

struct LineInertia {
    std::vector<Mat3> lower, diagonal, upper;
    std::vector<Vec3> transport;
    std::vector<Vec3> apply(const std::vector<Vec3>& values) const;
    std::vector<Vec3> impulseResponse(const SimulationState& state, const std::vector<Vec3>& impulse) const;
    std::vector<Vec3> acceleration(const SimulationState& state,
                                   const std::vector<Vec3>& forces) const;
};

struct MaterialMoments {
    double mass = 0.0;
    Vec3 momentum{};
    double kinetic_energy = 0.0;
};

struct WaterInertiaSample {
    Vec3 momentum{};
    double kinetic_energy = 0.0;
    // Positive inertial demand; the corresponding water force on the cable is negative.
    std::vector<Vec3> inertial_load;
};
WaterInertiaSample sampleConsistentWaterInertia(const SolverCase& cfg, const SimulationState& state,
    double time, const std::vector<Vec3>* acceleration = nullptr, bool linear_field = false);

bool usesConsistentMass(const SolverCase& cfg);
void validateLineInertia(const SolverCase& cfg);
double payoutInstantaneousSpeed(const SolverCase& cfg, double time);
double payoutSpeedDerivative(const SolverCase& cfg, double time);
Vec3 inletMaterialVelocity(const SolverCase& cfg, const SimulationState& state, double time);
Vec3 forceSamplingVelocity(const SolverCase& cfg, const SimulationState& state, std::size_t node);
LineInertia assembleLineInertia(const SolverCase& cfg, const SimulationState& state, double time);
MaterialMoments integrateMaterialMoments(const SolverCase& cfg, const SimulationState& state, double time,
                                        bool linear_field = false);

}  // namespace dynamics_solver
