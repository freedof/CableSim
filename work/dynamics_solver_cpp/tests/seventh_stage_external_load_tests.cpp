#include <algorithm>
#include <cmath>
#include <cstdlib>
#include <iostream>
#include <memory>
#include <string>
#include <vector>

#include "dynamics_solver/dynamics_solver.h"
#include "dynamics_solver/model/der_axial_bending_model.h"
#include "dynamics_solver/model/fixed_length_topology.h"
#include "dynamics_solver/model/uniform_property_field.h"
#include "dynamics_solver/physics/basic_force_models.h"
#include "dynamics_solver/physics/constant_environment_field.h"
#include "dynamics_solver/physics/fixed_tow_point_boundary.h"
#include "dynamics_solver/time/imex_axial.h"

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

void requireNearVec(const Vec3& actual, const Vec3& expected, const std::string& message, double tol = 1e-12) {
    requireNear(actual.x, expected.x, message + " x", tol);
    requireNear(actual.y, expected.y, message + " y", tol);
    requireNear(actual.z, expected.z, message + " z", tol);
}

SolverCase baseExternalLoadCase(double line_length, double dt, double t_end) {
    SolverCase cfg;
    cfg.line_length = line_length;
    cfg.ds = 0.25;
    cfg.dt = dt;
    cfg.t_end = t_end;
    cfg.max_steps = static_cast<int>(std::ceil(cfg.t_end / cfg.dt));
    cfg.initial_geometry = InitialGeometryKind::HorizontalX;
    cfg.current_velocity = {0.0, 0.0, 0.0};
    cfg.element_model = ElementModelKind::DerAxialBending;
    cfg.integrator = IntegratorKind::ImexAxial;
    cfg.compression = CompressionMode::LinearCompressionAllowed;
    cfg.line.mass_per_length = 1.0;
    cfg.line.wet_weight_per_length = 1.0;
    cfg.line.diameter = 0.05;
    cfg.line.EA = 100000.0;
    cfg.line.EI = 0.05;
    cfg.line.Cd_n = 1.2;
    cfg.line.Cd_t = 0.05;
    cfg.line.damping_per_length = 8.0;
    return cfg;
}

DynamicsSolver makeExternalLoadSolver(const SolverCase& cfg) {
    ForceAssembler assembler;
    assembler.addModel(std::make_unique<WetWeightForce>());
    assembler.addModel(std::make_unique<MorisonDragForce>());
    assembler.addModel(std::make_unique<LinearDampingForce>());
    assembler.addModel(std::make_unique<NodalExternalForce>());
    assembler.addModel(std::make_unique<ArcLengthDistributedForce>());
    assembler.addModel(std::make_unique<SpringDamperForce>());

    return DynamicsSolver(
        cfg,
        makeFixedLengthInitialState(cfg),
        std::make_unique<FixedLengthTopology>(),
        std::make_unique<UniformPropertyField>(),
        std::make_unique<ConstantEnvironmentField>(cfg.current_velocity),
        std::make_unique<FixedTowPointBoundary>(cfg.tow_point_position),
        std::make_unique<DerAxialBendingModel>(),
        std::make_unique<ImexAxialIntegrator>(),
        std::move(assembler));
}

double totalGeometricLength(const SimulationState& state) {
    double total = 0.0;
    for (double length : state.edge_length) {
        total += length;
    }
    return total;
}

double maxSpeed(const SimulationState& state) {
    double value = 0.0;
    for (const Vec3& velocity : state.velocity) {
        value = std::max(value, velocity.norm());
    }
    return value;
}

double maxTension(const SimulationState& state) {
    return state.tension.empty() ? 0.0 : *std::max_element(state.tension.begin(), state.tension.end());
}

double maxAbsStrain(const SimulationState& state) {
    double value = 0.0;
    for (double strain : state.strain) {
        value = std::max(value, std::abs(strain));
    }
    return value;
}

double minEdgeLength(const SimulationState& state) {
    return state.edge_length.empty() ? 0.0 : *std::min_element(state.edge_length.begin(), state.edge_length.end());
}

