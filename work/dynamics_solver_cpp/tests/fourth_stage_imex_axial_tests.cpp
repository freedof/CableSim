#include <algorithm>
#include <cmath>
#include <cstdlib>
#include <iostream>
#include <memory>
#include <string>
#include <vector>

#include "dynamics_solver/dynamics_solver.h"
#include "dynamics_solver/model/centerline_lumped_model.h"
#include "dynamics_solver/model/der_axial_model.h"
#include "dynamics_solver/model/fixed_length_topology.h"
#include "dynamics_solver/model/uniform_property_field.h"
#include "dynamics_solver/physics/basic_force_models.h"
#include "dynamics_solver/physics/constant_environment_field.h"
#include "dynamics_solver/physics/fixed_tow_point_boundary.h"
#include "dynamics_solver/time/block_tridiagonal_solver.h"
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

SolverCase baseCase(double dt, double t_end, Vec3 current = {}) {
    SolverCase cfg;
    cfg.line_length = 5.0;
    cfg.ds = 1.0;
    cfg.dt = dt;
    cfg.t_end = t_end;
    cfg.max_steps = static_cast<int>(std::ceil(t_end / dt));
    cfg.current_velocity = current;
    cfg.initial_geometry = InitialGeometryKind::VerticalDown;
    cfg.line.mass_per_length = 1.0;
    cfg.line.wet_weight_per_length = 1.0;
    cfg.line.diameter = 0.05;
    cfg.line.EA = 1000.0;
    cfg.line.Cd_n = 1.2;
    cfg.line.Cd_t = 0.05;
    cfg.line.damping_per_length = 0.1;
    return cfg;
}

DynamicsSolver makeSolver(
    const SolverCase& cfg,
    std::unique_ptr<InternalModel> model,
    std::unique_ptr<TimeIntegrator> integrator) {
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
        std::move(model),
        std::move(integrator),
        std::move(assembler));
}

DynamicsSolver makeFourthStageSolver(const SolverCase& cfg) {
    SolverCase selected = cfg;
    selected.element_model = ElementModelKind::DerAxial;
    selected.integrator = IntegratorKind::ImexAxial;
    return makeSolver(
        selected,
        std::make_unique<DerAxialModel>(),
        std::make_unique<ImexAxialIntegrator>());
}

