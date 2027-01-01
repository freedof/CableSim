#include <algorithm>
#include <cmath>
#include <cstdlib>
#include <iostream>
#include <memory>
#include <string>

#include "dynamics_solver/dynamics_solver.h"
#include "dynamics_solver/model/der_axial_model.h"
#include "dynamics_solver/model/fixed_length_topology.h"
#include "dynamics_solver/model/payout_retrieval_topology.h"
#include "dynamics_solver/model/uniform_property_field.h"
#include "dynamics_solver/physics/basic_force_models.h"
#include "dynamics_solver/physics/constant_environment_field.h"
#include "dynamics_solver/physics/fixed_tow_point_boundary.h"
#include "dynamics_solver/physics/prescribed_tow_point_boundary.h"
#include "dynamics_solver/time/imex_axial.h"

using namespace dynamics_solver;

namespace {

void require(bool condition, const std::string& message) {
    if (!condition) {
        std::cerr << "FAILED: " << message << '\n';
        std::exit(1);
    }
}

void requireNear(double actual, double expected, const std::string& message, double tol = 1e-10) {
    if (!nearlyEqual(actual, expected, tol)) {
        std::cerr << "FAILED: " << message << " expected=" << expected << " actual=" << actual << '\n';
        std::exit(1);
    }
}

void requireNearVec(const Vec3& actual, const Vec3& expected, const std::string& message, double tol = 1e-10) {
    requireNear(actual.x, expected.x, message + " x", tol);
    requireNear(actual.y, expected.y, message + " y", tol);
    requireNear(actual.z, expected.z, message + " z", tol);
}

SolverCase basePayoutCase() {
    SolverCase cfg;
    cfg.line_length = 2.0;
    cfg.ds = 0.5;
    cfg.dt = 0.01;
    cfg.t_end = 0.1;
    cfg.max_steps = static_cast<int>(std::ceil(cfg.t_end / cfg.dt));
    cfg.element_model = ElementModelKind::DerAxial;
    cfg.integrator = IntegratorKind::ImexAxial;
    cfg.compression = CompressionMode::LinearCompressionAllowed;
    cfg.line.mass_per_length = 1.0;
    cfg.line.wet_weight_per_length = 0.0;
    cfg.line.diameter = 0.05;
    cfg.line.EA = 1000.0;
    cfg.line.Cd_n = 0.0;
    cfg.line.Cd_t = 0.0;
    cfg.line.damping_per_length = 0.0;
    return cfg;
}

DynamicsSolver makePayoutTestSolver(const SolverCase& cfg) {
    ForceAssembler assembler;
    assembler.addModel(std::make_unique<WetWeightForce>());
    assembler.addModel(std::make_unique<LinearDampingForce>());

    std::unique_ptr<BoundaryCondition> boundary;
    if (cfg.boundary == BoundaryConditionKind::PrescribedMotion) {
        boundary = std::make_unique<PrescribedTowPointBoundary>(cfg);
    } else {
        boundary = std::make_unique<FixedTowPointBoundary>(cfg.tow_point_position);
    }

    SimulationState state = cfg.topology == TopologyMode::PayoutRetrieval
                                ? makePayoutRetrievalInitialState(cfg)
                                : makeFixedLengthInitialState(cfg);
    std::unique_ptr<LineTopology> topology;
    if (cfg.topology == TopologyMode::PayoutRetrieval) {
        topology = std::make_unique<PayoutRetrievalTopology>();
    } else {
        topology = std::make_unique<FixedLengthTopology>();
    }

    return DynamicsSolver(
        cfg,
        state,
        std::move(topology),
        std::make_unique<UniformPropertyField>(),
        std::make_unique<ConstantEnvironmentField>(cfg.current_velocity),
        std::move(boundary),
        std::make_unique<DerAxialModel>(),
        std::make_unique<ImexAxialIntegrator>(),
        std::move(assembler));
}

void runToEnd(DynamicsSolver& solver) {
    while (solver.diagnostics().step_count < solver.config().max_steps &&
           solver.state().time < solver.config().t_end) {
        const StepResult result = solver.step();
        require(result.status == SolverStatus::Ok, "payout solver step must succeed");
    }
}

double totalRestLength(const SimulationState& state) {
    double total = 0.0;
    for (double rest : state.rest_length) {
        total += rest;
    }
    return total;
}

void testZeroSpeedMatchesFixedLength(bool compatible_mapping = false) {
    SolverCase fixed = basePayoutCase();
    fixed.topology = TopologyMode::FixedLength;

    SolverCase payout = fixed;
    payout.topology = TopologyMode::PayoutRetrieval;
    payout.payout_speed = 0.0;
    payout.payout_release_strain_rate_mapping_enabled = compatible_mapping;
    payout.payout_event_substepping_enabled = compatible_mapping;

    DynamicsSolver fixed_solver = makePayoutTestSolver(fixed);
    DynamicsSolver payout_solver = makePayoutTestSolver(payout);
    runToEnd(fixed_solver);
    runToEnd(payout_solver);

    const SimulationState& a = fixed_solver.state();
    const SimulationState& b = payout_solver.state();
    require(a.nodeCount() == b.nodeCount(), "zero speed payout node count");
    require(a.edgeCount() == b.edgeCount(), "zero speed payout edge count");
    for (std::size_t i = 0; i < a.nodeCount(); ++i) {
        requireNearVec(b.position[i], a.position[i], "zero speed node position");
        requireNearVec(b.velocity[i], a.velocity[i], "zero speed node velocity");
    }
    for (std::size_t e = 0; e < a.edgeCount(); ++e) {
        requireNear(b.rest_length[e], a.rest_length[e], "zero speed rest length");
        requireNear(b.tension[e], a.tension[e], "zero speed tension");
        requireNear(b.strain[e], a.strain[e], "zero speed strain");
    }
}

void testSlowReleaseChangesOnlyFirstRestLength() {
    SolverCase cfg = basePayoutCase();
    cfg.topology = TopologyMode::PayoutRetrieval;
    cfg.t_end = 1.0;
    cfg.max_steps = 100;
    cfg.payout_initial_first_edge_length = 0.25;
    cfg.payout_min_first_edge_length = 0.10;
    cfg.payout_speed = 0.05;

    DynamicsSolver solver = makePayoutTestSolver(cfg);
    runToEnd(solver);

    const SimulationState& state = solver.state();
    require(state.edgeCount() == 4, "slow release edge count unchanged");
    requireNear(state.rest_length[0], 0.30, "slow release first edge rest length");
    for (std::size_t e = 1; e < state.edgeCount(); ++e) {
        requireNear(state.rest_length[e], 0.50, "slow release non-first rest length");
    }
    requireNear(state.s[1], state.rest_length[0], "slow release s coordinate follows first edge");
    requireNear(totalRestLength(state), 1.80, "slow release deployed rest length");
    requireNear(state.payout_deployed_length, 1.80, "slow release deployed diagnostic");
    require(state.payout_first_edge_at_min == 0, "slow release not at minimum");
    require(state.payout_first_edge_at_max == 0, "slow release not at maximum");
}

void testSlowRetrievalClampsAtMinimumFirstEdge() {
    SolverCase cfg = basePayoutCase();
    cfg.topology = TopologyMode::PayoutRetrieval;
    cfg.line_length = 0.5;
    cfg.ds = 0.5;
    cfg.t_end = 1.0;
    cfg.max_steps = 100;
    cfg.payout_initial_first_edge_length = 0.25;
    cfg.payout_min_first_edge_length = 0.20;
    cfg.payout_speed = -0.10;

    DynamicsSolver solver = makePayoutTestSolver(cfg);
    runToEnd(solver);

    const SimulationState& state = solver.state();
    require(state.edgeCount() == 1, "slow retrieval single edge count");
    requireNear(state.rest_length[0], 0.20, "slow retrieval first edge clamped at minimum");
    requireNear(totalRestLength(state), 0.20, "slow retrieval deployed rest length");
    requireNear(state.payout_min_first_edge_length, 0.20, "slow retrieval min diagnostic");
    require(state.payout_first_edge_at_min == 1, "slow retrieval minimum clamp diagnostic");
}

void testRetrievalRecoversFirstNodeBelowMinimum() {
    SolverCase cfg = basePayoutCase();
    cfg.topology = TopologyMode::PayoutRetrieval;
    cfg.dt = 0.1;
    cfg.payout_initial_first_edge_length = 0.21;
    cfg.payout_min_first_edge_length = 0.20;
    cfg.payout_speed = -0.20;

    SimulationState state = makePayoutRetrievalInitialState(cfg);
    const std::size_t initial_nodes = state.nodeCount();
    const std::size_t initial_edges = state.edgeCount();

    PayoutRetrievalTopology topology;
    const bool changed = topology.updateActiveSet(cfg, state, cfg.dt);

    require(changed, "retrieval recovery should change topology");
    require(state.nodeCount() == initial_nodes - 1, "retrieval recovery removes one node");
    require(state.edgeCount() == initial_edges - 1, "retrieval recovery removes one edge");
    requireNear(state.rest_length[0], 0.69, "retrieval recovery first edge rest length");
    requireNear(state.rest_length[1], 0.50, "retrieval recovery second edge rest length");
    requireNear(totalRestLength(state), 1.69, "retrieval recovery preserves commanded deployed length");
    requireNear(state.s[1], state.rest_length[0], "retrieval recovery s coordinate");
    require(state.edge_i[0] == 0 && state.edge_j[0] == 1, "retrieval recovery first edge connectivity");
    require(state.payout_node_retrieval_count == 1, "retrieval recovery diagnostic count");
}

void testPayoutWaitsWhenExposedLengthBelowMinimum() {
    SolverCase cfg = basePayoutCase();
    cfg.topology = TopologyMode::PayoutRetrieval;
    cfg.dt = 0.1;
    cfg.payout_initial_first_edge_length = 0.49;
    cfg.payout_min_first_edge_length = 0.05;
    cfg.payout_speed = 0.20;

    SimulationState state = makePayoutRetrievalInitialState(cfg);
    const std::size_t initial_nodes = state.nodeCount();
    const std::size_t initial_edges = state.edgeCount();

    PayoutRetrievalTopology topology;
    const bool changed = topology.updateActiveSet(cfg, state, cfg.dt);

    require(changed, "payout buffer should accumulate unresolved released length");
    require(state.nodeCount() == initial_nodes, "payout buffer keeps node count");
    require(state.edgeCount() == initial_edges, "payout buffer keeps edge count");
    requireNear(state.rest_length[0], 0.51, "payout buffer keeps unresolved length in first edge");
    requireNear(totalRestLength(state), 2.01, "payout buffer preserves commanded deployed length");
    require(state.payout_node_release_count == 0, "payout buffer does not release node");
}

void testPayoutReleasesNodeWhenExposedLengthIsResolvable() {
    SolverCase cfg = basePayoutCase();
    cfg.topology = TopologyMode::PayoutRetrieval;
    cfg.dt = 0.1;
    cfg.payout_initial_first_edge_length = 0.49;
    cfg.payout_min_first_edge_length = 0.05;
    cfg.payout_speed = 0.80;

    SimulationState state = makePayoutRetrievalInitialState(cfg);
    const std::size_t initial_nodes = state.nodeCount();
    const std::size_t initial_edges = state.edgeCount();

    PayoutRetrievalTopology topology;
    const bool changed = topology.updateActiveSet(cfg, state, cfg.dt);

    require(changed, "payout release should change topology");
    require(state.nodeCount() == initial_nodes + 1, "payout release inserts one node");
    require(state.edgeCount() == initial_edges + 1, "payout release inserts one edge");
    requireNear(state.rest_length[0], 0.07, "payout release exposed first edge rest length");
    requireNear(state.rest_length[1], 0.50, "payout release old first edge becomes second edge");
    requireNear(state.s[1], state.rest_length[0], "payout release s coordinate");
    requireNear(state.position[1].x, 0.49 * 0.07 / 0.57, "payout release inserted node x");
    require(state.edge_i[1] == 1 && state.edge_j[1] == 2, "payout release second edge connectivity");
    require(state.payout_node_release_count == 1, "payout release diagnostic count");
}

void testPayoutReleasePreservesAxialStateAndMomentum() {
    SolverCase cfg = basePayoutCase();
    cfg.topology = TopologyMode::PayoutRetrieval;
    cfg.dt = 0.1;
    cfg.payout_initial_first_edge_length = 0.49;
    cfg.payout_min_first_edge_length = 0.05;
    cfg.payout_speed = 0.80;

    SimulationState state = makePayoutRetrievalInitialState(cfg);
    const double trial_rest = 0.57;
    const double exposed_rest = 0.07;
    const double nominal_rest = 0.50;
    const double split_fraction = exposed_rest / trial_rest;
    const double inherited_strain = 0.02;
    const Vec3 direction{0.6, 0.8, 0.0};
    const Vec3 old_position_0{0.2, -0.3, 0.4};
    const Vec3 old_position_1 =
        old_position_0 + direction * (trial_rest * (1.0 + inherited_strain));
    const Vec3 old_velocity_0{0.1, -0.2, 0.3};
    const Vec3 old_velocity_1{0.5, 0.6, -0.1};
    const Vec3 old_acceleration_0{-0.3, 0.2, 0.1};
    const Vec3 old_acceleration_1{0.7, -0.4, 0.5};
    state.position[0] = old_position_0;
    state.position[1] = old_position_1;
    state.velocity[0] = old_velocity_0;
    state.velocity[1] = old_velocity_1;
    state.acceleration[0] = old_acceleration_0;
    state.acceleration[1] = old_acceleration_1;

    PayoutRetrievalTopology topology;
    require(
        topology.updateActiveSet(cfg, state, cfg.dt),
        "state-preserving payout release changes topology");

    const Vec3 expected_position =
        old_position_0 + (old_position_1 - old_position_0) * split_fraction;
    const Vec3 expected_velocity =
        old_velocity_0 + (old_velocity_1 - old_velocity_0) * split_fraction;
    const Vec3 expected_acceleration =
        old_acceleration_0 + (old_acceleration_1 - old_acceleration_0) * split_fraction;
    requireNearVec(state.position[1], expected_position, "payout release interpolated position");
    requireNearVec(state.velocity[1], expected_velocity, "payout release interpolated velocity");
    requireNearVec(state.acceleration[1], expected_acceleration, "payout release interpolated acceleration");

    UniformPropertyField properties;
    properties.updateEdgeProperties(cfg, state);
    DerAxialModel axial_model;
    SolverDiagnostics diagnostics;
    axial_model.updateDiagnostics(cfg, state, diagnostics);
    requireNear(state.strain[0], inherited_strain, "payout release first edge inherited strain");
    requireNear(state.strain[1], inherited_strain, "payout release adjacent edge inherited strain");
    requireNear(
        state.tension[0],
        cfg.line.EA * inherited_strain,
        "payout release first edge inherited tension");
    requireNear(
        state.tension[1],
        cfg.line.EA * inherited_strain,
        "payout release adjacent edge inherited tension");

    const double density = cfg.line.mass_per_length;
    const Vec3 momentum_before =
        (old_velocity_0 + old_velocity_1) * (0.5 * density * trial_rest);
    const Vec3 momentum_after =
        old_velocity_0 * (0.5 * density * exposed_rest) +
        expected_velocity * (0.5 * density * (exposed_rest + nominal_rest)) +
        old_velocity_1 * (0.5 * density * nominal_rest);
    requireNearVec(momentum_after, momentum_before, "payout release split-edge momentum");
}

void testRampPayoutSpeedIntegratesFirstEdgeLength() {
    SolverCase cfg = basePayoutCase();
    cfg.topology = TopologyMode::PayoutRetrieval;
    cfg.t_end = 1.0;
    cfg.max_steps = 100;
    cfg.payout_initial_first_edge_length = 0.25;
    cfg.payout_min_first_edge_length = 0.10;
    cfg.payout_speed = 0.02;
    cfg.payout_speed_time_function.kind = LoadTimeFunctionKind::Ramp;
    cfg.payout_speed_time_function.ramp_t0 = 0.0;
    cfg.payout_speed_time_function.ramp_t1 = 1.0;
    cfg.payout_speed_time_function.ramp_start_scale = 0.0;
    cfg.payout_speed_time_function.ramp_end_scale = 1.0;

    DynamicsSolver solver = makePayoutTestSolver(cfg);
    runToEnd(solver);

    const SimulationState& state = solver.state();
    requireNear(state.rest_length[0], 0.26, "ramp payout first edge rest length");
    requireNear(totalRestLength(state), 1.76, "ramp payout deployed rest length");
    requireNear(state.payout_speed, 0.02, "ramp payout final diagnostic speed");
}

void testReleaseStrainRateMappingAndImpulseAudit() {
    for (double speed : {0.0, 0.8}) {
        for (double strain : {-0.02, 0.02}) {
            SolverCase cfg = basePayoutCase();
            cfg.topology = TopologyMode::PayoutRetrieval;
            cfg.payout_min_first_edge_length = 0.25;
            cfg.payout_event_substepping_enabled = true;
            cfg.payout_release_strain_rate_mapping_enabled = true;
            cfg.payout_speed = speed;
            cfg.payout_speed_time_function.kind = LoadTimeFunctionKind::Ramp;
            cfg.payout_speed_time_function.ramp_t0 = 0.0;
            cfg.payout_speed_time_function.ramp_t1 = 1.0;
            cfg.payout_speed_time_function.ramp_start_scale = 0.0;
            cfg.payout_speed_time_function.ramp_end_scale = 1.0;
            SimulationState state = makePayoutRetrievalInitialState(cfg);
            const Vec3 tangent{0.6, 0.0, -0.8};
            const Vec3 x0{0.2, -0.3, 0.4};
            const Vec3 v0{0.1, -0.2, 0.3};
            const Vec3 v1{0.5, 0.6, -0.1};
            const double rest = 0.75;
            const double fraction = 1.0 / 3.0;
            state.rest_length[0] = rest;
            state.position[0] = x0;
            state.position[1] = x0 + tangent * (rest * (1.0 + strain));
            state.velocity[0] = v0;
            state.velocity[1] = v1;
            // Stage a pure remesh event, with no time integration or rest-length
            // increment, and evaluate its velocity at the accepted event time.
            PayoutRetrievalTopology topology;
            require(topology.updateActiveSet(cfg, state, 0.0), "stage frozen release");
            const double event_time = 0.4;
            require(topology.finalizeStep(cfg, state, event_time), "finalize frozen release");
            const double u = speed * event_time;
            const Vec3 transport = tangent * ((1.0 - fraction) * (1.0 + strain) * u);
            requireNearVec(state.position[1], x0 + tangent * (0.25 * (1.0 + strain)),
                           "compatible mapping keeps split geometry");
            requireNearVec(state.velocity[0], v0, "compatible mapping preserves tow velocity");
            requireNearVec(state.velocity[2], v1, "compatible mapping preserves old free velocity");
            requireNearVec(state.velocity[1], v0 + (v1 - v0) * fraction + transport,
                           "compatible mapping differentiates moving split fraction");
            const double parent_rate = (dot(v1 - v0, tangent) - (1.0 + strain) * u) / rest;
            const double first_rate = (dot(state.velocity[1] - v0, tangent) -
                                       (1.0 + strain) * u) / 0.25;
            const double second_rate = dot(v1 - state.velocity[1], tangent) / 0.5;
            requireNear(first_rate, parent_rate, "first child inherits parent strain rate");
            requireNear(second_rate, parent_rate, "second child inherits parent strain rate");
            UniformPropertyField properties;
            properties.updateEdgeProperties(cfg, state);
            DerAxialModel axial;
            SolverDiagnostics diagnostic;
            axial.updateDiagnostics(cfg, state, diagnostic);
            for (std::size_t e = 0; e < 2; ++e) {
                requireNear(state.strain[e], strain, "compatible mapping preserves strain");
                requireNear(state.tension[e], cfg.line.EA * strain,
                            "compatible mapping preserves elastic tension", 1e-9);
            }
            const double density = cfg.line.mass_per_length;
            const Vec3 before_p = (v0 + v1) * (0.5 * density * rest);
            const Vec3 after_p = v0 * (0.5 * density * 0.25) +
                state.velocity[1] * (0.5 * density * rest) + v1 * (0.5 * density * 0.5);
            requireNearVec(after_p - before_p, transport * (0.5 * density * rest),
                           "audit transport impulse without claiming conservation");
            const double before_ke = 0.25 * density * rest * (dot(v0, v0) + dot(v1, v1));
            const double after_ke = 0.25 * density *
                (0.25 * dot(v0, v0) + rest * dot(state.velocity[1], state.velocity[1]) +
                 0.5 * dot(v1, v1));
            const Vec3 linear = v0 + (v1 - v0) * fraction;
            const double expected_jump = -0.25 * density * rest * fraction * (1.0 - fraction) *
                dot(v1 - v0, v1 - v0) + 0.5 * density * rest *
                (dot(linear, transport) + 0.5 * dot(transport, transport));
            requireNear(after_ke - before_ke, expected_jump, "release kinetic-energy audit");
        }
    }
}

void testCompatibleReleaseSolverDiagnostics() {
    SolverCase cfg = basePayoutCase();
    cfg.topology = TopologyMode::PayoutRetrieval;
    cfg.payout_initial_first_edge_length = 0.49;
    cfg.payout_min_first_edge_length = 0.05;
    cfg.payout_speed = 0.8;
    cfg.payout_event_substepping_enabled = true;
    cfg.payout_release_strain_rate_mapping_enabled = true;
    cfg.line.wet_weight_per_length = 2.0;
    cfg.max_steps = 10000;
    auto solver = makePayoutTestSolver(cfg);
    while (solver.diagnostics().topology_event_count == 0 &&
           solver.diagnostics().step_count < cfg.max_steps) {
        require(solver.step().status == SolverStatus::Ok, "compatible event solver step");
    }
    const auto& d = solver.diagnostics();
    require(d.topology_event_count == 1, "compatible release reaches event");
    requireNear(d.topology_event_first_strain_rate_after, d.topology_event_first_strain_rate_before,
                "solver first child event strain-rate continuity", 1e-9);
    requireNear(d.topology_event_second_strain_rate_after, d.topology_event_first_strain_rate_before,
                "solver second child event strain-rate continuity", 1e-9);
    require(d.topology_event_momentum_jump.norm() > 0.0, "solver exposes nonzero mapping impulse");
    require(std::isfinite(d.topology_event_tracked_energy_jump), "solver finite energy audit");
}

void testMovingTowPointCombinesWithPayoutSpeed() {
    SolverCase cfg = basePayoutCase();
    cfg.topology = TopologyMode::PayoutRetrieval;
    cfg.boundary = BoundaryConditionKind::PrescribedMotion;
    cfg.tow_point_motion = TowPointMotionKind::ConstantVelocity;
    cfg.tow_point_velocity = {0.2, 0.0, 0.0};
    cfg.t_end = 0.5;
    cfg.max_steps = 50;
    cfg.payout_initial_first_edge_length = 0.25;
    cfg.payout_min_first_edge_length = 0.10;
    cfg.payout_speed = 0.02;

    DynamicsSolver solver = makePayoutTestSolver(cfg);
    runToEnd(solver);

    const SimulationState& state = solver.state();
    requireNear(state.time, 0.5, "moving payout final time");
    requireNearVec(state.position[0], {0.1, 0.0, 0.0}, "moving payout tow point position");
    requireNearVec(state.velocity[0], {0.2, 0.0, 0.0}, "moving payout tow point velocity");
    requireNear(state.rest_length[0], 0.26, "moving payout first edge rest length");
}

void testEventSubsteppingLandsReleaseOnStepBoundary() {
    SolverCase cfg = basePayoutCase();
    cfg.topology = TopologyMode::PayoutRetrieval;
    cfg.compression = CompressionMode::TensionOnly;
    cfg.dt = 0.1;
    cfg.t_end = 0.09;
    cfg.max_steps = 1000;
    cfg.payout_initial_first_edge_length = 0.49;
    cfg.payout_min_first_edge_length = 0.05;
    cfg.payout_speed = 0.80;
    cfg.payout_event_substepping_enabled = true;
    cfg.payout_event_step_safety_factor = 0.35;
    cfg.payout_event_refinement_wave_periods = 6.0;

    DynamicsSolver solver = makePayoutTestSolver(cfg);
    while (solver.state().payout_node_release_count == 0 &&
           solver.diagnostics().step_count < cfg.max_steps) {
        const StepResult result = solver.step();
        require(
            result.status == SolverStatus::Ok,
            "event-substepped payout step must succeed");
    }

    const SimulationState& state = solver.state();
    const SolverDiagnostics& diagnostics = solver.diagnostics();
    require(
        state.payout_node_release_count == 1,
        "event substepping releases exactly one node");
    requireNear(
        state.payout_last_topology_event_time,
        0.075,
        "release event time",
        1e-10);
    requireNear(
        state.time,
        state.payout_last_topology_event_time,
        "release occurs at accepted step boundary",
        1e-12);
    requireNear(
        totalRestLength(state),
        2.05,
        "event-substepped release preserves commanded deployed length",
        1e-10);
    requireNear(
        state.rest_length[0],
        0.05,
        "released first edge starts at minimum resolvable length",
        1e-10);
    requireNear(
        state.rest_length[1],
        0.50,
        "released adjacent edge retains nominal rest length",
        1e-10);
    require(
        diagnostics.topology_refined_step_count > 0,
        "event substepping records refined steps");
    require(
        diagnostics.min_dt < cfg.dt,
        "event substepping uses a smaller actual step");
    require(
        diagnostics.topology_event_refinement_active,
        "post-event refinement remains active after release");
    require(
        diagnostics.topology_event_count == 1,
        "release records one topology dynamics event");
    require(
        diagnostics.last_topology_event_kind ==
            TopologyEventKind::PayoutRelease,
        "release records its topology event kind");
    requireNear(
        diagnostics.topology_event_time,
        state.payout_last_topology_event_time,
        "topology dynamics event time");
    requireNear(
        diagnostics.topology_event_inertial_mass_jump,
        0.0,
        "pure remesh inertial mass jump",
        1e-10);
    requireNearVec(
        diagnostics.topology_event_momentum_jump,
        {},
        "pure remesh momentum jump",
        1e-10);
    requireNear(
        diagnostics.topology_event_kinetic_energy_jump,
        0.0,
        "pure remesh kinetic energy jump",
        1e-10);
    requireNear(
        diagnostics.topology_event_elastic_energy_jump,
        0.0,
        "pure remesh elastic energy jump",
        1e-10);
    requireNear(
        diagnostics.topology_event_tracked_energy_jump,
        0.0,
        "pure remesh tracked energy jump",
        1e-10);
    requireNear(
        diagnostics.topology_event_residual_before_max,
        0.0,
        "pure remesh residual before",
        1e-10);
    requireNear(
        diagnostics.topology_event_mapped_residual_after_max,
        0.0,
        "pure remesh mapped residual after",
        1e-10);
    requireNear(
        diagnostics.topology_event_force_acceleration_jump_max,
        0.0,
        "pure remesh force acceleration jump",
        1e-10);
}

void testEventReassemblesForcesAndRefreshesAcceleration() {
    SolverCase cfg = basePayoutCase();
    cfg.topology = TopologyMode::PayoutRetrieval;
    cfg.compression = CompressionMode::TensionOnly;
    cfg.dt = 0.1;
    cfg.t_end = 0.09;
    cfg.max_steps = 1000;
    cfg.payout_initial_first_edge_length = 0.49;
    cfg.payout_min_first_edge_length = 0.05;
    cfg.payout_speed = 0.80;
    cfg.payout_event_substepping_enabled = true;
    cfg.payout_event_residual_smoothing_enabled = true;
    cfg.payout_event_residual_smoothing_periods = 1.0;
    cfg.line.wet_weight_per_length = 2.0;

    DynamicsSolver solver = makePayoutTestSolver(cfg);
    while (solver.state().payout_node_release_count == 0 &&
           solver.diagnostics().step_count < cfg.max_steps) {
        const StepResult result = solver.step();
        require(
            result.status == SolverStatus::Ok,
            "wet-weight event reassembly step must succeed");
    }

    const SimulationState& state = solver.state();
    const SolverDiagnostics& diagnostics = solver.diagnostics();
    require(
        state.payout_node_release_count == 1,
        "wet-weight event releases one node");
    require(
        state.nodeCount() > 2,
        "wet-weight event creates a free node");
    requireNear(
        state.acceleration[1].z,
        -cfg.line.wet_weight_per_length / cfg.line.mass_per_length,
        "new node acceleration uses reassembled wet weight and mass",
        1e-8);
    require(
        diagnostics.topology_event_force_acceleration_jump_max > 1.0,
        "wet-weight event detects stale interpolated acceleration");
    require(
        diagnostics.topology_event_correction_active,
        "wet-weight event starts local residual smoothing");
    require(
        diagnostics.topology_event_correction_initial_max_force > 0.0,
        "wet-weight event creates a nonzero local correction");
    requireNear(
        diagnostics.topology_event_correction_net_force,
        0.0,
        "local event correction has zero net force",
        1e-10);
    requireNear(
        diagnostics.topology_event_inertial_mass_jump,
        0.0,
        "wet-weight remesh inertial mass jump",
        1e-10);
    requireNearVec(
        diagnostics.topology_event_momentum_jump,
        {},
        "wet-weight remesh momentum jump",
        1e-8);

    const StepResult corrected_step = solver.step();
    require(
        corrected_step.status == SolverStatus::Ok,
        "local residual smoothing step must succeed");
    require(
        solver.diagnostics().topology_event_correction_impulse > 0.0,
        "local residual smoothing accumulates correction impulse");
    requireNear(
        solver.diagnostics().topology_event_correction_net_force,
        0.0,
        "applied local event correction keeps zero net force",
        1e-10);
}

void testEventSubsteppingLandsRetrievalOnStepBoundary() {
    SolverCase cfg = basePayoutCase();
    cfg.topology = TopologyMode::PayoutRetrieval;
    cfg.dt = 0.1;
    cfg.t_end = 0.06;
    cfg.max_steps = 1000;
    cfg.payout_initial_first_edge_length = 0.21;
    cfg.payout_min_first_edge_length = 0.20;
    cfg.payout_speed = -0.20;
    cfg.payout_event_substepping_enabled = true;
    cfg.payout_event_step_safety_factor = 0.35;
    cfg.payout_event_refinement_wave_periods = 6.0;

    DynamicsSolver solver = makePayoutTestSolver(cfg);
    while (solver.state().payout_node_retrieval_count == 0 &&
           solver.diagnostics().step_count < cfg.max_steps) {
        const StepResult result = solver.step();
        require(
            result.status == SolverStatus::Ok,
            "event-substepped retrieval step must succeed");
    }

    const SimulationState& state = solver.state();
    require(
        state.payout_node_retrieval_count == 1,
        "event substepping retrieves exactly one node");
    requireNear(
        state.payout_last_topology_event_time,
        0.05,
        "retrieval event time",
        1e-10);
    requireNear(
        state.time,
        state.payout_last_topology_event_time,
        "retrieval occurs at accepted step boundary",
        1e-12);
    requireNear(
        totalRestLength(state),
        1.70,
        "event-substepped retrieval preserves commanded deployed length",
        1e-10);
    requireNear(
        state.rest_length[0],
        0.70,
        "retrieval merges the minimum first edge into its neighbor",
        1e-10);
}

void testOverlappingRefinementWindows() {
    for (double speed : {-1.0, 1.0}) {
        auto cfg = basePayoutCase();
        cfg.line_length = 5; cfg.line.EA = .5; cfg.line.mass_per_length = .5;
        cfg.dt = .1; cfg.payout_speed = speed;
        cfg.payout_initial_first_edge_length = speed > 0 ? .25 : .75;
        cfg.payout_min_first_edge_length = .25;
        cfg.payout_event_substepping_enabled = true;
        auto state = makePayoutRetrievalInitialState(cfg);
        // Start the retrieval from the merged first-edge length.
        if (speed < 0) state.rest_length[0] = .75;
        PayoutRetrievalTopology topology;
        int events = 0;
        for (int step = 0; step < 1000 && state.time < 2 - 1e-12; ++step) {
            const double dt = topology.recommendedStepSize(cfg, state, std::min(cfg.dt, 2 - state.time));
            require(dt > 0 && dt <= cfg.dt, "valid overlapping-window step");
            topology.updateActiveSet(cfg, state, dt);
            if (topology.finalizeStep(cfg, state, state.time + dt)) {
                ++events;
                requireNear(state.payout_last_topology_event_time, .5 * events,
                            "overlapping windows must align every crossing", 1e-10);
                requireNear(state.rest_length[0], speed > 0 ? .25 : .75,
                            "event first length has no temporal overshoot", 1e-10);
            }
            state.time += dt;
        }
        require(events == 4, "four aligned release/retrieval events");
    }
}

}  // namespace

int main() {
    testZeroSpeedMatchesFixedLength();
    testZeroSpeedMatchesFixedLength(true);
    testSlowReleaseChangesOnlyFirstRestLength();
    testSlowRetrievalClampsAtMinimumFirstEdge();
    testRetrievalRecoversFirstNodeBelowMinimum();
    testPayoutWaitsWhenExposedLengthBelowMinimum();
    testPayoutReleasesNodeWhenExposedLengthIsResolvable();
    testPayoutReleasePreservesAxialStateAndMomentum();
    testReleaseStrainRateMappingAndImpulseAudit();
    testCompatibleReleaseSolverDiagnostics();
    testRampPayoutSpeedIntegratesFirstEdgeLength();
    testMovingTowPointCombinesWithPayoutSpeed();
    testEventSubsteppingLandsReleaseOnStepBoundary();
    testEventReassemblesForcesAndRefreshesAcceleration();
    testEventSubsteppingLandsRetrievalOnStepBoundary();
    testOverlappingRefinementWindows();

    std::cout << "eighth_stage_payout_retrieval_tests_ok\n";
    return 0;
}