std::size_t minZNodeIndex(const SimulationState& state) {
    std::size_t index = 0;
    for (std::size_t i = 1; i < state.position.size(); ++i) {
        if (state.position[i].z < state.position[index].z) {
            index = i;
        }
    }
    return index;
}

double meanZInArcRange(const SimulationState& state, double s0, double s1) {
    double sum = 0.0;
    int count = 0;
    for (std::size_t i = 0; i < state.nodeCount(); ++i) {
        if (state.s[i] >= s0 && state.s[i] <= s1) {
            sum += state.position[i].z;
            count += 1;
        }
    }
    return count > 0 ? sum / static_cast<double>(count) : 0.0;
}

struct FrameMetrics {
    double time = 0.0;
    double tip_x = 0.0;
    double tip_z = 0.0;
    std::size_t min_node = 0;
    double min_z = 0.0;
    double max_tension = 0.0;
    double max_speed = 0.0;
    double total_length = 0.0;
    double min_edge_length = 0.0;
    double max_abs_strain = 0.0;
    double mid_buoy_mean_z = 0.0;
    double tip_anchor_distance = 0.0;
    double spring_force_norm = 0.0;
    ExternalLoadSummary external_load;
};

FrameMetrics collectMetrics(
    const SolverCase& cfg,
    const SimulationState& state,
    bool collect_mid_buoy = false,
    bool collect_spring = false,
    const Vec3& spring_anchor = {},
    double spring_stiffness = 0.0,
    double spring_damping = 0.0) {
    FrameMetrics out;
    out.time = state.time;
    const Vec3& tip = state.position.back();
    out.tip_x = tip.x;
    out.tip_z = tip.z;
    out.min_node = minZNodeIndex(state);
    out.min_z = state.position[out.min_node].z;
    out.max_tension = maxTension(state);
    out.max_speed = maxSpeed(state);
    out.total_length = totalGeometricLength(state);
    out.min_edge_length = minEdgeLength(state);
    out.max_abs_strain = maxAbsStrain(state);
    out.external_load = computeExternalLoadSummary(cfg, state);
    if (collect_mid_buoy) {
        out.mid_buoy_mean_z = meanZInArcRange(state, 4.5, 5.5);
    }
    if (collect_spring) {
        const Vec3& tip_velocity = state.velocity.back();
        const Vec3 spring_force =
            (tip - spring_anchor) * (-spring_stiffness) + tip_velocity * (-spring_damping);
        out.tip_anchor_distance = (tip - spring_anchor).norm();
        out.spring_force_norm = spring_force.norm();
    }
    return out;
}

std::vector<FrameMetrics> runAndSample(
    const SolverCase& cfg,
    const std::vector<double>& target_times,
    bool collect_mid_buoy = false,
    bool collect_spring = false,
    const Vec3& spring_anchor = {},
    double spring_stiffness = 0.0,
    double spring_damping = 0.0) {
    DynamicsSolver solver = makeExternalLoadSolver(cfg);
    std::vector<FrameMetrics> frames;
    std::size_t next_target = 0;
    const double half_dt = 0.5 * cfg.dt;

    while (next_target < target_times.size() && solver.state().time + half_dt >= target_times[next_target]) {
        frames.push_back(collectMetrics(
            cfg,
            solver.state(),
            collect_mid_buoy,
            collect_spring,
            spring_anchor,
            spring_stiffness,
            spring_damping));
        next_target += 1;
    }

    while (solver.diagnostics().step_count < cfg.max_steps && solver.state().time < cfg.t_end &&
           next_target < target_times.size()) {
        const StepResult result = solver.step();
        require(result.status == SolverStatus::Ok, "external load solver step should run");
        if (solver.state().time + half_dt >= target_times[next_target]) {
            frames.push_back(collectMetrics(
                cfg,
                solver.state(),
                collect_mid_buoy,
                collect_spring,
                spring_anchor,
                spring_stiffness,
                spring_damping));
            next_target += 1;
        }
    }

    require(frames.size() == target_times.size(), "all external load sample frames should be captured");
    return frames;
}

void requireCommonHealth(const FrameMetrics& frame, double expected_length, const std::string& label) {
    requireNear(frame.total_length, expected_length, label + " total length", 2e-3);
    require(frame.min_edge_length > 0.245, label + " min edge length");
    require(frame.max_abs_strain < 5e-4, label + " max strain");
}

