#pragma once

#include <string>
#include <utility>
#include <vector>

#include "dynamics_solver/model/internal_model.h"
#include "dynamics_solver/model/line_topology.h"
#include "dynamics_solver/model/property_field.h"
#include "dynamics_solver/physics/boundary_condition.h"
#include "dynamics_solver/physics/environment_field.h"
#include "dynamics_solver/physics/force_model.h"
#include "dynamics_solver/time/time_integrator.h"

namespace dynamics_solver::testing {

using Trace = std::vector<std::string>;

inline void record(Trace* trace, std::string event) {
    if (trace) {
        trace->push_back(std::move(event));
    }
}

class MockTopology final : public LineTopology {
public:
    explicit MockTopology(Trace* trace = nullptr, bool changed = false)
        : trace_(trace), changed_(changed) {}

    bool updateActiveSet(const SolverCase&, SimulationState&, double) override {
        record(trace_, "topology.updateActiveSet");
        return changed_;
    }

private:
    Trace* trace_ = nullptr;
    bool changed_ = false;
};

class MockPropertyField final : public PropertyField {
public:
    explicit MockPropertyField(Trace* trace = nullptr, bool changed = false)
        : trace_(trace), changed_(changed) {}

    bool updateEdgeProperties(const SolverCase&, SimulationState&) override {
        record(trace_, "property.updateEdgeProperties");
        return changed_;
    }

private:
    Trace* trace_ = nullptr;
    bool changed_ = false;
};

class ConstantEnvironment final : public EnvironmentField {
public:
    EnvironmentSample sample(const Vec3&, double) const override {
        return sample_;
    }

    EnvironmentSample sample_{};
};

class MockBoundary final : public BoundaryCondition {
public:
    explicit MockBoundary(Trace* trace = nullptr) : trace_(trace) {}

    void markConstrainedDofs(SimulationState& state) override {
        record(trace_, "boundary.markConstrainedDofs");
        if (!state.constrained.empty()) {
            state.constrained[0] = 1;
            state.inverse_mass[0] = 0.0;
        }
    }

    bool syncKnownDofs(SimulationState& state, double time) override {
        record(trace_, "boundary.syncKnownDofs");
        if (state.position.empty()) {
            return false;
        }
        const Vec3 target{time, 0.0, 0.0};
        const bool changed = !nearlyEqual(state.position[0], target);
        if (changed) {
            state.position[0] = target;
            state.velocity[0] = {1.0, 0.0, 0.0};
            sync_count += 1;
        }
        return changed;
    }

    void collectReaction(const SimulationState&, SolverDiagnostics& diagnostics) override {
        record(trace_, "boundary.collectReaction");
        diagnostics.boundary_sync_count = sync_count;
    }

    int sync_count = 0;

private:
    Trace* trace_ = nullptr;
};

class MockInternalModel final : public InternalModel {
public:
    explicit MockInternalModel(Trace* trace = nullptr) : trace_(trace) {}

    void ensureKinematics(SimulationState& state) override {
        record(trace_, "internal.ensureKinematics");
        ensure_count += 1;
        if (!state.kinematics_dirty && state.kinematics_version == state.state_version) {
            return;
        }
        recompute_count += 1;
        state.kinematics_dirty = false;
        state.kinematics_version = state.state_version;
    }

    void addExplicitInternalForces(const SolverCase&, SimulationState&, ForceBuffer&) override {
        record(trace_, "internal.addExplicitInternalForces");
    }

    void solveImplicitPart(SimulationState&, double) override {
        record(trace_, "internal.solveImplicitPart");
    }

    void updateDiagnostics(const SolverCase&, SimulationState&, SolverDiagnostics& diagnostics) override {
        record(trace_, "internal.updateDiagnostics");
        diagnostics.kinematics_recompute_count = recompute_count;
    }

    int ensure_count = 0;
    int recompute_count = 0;

private:
    Trace* trace_ = nullptr;
};

class MockForceModel final : public ForceModel {
public:
    explicit MockForceModel(Trace* trace = nullptr) : trace_(trace) {}

    void addForces(
        const SolverCase&,
        const SimulationState&,
        const EnvironmentField&,
        ForceBuffer& forces) override {
        record(trace_, "force.addForces");
        for (auto& force : forces.values) {
            force += {1.0, 0.0, 0.0};
        }
    }

private:
    Trace* trace_ = nullptr;
};

class MockIntegrator final : public TimeIntegrator {
public:
    explicit MockIntegrator(Trace* trace = nullptr, bool move_free_node = true)
        : trace_(trace), move_free_node_(move_free_node) {}

    StepResult step(
        const SolverCase&,
        SimulationState& state,
        const ForceBuffer&,
        InternalModel&,
        double dt) override {
        record(trace_, "integrator.step");
        if (move_free_node_ && state.nodeCount() > 1) {
            state.position[1].x += dt;
            state.markKinematicsDirty();
        }
        step_count += 1;
        return StepResult::accepted(dt);
    }

    int step_count = 0;

private:
    Trace* trace_ = nullptr;
    bool move_free_node_ = true;
};

}  // namespace dynamics_solver::testing
