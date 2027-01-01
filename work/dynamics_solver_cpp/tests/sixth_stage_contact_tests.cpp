#include <algorithm>
#include <cmath>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <limits>
#include <memory>
#include <string>
#include <utility>
#include <vector>

#include "dynamics_solver/dynamics_solver.h"
#include "dynamics_solver/model/centerline_lumped_model.h"
#include "dynamics_solver/model/der_axial_bending_model.h"
#include "dynamics_solver/model/der_axial_model.h"
#include "dynamics_solver/model/fixed_length_topology.h"
#include "dynamics_solver/model/uniform_property_field.h"
#include "dynamics_solver/physics/basic_force_models.h"
#include "dynamics_solver/physics/constant_environment_field.h"
#include "dynamics_solver/physics/fixed_tow_point_boundary.h"
#include "dynamics_solver/physics/seabed_height_field.h"
#include "dynamics_solver/physics/seabed_contact_model.h"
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

void requireNearVec(const Vec3& actual, const Vec3& expected, const std::string& message, double tol = 1e-12) {
    requireNear(actual.x, expected.x, message + " x", tol);
    requireNear(actual.y, expected.y, message + " y", tol);
    requireNear(actual.z, expected.z, message + " z", tol);
}

SolverCase baseContactCase() {
    SolverCase cfg;
    cfg.line_length = 3.0;
    cfg.ds = 1.0;
    cfg.dt = 0.001;
    cfg.t_end = 0.002;
    cfg.max_steps = 2;
    cfg.initial_geometry = InitialGeometryKind::VerticalDown;
    cfg.line.mass_per_length = 1.0;
    cfg.line.wet_weight_per_length = 0.0;
    cfg.line.diameter = 0.05;
    cfg.line.EA = 1000.0;
    cfg.line.EI = 0.05;
    cfg.line.Cd_n = 1.2;
    cfg.line.Cd_t = 0.05;
    cfg.line.damping_per_length = 0.0;
    cfg.seabed_enabled = true;
    cfg.seabed_z = -1.5;
    cfg.contact_stiffness = 100.0;
    cfg.contact_damping = 5.0;
    return cfg;
}

SimulationState oneNodeState(double z, double vz) {
    SimulationState state;
    state.resizeNodes(1);
    state.position[0] = {0.0, 0.0, z};
    state.velocity[0] = {0.0, 0.0, vz};
    state.active[0] = 1;
    return state;
}

void contactPenaltyIncludesDamping() {
    SolverCase cfg = baseContactCase();
    cfg.seabed_z = 0.0;
    cfg.contact_stiffness = 100.0;
    cfg.contact_damping = 10.0;

    SimulationState state = oneNodeState(-0.2, -0.5);
    EnvironmentSample sample;
    sample.has_seabed = true;
    sample.seabed_height = cfg.seabed_z;
    sample.seabed_normal = {0.0, 0.0, 1.0};
    const SeabedContactNode contact = computeSeabedContactNode(cfg, state, 0, sample);
    requireNear(contact.penetration, 0.2, "contact penetration");
    requireNearVec(contact.force, {0.0, 0.0, 25.0}, "contact force");

    ForceBuffer forces;
    forces.resize(state.nodeCount());
    ConstantEnvironmentField environment({}, true, cfg.seabed_z);
    SeabedContactForce model;
    model.addForces(cfg, state, environment, forces);
    requireNearVec(forces.values[0], {0.0, 0.0, 25.0}, "assembled contact force");
}

void surfaceGapAndForce() {
    auto cfg = baseContactCase();
    cfg.contact_geometry = ContactGeometry::Surface;
    cfg.contact_stiffness = 1000.;
    cfg.contact_damping = 10.;
    cfg.line.diameter = .02;
    auto state = makeFixedLengthInitialState(cfg);
    EnvironmentSample bed;
    bed.has_seabed = true;
    bed.seabed_height = 0.;
    auto sample = [&](double z, double vz) {
        state.position[1].z = z;
        state.velocity[1] = {0., 0., vz};
        return computeSeabedContactNode(cfg, state, 1, bed);
    };
    requireNear(sample(.011,-.1).force.z, 0., "approach above surface");
    requireNear(sample(.010,-.1).force.z, 0., "no damping before penetration");
    requireNear(sample(.009,0.).force.z, 1., "one millimetre intrusion");
    requireNear(sample(.009,-.1).force.z, 2., "bed approach");
    requireNear(sample(.009,.2).force.z, 0., "separation cannot attract");
    // Plane z=.75x. The centre is vertically 11.25 mm above the bed,
    // yet only 9 mm away in the normal direction.
    bed.seabed_normal = {-.6, 0., .8};
    const auto slope = sample(.01125, 0.);
    requireNear(slope.penetration, .001, "tangent plane distance");
    requireNearVec(slope.normal_force, {-.6,0.,.8}, "slope reaction");
    requireNear(sample(.01125,-.1).force.norm(), 1.8, "slope normal damping");
    cfg.contact_geometry = ContactGeometry::Centerline;
    requireNear(sample(.01125,0.).force.norm(), 0., "legacy ignores diameter");
    requireNear(sample(-.001,0.).force.norm(), 1., "legacy vertical depth");
    cfg.contact_geometry = ContactGeometry::Surface;
    state.edge_diameter[1] = .04;
    for (std::size_t i = 0; i < state.nodeCount(); ++i) {
        state.position[i].z = .015;
        requireNear(seabedContactGap(cfg,state,i,0.), (i==1 || i==2) ? -.005 : .005,
                    "larger diameter at either material interface");
    }
    state.edge_diameter[0] = std::numeric_limits<double>::quiet_NaN();
    bool rejected = false;
    try { seabedContactGap(cfg,state,1,0.); }
    catch (const std::invalid_argument&) { rejected = true; }
    require(rejected, "invalid diameter hidden by a valid neighbour");
}