void tipConcentratedForceCurrentRegression() {
    SolverCase cfg = baseExternalLoadCase(5.0, 0.005, 100.0);
    cfg.current_velocity = {0.5, 0.0, 0.0};
    cfg.nodal_forces.push_back({20, {0.0, 0.0, -5.0}});

    const std::vector<FrameMetrics> frames = runAndSample(cfg, {0.0, 20.0, 100.0});
    requireNear(frames[0].tip_x, 5.0, "tip force initial tip x", 1e-12);
    requireNear(frames[0].tip_z, 0.0, "tip force initial tip z", 1e-12);
    requireNearVec(frames[0].external_load.nodal_total, {0.0, 0.0, -5.0}, "tip force external nodal total");
    requireNearVec(frames[0].external_load.user_total, {0.0, 0.0, -5.0}, "tip force external user total");
    requireNear(frames[0].external_load.max_nodal_force, 5.0, "tip force max nodal force");

    requireNear(frames[1].tip_x, 4.26375, "tip force 20s tip x", 2e-3);
    requireNear(frames[1].tip_z, -2.28732, "tip force 20s tip z", 2e-3);
    require(frames[1].min_node == 20, "tip force 20s minimum should be tip");
    requireNear(frames[1].max_tension, 10.6449, "tip force 20s max tension", 2e-2);
    requireNear(frames[1].max_speed, 0.0297742, "tip force 20s max speed", 2e-3);

    requireNear(frames[2].tip_x, 4.12999, "tip force 100s tip x", 2e-3);
    requireNear(frames[2].tip_z, -2.52241, "tip force 100s tip z", 2e-3);
    require(frames[2].min_node == 20, "tip force 100s minimum should be tip");
    requireNear(frames[2].max_tension, 10.8446, "tip force 100s max tension", 2e-2);
    require(frames[2].max_speed < 1e-3, "tip force 100s should be steady");
    requireCommonHealth(frames[2], 5.0, "tip force final");
}

void midBuoyancyDistributedForceRegression() {
    SolverCase cfg = baseExternalLoadCase(10.0, 0.005, 120.0);
    cfg.current_velocity = {0.5, 0.0, 0.0};
    cfg.nodal_forces.push_back({40, {0.0, 0.0, -5.0}});
    cfg.distributed_forces.push_back({4.5, 5.5, {0.0, 0.0, 2.0}});

    const std::vector<FrameMetrics> frames = runAndSample(cfg, {0.0, 40.0, 120.0}, true);
    requireNear(frames[0].tip_x, 10.0, "mid buoy initial tip x", 1e-12);
    requireNear(frames[0].mid_buoy_mean_z, 0.0, "mid buoy initial buoy mean z", 1e-12);
    requireNearVec(frames[0].external_load.nodal_total, {0.0, 0.0, -5.0}, "mid buoy external nodal total");
    requireNearVec(frames[0].external_load.distributed_total, {0.0, 0.0, 2.0}, "mid buoy external distributed total");
    requireNearVec(frames[0].external_load.user_total, {0.0, 0.0, -3.0}, "mid buoy external user total");
    requireNear(frames[0].external_load.max_distributed_force, 0.5, "mid buoy max distributed force");

    requireNear(frames[1].tip_x, 9.11, "mid buoy 40s tip x", 5e-2);
    requireNear(frames[1].tip_z, -3.48, "mid buoy 40s tip z", 5e-2);
    require(frames[1].min_node == 40, "mid buoy 40s minimum should be tip");
    requireNear(frames[1].mid_buoy_mean_z, -1.25, "mid buoy 40s buoy mean z", 6e-2);
    requireNear(frames[1].max_tension, 16.04, "mid buoy 40s max tension", 8e-2);

    requireNear(frames[2].tip_x, 8.92772, "mid buoy 120s tip x", 3e-3);
    requireNear(frames[2].tip_z, -3.93268, "mid buoy 120s tip z", 3e-3);
    require(frames[2].min_node == 40, "mid buoy 120s minimum should be tip");
    requireNear(frames[2].mid_buoy_mean_z, -1.44293, "mid buoy 120s buoy mean z", 5e-3);
    require(frames[2].mid_buoy_mean_z > frames[2].tip_z + 2.0, "mid buoy segment should stay above weighted tip");
    requireNear(frames[2].max_tension, 16.2976, "mid buoy 120s max tension", 3e-2);
    require(frames[2].max_speed < 1e-3, "mid buoy 120s should be near steady");
    requireCommonHealth(frames[2], 10.0, "mid buoy final");
}

