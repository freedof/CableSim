#include <cstdlib>
#include <iostream>
#include <memory>
#include <stdexcept>
#include <string>
#include <vector>

#include "dynamics_solver/dynamics_solver.h"
#include "dynamics_solver/testing/mock_components.h"

using namespace dynamics_solver;

namespace {

void require(bool condition, const std::string& message) {
    if (!condition) {
        std::cerr << "FAILED: " << message << '\n';
        std::exit(1);
    }
}

SimulationState makeState() {
    SimulationState state;
    state.resizeNodes(2);
    state.resizeEdges(1);
    state.position[0] = {0.0, 0.0, 0.0};
    state.position[1] = {1.0, 0.0, 0.0};
    state.edge_i[0] = 0;
    state.edge_j[0] = 1;
    state.rest_length[0] = 1.0;
    state.inverse_mass[0] = 1.0;
    state.inverse_mass[1] = 1.0;
    state.markKinematicsDirty();
    return state;
}

DynamicsSolver makeMockSolver(testing::Trace* trace, bool move_free_node = true) {
    SolverCase cfg;
    cfg.dt = 0.01;
    cfg.t_end = 0.01;
    cfg.max_steps = 1;

    ForceAssembler assembler;
    assembler.addModel(std::make_unique<testing::MockForceModel>(trace));

    return DynamicsSolver(
        cfg,
        makeState(),
        std::make_unique<testing::MockTopology>(trace),
        std::make_unique<testing::MockPropertyField>(trace),
        std::make_unique<testing::ConstantEnvironment>(),
        std::make_unique<testing::MockBoundary>(trace),
        std::make_unique<testing::MockInternalModel>(trace),
        std::make_unique<testing::MockIntegrator>(trace, move_free_node),
        std::move(assembler));
}

void testCoreStepOrder() {
    testing::Trace trace;
    auto solver = makeMockSolver(&trace);
    solver.step();

    const std::vector<std::string> expected{
        "topology.updateActiveSet",
        "boundary.markConstrainedDofs",
        "boundary.syncKnownDofs",
        "property.updateEdgeProperties",
        "internal.ensureKinematics",
        "force.addForces",
        "integrator.step",
        "boundary.syncKnownDofs",
        "internal.ensureKinematics",
        "internal.updateDiagnostics",
        "boundary.collectReaction",
    };

    require(trace == expected, "core step order must stay stable");
}

void testModuleReplacement() {
    testing::Trace trace;
    auto solver = makeMockSolver(&trace, false);
    solver.step();

    require(nearlyEqual(solver.state().position[1], Vec3{1.0, 0.0, 0.0}),
            "replacement mock integrator must control whether free nodes move");
}

void testBoundaryKnownDofs() {
    testing::Trace trace;
    auto solver = makeMockSolver(&trace);
    solver.step();

    const auto& state = solver.state();
    require(state.constrained[0] == 1, "boundary node must be marked constrained");
    require(nearlyEqual(state.inverse_mass[0], 0.0), "boundary inverse mass must be zero");
    require(nearlyEqual(state.position[0], Vec3{0.01, 0.0, 0.0}),
            "boundary known dof must sync to t + dt");
}

void testKinematicsDirtyFlag() {
    testing::MockInternalModel model;
    SimulationState state = makeState();

    model.ensureKinematics(state);
    require(model.recompute_count == 1, "dirty state must recompute kinematics");

    model.ensureKinematics(state);
    require(model.recompute_count == 1, "clean state must not recompute kinematics");

    state.position[1].x += 0.1;
    state.markKinematicsDirty();
    model.ensureKinematics(state);
    require(model.recompute_count == 2, "changed state must recompute kinematics");
}

void testStateOwnership() {
    testing::Trace trace;
    auto solver = makeMockSolver(&trace);
    solver.step();

    require(solver.diagnostics().step_count == 1, "core should own step count");
    require(solver.diagnostics().kinematics_recompute_count == 2,
            "internal model reports recomputes through diagnostics");
}

class FailingIntegrator final : public TimeIntegrator {
public:
    explicit FailingIntegrator(bool throws) : throws_(throws) {}
    StepResult step(const SolverCase&, SimulationState& state, const ForceBuffer&,
                    InternalModel&, double dt) override {
        ++calls;
        state.position[1].x += dt;
        state.rest_length[0] += dt;
        state.markKinematicsDirty();
        if (calls == 1) return StepResult::accepted(dt);
        state.resizeNodes(3);
        state.resizeEdges(2);
        state.time += 100;
        state.payout_node_release_count += 1;
        if (throws_) throw std::runtime_error("injected step exception");
        StepResult failed;
        failed.status = SolverStatus::Failed;
        failed.message = "injected step failure";
        failed.dt = dt;
        return failed;
    }
    int calls = 0;
private:
    bool throws_;
};

void testFailedStepRestoresAcceptedState() {
    for (bool throws : {false, true}) {
        SolverCase cfg;
        cfg.dt = .01; cfg.t_end = .03; cfg.max_steps = 10;
        auto integrator = std::make_unique<FailingIntegrator>(throws);
        const auto* counter = integrator.get();
        DynamicsSolver solver(cfg, makeState(), nullptr, nullptr, nullptr, nullptr,
            std::make_unique<testing::MockInternalModel>(), std::move(integrator));
        require(solver.step().status == SolverStatus::Ok, "first step accepted");
        const auto accepted = solver.state();
        const auto diagnostics = solver.diagnostics();
        const auto failed = solver.step();
        require(failed.status == SolverStatus::Failed, "failure must propagate");
        require(!failed.message.empty(), "failure reason preserved");
        const auto& state = solver.state();
        require(state.nodeCount() == accepted.nodeCount() && state.edgeCount() == accepted.edgeCount(),
                "failed topology resize rolled back");
        require(nearlyEqual(state.position[1], accepted.position[1]) && state.rest_length == accepted.rest_length,
                "failed positions and rest lengths rolled back together");
        require(state.time == accepted.time && state.state_version == accepted.state_version &&
                state.kinematics_version == accepted.kinematics_version &&
                state.payout_node_release_count == accepted.payout_node_release_count,
                "accepted clock, caches and topology counters restored");
        require(solver.diagnostics().step_count == diagnostics.step_count &&
                solver.diagnostics().last_dt == diagnostics.last_dt &&
                solver.diagnostics().kinematics_recompute_count == diagnostics.kinematics_recompute_count,
                "accepted diagnostics restored");
        require(solver.step().message == failed.message && solver.run().message == failed.message && counter->calls == 2,
                "terminal solver must not retry partially advanced module caches");
    }
}

void testStepBudgetAndCompletedRun() {
    SolverCase cfg;
    cfg.dt = .01; cfg.t_end = .03; cfg.max_steps = 2;
    DynamicsSolver solver(cfg, makeState(), nullptr, nullptr, nullptr, nullptr,
        std::make_unique<testing::MockInternalModel>(), std::make_unique<testing::MockIntegrator>());
    require(solver.step().status == SolverStatus::Ok, "manual step before run");
    require(solver.run().status == SolverStatus::Failed, "run must fail on exhausted total budget");
    require(solver.diagnostics().step_count == 2 && nearlyEqual(solver.state().time, .02),
            "run must include prior manual steps in budget");
    auto complete = makeMockSolver(nullptr);
    require(complete.run().status == SolverStatus::Ok && complete.step().status == SolverStatus::Ok,
            "completed run is a successful no-op");
    require(complete.diagnostics().step_count == 1, "no step after t_end");
    cfg.t_end = .1; cfg.max_steps = 10;
    DynamicsSolver roundoff(cfg, makeState(), nullptr, nullptr, nullptr, nullptr,
        std::make_unique<testing::MockInternalModel>(), std::make_unique<testing::MockIntegrator>());
    require(roundoff.run().status == SolverStatus::Ok && roundoff.state().time == cfg.t_end &&
            roundoff.diagnostics().step_count == 10, "clock roundoff must not create an extra budgeted step");
    cfg.dt = .0005; cfg.t_end = 2; cfg.max_steps = 4000;
    DynamicsSolver many_steps(cfg, makeState(), nullptr, nullptr, nullptr, nullptr,
        std::make_unique<testing::MockInternalModel>(), std::make_unique<testing::MockIntegrator>());
    require(many_steps.run().status == SolverStatus::Ok && many_steps.state().time == cfg.t_end &&
            many_steps.diagnostics().step_count == 4000, "compensated clock avoids accumulated drift");
}

}  // namespace

int main() {
    testCoreStepOrder();
    testModuleReplacement();
    testBoundaryKnownDofs();
    testKinematicsDirtyFlag();
    testStateOwnership();
    testFailedStepRestoresAcceptedState();
    testStepBudgetAndCompletedRun();
    std::cout << "dynamics_solver_core_framework_tests_ok\n";
    return 0;
}

