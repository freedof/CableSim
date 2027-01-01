#include <cstdlib>
#include <iostream>
#include <memory>
#include <stdexcept>
#include <string>

#include "dynamics_solver/dynamics_solver.h"
#include "dynamics_solver/model/centerline_lumped_model.h"
#include "dynamics_solver/model/fixed_length_topology.h"
#include "dynamics_solver/model/mass_properties.h"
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

void requireNearVec(const Vec3& actual, const Vec3& expected, const std::string& message, double tol = 1e-12) {
    requireNear(actual.x, expected.x, message + " x", tol);
    requireNear(actual.y, expected.y, message + " y", tol);
    requireNear(actual.z, expected.z, message + " z", tol);
}

SolverCase baseCase() {
    SolverCase cfg;
    cfg.line_length = 2.0;
    cfg.ds = 1.0;
    cfg.dt = 0.1;
    cfg.t_end = 0.1;
    cfg.max_steps = 1;
    cfg.rho_water = 10.0;
    cfg.tow_point_position = {0.0, 0.0, 0.0};
    cfg.line.mass_per_length = 1.0;
    cfg.line.wet_weight_per_length = 2.0;
    cfg.line.diameter = 1.0;
    cfg.line.EA = 100.0;
    cfg.line.Cd_n = 2.0;
    cfg.line.Cd_t = 0.1;
    cfg.line.damping_per_length = 0.0;
    return cfg;
}

void applyProperties(const SolverCase& cfg, SimulationState& state) {
    UniformPropertyField property;
    property.updateEdgeProperties(cfg, state);
}

void testFixedLengthDiscretizer() {
    const SolverCase cfg = baseCase();
    SimulationState state = makeFixedLengthInitialState(cfg);
    require(state.nodeCount() == 3, "2 m line with ds 1 must create 3 nodes");
    require(state.edgeCount() == 2, "2 m line with ds 1 must create 2 edges");
    requireNear(state.representative_length[0], 0.5, "top representative length");
    requireNear(state.representative_length[1], 1.0, "middle representative length");
    requireNear(state.representative_length[2], 0.5, "end representative length");
}

void testVerticalInitialGeometry() {
    SolverCase cfg = baseCase();
    cfg.initial_geometry = InitialGeometryKind::VerticalDown;
    SimulationState state = makeFixedLengthInitialState(cfg);

    requireNear(state.position[0].x, 0.0, "top node x for vertical initial geometry");
    requireNear(state.position[0].z, 0.0, "top node z for vertical initial geometry");
    requireNear(state.position[1].x, 0.0, "middle node x for vertical initial geometry");
    requireNear(state.position[1].z, -1.0, "middle node z for vertical initial geometry");
    requireNear(state.position[2].x, 0.0, "end node x for vertical initial geometry");
    requireNear(state.position[2].z, -2.0, "end node z for vertical initial geometry");
}

void testWetWeightForce() {
    const SolverCase cfg = baseCase();
    SimulationState state = makeFixedLengthInitialState(cfg);
    applyProperties(cfg, state);

    ForceBuffer forces;
    forces.resize(state.nodeCount());
    WetWeightForce wet;
    ConstantEnvironmentField env;
    wet.addForces(cfg, state, env, forces);

    requireNear(forces.values[0].z, -1.0, "top wet weight");
    requireNear(forces.values[1].z, -2.0, "middle wet weight");
    requireNear(forces.values[2].z, -1.0, "end wet weight");
}

void testMorisonDragForce() {
    SolverCase cfg = baseCase();
    cfg.current_velocity = {0.0, 1.0, 0.0};
    SimulationState state = makeFixedLengthInitialState(cfg);
    applyProperties(cfg, state);

    ForceBuffer forces;
    forces.resize(state.nodeCount());
    MorisonDragForce drag;
    ConstantEnvironmentField env(cfg.current_velocity);
    drag.addForces(cfg, state, env, forces);

    requireNear(forces.values[0].y, 5.0, "top normal drag");
    requireNear(forces.values[1].y, 10.0, "middle normal drag");
    requireNear(forces.values[2].y, 5.0, "end normal drag");
}