void tipSpringDamperWetWeightRegression() {
    const Vec3 anchor{5.0, 0.0, 0.0};
    constexpr double stiffness = 5.0;
    constexpr double damping = 2.0;
    SolverCase cfg = baseExternalLoadCase(5.0, 0.002, 60.0);
    cfg.current_velocity = {0.0, 0.0, 0.0};
    cfg.line.damping_per_length = 4.0;
    cfg.spring_dampers.push_back({20, anchor, {}, stiffness, damping});

    const std::vector<FrameMetrics> frames =
        runAndSample(cfg, {0.0, 20.0, 60.0}, false, true, anchor, stiffness, damping);
    requireNear(frames[0].tip_anchor_distance, 0.0, "spring initial anchor distance", 1e-12);
    requireNear(frames[0].spring_force_norm, 0.0, "spring initial force", 1e-12);

    requireNear(frames[1].tip_x, 4.464, "spring 20s tip x", 5e-3);
    requireNear(frames[1].tip_z, -0.434, "spring 20s tip z", 5e-3);
    require(frames[1].min_node == 11, "spring 20s minimum should be mid span");
    requireNear(frames[1].min_z, -1.20, "spring 20s min z", 2e-2);
    requireNear(frames[1].tip_anchor_distance, 0.69, "spring 20s anchor distance", 2e-2);
    requireNear(frames[1].spring_force_norm, 3.45, "spring 20s force norm", 5e-2);

    requireNear(frames[2].tip_x, 4.4617, "spring 60s tip x", 3e-3);
    requireNear(frames[2].tip_z, -0.435918, "spring 60s tip z", 3e-3);
    require(frames[2].min_node == 11, "spring 60s minimum should be mid span");
    requireNear(frames[2].min_z, -1.20252, "spring 60s min z", 5e-3);
    require(frames[2].tip_z > frames[2].min_z + 0.5, "spring should hold tip above mid-span low point");
    requireNear(frames[2].tip_anchor_distance, 0.69267, "spring 60s anchor distance", 5e-3);
    requireNear(frames[2].spring_force_norm, 3.46335, "spring 60s force norm", 5e-2);
    requireNearVec(frames[2].external_load.nodal_total, {}, "spring external nodal total");
    requireNearVec(frames[2].external_load.distributed_total, {}, "spring external distributed total");
    requireNear(frames[2].external_load.spring_total.norm(), frames[2].spring_force_norm, "spring external summary force norm", 1e-10);
    requireNear(frames[2].external_load.max_spring_force, frames[2].spring_force_norm, "spring external max force", 1e-10);
    require(frames[2].max_speed < 1e-3, "spring 60s should be steady");
    requireCommonHealth(frames[2], 5.0, "spring final");
}

void timeVaryingExternalLoadDiagnosticRegression() {
    LoadTimeFunction ramp;
    ramp.kind = LoadTimeFunctionKind::Ramp;
    ramp.ramp_t0 = 0.0;
    ramp.ramp_t1 = 2.0;
    ramp.ramp_start_scale = 0.0;
    ramp.ramp_end_scale = 1.0;

    SolverCase cfg = baseExternalLoadCase(5.0, 0.01, 2.0);
    cfg.current_velocity = {0.0, 0.0, 0.0};
    cfg.nodal_forces.push_back({20, {0.0, 0.0, -4.0}, ramp});

    const std::vector<FrameMetrics> frames = runAndSample(cfg, {0.0, 1.0, 2.0});
    requireNearVec(frames[0].external_load.nodal_total, {0.0, 0.0, 0.0}, "time-varying ramp 0s total");
    requireNearVec(frames[1].external_load.nodal_total, {0.0, 0.0, -2.0}, "time-varying ramp 1s total", 1e-10);
    requireNearVec(frames[2].external_load.nodal_total, {0.0, 0.0, -4.0}, "time-varying ramp 2s total", 1e-10);
    requireNear(frames[2].external_load.max_nodal_force, 4.0, "time-varying ramp max nodal", 1e-10);
}

