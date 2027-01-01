#pragma once

#include "dynamics_solver/physics/force_model.h"

namespace dynamics_solver {

Vec3 morisonDrag(const Vec3& relative,const Vec3& tangent,double rho,double diameter,double cd_n,double cd_t,double length);

class WetWeightForce final : public ForceModel {
public:
    void addForces(
        const SolverCase& cfg,
        const SimulationState& state,
        const EnvironmentField& environment,
        ForceBuffer& forces) override;
};

class LinearDampingForce final : public ForceModel {
public:
    void addForces(
        const SolverCase& cfg,
        const SimulationState& state,
        const EnvironmentField& environment,
        ForceBuffer& forces) override;
};

class MorisonDragForce final : public ForceModel {
public:
    void addForces(
        const SolverCase& cfg,
        const SimulationState& state,
        const EnvironmentField& environment,
        ForceBuffer& forces) override;
};

class NodalExternalForce final : public ForceModel {
public:
    void addForces(
        const SolverCase& cfg,
        const SimulationState& state,
        const EnvironmentField& environment,
        ForceBuffer& forces) override;
};

class ArcLengthDistributedForce final : public ForceModel {
public:
    void addForces(
        const SolverCase& cfg,
        const SimulationState& state,
        const EnvironmentField& environment,
        ForceBuffer& forces) override;
};

class SpringDamperForce final : public ForceModel {
public:
    void addForces(
        const SolverCase& cfg,
        const SimulationState& state,
        const EnvironmentField& environment,
        ForceBuffer& forces) override;
};

double evaluateLoadTimeScale(const LoadTimeFunction& time_function, double time);

struct ExternalLoadSummary {
    Vec3 nodal_total;
    Vec3 distributed_total;
    Vec3 spring_total;
    Vec3 user_total;
    double max_nodal_force = 0.0;
    double max_distributed_force = 0.0;
    double max_spring_force = 0.0;
};

ExternalLoadSummary computeExternalLoadSummary(
    const SolverCase& cfg,
    const SimulationState& state);

}  // namespace dynamics_solver
