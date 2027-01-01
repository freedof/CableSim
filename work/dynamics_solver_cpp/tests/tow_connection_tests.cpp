#include <algorithm>
#include <cmath>
#include <cstdlib>
#include <exception>
#include <iostream>
#include <memory>
#include <string>

#include "dynamics_solver/dynamics_solver.h"
#include "dynamics_solver/model/centerline_lumped_model.h"
#include "dynamics_solver/model/der_axial_bending_model.h"
#include "dynamics_solver/model/der_axial_model.h"
#include "dynamics_solver/model/fixed_length_topology.h"
#include "dynamics_solver/model/uniform_property_field.h"
#include "dynamics_solver/physics/constant_environment_field.h"
#include "dynamics_solver/physics/fixed_tow_point_boundary.h"
#include "dynamics_solver/physics/prescribed_tow_point_boundary.h"
#include "dynamics_solver/physics/tow_connection_model.h"
#include "dynamics_solver/time/imex_axial.h"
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

void requireNear(const Vec3& actual, const Vec3& expected, const std::string& message, double tol = 1e-12) {
    requireNear(actual.x, expected.x, message + ".x", tol);
    requireNear(actual.y, expected.y, message + ".y", tol);
    requireNear(actual.z, expected.z, message + ".z", tol);
}

SolverCase baseCase() {
    SolverCase cfg;
    cfg.line_length = 5.0;
    cfg.ds = 1.0;
    cfg.dt = 0.01;
    cfg.t_end = 0.5;
    cfg.max_steps = 50;
    cfg.initial_geometry = InitialGeometryKind::HorizontalX;
    cfg.element_model = ElementModelKind::DerAxialBending;
    cfg.integrator = IntegratorKind::ImexAxial;
    cfg.line.mass_per_length = 1.0;
    cfg.line.wet_weight_per_length = 0.0;
    cfg.line.diameter = 0.05;
    cfg.line.EA = 1000.0;
    cfg.line.EI = 0.1;
    cfg.line.damping_per_length = 0.1;
    cfg.tow_connection = TowConnectionKind::AppliedBendingMoment;
    cfg.tow_applied_moment = {0.0, 0.0, 0.25};
    return cfg;
}

Vec3 sumForces(const ForceBuffer& forces) {
    Vec3 sum;
    for (const Vec3& force : forces.values) {
        sum += force;
    }
    return sum;
}

Vec3 recoveredMomentAboutTow(const SimulationState& state, const ForceBuffer& forces) {
    Vec3 moment;
    const Vec3 tow = state.position[0];
    for (std::size_t i = 0; i < state.nodeCount(); ++i) {
        moment += cross(state.position[i] - tow, forces.values[i]);
    }
    return moment;
}

double maxCurvature(const SimulationState& state) {
    double value = 0.0;
    for (const double curvature : state.curvature) {
        value = std::max(value, curvature);
    }
    return value;
}

double maxBendingForce(const SimulationState& state) {
    double value = 0.0;
    for (const Vec3& force : state.bending_force) {
        value = std::max(value, force.norm());
    }
    return value;
}

DynamicsSolver makeSolver(const SolverCase& cfg) {
    std::unique_ptr<InternalModel> internal_model;
    if (cfg.element_model == ElementModelKind::CenterlineLumped) {
        internal_model = std::make_unique<CenterlineLumpedModel>();
    } else if (cfg.element_model == ElementModelKind::DerAxial) {
        internal_model = std::make_unique<DerAxialModel>();
    } else {
        internal_model = std::make_unique<DerAxialBendingModel>();
    }

    std::unique_ptr<TimeIntegrator> integrator;
    if (cfg.integrator == IntegratorKind::SemiImplicitEuler) {
        integrator = std::make_unique<SemiImplicitEulerIntegrator>();
    } else {
        integrator = std::make_unique<ImexAxialIntegrator>();
    }

    return DynamicsSolver(
        cfg,
        makeFixedLengthInitialState(cfg),
        std::make_unique<FixedLengthTopology>(),
        std::make_unique<UniformPropertyField>(),
        std::make_unique<ConstantEnvironmentField>(cfg.current_velocity),
        cfg.boundary == BoundaryConditionKind::PrescribedMotion
            ? std::unique_ptr<BoundaryCondition>(std::make_unique<PrescribedTowPointBoundary>(cfg))
            : std::unique_ptr<BoundaryCondition>(std::make_unique<FixedTowPointBoundary>(cfg.tow_point_position)),
        std::move(internal_model),
        std::move(integrator));
}

void requireThrowsInvalidConfig(const SolverCase& cfg, const std::string& message) {
    try {
        (void)makeSolver(cfg);
    } catch (const std::invalid_argument&) {
        return;
    }
    require(false, message);
}

void testEquivalentForceRecoversAppliedBendingMoment() {
    SolverCase cfg = baseCase();
    SimulationState state = makeFixedLengthInitialState(cfg);
    ForceBuffer forces;
    forces.resize(state.nodeCount());

    addTowConnectionForces(cfg, state, forces);
    requireNear(sumForces(forces), {}, "tow equivalent force total force", 1e-12);
    requireNear(recoveredMomentAboutTow(state, forces), cfg.tow_applied_moment,
                "tow equivalent force recovered moment", 1e-12);

    const TowConnectionDiagnostics diagnostics = computeTowConnectionDiagnostics(cfg, state);
    requireNear(diagnostics.recovered_moment, cfg.tow_applied_moment, "tow diagnostics recovered moment", 1e-12);
    requireNear(diagnostics.moment_error, 0.0, "tow diagnostics moment error", 1e-12);
    require(diagnostics.equivalent_force_norm > 0.0, "tow diagnostics equivalent force nonzero");
}

