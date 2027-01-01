#include <algorithm>
#include <cmath>
#include <cstdlib>
#include <iostream>
#include <memory>
#include <string>

#include "dynamics_solver/dynamics_solver.h"
#include "dynamics_solver/model/der_axial_bending_model.h"
#include "dynamics_solver/model/der_axial_model.h"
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

void requireNear(const Vec3& actual, const Vec3& expected, const std::string& message, double tol = 1e-12) {
    requireNear(actual.x, expected.x, message + ".x", tol);
    requireNear(actual.y, expected.y, message + ".y", tol);
    requireNear(actual.z, expected.z, message + ".z", tol);
}

SimulationState makeThreeNodeState(Vec3 x0, Vec3 x1, Vec3 x2, double ea, double ei) {
    SimulationState state;
    state.resizeNodes(3);
    state.resizeEdges(2);
    state.position[0] = x0;
    state.position[1] = x1;
    state.position[2] = x2;
    state.edge_i[0] = 0;
    state.edge_j[0] = 1;
    state.edge_i[1] = 1;
    state.edge_j[1] = 2;
    state.rest_length[0] = (x1 - x0).norm();
    state.rest_length[1] = (x2 - x1).norm();
    state.edge_EA[0] = ea;
    state.edge_EA[1] = ea;
    state.edge_EI[0] = ei;
    state.edge_EI[1] = ei;
    state.markKinematicsDirty();
    return state;
}

Vec3 sumForces(const ForceBuffer& forces) {
    Vec3 sum;
    for (const Vec3& force : forces.values) {
        sum += force;
    }
    return sum;
}

Vec3 sumForces(const std::vector<Vec3>& forces) {
    Vec3 sum;
    for (const Vec3& force : forces) {
        sum += force;
    }
    return sum;
}

Vec3 forceAt(const ForceBuffer& forces, std::size_t node) {
    return forces.values[node];
}

Vec3 bendingForceAt(const SimulationState& state, std::size_t node) {
    return node < state.bending_force.size() ? state.bending_force[node] : Vec3{};
}

double bendingEnergy(const SimulationState& state) {
    double energy = 0.0;
    for (std::size_t i = 1; i + 1 < state.nodeCount(); ++i) {
        const std::size_t left_edge = i - 1;
        const std::size_t right_edge = i;
        const double ei = 0.5 * (state.edge_EI[left_edge] + state.edge_EI[right_edge]);
        if (ei <= 0.0) {
            continue;
        }
        const Vec3 e0 = state.position[i] - state.position[i - 1];
        const Vec3 e1 = state.position[i + 1] - state.position[i];
        const double l0 = e0.norm();
        const double l1 = e1.norm();
        const double chi = l0 * l1 + dot(e0, e1);
        if (l0 <= 1e-12 || l1 <= 1e-12 || chi <= 1e-12) {
            continue;
        }
        const Vec3 kb = cross(e0, e1) * (2.0 / chi);
        const double dual_length = 0.5 * (state.rest_length[left_edge] + state.rest_length[right_edge]);
        energy += ei / (2.0 * std::max(dual_length, 1e-12)) * kb.norm2();
    }
    return energy;
}

void perturb(SimulationState& state, std::size_t node, int component, double delta) {
    if (component == 0) {
        state.position[node].x += delta;
    } else if (component == 1) {
        state.position[node].y += delta;
    } else {
        state.position[node].z += delta;
    }
    state.markKinematicsDirty();
}

double component(const Vec3& value, int component) {
    if (component == 0) {
        return value.x;
    }
    if (component == 1) {
        return value.y;
    }
    return value.z;
}

SolverCase baseCase(double dt, double t_end, Vec3 current = {}) {
    SolverCase cfg;
    cfg.line_length = 5.0;
    cfg.ds = 1.0;
    cfg.dt = dt;
    cfg.t_end = t_end;
    cfg.max_steps = static_cast<int>(std::ceil(t_end / dt));
    cfg.current_velocity = current;
    cfg.initial_geometry = InitialGeometryKind::VerticalDown;
    cfg.element_model = ElementModelKind::DerAxialBending;
    cfg.integrator = IntegratorKind::ImexAxial;
    cfg.line.mass_per_length = 1.0;
    cfg.line.wet_weight_per_length = 1.0;
    cfg.line.diameter = 0.05;
    cfg.line.EA = 1000.0;
    cfg.line.EI = 0.05;
    cfg.line.Cd_n = 1.2;
    cfg.line.Cd_t = 0.05;
    cfg.line.damping_per_length = 0.1;
    return cfg;
}

