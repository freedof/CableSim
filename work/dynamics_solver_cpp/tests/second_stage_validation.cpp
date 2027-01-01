#include <cmath>
#include <iostream>
#include <memory>
#include <stdexcept>
#include <string>
#include <vector>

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

DynamicsSolver makeSolver(const SolverCase& cfg) {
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
    DynamicsSolver solver = makeSolver(cfg);
    solver.run();
    return solver.state();
}

double maxSpeed(const SimulationState& state) {
    double value = 0.0;
    for (const auto& v : state.velocity) {
        value = std::max(value, v.norm());
    }
    return value;
}

double maxStaticTensionError(const SolverCase& cfg, const SimulationState& state) {
    double max_error = 0.0;
    for (std::size_t e = 0; e < state.edgeCount(); ++e) {
        const std::size_t i = state.edge_i[e];
        const std::size_t j = state.edge_j[e];
        const double s_mid = 0.5 * (state.s[i] + state.s[j]);
        const double analytic = cfg.line.wet_weight_per_length * (cfg.line_length - s_mid);
        max_error = std::max(max_error, std::abs(state.tension[e] - analytic));
    }
    return max_error;
}

void require(bool condition, const std::string& message) {
    if (!condition) {
        throw std::runtime_error(message);
    }
}

void testStillWaterAnalyticTension() {
    const SolverCase cfg = baseCase(0.01, 100.0);
    const SimulationState state = runState(cfg);

    const double tension_error = maxStaticTensionError(cfg, state);
    const double speed = maxSpeed(state);

    require(tension_error < 1e-3, "still water analytic tension error too large");
    require(speed < 1e-3, "still water final speed too large for steady validation");
}

void testDtSteadyConsistency() {
    const std::vector<double> dts{0.02, 0.01, 0.005};
    for (const double dt : dts) {
        const SolverCase cfg = baseCase(dt, 100.0);
        const SimulationState state = runState(cfg);
        const double tension_error = maxStaticTensionError(cfg, state);
        require(tension_error < 5e-3, "dt steady consistency tension error too large");
        require(maxSpeed(state) < 2e-3, "dt steady consistency speed too large");
    }
}

void testCurrentIncreasesTopTension() {
    const SolverCase still_cfg = baseCase(0.01, 100.0);
    const SimulationState still_state = runState(still_cfg);

    const SolverCase current_cfg = baseCase(0.01, 100.0, {0.5, 0.0, 0.0});
    const SimulationState current_state = runState(current_cfg);

    require(current_state.tension.front() > still_state.tension.front(),
            "constant current should increase top tension in this validation case");
    require(maxSpeed(current_state) < 1e-6, "constant current validation did not settle");
    for (const double tension : current_state.tension) {
        require(tension > 0.0, "constant current validation should keep all edges in tension");
    }
}

}  // namespace

int main() {
    try {
        testStillWaterAnalyticTension();
        testDtSteadyConsistency();
        testCurrentIncreasesTopTension();
        std::cout << "second_stage_validation passed\n";
        return 0;
    } catch (const std::exception& ex) {
        std::cerr << "second_stage_validation failed: " << ex.what() << "\n";
        return 1;
    }
}