DynamicsSolver makeSecondStageSolver(const SolverCase& cfg) {
    SolverCase selected = cfg;
    selected.element_model = ElementModelKind::CenterlineLumped;
    selected.integrator = IntegratorKind::SemiImplicitEuler;
    return makeSolver(
        selected,
        std::make_unique<CenterlineLumpedModel>(),
        std::make_unique<SemiImplicitEulerIntegrator>());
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

void requireTensionStretchConsistency(const SimulationState& state, const std::string& label) {
    for (std::size_t e = 0; e < state.edgeCount(); ++e) {
        const double rest = state.rest_length[e];
        const double stretch = state.edge_length[e] - rest;
        const double expected_strain = stretch / rest;
        const double expected_tension = std::max(0.0, state.edge_EA[e] * expected_strain);
        const double expected_stretch = state.tension[e] / state.edge_EA[e] * rest;

        requireNear(state.strain[e], expected_strain, label + " strain/stretch edge", 1e-10);
        requireNear(state.tension[e], expected_tension, label + " tension/stretch edge", 1e-10);
        requireNear(stretch, expected_stretch, label + " stretch/tension edge", 1e-10);
    }
}

void requireHorizontalCurrentTensionEstimate(const SolverCase& cfg, const SimulationState& state) {
    constexpr double pi = 3.141592653589793238462643383279502884;

    const Vec3 average_tangent = normalized(state.position.back() - state.position.front());
    const double u_t = dot(cfg.current_velocity, average_tangent);
    const Vec3 u_n = cfg.current_velocity - average_tangent * u_t;
    const double q_t = 0.5 * cfg.rho_water * cfg.line.Cd_t * pi * cfg.line.diameter * u_t * u_t;
    const double q_w_parallel = cfg.line.wet_weight_per_length * std::abs(average_tangent.z);
    const double q_axial = q_t + q_w_parallel;

    requireNear(std::abs(u_t), 0.469, "4A horizontal current tangential speed estimate", 2e-3);
    requireNear(u_n.norm(), 0.175, "4A horizontal current normal speed estimate", 2e-3);
    requireNear(q_axial, 1.233, "4A horizontal current axial load estimate", 3e-3);

    for (std::size_t e = 0; e < state.edgeCount(); ++e) {
        const auto i = static_cast<std::size_t>(state.edge_i[e]);
        const auto j = static_cast<std::size_t>(state.edge_j[e]);
        const double s_mid = 0.5 * (state.s[i] + state.s[j]);
        const double estimated_tension = q_axial * (cfg.line_length - s_mid);
        requireNear(state.tension[e], estimated_tension,
                    "4A horizontal current hand-estimated tension edge", 3e-2);
    }
}

SimulationState makeTwoNodeState(double free_x) {
    SimulationState state;
    state.resizeNodes(2);
    state.resizeEdges(1);
    state.position[0] = {0.0, 0.0, 0.0};
    state.position[1] = {free_x, 0.0, 0.0};
    state.mass_inertia[0] = 1.0;
    state.mass_inertia[1] = 1.0;
    state.inverse_mass[0] = 0.0;
    state.inverse_mass[1] = 1.0;
    state.constrained[0] = 1;
    state.edge_i[0] = 0;
    state.edge_j[0] = 1;
    state.rest_length[0] = 1.0;
    state.edge_EA[0] = 100.0;
    state.markKinematicsDirty();
    return state;
}

void testBlockTridiagonalSolver() {
    std::vector<Mat3> lower(2);
    std::vector<Mat3> diagonal(2, Mat3::identity(2.0));
    std::vector<Mat3> upper(2);
    lower[1] = Mat3::identity(-1.0);
    upper[0] = Mat3::identity(-1.0);

    const std::vector<Vec3> rhs{{1.0, 0.0, 0.0}, {0.0, 2.0, 0.0}};
    const std::vector<Vec3> x = solveBlockTridiagonal(lower, diagonal, upper, rhs);

    requireNear(x[0].x, 2.0 / 3.0, "block Thomas x0.x");
    requireNear(x[1].x, 1.0 / 3.0, "block Thomas x1.x");
    requireNear(x[0].y, 2.0 / 3.0, "block Thomas x0.y");
    requireNear(x[1].y, 4.0 / 3.0, "block Thomas x1.y");
}

void testDerAxialTensionAndStiffness() {
    SolverCase cfg;
    cfg.compression = CompressionMode::TensionOnly;
    SimulationState state = makeTwoNodeState(1.1);

    DerAxialModel model;
    ForceBuffer forces;
    forces.resize(state.nodeCount());
    model.addExplicitInternalForces(cfg, state, forces);

    requireNear(state.strain[0], 0.1, "DerAxial strain");
    requireNear(state.tension[0], 10.0, "DerAxial tension");
    requireNear(forces.values[0].x, 10.0, "DerAxial force on fixed-side node");
    requireNear(forces.values[1].x, -10.0, "DerAxial force on free-side node");

    std::vector<AxialImplicitBlock> blocks;
    model.assembleAxialImplicitBlocks(cfg, state, blocks);
    require(blocks.size() == 1, "stretched edge must contribute one axial implicit block");
    requireNear(blocks[0].stiffness, 100.0, "DerAxial axial stiffness");
    requireNear(blocks[0].direction.x, 1.0, "DerAxial stiffness direction");
}

void testDerAxialCompressionDoesNotCarryTension() {
    SolverCase cfg;
    cfg.compression = CompressionMode::TensionOnly;
    SimulationState state = makeTwoNodeState(0.9);

    DerAxialModel model;
    ForceBuffer forces;
    forces.resize(state.nodeCount());
    model.addExplicitInternalForces(cfg, state, forces);

    requireNear(state.tension[0], 0.0, "compressed DerAxial edge tension");

    std::vector<AxialImplicitBlock> blocks;
    model.assembleAxialImplicitBlocks(cfg, state, blocks);
    require(blocks.empty(), "compressed edge must not contribute tension-only axial stiffness");
}

void testDerAxialLinearCompressionRestoresLength() {
    SolverCase cfg;
    cfg.compression = CompressionMode::LinearCompressionAllowed;
    SimulationState state = makeTwoNodeState(0.9);

    DerAxialModel model;
    ForceBuffer forces;
    forces.resize(state.nodeCount());
    model.addExplicitInternalForces(cfg, state, forces);

    requireNear(state.strain[0], -0.1, "linear compression strain");
    requireNear(state.tension[0], -10.0, "linear compression negative axial force diagnostic");
    requireNear(forces.values[0].x, -10.0, "linear compression force on fixed-side node");
    requireNear(forces.values[1].x, 10.0, "linear compression force on free-side node");

    std::vector<AxialImplicitBlock> blocks;
    model.assembleAxialImplicitBlocks(cfg, state, blocks);
    require(blocks.size() == 1, "compressed edge contributes axial block when linear compression is enabled");
}

void testImexAxialReducesStretch() {
    SolverCase cfg;
    cfg.dt = 0.1;
    cfg.compression = CompressionMode::TensionOnly;
    SimulationState state = makeTwoNodeState(1.1);

    ForceBuffer external;
    external.resize(state.nodeCount());

    DerAxialModel model;
    ImexAxialIntegrator integrator;
    const StepResult result = integrator.step(cfg, state, external, model, cfg.dt);

    require(result.status == SolverStatus::Ok, "ImexAxial stretched step must be accepted");
    requireNear(state.position[0].x, 0.0, "ImexAxial fixed node remains fixed");
    requireNear(state.position[1].x, 1.05, "ImexAxial implicit stretch correction");
    requireNear(state.velocity[1].x, -0.5, "ImexAxial velocity from position increment");
    requireNear(state.tension[0], 5.0, "ImexAxial updates diagnostic tension after step");
}

void testImexAxialExternalForceAtRest() {
    SolverCase cfg;
    cfg.dt = 0.1;
    cfg.compression = CompressionMode::TensionOnly;
    SimulationState state = makeTwoNodeState(1.0);

    ForceBuffer external;
    external.resize(state.nodeCount());
    external.values[1] = {10.0, 0.0, 0.0};

    DerAxialModel model;
    ImexAxialIntegrator integrator;
    const StepResult result = integrator.step(cfg, state, external, model, cfg.dt);

    require(result.status == SolverStatus::Ok, "ImexAxial forced rest step must be accepted");
    requireNear(state.position[1].x, 1.05, "ImexAxial external force is moderated by axial stiffness");
    requireNear(state.tension[0], 5.0, "ImexAxial tension after forced rest step");
}

// With m=1 and an explicit spring, each correction multiplies |R| by k*dt^2.
class ExplicitTestSpring final : public InternalModel, public AxialImplicitModel {
public:
    explicit ExplicitTestSpring(double k) : stiffness(k) {}
    const double stiffness;
    int corrections = 0;
    void ensureKinematics(SimulationState&) override {}
    void solveImplicitPart(SimulationState&, double) override {}
    void updateDiagnostics(const SolverCase&, SimulationState&, SolverDiagnostics&) override {}
    void addExplicitInternalForces(const SolverCase&, SimulationState& s, ForceBuffer& f) override {
        const double tension = stiffness * (s.position[1].x - s.position[0].x - s.rest_length[0]);
        f.values[0].x += tension;
        f.values[1].x -= tension;
    }
    void assembleAxialImplicitBlocks(const SolverCase&, SimulationState&,
                                     std::vector<AxialImplicitBlock>& blocks) override {
        ++corrections;
        blocks.clear();
    }
};

void testNonlinearLastCorrection() {
    SolverCase cfg;
    cfg.imex_axial_nonlinear_enabled = true;
    constexpr double dt = 1.0 / 128.0;
    struct Trial { double stiffness, load; int corrections; bool accepted; };
    const Trial trials[] = {{8192.,8192.,40,true}, {8192.,16384.,41,true},
                            {12288.,27500.,100,true}, {12288.,38000.,100,false}};
    for (const auto& t : trials) {
        auto s = makeTwoNodeState(1.0);
        ForceBuffer external;
        external.resize(s.nodeCount());
        external.values[1].x = t.load;
        ExplicitTestSpring model(t.stiffness);
        const auto result = ImexAxialIntegrator{}.step(cfg, s, external, model, dt);
        require(model.corrections == t.corrections, "unexpected nonlinear correction count");
        if (t.accepted) {
            require(result.status == SolverStatus::Ok, "converged last correction must be committed");
            const double q = s.position[1].x - 1.0;
            const double residual = s.acceleration[1].x + t.stiffness*q - t.load;
            const double expected = t.load * std::pow(t.stiffness*dt*dt, t.corrections);
            requireNear(std::abs(residual), expected, "committed final residual", 5e-11);
            requireNear(q, s.velocity[1].x*dt, "last correction updates velocity");
            requireNear(q, s.acceleration[1].x*dt*dt, "last correction updates acceleration");
        } else {
            require(result.status == SolverStatus::Failed, "unconverged last correction must be rejected");
            requireNear(s.position[1].x, 1.0, "failure must not commit a trial position");
            requireNear(s.velocity[1].x, 0.0, "failure must not commit a trial velocity");
        }
    }
}

void testFourthStageStillWaterFullCase() {
    const SolverCase cfg = baseCase(0.01, 100.0);
    DynamicsSolver solver = makeFourthStageSolver(cfg);
    solver.run();
    const SimulationState& state = solver.state();

    require(maxSpeed(state) < 1e-6, "4A still-water full case should settle");
    require(maxStillWaterTensionError(cfg, state) < 1e-6, "4A still-water tension should match analytic oracle");
    requireTensionStretchConsistency(state, "4A still-water full case");
    for (std::size_t i = 0; i < state.nodeCount(); ++i) {
        requireNear(state.position[i].x, 0.0, "4A still-water x should stay under tow point", 1e-10);
        requireNear(state.position[i].y, 0.0, "4A still-water y should stay under tow point", 1e-10);
        if (i > 0) {
            require(state.position[i].z < state.position[i - 1].z, "4A still-water z should be monotone downward");
        }
    }
}

void testFourthStageCurrentFullCase() {
    SolverCase cfg = baseCase(0.01, 100.0, {0.5, 0.0, 0.0});
    DynamicsSolver solver = makeFourthStageSolver(cfg);
    solver.run();
    const SimulationState& state = solver.state();

    requireNear(state.position.back().x, 4.6998, "4A current steady tail x", 2e-4);
    requireNear(state.position.back().z, -1.75106, "4A current steady tail z", 2e-4);
    requireNear(state.tension.front(), 5.54744, "4A current steady top tension", 2e-4);
    require(maxSpeed(state) < 1e-6, "4A current case should settle by 100 s");
    requireTensionStretchConsistency(state, "4A current full case");
    for (std::size_t i = 0; i < state.nodeCount(); ++i) {
        require(std::isfinite(state.position[i].x) && std::isfinite(state.position[i].z),
                "4A current case positions must remain finite");
    }
}

void testFourthStageDtSteadyConsistency() {
    const std::vector<double> dts{0.02, 0.01, 0.005};
    for (const double dt : dts) {
        const SolverCase cfg = baseCase(dt, 100.0);
        DynamicsSolver solver = makeFourthStageSolver(cfg);
        solver.run();
        const SimulationState& state = solver.state();
        require(maxStillWaterTensionError(cfg, state) < 1e-5,
                "4A dt steady consistency tension error");
        require(maxSpeed(state) < 1e-5, "4A dt steady consistency speed");
    }
}

struct CurrentHistoryExpectation {
    int step = 0;
    double tail_x = 0.0;
    double tail_z = 0.0;
    double top_tension = 0.0;
    double tail_tension = 0.0;
};

void testFourthStageSampledCurrentHistoryBaseline() {
    SolverCase cfg = baseCase(0.01, 100.0, {0.5, 0.0, 0.0});
    DynamicsSolver solver = makeFourthStageSolver(cfg);

    const std::vector<CurrentHistoryExpectation> expected{
        {0, 0.0, -5.0, 0.0, 0.0},
        {2500, 4.69296, -1.76925, 5.55277, 0.617970},
        {5000, 4.69979, -1.75107, 5.54744, 0.616384},
        {7500, 4.69980, -1.75106, 5.54744, 0.616382},
        {10000, 4.69980, -1.75106, 5.54744, 0.616382},
    };

    std::size_t next_sample = 0;
    requireNear(solver.state().position.back().x, expected[next_sample].tail_x,
                "4A sampled current initial tail x", 1e-12);
    requireNear(solver.state().position.back().z, expected[next_sample].tail_z,
                "4A sampled current initial tail z", 1e-12);
    ++next_sample;

    while (solver.diagnostics().step_count < cfg.max_steps) {
        const StepResult result = solver.step();
        require(result.status == SolverStatus::Ok, "4A sampled current step accepted");
        if (next_sample < expected.size() &&
            solver.diagnostics().step_count == expected[next_sample].step) {
            const SimulationState& state = solver.state();
            requireNear(state.position.back().x, expected[next_sample].tail_x,
                        "4A sampled current tail x", 2e-4);
            requireNear(state.position.back().z, expected[next_sample].tail_z,
                        "4A sampled current tail z", 2e-4);
            requireNear(state.tension.front(), expected[next_sample].top_tension,
                        "4A sampled current top tension", 2e-4);
            requireNear(state.tension.back(), expected[next_sample].tail_tension,
                        "4A sampled current tail tension", 2e-4);
            ++next_sample;
        }
    }

    require(next_sample == expected.size(), "4A sampled current must visit all baseline frames");
}

void testFourthStageHorizontalInitialCurrentHistoryBaseline() {
    SolverCase cfg = baseCase(0.01, 100.0, {0.5, 0.0, 0.0});
    cfg.initial_geometry = InitialGeometryKind::HorizontalX;
    DynamicsSolver solver = makeFourthStageSolver(cfg);

    const std::vector<CurrentHistoryExpectation> expected{
        {0, 5.0, 0.0, 0.0, 0.0},
        {2500, 4.70107, -1.74763, 5.54643, 0.616098},
        {5000, 4.69980, -1.75105, 5.54744, 0.616382},
        {7500, 4.69980, -1.75106, 5.54744, 0.616382},
        {10000, 4.69980, -1.75106, 5.54744, 0.616382},
    };

    std::size_t next_sample = 0;
    requireNear(solver.state().position.back().x, expected[next_sample].tail_x,
                "4A horizontal current initial tail x", 1e-12);
    requireNear(solver.state().position.back().z, expected[next_sample].tail_z,
                "4A horizontal current initial tail z", 1e-12);
    ++next_sample;

    while (solver.diagnostics().step_count < cfg.max_steps) {
        const StepResult result = solver.step();
        require(result.status == SolverStatus::Ok, "4A horizontal current step accepted");
        if (next_sample < expected.size() &&
            solver.diagnostics().step_count == expected[next_sample].step) {
            const SimulationState& state = solver.state();
            requireNear(state.position.back().x, expected[next_sample].tail_x,
                        "4A horizontal sampled current tail x", 2e-4);
            requireNear(state.position.back().z, expected[next_sample].tail_z,
                        "4A horizontal sampled current tail z", 2e-4);
            requireNear(state.tension.front(), expected[next_sample].top_tension,
                        "4A horizontal sampled current top tension", 2e-4);
            requireNear(state.tension.back(), expected[next_sample].tail_tension,
                        "4A horizontal sampled current tail tension", 2e-4);
            ++next_sample;
        }
    }

    const SimulationState& state = solver.state();
    require(maxSpeed(state) < 1e-6, "4A horizontal current case should settle by 100 s");
    requireTensionStretchConsistency(state, "4A horizontal current case");
    requireHorizontalCurrentTensionEstimate(cfg, state);
    require(next_sample == expected.size(), "4A horizontal current must visit all baseline frames");
}
void testFourthStageHighEaLargeDtStability() {
    SolverCase cfg = baseCase(0.05, 20.0);
    cfg.line.EA = 1000000.0;
    DynamicsSolver solver = makeFourthStageSolver(cfg);
    solver.run();
    const SimulationState& state = solver.state();

    require(maxSpeed(state) < 1e-6, "4A high-EA large-dt case should settle");
    require(maxStillWaterTensionError(cfg, state) < 1e-6,
            "4A high-EA large-dt tension should match analytic oracle");
    require(state.strain.front() < 1e-5, "4A high-EA strain should remain small");
    requireNear(state.position.back().x, 0.0, "4A high-EA tail x", 1e-12);
    requireNear(state.position.back().z, -5.0000125, "4A high-EA tail z", 1e-6);
}
void testFourthStageMatchesSecondStageCurrentCase() {
    const SolverCase cfg = baseCase(0.01, 10.0, {0.5, 0.0, 0.0});
    DynamicsSolver second_stage = makeSecondStageSolver(cfg);
    DynamicsSolver fourth_stage = makeFourthStageSolver(cfg);
    second_stage.run();
    fourth_stage.run();

    const SimulationState& a = second_stage.state();
    const SimulationState& b = fourth_stage.state();
    requireNear(b.position.back().x, a.position.back().x, "4A current tail x should match second stage", 2e-3);
    requireNear(b.position.back().z, a.position.back().z, "4A current tail z should match second stage", 2e-3);
    requireNear(b.tension.front(), a.tension.front(), "4A current top tension should match second stage", 2e-3);
}

}  // namespace

int main() {
    testBlockTridiagonalSolver();
    testDerAxialTensionAndStiffness();
    testDerAxialCompressionDoesNotCarryTension();
    testDerAxialLinearCompressionRestoresLength();
    testImexAxialReducesStretch();
    testImexAxialExternalForceAtRest();
    testNonlinearLastCorrection();
    testFourthStageStillWaterFullCase();
    testFourthStageDtSteadyConsistency();
    testFourthStageCurrentFullCase();
    testFourthStageSampledCurrentHistoryBaseline();
    testFourthStageHorizontalInitialCurrentHistoryBaseline();
    testFourthStageHighEaLargeDtStability();
    testFourthStageMatchesSecondStageCurrentCase();
    std::cout << "dynamics_solver_fourth_stage_imex_axial_tests_ok\n";
    return 0;
}
