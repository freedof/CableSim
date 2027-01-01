#pragma once

#include "dynamics_solver/core/math_types.h"
#include "dynamics_solver/physics/boundary_condition.h"

namespace dynamics_solver {

class FixedTowPointBoundary final : public BoundaryCondition {
public:
    explicit FixedTowPointBoundary(Vec3 position = {});

    void markConstrainedDofs(SimulationState& state) override;
    bool syncKnownDofs(SimulationState& state, double time) override;
    void collectReaction(const SimulationState& state, SolverDiagnostics& diagnostics) override;

private:
    Vec3 position_{};
};

}  // namespace dynamics_solver