void testNodalExternalForce() {
    SolverCase cfg = baseCase();
    cfg.nodal_forces.push_back({1, {1.0, 2.0, 3.0}});
    cfg.nodal_forces.push_back({42, {10.0, 0.0, 0.0}});
    SimulationState state = makeFixedLengthInitialState(cfg);

    ForceBuffer forces;
    forces.resize(state.nodeCount());
    NodalExternalForce model;
    ConstantEnvironmentField env;
    model.addForces(cfg, state, env, forces);

    requireNearVec(forces.values[0], {}, "nodal force top");
    requireNearVec(forces.values[1], {1.0, 2.0, 3.0}, "nodal force middle");
    requireNearVec(forces.values[2], {}, "nodal force end");
}

void testArcLengthDistributedForce() {
    SolverCase cfg = baseCase();
    cfg.distributed_forces.push_back({0.25, 1.75, {0.0, 0.0, 2.0}});
    SimulationState state = makeFixedLengthInitialState(cfg);

    ForceBuffer forces;
    forces.resize(state.nodeCount());
    ArcLengthDistributedForce model;
    ConstantEnvironmentField env;
    model.addForces(cfg, state, env, forces);

    requireNearVec(forces.values[0], {0.0, 0.0, 0.5}, "distributed force top overlap");
    requireNearVec(forces.values[1], {0.0, 0.0, 2.0}, "distributed force middle overlap");
    requireNearVec(forces.values[2], {0.0, 0.0, 0.5}, "distributed force end overlap");
}

void testSpringDamperForce() {
    SolverCase cfg = baseCase();
    cfg.spring_dampers.push_back({2, {1.0, 0.0, 0.0}, {0.5, 0.0, 0.0}, 10.0, 2.0});
    SimulationState state = makeFixedLengthInitialState(cfg);
    state.position[2] = {1.3, 0.0, 0.0};
    state.velocity[2] = {0.7, 0.0, 0.0};

    ForceBuffer forces;
    forces.resize(state.nodeCount());
    SpringDamperForce model;
    ConstantEnvironmentField env;
    model.addForces(cfg, state, env, forces);

    requireNearVec(forces.values[0], {}, "spring damper top");
    requireNearVec(forces.values[1], {}, "spring damper middle");
    requireNearVec(forces.values[2], {-3.4, 0.0, 0.0}, "spring damper end");

    auto& spring = cfg.spring_dampers.front();
    spring.stiffness = 100.0;
    spring.rest_length = 1.0;
    state.velocity[2] = spring.anchor_velocity;
    auto check = [&](Vec3 offset, Vec3 expected, const char* label) {
        state.position[2] = spring.anchor + offset;
        forces.values[2] = {};
        model.addForces(cfg, state, env, forces);
        requireNearVec(forces.values[2], expected, label);
        requireNearVec(computeExternalLoadSummary(cfg, state).spring_total, expected, label);
    };
    check({0, 0, 1}, {}, "unstrained spring");
    check({0.9, 1.2, 0}, {-30, -40, 0}, "extended spring");
    check({0, -0.75, 0}, {0, -25, 0}, "compressed spring");
    state.velocity[2] = {0.5, 1.0, 0};
    spring.time_function.constant_scale = 0.5;
    check({0, 0, 1.2}, {0, -1, -10}, "scaled spring and transverse damping");
    bool rejected = false;
    try { check({}, {}, "undefined axis"); }
    catch (const std::domain_error&) { rejected = true; }
    require(rejected, "nonzero rest length requires direction");
    spring.rest_length = 0.0;
    check({}, {0, -1, 0}, "zero-length legacy damper");
}

void testLoadTimeFunctionScale() {
    LoadTimeFunction constant;
    constant.constant_scale = 2.0;
    requireNear(evaluateLoadTimeScale(constant, 10.0), 2.0, "constant load scale");

    LoadTimeFunction ramp;
    ramp.kind = LoadTimeFunctionKind::Ramp;
    ramp.ramp_t0 = 1.0;
    ramp.ramp_t1 = 3.0;
    ramp.ramp_start_scale = 0.2;
    ramp.ramp_end_scale = 1.0;
    requireNear(evaluateLoadTimeScale(ramp, 0.5), 0.2, "ramp before start");
    requireNear(evaluateLoadTimeScale(ramp, 2.0), 0.6, "ramp midpoint");
    requireNear(evaluateLoadTimeScale(ramp, 4.0), 1.0, "ramp after end");

    LoadTimeFunction sine;
    sine.kind = LoadTimeFunctionKind::Sinusoidal;
    sine.sinusoidal_offset = 1.0;
    sine.sinusoidal_amplitude = 0.5;
    sine.sinusoidal_frequency_hz = 0.25;
    sine.sinusoidal_phase = 0.0;
    requireNear(evaluateLoadTimeScale(sine, 1.0), 1.5, "sinusoidal quarter period scale");
}