void testPinnedConnectionAddsNoForces() {
    SolverCase cfg = baseCase();
    cfg.tow_connection = TowConnectionKind::Pinned;
    cfg.tow_applied_moment = {};
    SimulationState state = makeFixedLengthInitialState(cfg);
    ForceBuffer forces;
    forces.resize(state.nodeCount());

    addTowConnectionForces(cfg, state, forces);
    requireNear(sumForces(forces), {}, "pinned connection total force", 1e-12);
    for (std::size_t i = 0; i < forces.size(); ++i) {
        requireNear(forces.values[i], {}, "pinned connection node force", 1e-12);
    }

    const TowConnectionDiagnostics diagnostics = computeTowConnectionDiagnostics(cfg, state);
    requireNear(diagnostics.applied_moment, {}, "pinned diagnostics applied moment", 1e-12);
    requireNear(diagnostics.recovered_moment, {}, "pinned diagnostics recovered moment", 1e-12);
    requireNear(diagnostics.moment_error, 0.0, "pinned diagnostics moment error", 1e-12);
    requireNear(diagnostics.equivalent_force_norm, 0.0, "pinned diagnostics equivalent force", 1e-12);
}

void testUnsupportedElementModelsFailEarly() {
    SolverCase cfg = baseCase();

    cfg.element_model = ElementModelKind::CenterlineLumped;
    cfg.integrator = IntegratorKind::SemiImplicitEuler;
    requireThrowsInvalidConfig(cfg, "centerline lumped should reject applied bending moment");

    cfg.element_model = ElementModelKind::DerAxial;
    cfg.integrator = IntegratorKind::ImexAxial;
    requireThrowsInvalidConfig(cfg, "DerAxial should reject applied bending moment");

    cfg = baseCase();
    cfg.tow_connection = TowConnectionKind::Pinned;
    requireThrowsInvalidConfig(cfg, "Pinned should reject nonzero applied moment");
}

struct BendingMomentScenario {
    const char* name;
    SolverCase cfg;
};

void testBendingMomentCaseRunsWithDerAxialBending() {
    SolverCase horizontal_fixed = baseCase();
    horizontal_fixed.t_end = 1.0;
    horizontal_fixed.max_steps = 100;

    SolverCase vertical_fixed = baseCase();
    vertical_fixed.initial_geometry = InitialGeometryKind::VerticalDown;
    vertical_fixed.tow_applied_moment = {0.0, 0.25, 0.0};
    vertical_fixed.t_end = 1.0;
    vertical_fixed.max_steps = 100;

    SolverCase cross_current = baseCase();
    cross_current.current_velocity = {0.0, 0.25, 0.0};
    cross_current.line.wet_weight_per_length = 0.2;
    cross_current.t_end = 1.0;
    cross_current.max_steps = 100;

    SolverCase sinusoidal_tow = baseCase();
    sinusoidal_tow.boundary = BoundaryConditionKind::PrescribedMotion;
    sinusoidal_tow.tow_point_motion = TowPointMotionKind::Sinusoidal;
    sinusoidal_tow.tow_point_motion_amplitude = {0.0, 0.05, 0.0};
    sinusoidal_tow.tow_point_motion_frequency_hz = 0.5;
    sinusoidal_tow.t_end = 1.0;
    sinusoidal_tow.max_steps = 100;

    const BendingMomentScenario scenarios[] = {
        {"horizontal fixed tow, still water", horizontal_fixed},
        {"vertical fixed tow, still water", vertical_fixed},
        {"horizontal fixed tow, cross current", cross_current},
        {"horizontal sinusoidal tow, still water", sinusoidal_tow},
    };

    for (const BendingMomentScenario& scenario : scenarios) {
        DynamicsSolver solver = makeSolver(scenario.cfg);
        solver.run();

        const SimulationState& state = solver.state();
        require(solver.diagnostics().step_count == scenario.cfg.max_steps,
                std::string(scenario.name) + " should finish all steps");
        require(std::isfinite(state.position.back().x), std::string(scenario.name) + " tail x finite");
        require(std::isfinite(state.position.back().y), std::string(scenario.name) + " tail y finite");
        require(std::isfinite(state.position.back().z), std::string(scenario.name) + " tail z finite");
        require(maxCurvature(state) > 1e-6, std::string(scenario.name) + " should produce curvature");
        require(maxBendingForce(state) > 1e-6, std::string(scenario.name) + " should produce bending force");

        const TowConnectionDiagnostics diagnostics = computeTowConnectionDiagnostics(scenario.cfg, state);
        require(diagnostics.equivalent_force_norm > 0.0,
                std::string(scenario.name) + " equivalent force remains nonzero");
        require(diagnostics.moment_error < 1e-9, std::string(scenario.name) + " recovered moment error small");
    }
}

}  // namespace

int main() {
    testEquivalentForceRecoversAppliedBendingMoment();
    testPinnedConnectionAddsNoForces();
    testUnsupportedElementModelsFailEarly();
    testBendingMomentCaseRunsWithDerAxialBending();
    std::cout << "dynamics_solver_tow_connection_tests_ok\n";
    return 0;
}