void normalContactPerReferenceLength() {
    SolverCase cfg = baseContactCase();
    cfg.seabed_z = 0.;
    cfg.contact_normal_basis = ContactNormalBasis::PerReferenceLength;
    cfg.contact_stiffness = 10000.;
    cfg.contact_damping = 20.;
    cfg.seabed_friction_enabled = true;
    cfg.seabed_friction_coefficient = .5;
    ConstantEnvironmentField environment({}, true, 0.);
    SeabedContactForce model;
    for (const auto& edges : std::vector<std::vector<double>>{
            {.5, .5}, std::vector<double>(10, .1), {.2, .3, .5}}) {
        cfg.line_length = 1.;
        cfg.initial_geometry = InitialGeometryKind::Polyline;
        cfg.initial_unstrained = false;
        cfg.initial_rest_lengths = edges;
        cfg.tow_point_position = {0.,0.,-.001};
        cfg.initial_positions = {cfg.tow_point_position};
        // Stretch the geometry by 2%: tributary length must still sum to one metre.
        for (double length : edges)
            cfg.initial_positions.push_back(cfg.initial_positions.back() + Vec3{1.02*length,0.,0.});
        auto s = makeFixedLengthInitialState(cfg);
        auto legacy = cfg;
        legacy.contact_normal_basis = ContactNormalBasis::PerNode;
        legacy.contact_stiffness = 1000.;
        legacy.contact_damping = 0.;
        for (double vz : {0., -.1, 1.}) {
            for (std::size_t i = 0; i < s.nodeCount(); ++i) {
                s.velocity[i] = {.5, 0., vz};
                s.contact_mode[i] = 1;
                s.contact_stick_anchor[i] = {3., 2., 1.};
            }
            ForceBuffer forces;
            forces.resize(s.nodeCount());
            model.addForces(cfg, s, environment, forces);
            updateSeabedContactDiagnostics(cfg, s, environment);
            double support = 0., moment = 0., legacySupport = 0.;
            const double expected = vz == 0. ? 10. : (vz < 0. ? 12. : 0.);
            for (std::size_t i = 0; i < s.nodeCount(); ++i) {
                const auto trial = computeSeabedContactNode(cfg, s, i, environment.sample(s.position[i], 0.));
                const double weight = .5*((i ? edges[i-1] : 0.) + (i < edges.size() ? edges[i] : 0.));
                const double fn = expected * weight;
                requireNearVec(forces.values[i], {0.,0.,fn}, "normal assembly only");
                requireNearVec(s.contact_force[i], forces.values[i], "normal diagnostics");
                requireNear(trial.friction_force.x, -.5 * fn, "distributed Coulomb limit");
                require(s.contact_mode[i] == 1, "diagnostics changed contact mode");
                requireNearVec(s.contact_stick_anchor[i], {3.,2.,1.}, "diagnostics changed anchor");
                support += forces.values[i].z;
                moment += s.position[i].x * forces.values[i].z;
                legacySupport += computeSeabedContactNode(legacy, s, i, environment.sample(s.position[i], 0.)).normal_force.z;
            }
            requireNear(support, expected, "one metre total bed support");
            requireNear(moment, .51*expected, "support resultant acts at midpoint");
            requireNear(legacySupport, static_cast<double>(s.nodeCount()), "per-node support");
        }
    }
    auto s = oneNodeState(-.001, 0.);
    const auto sample = environment.sample(s.position[0], 0.);
    s.representative_length[0] = .2;
    requireNear(computeSeabedContactNode(cfg, s, 0, sample).normal_force.z, 2., "before mesh change");
    s.representative_length[0] = .1;
    requireNear(computeSeabedContactNode(cfg, s, 0, sample).normal_force.z, 1., "after mesh change");
    s.representative_length[0] = 0.;
    bool refused = false;
    try { computeSeabedContactNode(cfg, s, 0, sample); }
    catch (const std::invalid_argument&) { refused = true; }
    require(refused, "missing weight must not default to one metre");
}

void contactFrictionOpposesTangentialVelocity() {
    SolverCase cfg = baseContactCase();
    cfg.seabed_z = 0.0;
    cfg.contact_stiffness = 100.0;
    cfg.contact_damping = 0.0;
    cfg.seabed_friction_enabled = true;
    cfg.seabed_friction_coefficient = 0.5;
    cfg.seabed_friction_regularization_velocity = 0.01;

    SimulationState state = oneNodeState(-0.2, 0.0);
    state.velocity[0] = {0.3, 0.0, 0.0};
    EnvironmentSample sample;
    sample.has_seabed = true;
    sample.seabed_height = cfg.seabed_z;
    sample.seabed_normal = {0.0, 0.0, 1.0};

    const SeabedContactNode contact = computeSeabedContactNode(cfg, state, 0, sample);
    requireNear(contact.penetration, 0.2, "friction contact penetration");
    requireNearVec(contact.normal_force, {0.0, 0.0, 20.0}, "friction contact normal force");
    requireNearVec(contact.friction_force, {-10.0, 0.0, 0.0}, "friction force opposes slip");
    requireNearVec(contact.force, {-10.0, 0.0, 20.0}, "friction total contact force");
    requireNear(contact.tangent_speed, 0.3, "friction tangent speed");
    require(contact.slipping, "moving contact should be in slip state");

    ForceBuffer forces;
    forces.resize(state.nodeCount());
    ConstantEnvironmentField environment({}, true, cfg.seabed_z);
    SeabedContactForce model;
    model.addForces(cfg, state, environment, forces);
    requireNearVec(forces.values[0], {0.0, 0.0, 20.0}, "seabed contact model assembles normal force only");

    ForceAssembler assembler;
    assembler.addModel(std::make_unique<SeabedContactForce>());
    ForceBuffer assembled;
    assembled.resize(state.nodeCount());
    assembler.addForces(cfg, state, environment, assembled);
    requireNearVec(assembled.values[0], {0.0, 0.0, 20.0}, "force assembler keeps seabed friction out of external force stage");

    updateSeabedContactDiagnostics(cfg, state, environment);
    const SeabedContactSummary summary = computeSeabedContactSummary(state);
    require(summary.contact_node_count == 1, "friction contact node count");
    requireNear(summary.max_contact_normal_force, 20.0, "friction summary normal force");
    requireNear(summary.max_contact_friction_force, 0.0, "plain diagnostic refresh does not synthesize friction");
    requireNear(summary.max_contact_tangent_speed, 0.3, "friction summary tangent speed");
    require(summary.contact_slip_node_count == 0, "plain diagnostic refresh does not synthesize slip state");
}

void contactStickConstraintLocksTangentialAnchor() {
    SolverCase cfg = baseContactCase();
    cfg.seabed_z = 0.0;
    cfg.dt = 0.1;
    cfg.contact_stiffness = 100.0;
    cfg.contact_damping = 0.0;
    cfg.seabed_friction_enabled = true;
    cfg.seabed_static_friction_coefficient = 10.0;
    cfg.seabed_dynamic_friction_coefficient = 0.3;
    cfg.seabed_friction_regularization_velocity = 0.01;

    SimulationState state = oneNodeState(-0.2, 0.0);
    state.position[0].x = 0.01;
    state.velocity[0] = {0.1, 0.0, 0.0};
    state.mass_inertia[0] = 1.0;
    state.inverse_mass[0] = 1.0;
    state.contact_mode[0] = 1;
    state.contact_stick_anchor[0] = {0.0, 0.0, -0.2};

    ConstantEnvironmentField environment({}, true, cfg.seabed_z);
    solveSeabedContactConstraints(cfg, state, environment, cfg.dt);

    requireNear(state.position[0].x, 0.0, "stick constraint should restore anchor x");
    requireNear(state.velocity[0].x, 0.0, "stick constraint should remove tangential velocity");
    requireNearVec(state.contact_friction_force[0], {-1.0, 0.0, 0.0}, "stick constraint equivalent friction");
    require(state.contact_sticking[0] != 0, "stick constraint should report sticking");
    require(state.contact_slipping[0] == 0, "stick constraint should not report slipping");
}

void contactStaticFrictionBalancesTangentialDrive() {
    SolverCase cfg = baseContactCase();
    cfg.seabed_z = 0.0;
    cfg.contact_stiffness = 100.0;
    cfg.contact_damping = 0.0;
    cfg.seabed_friction_enabled = true;
    cfg.seabed_static_friction_coefficient = 0.5;
    cfg.seabed_dynamic_friction_coefficient = 0.3;
    cfg.seabed_friction_regularization_velocity = 0.01;

    SimulationState state = oneNodeState(-0.2, 0.0);
    state.velocity[0] = {};
    EnvironmentSample sample;
    sample.has_seabed = true;
    sample.seabed_height = cfg.seabed_z;
    sample.seabed_normal = {0.0, 0.0, 1.0};

    const SeabedContactNode contact =
        computeSeabedContactNode(cfg, state, 0, sample, {4.0, 0.0, 20.0});
    requireNearVec(contact.normal_force, {0.0, 0.0, 20.0}, "static friction normal force");
    requireNearVec(contact.tangent_drive_force, {4.0, 0.0, 0.0}, "static friction drive force");
    requireNearVec(contact.friction_force, {-4.0, 0.0, 0.0}, "static friction balances drive");
    require(contact.sticking, "static friction should stick below limit");
    require(!contact.slipping, "static friction should not slip below limit");
    requireNear(contact.friction_utilization, 0.4, "static friction utilization");

    const SeabedContactNode slip =
        computeSeabedContactNode(cfg, state, 0, sample, {12.0, 0.0, 20.0});
    requireNearVec(slip.friction_force, {-6.0, 0.0, 0.0}, "dynamic friction caps excess drive");
    require(!slip.sticking, "excess drive should not stick");
    require(slip.slipping, "excess drive should slip");
    requireNear(slip.friction_utilization, 1.0, "dynamic friction utilization");
}