void testExternalLoadSummary() {
    SolverCase cfg = baseCase();
    cfg.nodal_forces.push_back({1, {1.0, 0.0, 0.0}});
    cfg.distributed_forces.push_back({0.25, 1.75, {0.0, 0.0, 2.0}});
    cfg.spring_dampers.push_back({2, {1.0, 0.0, 0.0}, {0.5, 0.0, 0.0}, 10.0, 2.0});
    SimulationState state = makeFixedLengthInitialState(cfg);
    state.position[2] = {1.3, 0.0, 0.0};
    state.velocity[2] = {0.7, 0.0, 0.0};

    const ExternalLoadSummary summary = computeExternalLoadSummary(cfg, state);
    requireNearVec(summary.nodal_total, {1.0, 0.0, 0.0}, "external load summary nodal total");
    requireNearVec(summary.distributed_total, {0.0, 0.0, 3.0}, "external load summary distributed total");
    requireNearVec(summary.spring_total, {-3.4, 0.0, 0.0}, "external load summary spring total");
    requireNearVec(summary.user_total, {-2.4, 0.0, 3.0}, "external load summary user total");
    requireNear(summary.max_nodal_force, 1.0, "external load summary max nodal");
    requireNear(summary.max_distributed_force, 2.0, "external load summary max distributed");
    requireNear(summary.max_spring_force, 3.4, "external load summary max spring");
}

void testTimeVaryingExternalLoadSummary() {
    SolverCase cfg = baseCase();
    LoadTimeFunction ramp;
    ramp.kind = LoadTimeFunctionKind::Ramp;
    ramp.ramp_t0 = 0.0;
    ramp.ramp_t1 = 2.0;
    ramp.ramp_start_scale = 0.0;
    ramp.ramp_end_scale = 1.0;
    cfg.nodal_forces.push_back({1, {2.0, 0.0, 0.0}, ramp});

    LoadTimeFunction sine;
    sine.kind = LoadTimeFunctionKind::Sinusoidal;
    sine.sinusoidal_offset = 1.0;
    sine.sinusoidal_amplitude = 1.0;
    sine.sinusoidal_frequency_hz = 0.25;
    cfg.distributed_forces.push_back({0.5, 1.5, {0.0, 0.0, 1.0}, sine});

    SimulationState state = makeFixedLengthInitialState(cfg);
    state.time = 1.0;
    const ExternalLoadSummary summary = computeExternalLoadSummary(cfg, state);
    requireNearVec(summary.nodal_total, {1.0, 0.0, 0.0}, "time-varying nodal total");
    requireNearVec(summary.distributed_total, {0.0, 0.0, 2.0}, "time-varying distributed total");
    requireNearVec(summary.user_total, {1.0, 0.0, 2.0}, "time-varying user total");
    requireNear(summary.max_nodal_force, 1.0, "time-varying max nodal");
    requireNear(summary.max_distributed_force, 2.0, "time-varying max distributed");
}

void testAxialTensionTensionOnly() {
    SolverCase cfg = baseCase();
    SimulationState state = makeFixedLengthInitialState(cfg);
    applyProperties(cfg, state);
    state.position[1].x = 1.1;
    state.markKinematicsDirty();

    CenterlineLumpedModel model;
    ForceBuffer forces;
    forces.resize(state.nodeCount());
    model.addExplicitInternalForces(cfg, state, forces);

    requireNear(state.tension[0], 10.0, "stretched first edge tension");
    requireNear(state.tension[1], 0.0, "compressed second edge must not carry tension");
    requireNear(forces.values[0].x, 10.0, "top node axial force");
    requireNear(forces.values[1].x, -10.0, "middle node axial force from first edge");
}

void testSemiImplicitStep() {
    SolverCase cfg = baseCase();
    cfg.dt = 0.1;
    SimulationState state;
    state.resizeNodes(1);
    state.resizeEdges(0);
    state.position[0] = {0.0, 0.0, 0.0};
    state.mass_inertia[0] = 1.0;
    state.inverse_mass[0] = 1.0;
    state.constrained[0] = 0;

    ForceBuffer external;
    external.resize(1);
    external.values[0] = {1.0, 0.0, 0.0};

    CenterlineLumpedModel model;
    SemiImplicitEulerIntegrator integrator;
    integrator.step(cfg, state, external, model, cfg.dt);

    requireNear(state.velocity[0].x, 0.1, "semi-implicit velocity update");
    requireNear(state.position[0].x, 0.01, "semi-implicit position update");
}