void fullTimeVaryingExternalLoadRegression() {
    LoadTimeFunction ramp;
    ramp.kind = LoadTimeFunctionKind::Ramp;
    ramp.ramp_t0 = 0.0;
    ramp.ramp_t1 = 20.0;
    ramp.ramp_start_scale = 0.0;
    ramp.ramp_end_scale = 1.0;

    LoadTimeFunction sine;
    sine.kind = LoadTimeFunctionKind::Sinusoidal;
    sine.sinusoidal_offset = 1.0;
    sine.sinusoidal_amplitude = 0.25;
    sine.sinusoidal_frequency_hz = 0.02;
    sine.sinusoidal_phase = 0.0;

    SolverCase cfg = baseExternalLoadCase(10.0, 0.005, 120.0);
    cfg.current_velocity = {0.5, 0.0, 0.0};
    cfg.nodal_forces.push_back({40, {0.0, 0.0, -5.0}, ramp});
    cfg.distributed_forces.push_back({4.5, 5.5, {0.0, 0.0, 2.0}, sine});

    const std::vector<FrameMetrics> frames = runAndSample(cfg, {0.0, 20.0, 60.0, 120.0}, true);
    requireNearVec(frames[0].external_load.user_total, {0.0, 0.0, 2.0}, "full time-varying 0s user force");
    requireNearVec(frames[1].external_load.user_total, {0.0, 0.0, -2.70611}, "full time-varying 20s user force", 5e-5);
    requireNearVec(frames[2].external_load.user_total, {0.0, 0.0, -2.52447}, "full time-varying 60s user force", 5e-5);
    requireNearVec(frames[3].external_load.user_total, {0.0, 0.0, -2.70611}, "full time-varying 120s user force", 5e-5);

    requireNear(frames[1].tip_x, 9.46467, "full time-varying 20s tip x", 5e-3);
    requireNear(frames[1].tip_z, -2.34811, "full time-varying 20s tip z", 5e-3);
    require(frames[1].min_node == 40, "full time-varying 20s minimum should be tip");
    requireNear(frames[1].mid_buoy_mean_z, -0.745942, "full time-varying 20s buoy mean z", 1e-2);
    requireNear(frames[1].max_tension, 15.2546, "full time-varying 20s max tension", 8e-2);

    requireNear(frames[2].tip_x, 8.9926, "full time-varying 60s tip x", 5e-3);
    requireNear(frames[2].tip_z, -3.77151, "full time-varying 60s tip z", 5e-3);
    require(frames[2].min_node == 40, "full time-varying 60s minimum should be tip");
    requireNear(frames[2].mid_buoy_mean_z, -1.34806, "full time-varying 60s buoy mean z", 1e-2);
    requireNear(frames[2].max_tension, 16.1228, "full time-varying 60s max tension", 8e-2);

    requireNear(frames[3].tip_x, 8.92044, "full time-varying 120s tip x", 5e-3);
    requireNear(frames[3].tip_z, -3.91873, "full time-varying 120s tip z", 5e-3);
    require(frames[3].min_node == 40, "full time-varying 120s minimum should be tip");
    requireNear(frames[3].mid_buoy_mean_z, -1.39582, "full time-varying 120s buoy mean z", 1e-2);
    requireNear(frames[3].max_tension, 16.2263, "full time-varying 120s max tension", 8e-2);
    require(frames[3].max_speed < 5e-3, "full time-varying 120s should be near steady");
    requireCommonHealth(frames[3], 10.0, "full time-varying final");
}

}  // namespace

int main() {
    tipConcentratedForceCurrentRegression();
    midBuoyancyDistributedForceRegression();
    tipSpringDamperWetWeightRegression();
    timeVaryingExternalLoadDiagnosticRegression();
    fullTimeVaryingExternalLoadRegression();
    std::cout << "seventh_stage_external_load_tests passed\n";
    return 0;
}