DynamicsSolver makeBendingSolver(const SolverCase& cfg) {
    ForceAssembler assembler;
    assembler.addModel(std::make_unique<WetWeightForce>());
    assembler.addModel(std::make_unique<MorisonDragForce>());
    assembler.addModel(std::make_unique<LinearDampingForce>());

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

double maxSpeed(const SimulationState& state) {
    double value = 0.0;
    for (const Vec3& velocity : state.velocity) {
        value = std::max(value, velocity.norm());
    }
    return value;
}

double maxCurvature(const SimulationState& state) {
    return state.curvature.empty() ? 0.0 : *std::max_element(state.curvature.begin(), state.curvature.end());
}

double maxBendingForce(const SimulationState& state) {
    double value = 0.0;
    for (const Vec3& force : state.bending_force) {
        value = std::max(value, force.norm());
    }
    return value;
}

void testStraightBendingForceIsZero() {
    SolverCase cfg;
    SimulationState state = makeThreeNodeState({0.0, 0.0, 0.0}, {1.0, 0.0, 0.0}, {2.0, 0.0, 0.0}, 0.0, 2.0);
    DerAxialBendingModel model;
    ForceBuffer forces;
    forces.resize(state.nodeCount());
    model.addExplicitInternalForces(cfg, state, forces);

    requireNear(forceAt(forces, 0), {}, "straight bending force node 0", 1e-12);
    requireNear(forceAt(forces, 1), {}, "straight bending force node 1", 1e-12);
    requireNear(forceAt(forces, 2), {}, "straight bending force node 2", 1e-12);
    requireNear(bendingForceAt(state, 0), {}, "straight bending diagnostic node 0", 1e-12);
    requireNear(bendingForceAt(state, 1), {}, "straight bending diagnostic node 1", 1e-12);
    requireNear(bendingForceAt(state, 2), {}, "straight bending diagnostic node 2", 1e-12);
    requireNear(state.curvature[1], 0.0, "straight bending curvature", 1e-12);
}

void testBentBendingForceSelfBalances() {
    SolverCase cfg;
    SimulationState state = makeThreeNodeState({0.0, 0.0, 0.0}, {1.0, 0.0, 0.0}, {1.0, 1.0, 0.0}, 0.0, 2.0);
    DerAxialBendingModel model;
    ForceBuffer forces;
    forces.resize(state.nodeCount());
    model.addExplicitInternalForces(cfg, state, forces);

    require(state.curvature[1] > 1.0, "bent bending curvature should be nonzero");
    requireNear(sumForces(forces), {}, "single bending term total force", 1e-12);
    requireNear(sumForces(state.bending_force), {}, "single bending diagnostic total force", 1e-12);
    for (std::size_t i = 0; i < state.nodeCount(); ++i) {
        requireNear(bendingForceAt(state, i), forceAt(forces, i), "single bending diagnostic matches buffer", 1e-12);
    }
}

void testBendingForceMatchesEnergyFiniteDifference() {
    SolverCase cfg;
    const SimulationState base = makeThreeNodeState(
        {0.0, 0.0, 0.0}, {1.0, 0.2, 0.0}, {1.2, 1.1, 0.15}, 0.0, 1.7);
    SimulationState force_state = base;
    DerAxialBendingModel model;
    ForceBuffer forces;
    forces.resize(force_state.nodeCount());
    model.addExplicitInternalForces(cfg, force_state, forces);

    constexpr double eps = 1e-6;
    for (std::size_t node = 0; node < base.nodeCount(); ++node) {
        for (int component_id = 0; component_id < 3; ++component_id) {
            SimulationState plus = base;
            SimulationState minus = base;
            perturb(plus, node, component_id, eps);
            perturb(minus, node, component_id, -eps);
            const double gradient = (bendingEnergy(plus) - bendingEnergy(minus)) / (2.0 * eps);
            const double expected_force = -gradient;
            requireNear(component(bendingForceAt(force_state, node), component_id), expected_force,
                        "bending diagnostic finite difference", 2e-5);
        }
    }
}

void testZeroEiMatchesDerAxialForces() {
    SolverCase cfg;
    SimulationState axial_state = makeThreeNodeState(
        {0.0, 0.0, 0.0}, {1.05, 0.1, 0.0}, {2.1, 0.0, 0.0}, 100.0, 0.0);
    SimulationState bending_state = axial_state;

    DerAxialModel axial_model;
    DerAxialBendingModel bending_model;
    ForceBuffer axial_forces;
    ForceBuffer bending_forces;
    axial_forces.resize(axial_state.nodeCount());
    bending_forces.resize(bending_state.nodeCount());
    axial_model.addExplicitInternalForces(cfg, axial_state, axial_forces);
    bending_model.addExplicitInternalForces(cfg, bending_state, bending_forces);

    for (std::size_t i = 0; i < axial_state.nodeCount(); ++i) {
        requireNear(forceAt(bending_forces, i), forceAt(axial_forces, i), "EI=0 force matches axial", 1e-12);
        requireNear(bendingForceAt(bending_state, i), {}, "EI=0 bending diagnostic is zero", 1e-12);
    }
    for (std::size_t e = 0; e < axial_state.edgeCount(); ++e) {
        requireNear(bending_state.tension[e], axial_state.tension[e], "EI=0 tension matches axial", 1e-12);
        requireNear(bending_state.strain[e], axial_state.strain[e], "EI=0 strain matches axial", 1e-12);
    }
}

void testBendingFullCurrentCaseRuns() {
    SolverCase cfg = baseCase(0.01, 5.0, {0.5, 0.0, 0.0});
    DynamicsSolver solver = makeBendingSolver(cfg);
    solver.run();
    const SimulationState& state = solver.state();

    require(solver.diagnostics().step_count == cfg.max_steps, "4B full current case should finish all steps");
    require(std::isfinite(state.position.back().x), "4B tail x finite");
    require(std::isfinite(state.position.back().z), "4B tail z finite");
    require(maxSpeed(state) < 10.0, "4B current case speed should remain bounded");
    require(maxCurvature(state) > 1e-6, "4B current case should report nonzero curvature");
    require(maxBendingForce(state) > 1e-6, "4B current case should report nonzero bending force");
}

}  // namespace

int main() {
    testStraightBendingForceIsZero();
    testBentBendingForceSelfBalances();
    testBendingForceMatchesEnergyFiniteDifference();
    testZeroEiMatchesDerAxialForces();
    testBendingFullCurrentCaseRuns();
    std::cout << "dynamics_solver_fourth_stage_der_bending_tests_ok\n";
    return 0;
}