void testAddedMassAnisotropicMassOperator() {
    SolverCase cfg = baseCase();
    cfg.line.added_mass_enabled = true;
    cfg.line.Ca_n = 1.0;
    cfg.line.Ca_t = 0.0;
    SimulationState state = makeFixedLengthInitialState(cfg);
    applyProperties(cfg, state);
    refreshNodeMassMatrices(cfg, state);

    const double added = cfg.rho_water * 3.14159265358979323846264338327950288 *
                         cfg.line.diameter * cfg.line.diameter * 0.25 *
                         state.representative_length[1] * cfg.line.Ca_n;
    requireNear(state.added_mass_normal[1], added, "middle node normal added mass");
    requireNear(state.added_mass_tangential[1], 0.0, "middle node tangential added mass");

    const Vec3 tangential_accel = applyInverseMass(state, 1, {1.0, 0.0, 0.0});
    const Vec3 normal_accel = applyInverseMass(state, 1, {0.0, 1.0, 0.0});
    requireNear(tangential_accel.x, 1.0 / state.mass_inertia[1], "tangential inverse mass unchanged");
    requireNear(normal_accel.y, 1.0 / (state.mass_inertia[1] + added), "normal inverse mass includes added mass");
}

void testSemiImplicitStepWithAddedMass() {
    SolverCase cfg = baseCase();
    cfg.dt = 0.1;
    cfg.line.added_mass_enabled = true;
    cfg.line.Ca_n = 1.0;
    cfg.line.Ca_t = 0.0;

    SimulationState state;
    state.resizeNodes(1);
    state.resizeEdges(0);
    state.position[0] = {0.0, 0.0, 0.0};
    state.mass_inertia[0] = 1.0;
    state.inverse_mass[0] = 1.0;
    state.representative_length[0] = 1.0;
    state.constrained[0] = 0;

    ForceBuffer external;
    external.resize(1);
    external.values[0] = {0.0, 1.0, 0.0};

    CenterlineLumpedModel model;
    SemiImplicitEulerIntegrator integrator;
    integrator.step(cfg, state, external, model, cfg.dt);

    const double added = cfg.rho_water * 3.14159265358979323846264338327950288 *
                         cfg.line.diameter * cfg.line.diameter * 0.25;
    const double expected_velocity = cfg.dt / (1.0 + added);
    requireNear(state.velocity[0].y, expected_velocity, "semi-implicit velocity with normal added mass");
    requireNear(state.position[0].y, expected_velocity * cfg.dt, "semi-implicit position with normal added mass");
}

void testSolverSmoke() {
    SolverCase cfg = baseCase();
    cfg.current_velocity = {0.0, 0.0, 0.0};
    SimulationState state = makeFixedLengthInitialState(cfg);

    ForceAssembler assembler;
    assembler.addModel(std::make_unique<WetWeightForce>());
    assembler.addModel(std::make_unique<LinearDampingForce>());

    DynamicsSolver solver(
        cfg,
        state,
        std::make_unique<FixedLengthTopology>(),
        std::make_unique<UniformPropertyField>(),
        std::make_unique<ConstantEnvironmentField>(cfg.current_velocity),
        std::make_unique<FixedTowPointBoundary>(cfg.tow_point_position),
        std::make_unique<CenterlineLumpedModel>(),
        std::make_unique<SemiImplicitEulerIntegrator>(),
        std::move(assembler));

    solver.run();
    require(solver.diagnostics().step_count == 1, "solver smoke step count");
    require(solver.state().position[1].z < 0.0, "middle node should move downward under wet weight");
}

}  // namespace

int main() {
    testFixedLengthDiscretizer();
    testVerticalInitialGeometry();
    testWetWeightForce();
    testMorisonDragForce();
    testNodalExternalForce();
    testArcLengthDistributedForce();
    testSpringDamperForce();
    testLoadTimeFunctionScale();
    testExternalLoadSummary();
    testTimeVaryingExternalLoadSummary();
    testAxialTensionTensionOnly();
    testSemiImplicitStep();
    testAddedMassAnisotropicMassOperator();
    testSemiImplicitStepWithAddedMass();
    testSolverSmoke();
    std::cout << "dynamics_solver_second_stage_physics_tests_ok\n";
    return 0;
}