void noPenetrationHasZeroImpact() {
    SolverCase cfg = baseContactCase();
    cfg.seabed_z = 0.0;
    SimulationState state = oneNodeState(0.1, -1.0);

    ForceBuffer forces;
    forces.resize(state.nodeCount());
    ConstantEnvironmentField environment({}, true, cfg.seabed_z);
    SeabedContactForce model;
    model.addForces(cfg, state, environment, forces);
    requireNearVec(forces.values[0], {}, "no-penetration contact force");

    updateSeabedContactDiagnostics(cfg, state, environment);
    const SeabedContactSummary summary = computeSeabedContactSummary(state);
    require(summary.contact_node_count == 0, "no-penetration contact node count");
    requireNear(summary.max_penetration, 0.0, "no-penetration max penetration");
    requireNear(summary.max_contact_force, 0.0, "no-penetration max force");
    requireNear(summary.max_contact_friction_force, 0.0, "no-penetration max friction");
}

DynamicsSolver makeContactSolver(
    const SolverCase& cfg,
    std::unique_ptr<InternalModel> model,
    std::unique_ptr<TimeIntegrator> integrator) {
    ForceAssembler assembler;
    assembler.addModel(std::make_unique<WetWeightForce>());
    assembler.addModel(std::make_unique<MorisonDragForce>());
    assembler.addModel(std::make_unique<LinearDampingForce>());
    assembler.addModel(std::make_unique<SeabedContactForce>());

    return DynamicsSolver(
        cfg,
        makeFixedLengthInitialState(cfg),
        std::make_unique<FixedLengthTopology>(),
        std::make_unique<UniformPropertyField>(),
        std::make_unique<ConstantEnvironmentField>(cfg.current_velocity, cfg.seabed_enabled, cfg.seabed_z),
        std::make_unique<FixedTowPointBoundary>(cfg.tow_point_position),
        std::move(model),
        std::move(integrator),
        std::move(assembler));
}

