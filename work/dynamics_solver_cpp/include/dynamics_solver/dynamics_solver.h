#pragma once

#include <memory>
#include <optional>

#include "dynamics_solver/core/diagnostics.h"
#include "dynamics_solver/core/force_buffer.h"
#include "dynamics_solver/core/simulation_state.h"
#include "dynamics_solver/core/solver_case.h"
#include "dynamics_solver/model/internal_model.h"
#include "dynamics_solver/model/line_topology.h"
#include "dynamics_solver/model/property_field.h"
#include "dynamics_solver/physics/boundary_condition.h"
#include "dynamics_solver/physics/environment_field.h"
#include "dynamics_solver/physics/force_assembler.h"
#include "dynamics_solver/time/time_integrator.h"
#include "dynamics_solver/time/topology_event_stabilizer.h"

namespace dynamics_solver {

class DynamicsSolver {
public:
    DynamicsSolver(
        SolverCase cfg,
        SimulationState initial_state,
        std::unique_ptr<LineTopology> topology,
        std::unique_ptr<PropertyField> property_field,
        std::unique_ptr<EnvironmentField> environment,
        std::unique_ptr<BoundaryCondition> boundary,
        std::unique_ptr<InternalModel> internal_model,
        std::unique_ptr<TimeIntegrator> integrator,
        ForceAssembler force_assembler = {});

    StepResult step();
    StepResult run();

    const SimulationState& state() const {
        return state_;
    }

    const SolverDiagnostics& diagnostics() const {
        return diagnostics_;
    }

    const SolverCase& config() const {
        return cfg_;
    }

private:
    StepResult advanceStep();
    StepResult advanceMechanics(const SolverCase& cfg, double step_limit);
    void finalizeTopology(const SolverCase& cfg, double time);

    SolverCase cfg_;
    std::optional<SolverCase> drive_;
    SimulationState state_;
    SimulationState step_snapshot_;
    StepResult terminal_result_;
    double time_roundoff_ = 0.0;
    std::unique_ptr<LineTopology> topology_;
    std::unique_ptr<PropertyField> property_field_;
    std::unique_ptr<EnvironmentField> environment_;
    std::unique_ptr<BoundaryCondition> boundary_;
    std::unique_ptr<InternalModel> internal_model_;
    std::unique_ptr<TimeIntegrator> integrator_;
    ForceAssembler force_assembler_;
    TopologyEventStabilizer topology_event_stabilizer_;
    SolverDiagnostics diagnostics_;
};

}  // namespace dynamics_solver
