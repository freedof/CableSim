#pragma once

#include "dynamics_solver/model/axial_implicit_model.h"
#include "dynamics_solver/model/internal_model.h"

namespace dynamics_solver {

double axialTension(CompressionMode compression,double ea,double strain);

class DerAxialModel final : public InternalModel, public AxialImplicitModel {
public:
    void ensureKinematics(SimulationState& state) override;
    void addExplicitInternalForces(
        const SolverCase& cfg,
        SimulationState& state,
        ForceBuffer& forces) override;
    void solveImplicitPart(SimulationState& state, double dt) override;
    void updateDiagnostics(
        const SolverCase& cfg,
        SimulationState& state,
        SolverDiagnostics& diagnostics) override;

    void assembleAxialImplicitBlocks(
        const SolverCase& cfg,
        SimulationState& state,
        std::vector<AxialImplicitBlock>& blocks) override;

private:
    int recompute_count_ = 0;
};

}  // namespace dynamics_solver
