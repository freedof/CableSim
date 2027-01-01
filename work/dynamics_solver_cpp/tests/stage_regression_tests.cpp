#include <algorithm>
#include <array>
#include <cmath>
#include <cstdlib>
#include <iostream>
#include <memory>
#include <string>

#include "dynamics_solver/dynamics_solver.h"
#include "dynamics_solver/model/centerline_lumped_model.h"
#include "dynamics_solver/model/fixed_length_topology.h"
#include "dynamics_solver/model/uniform_property_field.h"
#include "dynamics_solver/physics/basic_force_models.h"
#include "dynamics_solver/physics/constant_environment_field.h"
#include "dynamics_solver/physics/fixed_tow_point_boundary.h"
#include "dynamics_solver/time/semi_implicit_euler.h"

using namespace dynamics_solver;

namespace {

void require(bool condition, const std::string& message) {
    if (!condition) {
        std::cerr << "FAILED: " << message << '\n';
        std::exit(1);
    }
}

void requireNear(double actual, double expected, const std::string& message, double tol = 1e-12) {
    if (!nearlyEqual(actual, expected, tol)) {
        std::cerr << "FAILED: " << message << " expected=" << expected << " actual=" << actual << '\n';
        std::exit(1);
    }
}

SolverCase baseCase(double dt, double t_end, Vec3 current = {}) {
    SolverCase cfg;
    cfg.line_length = 5.0;
    cfg.ds = 1.0;
    cfg.dt = dt;
    cfg.t_end = t_end;
    cfg.max_steps = static_cast<int>(std::ceil(t_end / dt));
    cfg.current_velocity = current;
    cfg.line.mass_per_length = 1.0;
    cfg.line.wet_weight_per_length = 1.0;
    cfg.line.diameter = 0.05;
    cfg.line.EA = 1000.0;
    cfg.line.Cd_n = 1.2;
    cfg.line.Cd_t = 0.05;
    cfg.line.damping_per_length = 0.1;
    return cfg;
}

DynamicsSolver makeSecondStageSolver(const SolverCase& cfg) {
    SimulationState state = makeFixedLengthInitialState(cfg);

    ForceAssembler assembler;
    assembler.addModel(std::make_unique<WetWeightForce>());
    assembler.addModel(std::make_unique<MorisonDragForce>());
    assembler.addModel(std::make_unique<LinearDampingForce>());

    return DynamicsSolver(
        cfg,
        state,
        std::make_unique<FixedLengthTopology>(),
        std::make_unique<UniformPropertyField>(),
        std::make_unique<ConstantEnvironmentField>(cfg.current_velocity),
        std::make_unique<FixedTowPointBoundary>(cfg.tow_point_position),
        std::make_unique<CenterlineLumpedModel>(),
        std::make_unique<SemiImplicitEulerIntegrator>(),
        std::move(assembler));
}

SimulationState runState(const SolverCase& cfg) {
    DynamicsSolver solver = makeSecondStageSolver(cfg);
    solver.run();
    return solver.state();
}

double maxSpeed(const SimulationState& state) {
    double value = 0.0;
    for (const Vec3& velocity : state.velocity) {
        value = std::max(value, velocity.norm());
    }
    return value;
}

double maxStillWaterTensionError(const SolverCase& cfg, const SimulationState& state) {
    double max_error = 0.0;
    for (std::size_t e = 0; e < state.edgeCount(); ++e) {
        const auto i = static_cast<std::size_t>(state.edge_i[e]);
        const auto j = static_cast<std::size_t>(state.edge_j[e]);
        const double s_mid = 0.5 * (state.s[i] + state.s[j]);
        const double analytic = cfg.line.wet_weight_per_length * (cfg.line_length - s_mid);
        max_error = std::max(max_error, std::abs(state.tension[e] - analytic));
    }
    return max_error;
}

void testFirstStageNoForceCaseRemainsStationary() {
    SolverCase cfg = baseCase(0.05, 0.15);
    cfg.line.wet_weight_per_length = 0.0;
    cfg.line.damping_per_length = 0.0;
    cfg.current_velocity = {};
    cfg.max_steps = 3;

    const SimulationState initial = makeFixedLengthInitialState(cfg);
    const SimulationState final = runState(cfg);

    for (std::size_t i = 0; i < final.nodeCount(); ++i) {
        require(nearlyEqual(final.position[i], initial.position[i], 1e-12),
                "first-stage no-force baseline must remain stationary");
        require(nearlyEqual(final.velocity[i], Vec3{}, 1e-12),
                "first-stage no-force baseline velocity must remain zero");
    }
}

void testSecondStageStillWaterCase() {
    const SolverCase cfg = baseCase(0.01, 100.0);
    const SimulationState state = runState(cfg);

    require(maxStillWaterTensionError(cfg, state) < 1e-3,
            "second-stage still-water case tension regression");
    require(maxSpeed(state) < 1e-3, "second-stage still-water case speed regression");
}

void testSecondStageCurrentCase() {
    const SolverCase still_cfg = baseCase(0.01, 100.0);
    const SimulationState still = runState(still_cfg);

    const SolverCase current_cfg = baseCase(0.01, 100.0, {0.5, 0.0, 0.0});
    const SimulationState current = runState(current_cfg);

    require(current.tension.front() > still.tension.front(),
            "second-stage current case must increase top tension");
    require(maxSpeed(current) < 1e-6, "second-stage current case must settle");
}

void testSecondStageVerticalInitialCurrentCase() {
    SolverCase cfg = baseCase(0.01, 2.0, {0.5, 0.0, 0.0});
    cfg.initial_geometry = InitialGeometryKind::VerticalDown;
    const SimulationState state = runState(cfg);

    require(state.position.back().x > 0.0,
            "vertical initial current case must advect the free end in current direction");
    for (std::size_t i = 0; i < state.nodeCount(); ++i) {
        require(std::isfinite(state.position[i].x) && std::isfinite(state.position[i].z),
                "vertical initial current case must remain finite");
    }
}

struct SampleExpectation {
    int step = 0;
    double node3_x = 0.0;
    double node3_z = 0.0;
    double tail_x = 0.0;
    double tail_z = 0.0;
    double top_tension = 0.0;
    double tail_tension = 0.0;
};

void checkSampledCurrentHistory(
    const SimulationState& state,
    const SampleExpectation& expected,
    double position_tol,
    double tension_tol) {
    requireNear(state.position[3].x, expected.node3_x, "sampled history node3 x", position_tol);
    requireNear(state.position[3].z, expected.node3_z, "sampled history node3 z", position_tol);
    requireNear(state.position[5].x, expected.tail_x, "sampled history tail x", position_tol);
    requireNear(state.position[5].z, expected.tail_z, "sampled history tail z", position_tol);
    requireNear(state.tension[0], expected.top_tension, "sampled history top tension", tension_tol);
    requireNear(state.tension[4], expected.tail_tension, "sampled history tail tension", tension_tol);
}

void testSecondStageSampledCurrentHistoryBaseline() {
    SolverCase cfg = baseCase(0.01, 100.0, {0.5, 0.0, 0.0});
    cfg.initial_geometry = InitialGeometryKind::VerticalDown;
    DynamicsSolver solver = makeSecondStageSolver(cfg);

    const std::array<SampleExpectation, 5> expected{{
        {0, 0.0, -3.0, 0.0, -5.0, 0.0, 0.0},
        {2500, 2.82105, -1.05811, 4.69296, -1.76925, 5.55277, 0.617969},
        {5000, 2.82334, -1.05193, 4.69979, -1.75107, 5.54744, 0.616384},
        {7500, 2.82335, -1.05193, 4.69980, -1.75106, 5.54744, 0.616382},
        {10000, 2.82335, -1.05193, 4.69980, -1.75106, 5.54744, 0.616382},
    }};

    std::size_t next_sample = 0;
    checkSampledCurrentHistory(solver.state(), expected[next_sample], 1e-12, 1e-12);
    ++next_sample;

    while (solver.diagnostics().step_count < cfg.max_steps) {
        const StepResult result = solver.step();
        require(result.status == SolverStatus::Ok, "sampled current history step must be accepted");
        if (next_sample < expected.size() &&
            solver.diagnostics().step_count == expected[next_sample].step) {
            checkSampledCurrentHistory(solver.state(), expected[next_sample], 2e-4, 2e-4);
            ++next_sample;
        }
    }

    require(next_sample == expected.size(), "sampled current history must visit all baseline frames");
}

}  // namespace

int main() {
    testFirstStageNoForceCaseRemainsStationary();
    testSecondStageStillWaterCase();
    testSecondStageCurrentCase();
    testSecondStageVerticalInitialCurrentCase();
    testSecondStageSampledCurrentHistoryBaseline();
    std::cout << "dynamics_solver_stage_regression_tests_ok\n";
    return 0;
}