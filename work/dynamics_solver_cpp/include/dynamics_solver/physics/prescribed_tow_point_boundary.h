#pragma once

#include <memory>

#include "dynamics_solver/core/solver_case.h"
#include "dynamics_solver/physics/boundary_condition.h"

namespace dynamics_solver {

struct TowPointKinematics {
    Vec3 position{};
    Vec3 velocity{};
    Vec3 acceleration{};
};

class TowPointTrajectory {
public:
    virtual ~TowPointTrajectory() = default;
    virtual TowPointKinematics evaluate(double time) const = 0;
};

std::unique_ptr<TowPointTrajectory> makeTowPointTrajectory(const SolverCase& cfg);
std::unique_ptr<TowPointTrajectory> makePlatformPoseTrajectory(const SolverCase& cfg);
TowPointKinematics initialCableAnchor(const SolverCase& cfg);

class PrescribedTowPointBoundary final : public BoundaryCondition {
public:
    explicit PrescribedTowPointBoundary(const SolverCase& cfg);
    explicit PrescribedTowPointBoundary(std::unique_ptr<TowPointTrajectory> trajectory);

    void markConstrainedDofs(SimulationState& state) override;
    bool syncKnownDofs(SimulationState& state, double time) override;
    void prepareStepKnownDofs(SimulationState& state, double time, double dt) override;
    void collectReaction(const SimulationState& state, SolverDiagnostics& diagnostics) override;

    TowPointKinematics evaluate(double time) const;

private:
    std::unique_ptr<TowPointTrajectory> trajectory_;
};

}  // namespace dynamics_solver