DynamicsSolver makeGridContactSolver(const SolverCase& cfg, std::shared_ptr<const SeabedHeightField> seabed) {
    ForceAssembler assembler;
    assembler.addModel(std::make_unique<WetWeightForce>());
    assembler.addModel(std::make_unique<MorisonDragForce>());
    assembler.addModel(std::make_unique<LinearDampingForce>());
    assembler.addModel(std::make_unique<SeabedContactForce>());

    return DynamicsSolver(
        cfg,
        makeFixedLengthInitialState(cfg),
        std::make_unique<FixedLengthTopology>(),
        std::make_unique<UniformPropertyField>(),
        std::make_unique<ConstantEnvironmentField>(cfg.current_velocity, std::move(seabed)),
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

std::shared_ptr<const RegularGridSeabedField> makeTrenchSeabedField() {
    const double x0 = -2.0;
    const double y0 = -6.0;
    const double dx = 0.1;
    const double dy = 0.1;
    const int nx = 141;
    const int ny = 121;
    const double base_z = -4.8;
    const double depth = 3.0;
    const double center_x = 3.0;
    const double width = 1.0;
    const double pi = std::acos(-1.0);

    std::vector<double> z_values;
    z_values.reserve(static_cast<std::size_t>(nx * ny));
    for (int iy = 0; iy < ny; ++iy) {
        (void)iy;
        for (int ix = 0; ix < nx; ++ix) {
            const double x = x0 + static_cast<double>(ix) * dx;
            const double r = std::abs(x - center_x) / (0.5 * width);
            double trench_shape = 0.0;
            if (r < 1.0) {
                trench_shape = 0.5 * (1.0 + std::cos(pi * r));
            }
            z_values.push_back(base_z - depth * trench_shape);
        }
    }

    return std::make_shared<RegularGridSeabedField>(x0, y0, dx, dy, nx, ny, std::move(z_values));
}

std::shared_ptr<const RegularGridSeabedField> makeSlopeSeabedField() {
    std::vector<double> z_values;
    z_values.reserve(25);
    for (int iy = 0; iy < 5; ++iy) {
        (void)iy;
        for (int ix = 0; ix < 5; ++ix) {
            const double x = -2.0 + static_cast<double>(ix);
            z_values.push_back(-4.5 + 0.1 * x);
        }
    }
    return std::make_shared<RegularGridSeabedField>(-2.0, -2.0, 1.0, 1.0, 5, 5, std::move(z_values));
}

std::shared_ptr<const RegularGridSeabedField> makeSineMoundSeabedField() {
    const double x0 = -2.0;
    const double y0 = -6.0;
    const double dx = 0.3;
    const double dy = 0.3;
    const int nx = 48;
    const int ny = 41;
    const double base_z = -4.8;
    const double amplitude = 0.55;
    const double center_x = 0.75;
    const double center_y = -0.45;
    const double half_width_x = 1.85;
    const double half_width_y = 1.45;
    const double pi = std::acos(-1.0);

    std::vector<double> z_values;
    z_values.reserve(static_cast<std::size_t>(nx * ny));
    for (int iy = 0; iy < ny; ++iy) {
        const double y = y0 + static_cast<double>(iy) * dy;
        for (int ix = 0; ix < nx; ++ix) {
            const double x = x0 + static_cast<double>(ix) * dx;
            double mx = 0.0;
            double my = 0.0;
            if (std::abs(x - center_x) <= half_width_x) {
                mx = std::sin(pi * ((x - (center_x - half_width_x)) / (2.0 * half_width_x)));
            }
            if (std::abs(y - center_y) <= half_width_y) {
                my = std::sin(pi * ((y - (center_y - half_width_y)) / (2.0 * half_width_y)));
            }
            z_values.push_back(base_z + amplitude * mx * mx * my * my);
        }
    }

    return std::make_shared<RegularGridSeabedField>(x0, y0, dx, dy, nx, ny, std::move(z_values));
}

SolverCase trenchRegressionCase(double bending_stiffness) {
    SolverCase cfg;
    cfg.line_length = 10.0;
    cfg.ds = 0.25;
    cfg.dt = 0.001;
    cfg.t_end = 300.0;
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
    cfg.line.EI = bending_stiffness;
    cfg.line.Cd_n = 1.2;
    cfg.line.Cd_t = 0.05;
    cfg.line.damping_per_length = 8.0;
    cfg.seabed_enabled = true;
    cfg.contact_stiffness = 5000.0;
    cfg.contact_damping = 200.0;
    return cfg;
}

SolverCase slopeRegressionCase() {
    SolverCase cfg;
    cfg.line_length = 5.0;
    cfg.ds = 0.25;
    cfg.dt = 0.0005;
    cfg.t_end = 2.0;
    cfg.max_steps = static_cast<int>(std::ceil(cfg.t_end / cfg.dt));
    cfg.initial_geometry = InitialGeometryKind::VerticalDown;
    cfg.initial_tip_offset = {0.02, 0.0, 0.0};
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
    cfg.seabed_enabled = true;
    cfg.contact_stiffness = 5000.0;
    cfg.contact_damping = 200.0;
    return cfg;
}

SolverCase sineMoundRegressionCase() {
    SolverCase cfg;
    cfg.line_length = 10.0;
    cfg.ds = 0.25;
    cfg.dt = 0.001;
    cfg.t_end = 70.0;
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
    cfg.seabed_enabled = true;
    cfg.contact_stiffness = 5000.0;
    cfg.contact_damping = 200.0;
    return cfg;
}

void enableRegressionFriction(SolverCase& cfg) {
    cfg.seabed_friction_enabled = true;
    cfg.seabed_friction_coefficient = 0.3;
    cfg.seabed_friction_regularization_velocity = 0.01;
}

void setRegressionFriction(SolverCase& cfg, double coefficient) {
    cfg.seabed_friction_enabled = coefficient > 0.0;
    cfg.seabed_friction_coefficient = coefficient;
    cfg.seabed_static_friction_coefficient = 0.0;
    cfg.seabed_dynamic_friction_coefficient = 0.0;
    cfg.seabed_friction_regularization_velocity = 0.01;
}

double minEdgeLength(const SimulationState& state) {
    if (state.edge_length.empty()) {
        return 0.0;
    }
    return *std::min_element(state.edge_length.begin(), state.edge_length.end());
}

double minZ(const SimulationState& state) {
    double value = std::numeric_limits<double>::infinity();
    for (const Vec3& position : state.position) {
        value = std::min(value, position.z);
    }
    return value;
}

double maxZ(const SimulationState& state) {
    double value = -std::numeric_limits<double>::infinity();
    for (const Vec3& position : state.position) {
        value = std::max(value, position.z);
    }
    return value;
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

double xSpan(const SimulationState& state) {
    double min_x = std::numeric_limits<double>::infinity();
    double max_x = -std::numeric_limits<double>::infinity();
    for (const Vec3& position : state.position) {
        min_x = std::min(min_x, position.x);
        max_x = std::max(max_x, position.x);
    }
    return max_x - min_x;
}

double maxSpeed(const SimulationState& state) {
    double value = 0.0;
    for (const Vec3& velocity : state.velocity) {
        value = std::max(value, velocity.norm());
    }
    return value;
}

double maxVecNorm(const std::vector<Vec3>& values) {
    double value = 0.0;
    for (const Vec3& item : values) {
        value = std::max(value, item.norm());
    }
    return value;
}

double maxAbsStrain(const SimulationState& state) {
    double value = 0.0;
    for (double strain : state.strain) {
        value = std::max(value, std::abs(strain));
    }
    return value;
}

void regularGridSeabedInterpolatesHeightAndNormal() {
    RegularGridSeabedField field(
        0.0,
        0.0,
        1.0,
        1.0,
        3,
        3,
        {
            -4.5, -4.4, -4.3,
            -4.5, -4.4, -4.3,
            -4.5, -4.4, -4.3,
        });

    const SeabedSurfaceSample sample = field.sample(0.5, 0.5);
    require(sample.valid, "regular grid sample should be valid");
    requireNear(sample.height, -4.45, "regular grid bilinear height", 1e-12);
    const Vec3 expected_normal = normalized({-0.1, 0.0, 1.0});
    requireNearVec(sample.normal, expected_normal, "regular grid normal", 1e-12);
}

void regularGridLoaderAcceptsUtf8BomAndComments() {
    const std::filesystem::path path =
        std::filesystem::temp_directory_path() / "dynamics_solver_seabed_grid_bom_test.txt";
    {
        std::ofstream out(path, std::ios::binary);
        out << "\xef\xbb\xbf# x0 y0 dx dy nx ny\n";
        out << "0 0 1 1 2 2\n";
        out << "-4.0, -3.9\n";
        out << "-4.0, -3.9\n";
    }

    const auto field = loadRegularGridSeabedField(path);
    const SeabedSurfaceSample sample = field->sample(0.5, 0.5);
    requireNear(sample.height, -3.95, "regular grid loader should tolerate UTF-8 BOM and comments", 1e-12);
    std::filesystem::remove(path);
}

void slopeContactUsesSeabedNormal() {
    SolverCase cfg = baseContactCase();
    cfg.seabed_z = 0.0;
    cfg.contact_stiffness = 100.0;
    cfg.contact_damping = 0.0;

    SimulationState state = oneNodeState(-0.2, 0.0);
    EnvironmentSample sample;
    sample.has_seabed = true;
    sample.seabed_height = 0.0;
    sample.seabed_normal = normalized({-0.1, 0.0, 1.0});

    const SeabedContactNode contact = computeSeabedContactNode(cfg, state, 0, sample);
    requireNear(contact.penetration, 0.2, "slope contact penetration");
    requireNearVec(contact.force, sample.seabed_normal * 20.0, "slope contact force follows normal");
}

void gridSeabedRunsThroughSolverDiagnostics() {
    SolverCase cfg = baseContactCase();
    cfg.element_model = ElementModelKind::DerAxialBending;
    cfg.integrator = IntegratorKind::ImexAxial;
    cfg.initial_geometry = InitialGeometryKind::VerticalDown;
    cfg.contact_stiffness = 100.0;
    cfg.contact_damping = 0.0;

    std::vector<double> z_values;
    for (int iy = 0; iy < 5; ++iy) {
        (void)iy;
        for (int ix = 0; ix < 5; ++ix) {
            const double x = -2.0 + static_cast<double>(ix);
            z_values.push_back(-1.5 + 0.1 * x);
        }
    }
    auto seabed = std::make_shared<RegularGridSeabedField>(
        -2.0, -2.0, 1.0, 1.0, 5, 5, std::move(z_values));

    ForceAssembler assembler;
    assembler.addModel(std::make_unique<SeabedContactForce>());

    DynamicsSolver solver(
        cfg,
        makeFixedLengthInitialState(cfg),
        std::make_unique<FixedLengthTopology>(),
        std::make_unique<UniformPropertyField>(),
        std::make_unique<ConstantEnvironmentField>(cfg.current_velocity, seabed),
        std::make_unique<FixedTowPointBoundary>(cfg.tow_point_position),
        std::make_unique<DerAxialBendingModel>(),
        std::make_unique<ImexAxialIntegrator>(),
        std::move(assembler));

    const SeabedContactSummary contact = computeSeabedContactSummary(solver.state());
    require(contact.max_contact_force > 0.0, "grid seabed solver diagnostics reports contact");
    require(solver.state().contact_force.back().x < 0.0,
            "grid seabed contact force should include slope-normal x component");
}

void slopeSeabedVerticalShapeRegression() {
    const SolverCase cfg = slopeRegressionCase();
    DynamicsSolver solver = makeGridContactSolver(cfg, makeSlopeSeabedField());
    const StepResult result = solver.run();
    const SimulationState& state = solver.state();
    const SeabedContactSummary contact = computeSeabedContactSummary(state);

    require(result.status == SolverStatus::Ok, "slope seabed vertical case should run");
    requireNear(totalGeometricLength(state), 5.0, "slope seabed total length", 2e-3);
    require(minEdgeLength(state) > 0.245, "slope seabed should not collapse an edge");
    require(maxAbsStrain(state) < 1e-3, "slope seabed strain should remain small");
    require(contact.contact_node_count == 2, "slope seabed contact node count regression");
    requireNear(contact.max_penetration, 0.00014635, "slope seabed max penetration", 5e-6);
    requireNear(contact.max_contact_force, 0.73580, "slope seabed max contact force", 5e-3);

    struct ShapeSample {
        std::size_t node = 0;
        double x = 0.0;
        double z = 0.0;
    };
    const ShapeSample expected_shape[] = {
        {0, 0.000000, 0.000000},
        {1, 0.000673, -0.250007},
        {2, 0.001831, -0.500012},
        {3, 0.003136, -0.750015},
        {4, 0.003839, -1.000020},
        {5, 0.004604, -1.250020},
        {6, 0.006693, -1.500020},
        {7, 0.009740, -1.750010},
        {8, 0.010274, -2.000010},
        {9, 0.003214, -2.249910},
        {10, -0.012690, -2.499410},
        {11, -0.024937, -2.749110},
        {12, -0.007180, -2.998480},
        {13, 0.057886, -3.239860},
        {14, 0.130957, -3.478950},
        {15, 0.121066, -3.728750},
        {16, -0.017091, -3.937110},
        {17, -0.187860, -4.119690},
        {18, -0.194738, -4.369600},
        {19, 0.019656, -4.498180},
        {20, 0.268415, -4.473300},
    };
    for (const ShapeSample& expected : expected_shape) {
        require(expected.node < state.nodeCount(), "slope seabed shape sample node exists");
        requireNear(state.position[expected.node].x, expected.x, "slope seabed final shape x", 1e-3);
        requireNear(state.position[expected.node].z, expected.z, "slope seabed final shape z", 1e-3);
        requireNear(state.position[expected.node].y, 0.0, "slope seabed final shape y", 1e-12);
    }
}

void slopeSeabedVerticalFrictionRegression() {
    SolverCase cfg = slopeRegressionCase();
    enableRegressionFriction(cfg);
    DynamicsSolver solver = makeGridContactSolver(cfg, makeSlopeSeabedField());
    const StepResult result = solver.run();
    const SimulationState& state = solver.state();
    const SeabedContactSummary contact = computeSeabedContactSummary(state);

    require(result.status == SolverStatus::Ok, "slope seabed friction case should run");
    requireNear(totalGeometricLength(state), 5.0, "slope friction total length", 2e-3);
    require(minEdgeLength(state) > 0.245, "slope friction should not collapse an edge");
    require(maxAbsStrain(state) < 1e-3, "slope friction strain should remain small");
    require(contact.contact_node_count > 0, "slope friction should retain contact");
    require(contact.max_penetration < 1e-3, "slope friction penetration should remain small");
    require(contact.max_contact_force > 0.0, "slope friction total contact force");
    require(contact.max_contact_friction_force > 0.0, "slope friction force should be nonzero");
    require(contact.contact_stick_node_count + contact.contact_slip_node_count > 0, "slope friction should report contact friction mode");
    requireNear(state.position.back().x, -0.0296648, "slope friction free end x", 5e-4);
    requireNear(state.position.back().z, -4.5034, "slope friction free end z", 5e-4);
    require(contact.contact_node_count == 1, "slope friction contact node count regression");
    requireNear(contact.max_penetration, 0.000429765, "slope friction max penetration", 5e-6);
    requireNear(contact.max_contact_force, 2.17125, "slope friction max contact force", 5e-3);
    requireNear(contact.max_contact_friction_force, 0.337568, "slope friction max friction force", 5e-3);
    requireNear(contact.max_contact_tangent_speed, 0.0, "slope friction max tangent speed", 5e-5);
}

SolverCase seabedRegressionCase(InitialGeometryKind initial, double current_x, double t_end) {
    SolverCase cfg;
    cfg.line_length = 5.0;
    cfg.ds = 0.25;
    cfg.dt = 0.001;
    cfg.t_end = t_end;
    cfg.max_steps = static_cast<int>(std::ceil(t_end / cfg.dt));
    cfg.initial_geometry = initial;
    cfg.initial_tip_offset = initial == InitialGeometryKind::VerticalDown ? Vec3{0.02, 0.0, 0.0} : Vec3{};
    cfg.current_velocity = {current_x, 0.0, 0.0};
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
    cfg.seabed_enabled = true;
    cfg.seabed_z = -4.5;
    cfg.contact_stiffness = 5000.0;
    cfg.contact_damping = 200.0;
    return cfg;
}

struct SeabedRegressionExpectation {
    const char* name = "";
    InitialGeometryKind initial = InitialGeometryKind::VerticalDown;
    double current_x = 0.0;
    double t_end = 0.0;
    double total_length = 0.0;
    double min_z = 0.0;
    double x_span = 0.0;
    double tip_x = 0.0;
    double tip_z = 0.0;
    double max_speed = 0.0;
    int contact_nodes = 0;
};

void checkSeabedRegressionCase(const SeabedRegressionExpectation& expected) {
    const SolverCase cfg = seabedRegressionCase(expected.initial, expected.current_x, expected.t_end);
    DynamicsSolver solver = makeContactSolver(
        cfg,
        std::make_unique<DerAxialBendingModel>(),
        std::make_unique<ImexAxialIntegrator>());
    const StepResult result = solver.run();
    const SimulationState& state = solver.state();
    const SeabedContactSummary contact = computeSeabedContactSummary(state);

    require(result.status == SolverStatus::Ok, std::string(expected.name) + " should run");
    requireNear(totalGeometricLength(state), expected.total_length,
                std::string(expected.name) + " final total length", 5e-4);
    requireNear(minZ(state), expected.min_z, std::string(expected.name) + " final min z", 5e-3);
    requireNear(xSpan(state), expected.x_span, std::string(expected.name) + " final x span", 5e-3);
    requireNear(state.position.back().x, expected.tip_x,
                std::string(expected.name) + " final tip x", 5e-3);
    requireNear(state.position.back().z, expected.tip_z,
                std::string(expected.name) + " final tip z", 5e-3);
    requireNear(maxSpeed(state), expected.max_speed,
                std::string(expected.name) + " final max speed", 2e-3);

    require(minEdgeLength(state) > 0.245, std::string(expected.name) + " should not collapse an edge");
    require(maxAbsStrain(state) < 1e-3, std::string(expected.name) + " strain should remain small");
    require(contact.max_penetration < 1e-3, std::string(expected.name) + " penetration should remain small");
    require(contact.contact_node_count == expected.contact_nodes,
            std::string(expected.name) + " contact node count");
}

void contactRunsWithImplementedRoutes() {
    {
        SolverCase cfg = baseContactCase();
        cfg.element_model = ElementModelKind::CenterlineLumped;
        cfg.integrator = IntegratorKind::SemiImplicitEuler;
        DynamicsSolver solver = makeContactSolver(
            cfg,
            std::make_unique<CenterlineLumpedModel>(),
            std::make_unique<SemiImplicitEulerIntegrator>());
        const StepResult result = solver.run();
        require(result.status == SolverStatus::Ok, "centerline contact case runs");
        require(computeSeabedContactSummary(solver.state()).max_contact_force > 0.0,
                "centerline contact case reports contact force");
    }
    {
        SolverCase cfg = baseContactCase();
        cfg.element_model = ElementModelKind::DerAxial;
        cfg.integrator = IntegratorKind::ImexAxial;
        DynamicsSolver solver = makeContactSolver(
            cfg,
            std::make_unique<DerAxialModel>(),
            std::make_unique<ImexAxialIntegrator>());
        const StepResult result = solver.run();
        require(result.status == SolverStatus::Ok, "der axial contact case runs");
        require(computeSeabedContactSummary(solver.state()).max_contact_force > 0.0,
                "der axial contact case reports contact force");
    }
    {
        SolverCase cfg = baseContactCase();
        cfg.element_model = ElementModelKind::DerAxialBending;
        cfg.integrator = IntegratorKind::ImexAxial;
        DynamicsSolver solver = makeContactSolver(
            cfg,
            std::make_unique<DerAxialBendingModel>(),
            std::make_unique<ImexAxialIntegrator>());
        const StepResult result = solver.run();
        require(result.status == SolverStatus::Ok, "der axial bending contact case runs");
        require(computeSeabedContactSummary(solver.state()).max_contact_force > 0.0,
                "der axial bending contact case reports contact force");
    }
}

void flatSeabedLaydownPreservesLength() {
    SolverCase cfg;
    cfg.line_length = 5.0;
    cfg.ds = 0.25;
    cfg.dt = 0.0005;
    cfg.t_end = 2.0;
    cfg.max_steps = 4000;
    cfg.initial_geometry = InitialGeometryKind::VerticalDown;
    cfg.initial_tip_offset = {0.02, 0.0, 0.0};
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
    cfg.line.damping_per_length = 5.0;
    cfg.seabed_enabled = true;
    cfg.seabed_z = -4.5;
    cfg.contact_stiffness = 5000.0;
    cfg.contact_damping = 200.0;

    DynamicsSolver solver = makeContactSolver(
        cfg,
        std::make_unique<DerAxialBendingModel>(),
        std::make_unique<ImexAxialIntegrator>());
    const StepResult result = solver.run();
    const SimulationState& state = solver.state();
    const SeabedContactSummary contact = computeSeabedContactSummary(state);

    require(result.status == SolverStatus::Ok, "flat seabed laydown case runs");
    require(totalGeometricLength(state) > 4.99, "flat seabed laydown should preserve total geometric length");
    require(minEdgeLength(state) > 0.245, "flat seabed laydown should not collapse an edge");
    require(minZ(state) > cfg.seabed_z - 1e-3, "flat seabed laydown should not visibly penetrate seabed");
    require(minZ(state) < cfg.seabed_z + 0.01, "flat seabed laydown should settle close to seabed");
    require(contact.max_penetration < 1e-3, "flat seabed laydown penetration should remain small");

    const Vec3 last_edge = state.position.back() - state.position[state.nodeCount() - 2];
    require(std::abs(last_edge.x) > 0.2, "flat seabed laydown should develop a slanted or laid bottom edge");
    require(std::abs(last_edge.z) < 0.02, "flat seabed laydown bottom edge should be close to the seabed");
}

void flatSeabedFourCaseNumericRegression() {
    const SeabedRegressionExpectation cases[] = {
        {
            "vertical still",
            InitialGeometryKind::VerticalDown,
            0.0,
            5.0,
            5.000096,
            -4.50008,
            0.715897,
            0.601413,
            -4.50008,
            0.0195726,
            2,
        },
        {
            "horizontal still",
            InitialGeometryKind::HorizontalX,
            0.0,
            100.0,
            5.000103,
            -4.50008,
            1.16654,
            1.16654,
            -4.50008,
            0.0119925,
            1,
        },
        {
            "vertical current",
            InitialGeometryKind::VerticalDown,
            0.5,
            40.0,
            5.000154,
            -1.78601,
            4.67020,
            4.67020,
            -1.78601,
            0.00667496,
            0,
        },
        {
            "horizontal current",
            InitialGeometryKind::HorizontalX,
            0.5,
            40.0,
            5.000153,
            -1.73486,
            4.68953,
            4.68953,
            -1.73486,
            0.00179492,
            0,
        },
    };

    for (const SeabedRegressionExpectation& item : cases) {
        checkSeabedRegressionCase(item);
    }
}

void trenchSeabedHorizontalEiZeroRegression() {
    const SolverCase cfg = trenchRegressionCase(0.0);
    DynamicsSolver solver = makeGridContactSolver(cfg, makeTrenchSeabedField());
    const StepResult result = solver.run();
    const SimulationState& state = solver.state();
    const SeabedContactSummary contact = computeSeabedContactSummary(state);

    const std::size_t min_node = minZNodeIndex(state);
    const Vec3& min_position = state.position[min_node];
    const Vec3& tip = state.position.back();

    require(result.status == SolverStatus::Ok, "trench EI=0 case should run");
    requireNear(totalGeometricLength(state), 10.0, "trench EI=0 total length", 2e-3);
    require(minEdgeLength(state) > 0.245, "trench EI=0 should not collapse an edge");
    require(maxAbsStrain(state) < 1e-3, "trench EI=0 strain should remain small");
    require(maxSpeed(state) < 1e-8, "trench EI=0 should reach steady state by 300s");
    require(maxVecNorm(state.bending_force) < 1e-12, "trench EI=0 should have zero bending force");

    require(min_node == 33, "trench EI=0 minimum node index regression");
    requireNear(min_position.x, 2.89833, "trench EI=0 minimum node x", 5e-4);
    requireNear(min_position.z, -7.50150, "trench EI=0 minimum node z", 5e-4);
    requireNear(tip.x, 3.29401, "trench EI=0 free end x", 5e-4);
    requireNear(tip.z, -5.89205, "trench EI=0 free end z", 5e-4);
    require(contact.contact_node_count == 18, "trench EI=0 contact node count regression");
    requireNear(contact.max_penetration, 0.000515455, "trench EI=0 max penetration", 5e-6);
    requireNear(contact.max_contact_force, 2.57727, "trench EI=0 max contact force", 5e-3);
}

void trenchSeabedHorizontalEiZeroFrictionRegression() {
    SolverCase cfg = trenchRegressionCase(0.0);
    enableRegressionFriction(cfg);
    DynamicsSolver solver = makeGridContactSolver(cfg, makeTrenchSeabedField());
    const StepResult result = solver.run();
    const SimulationState& state = solver.state();
    const SeabedContactSummary contact = computeSeabedContactSummary(state);

    const std::size_t min_node = minZNodeIndex(state);
    const Vec3& min_position = state.position[min_node];
    const Vec3& tip = state.position.back();

    require(result.status == SolverStatus::Ok, "trench EI=0 friction case should run");
    requireNear(totalGeometricLength(state), 10.0, "trench friction total length", 2e-3);
    require(minEdgeLength(state) > 0.245, "trench friction should not collapse an edge");
    require(maxAbsStrain(state) < 1e-3, "trench friction strain should remain small");
    require(maxVecNorm(state.bending_force) < 1e-12, "trench friction EI=0 should have zero bending force");
    require(contact.contact_node_count > 0, "trench friction should retain contact");
    require(contact.max_penetration < 1e-3, "trench friction penetration should remain small");
    require(contact.max_contact_force > 0.0, "trench friction total contact force");
    require(contact.max_contact_friction_force > 0.0, "trench friction force should be nonzero");
    require(contact.contact_stick_node_count + contact.contact_slip_node_count > 0, "trench friction should report contact friction mode");
    requireNear(static_cast<double>(min_node), 25.0, "trench friction minimum node index regression");
    requireNear(min_position.x, 3.04028, "trench friction minimum node x", 5e-4);
    requireNear(min_position.z, -4.95142, "trench friction minimum node z", 5e-4);
    requireNear(tip.x, 6.76439, "trench friction free end x", 5e-4);
    requireNear(tip.z, -4.80003, "trench friction free end z", 5e-4);
    requireNear(static_cast<double>(contact.contact_node_count), 15.0, "trench friction contact node count regression");
    requireNear(contact.max_penetration, 0.000149898, "trench friction max penetration", 5e-6);
    requireNear(contact.max_contact_force, 0.78249, "trench friction max contact force", 5e-3);
    requireNear(contact.max_contact_friction_force, 0.224847, "trench friction max friction force", 5e-3);
    requireNear(contact.max_contact_tangent_speed, 0.00090763, "trench friction max tangent speed", 5e-5);
    requireNear(static_cast<double>(contact.contact_stick_node_count), 0.0, "trench friction stick node count regression");
    requireNear(static_cast<double>(contact.contact_slip_node_count), 15.0, "trench friction slip node count regression");
}

void trenchSeabedHorizontalEiZeroHighFrictionStickRegression() {
    SolverCase cfg = trenchRegressionCase(0.0);
    cfg.t_end = 500.0;
    cfg.max_steps = static_cast<int>(std::ceil(cfg.t_end / cfg.dt));
    setRegressionFriction(cfg, 5.0);
    DynamicsSolver solver = makeGridContactSolver(cfg, makeTrenchSeabedField());
    const StepResult result = solver.run();
    const SimulationState& state = solver.state();
    const SeabedContactSummary contact = computeSeabedContactSummary(state);

    const std::size_t min_node = minZNodeIndex(state);
    const Vec3& min_position = state.position[min_node];
    const Vec3& tip = state.position.back();

    require(result.status == SolverStatus::Ok, "trench EI=0 high-friction case should run");
    requireNear(totalGeometricLength(state), 10.0, "trench high-friction total length", 2e-3);
    require(minEdgeLength(state) > 0.245, "trench high-friction should not collapse an edge");
    require(maxAbsStrain(state) < 1e-3, "trench high-friction strain should remain small");
    require(maxSpeed(state) < 1e-8, "trench high-friction should reach steady state by 500s");
    require(maxVecNorm(state.bending_force) < 1e-12, "trench high-friction EI=0 should have zero bending force");
    require(contact.contact_node_count > 0, "trench high-friction should retain contact");
    require(contact.max_penetration < 1e-3, "trench high-friction penetration should remain small");
    require(contact.max_contact_force > 0.0, "trench high-friction total contact force");
    require(contact.max_contact_friction_force > 0.0, "trench high-friction force should be nonzero");

    requireNear(static_cast<double>(min_node), 37.0, "trench high-friction minimum node index regression");
    requireNear(min_position.x, 7.26782, "trench high-friction minimum node x", 5e-4);
    requireNear(min_position.z, -4.80005, "trench high-friction minimum node z", 5e-4);
    requireNear(tip.x, 8.01783, "trench high-friction free end x", 5e-4);
    requireNear(tip.z, -4.80003, "trench high-friction free end z", 5e-4);
    requireNear(static_cast<double>(contact.contact_node_count), 8.0, "trench high-friction contact node count regression");
    requireNear(contact.max_penetration, 0.00005, "trench high-friction max penetration", 5e-6);
    requireNear(contact.max_contact_force, 1.1717, "trench high-friction max contact force", 5e-3);
    requireNear(contact.max_contact_friction_force, 1.14472, "trench high-friction max friction force", 5e-3);
    requireNear(contact.max_contact_tangent_speed, 0.0, "trench high-friction max tangent speed", 5e-8);
    require(contact.max_contact_friction_utilization < 1.0, "trench high-friction should stay below static friction limit");
    requireNear(static_cast<double>(contact.contact_stick_node_count), 8.0, "trench high-friction stick node count regression");
    requireNear(static_cast<double>(contact.contact_slip_node_count), 0.0, "trench high-friction slip node count regression");
}

void sineMoundSeabedHorizontalRegression() {
    const auto seabed = makeSineMoundSeabedField();
    const SeabedSurfaceSample center = seabed->sample(0.75, -0.45);
    const SeabedSurfaceSample edge = seabed->sample(-1.8, 0.0);
    require(center.height > -4.35, "sine mound should have an off-center raised crest");
    requireNear(edge.height, -4.8, "sine mound far field should stay at base seabed", 1e-12);

    const SolverCase cfg = sineMoundRegressionCase();
    DynamicsSolver solver = makeGridContactSolver(cfg, seabed);
    const StepResult result = solver.run();
    const SimulationState& state = solver.state();
    const SeabedContactSummary contact = computeSeabedContactSummary(state);

    const std::size_t min_node = minZNodeIndex(state);
    const Vec3& min_position = state.position[min_node];
    const Vec3& tip = state.position.back();

    require(result.status == SolverStatus::Ok, "sine mound horizontal case should run");
    requireNear(totalGeometricLength(state), 10.0, "sine mound total length", 2e-3);
    require(minEdgeLength(state) > 0.245, "sine mound should not collapse an edge");
    require(maxAbsStrain(state) < 1e-3, "sine mound strain should remain small");

    require(min_node == 26, "sine mound minimum node index regression");
    requireNear(min_position.x, 3.87337, "sine mound minimum node x", 5e-4);
    requireNear(min_position.z, -4.80007, "sine mound minimum node z", 5e-4);
    requireNear(tip.x, 7.37338, "sine mound free end x", 5e-4);
    requireNear(tip.z, -4.80003, "sine mound free end z", 5e-4);
    require(contact.contact_node_count == 15, "sine mound contact node count regression");
    requireNear(contact.max_penetration, 0.0000726389, "sine mound max penetration", 2e-6);
    requireNear(contact.max_contact_force, 0.365019, "sine mound max contact force", 2e-3);

    struct ShapeSample {
        std::size_t node = 0;
        double x = 0.0;
        double z = 0.0;
    };
    const ShapeSample expected_shape[] = {
        {0, 0.000000, 0.000000},
        {1, 0.085335, -0.235001},
        {2, 0.173691, -0.468882},
        {3, 0.265488, -0.701433},
        {4, 0.360876, -0.932534},
        {5, 0.459978, -1.162070},
        {6, 0.562922, -1.389900},
        {7, 0.669838, -1.615900},
        {8, 0.780869, -1.839900},
        {9, 0.896163, -2.061740},
        {10, 1.015880, -2.281220},
        {11, 1.140210, -2.498120},
        {12, 1.269340, -2.712200},
        {13, 1.403500, -2.923160},
        {14, 1.542970, -3.130660},
        {15, 1.688050, -3.334260},
        {16, 1.839150, -3.533440},
        {17, 1.996800, -3.727480},
        {18, 2.161670, -3.915410},
        {19, 2.334710, -4.095860},
        {20, 2.517200, -4.266730},
        {21, 2.710880, -4.424820},
        {22, 2.917790, -4.565130},
        {23, 3.139690, -4.680290},
        {24, 3.376340, -4.760910},
        {25, 3.623370, -4.799370},
        {26, 3.873370, -4.800070},
        {27, 4.123370, -4.800050},
        {28, 4.373370, -4.800050},
        {29, 4.623370, -4.800050},
        {30, 4.873370, -4.800050},
        {31, 5.123380, -4.800050},
        {32, 5.373380, -4.800050},
        {33, 5.623380, -4.800050},
        {34, 5.873380, -4.800050},
        {35, 6.123380, -4.800050},
        {36, 6.373380, -4.800050},
        {37, 6.623380, -4.800050},
        {38, 6.873380, -4.800050},
        {39, 7.123380, -4.800050},
        {40, 7.373380, -4.800030},
    };
    for (const ShapeSample& expected : expected_shape) {
        require(expected.node < state.nodeCount(), "sine mound shape sample node exists");
        requireNear(state.position[expected.node].x, expected.x, "sine mound final shape x", 1e-3);
        requireNear(state.position[expected.node].z, expected.z, "sine mound final shape z", 1e-3);
        requireNear(state.position[expected.node].y, 0.0, "sine mound final shape y", 1e-12);
    }
}

void sineMoundSeabedHorizontalFrictionRegression() {
    const auto seabed = makeSineMoundSeabedField();
    SolverCase cfg = sineMoundRegressionCase();
    enableRegressionFriction(cfg);
    DynamicsSolver solver = makeGridContactSolver(cfg, seabed);
    const StepResult result = solver.run();
    const SimulationState& state = solver.state();
    const SeabedContactSummary contact = computeSeabedContactSummary(state);

    const std::size_t min_node = minZNodeIndex(state);
    const Vec3& min_position = state.position[min_node];
    const Vec3& tip = state.position.back();

    require(result.status == SolverStatus::Ok, "sine mound friction case should run");
    requireNear(totalGeometricLength(state), 10.0, "sine mound friction total length", 2e-3);
    require(minEdgeLength(state) > 0.245, "sine mound friction should not collapse an edge");
    require(maxAbsStrain(state) < 1e-3, "sine mound friction strain should remain small");
    require(contact.contact_node_count > 0, "sine mound friction should retain contact");
    require(contact.max_penetration < 1e-3, "sine mound friction penetration should remain small");
    require(contact.max_contact_force > 0.0, "sine mound friction total contact force");
    require(contact.max_contact_friction_force > 0.0, "sine mound friction force should be nonzero");
    require(contact.contact_stick_node_count + contact.contact_slip_node_count > 0, "sine mound friction should report contact friction mode");
    requireNear(static_cast<double>(min_node), 28.0, "sine mound friction minimum node index regression");
    requireNear(min_position.x, 4.50751, "sine mound friction minimum node x", 5e-4);
    requireNear(min_position.z, -4.80006, "sine mound friction minimum node z", 5e-4);
    requireNear(tip.x, 7.50754, "sine mound friction free end x", 5e-4);
    requireNear(tip.z, -4.80003, "sine mound friction free end z", 5e-4);
    requireNear(static_cast<double>(contact.contact_node_count), 14.0, "sine mound friction contact node count regression");
    requireNear(contact.max_penetration, 0.0000570087, "sine mound friction max penetration", 2e-6);
    requireNear(contact.max_contact_force, 0.297197, "sine mound friction max contact force", 2e-3);
    requireNear(contact.max_contact_friction_force, 0.0853989, "sine mound friction max friction force", 2e-3);
    requireNear(contact.max_contact_tangent_speed, 0.0198438, "sine mound friction max tangent speed", 5e-5);
    requireNear(static_cast<double>(contact.contact_stick_node_count), 0.0, "sine mound friction stick node count regression");
    requireNear(static_cast<double>(contact.contact_slip_node_count), 14.0, "sine mound friction slip node count regression");
}

struct NormalContactSweepResult {
    double max_speed = 0.0;
    double max_penetration = 0.0;
    double max_contact_force = 0.0;
    double total_length = 0.0;
    double min_z = 0.0;
    double tip_x = 0.0;
    double tip_z = 0.0;
    int contact_nodes = 0;
};

NormalContactSweepResult runTrenchNormalContactPoint(
    double contact_stiffness,
    double contact_damping,
    double dt,
    const std::string& label) {
    SolverCase cfg = trenchRegressionCase(0.0);
    cfg.contact_stiffness = contact_stiffness;
    cfg.contact_damping = contact_damping;
    cfg.dt = dt;
    cfg.max_steps = static_cast<int>(std::ceil(cfg.t_end / cfg.dt));

    DynamicsSolver solver = makeGridContactSolver(cfg, makeTrenchSeabedField());
    const StepResult result = solver.run();
    const SimulationState& state = solver.state();
    const SeabedContactSummary contact = computeSeabedContactSummary(state);

    require(result.status == SolverStatus::Ok, label + " should run");
    requireNear(totalGeometricLength(state), 10.0, label + " total length", 2e-3);
    require(minEdgeLength(state) > 0.245, label + " should not collapse an edge");
    require(maxAbsStrain(state) < 1e-3, label + " strain should remain small");
    require(contact.contact_node_count > 0, label + " should retain contact");
    require(contact.max_contact_force > 0.0, label + " should produce contact force");
    require(maxVecNorm(state.bending_force) < 1e-12, label + " EI=0 should have zero bending force");

    NormalContactSweepResult out;
    out.max_speed = maxSpeed(state);
    out.max_penetration = contact.max_penetration;
    out.max_contact_force = contact.max_contact_force;
    out.total_length = totalGeometricLength(state);
    out.min_z = minZ(state);
    out.tip_x = state.position.back().x;
    out.tip_z = state.position.back().z;
    out.contact_nodes = contact.contact_node_count;
    return out;
}

void normalContactSixD2ParameterRegression() {
    const NormalContactSweepResult k2000 =
        runTrenchNormalContactPoint(2000.0, 200.0, 0.001, "6D-2 trench k2000");
    const NormalContactSweepResult k5000 =
        runTrenchNormalContactPoint(5000.0, 200.0, 0.001, "6D-2 trench k5000");
    const NormalContactSweepResult k10000 =
        runTrenchNormalContactPoint(10000.0, 200.0, 0.001, "6D-2 trench k10000");
    const NormalContactSweepResult c400_dt0005 =
        runTrenchNormalContactPoint(5000.0, 400.0, 0.0005, "6D-2 trench c400 dt0005");

    require(k2000.max_penetration > k5000.max_penetration,
            "6D-2 penetration should decrease from k2000 to k5000");
    require(k5000.max_penetration > k10000.max_penetration,
            "6D-2 penetration should decrease from k5000 to k10000");
    require(k2000.max_penetration < 1.5e-3, "6D-2 k2000 penetration bound");
    require(k5000.max_penetration < 8.0e-4, "6D-2 k5000 penetration bound");
    require(k10000.max_penetration < 4.0e-4, "6D-2 k10000 penetration bound");

    require(k2000.max_speed < 1e-8, "6D-2 k2000 should reach steady state");
    require(k5000.max_speed < 1e-8, "6D-2 k5000 should reach steady state");
    require(k10000.max_speed < 1e-8, "6D-2 k10000 should reach steady state");
    require(c400_dt0005.max_speed < 1e-8, "6D-2 high damping should recover steady state with smaller dt");

    requireNear(c400_dt0005.max_penetration, k5000.max_penetration,
                "6D-2 c400 dt0005 penetration should match baseline", 2e-6);
    requireNear(c400_dt0005.min_z, k5000.min_z, "6D-2 c400 dt0005 min z should match baseline", 2e-3);
    requireNear(c400_dt0005.tip_x, k5000.tip_x, "6D-2 c400 dt0005 tip x should match baseline", 2e-3);
    requireNear(c400_dt0005.tip_z, k5000.tip_z, "6D-2 c400 dt0005 tip z should match baseline", 2e-3);
    require(c400_dt0005.contact_nodes == k5000.contact_nodes,
            "6D-2 c400 dt0005 contact node count should match baseline");
}

}  // namespace

int main() {
    contactPenaltyIncludesDamping();
    surfaceGapAndForce();
    normalContactPerReferenceLength();
    contactFrictionOpposesTangentialVelocity();
    contactStickConstraintLocksTangentialAnchor();
    contactStaticFrictionBalancesTangentialDrive();
    noPenetrationHasZeroImpact();
    regularGridSeabedInterpolatesHeightAndNormal();
    regularGridLoaderAcceptsUtf8BomAndComments();
    slopeContactUsesSeabedNormal();
    gridSeabedRunsThroughSolverDiagnostics();
    slopeSeabedVerticalShapeRegression();
    slopeSeabedVerticalFrictionRegression();
    contactRunsWithImplementedRoutes();
    flatSeabedLaydownPreservesLength();
    flatSeabedFourCaseNumericRegression();
    trenchSeabedHorizontalEiZeroRegression();
    trenchSeabedHorizontalEiZeroFrictionRegression();
    trenchSeabedHorizontalEiZeroHighFrictionStickRegression();
    sineMoundSeabedHorizontalRegression();
    sineMoundSeabedHorizontalFrictionRegression();
    normalContactSixD2ParameterRegression();
    std::cout << "sixth_stage_contact_tests passed\n";
    return 0;
}
