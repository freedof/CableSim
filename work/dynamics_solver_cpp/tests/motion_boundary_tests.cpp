#include <cmath>
#include <algorithm>
#include <array>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <memory>
#include <string>

#include "dynamics_solver/dynamics_solver.h"
#include "dynamics_solver/model/centerline_lumped_model.h"
#include "dynamics_solver/model/der_axial_bending_model.h"
#include "dynamics_solver/model/der_axial_model.h"
#include "dynamics_solver/model/fixed_length_topology.h"
#include "dynamics_solver/model/uniform_property_field.h"
#include "dynamics_solver/physics/basic_force_models.h"
#include "dynamics_solver/physics/constant_environment_field.h"
#include "dynamics_solver/physics/prescribed_tow_point_boundary.h"
#include "dynamics_solver/time/imex_axial.h"
#include "dynamics_solver/time/semi_implicit_euler.h"

using namespace dynamics_solver;

namespace {

constexpr std::size_t kBaselineNodeCount = 6;
constexpr std::size_t kBaselineEdgeCount = 5;
constexpr std::size_t kBaselineFrameCount = 7;

struct FrameBaseline {
    double time = 0.0;
    std::array<Vec3, kBaselineNodeCount> position{};
    std::array<double, kBaselineEdgeCount> tension{};
    std::array<double, kBaselineEdgeCount> strain{};
    double max_tension = 0.0;
    double max_strain = 0.0;
    double max_speed = 0.0;
    double max_bending_force = 0.0;
};

using MotionBaseline = std::array<FrameBaseline, kBaselineFrameCount>;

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

SolverCase baseMotionCase() {
    SolverCase cfg;
    cfg.line_length = 2.0;
    cfg.ds = 1.0;
    cfg.dt = 0.01;
    cfg.t_end = 0.05;
    cfg.max_steps = 5;
    cfg.boundary = BoundaryConditionKind::PrescribedMotion;
    cfg.tow_point_motion = TowPointMotionKind::ConstantVelocity;
    cfg.tow_point_velocity = {0.2, 0.0, 0.0};
    cfg.line.mass_per_length = 1.0;
    cfg.line.wet_weight_per_length = 0.0;
    cfg.line.diameter = 0.05;
    cfg.line.EA = 1000.0;
    cfg.line.EI = 0.05;
    cfg.line.Cd_n = 0.0;
    cfg.line.Cd_t = 0.0;
    cfg.line.damping_per_length = 0.0;
    return cfg;
}

DynamicsSolver makeMotionSolver(
    const SolverCase& cfg,
    std::unique_ptr<InternalModel> model,
    std::unique_ptr<TimeIntegrator> integrator) {
    ForceAssembler assembler;
    return DynamicsSolver(
        cfg,
        makeFixedLengthInitialState(cfg),
        std::make_unique<FixedLengthTopology>(),
        std::make_unique<UniformPropertyField>(),
        std::make_unique<ConstantEnvironmentField>(cfg.current_velocity),
        std::make_unique<PrescribedTowPointBoundary>(cfg),
        std::move(model),
        std::move(integrator),
        std::move(assembler));
}

DynamicsSolver makeRunCaseLikeMotionSolver(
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
        std::make_unique<PrescribedTowPointBoundary>(cfg),
        std::move(model),
        std::move(integrator),
        std::move(assembler));
}

SolverCase baseRunCaseMotionCase() {
    SolverCase cfg;
    cfg.line_length = 5.0;
    cfg.ds = 1.0;
    cfg.dt = 0.01;
    cfg.t_end = 100.0;
    cfg.max_steps = 10000;
    cfg.boundary = BoundaryConditionKind::PrescribedMotion;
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

const MotionBaseline kSinusoidalCenterlineBaseline{{
    FrameBaseline{
        0.0,
        {Vec3{0, 0, 0}, Vec3{1, 0, 0}, Vec3{2, 0, 0}, Vec3{3, 0, 0}, Vec3{4, 0, 0}, Vec3{5, 0, 0}},
        {0, 0, 0, 0, 0},
        {0, 0, 0, 0, 0},
        0, 0, 0, 0},
    FrameBaseline{
        5.0,
        {Vec3{0, 0.5, 0}, Vec3{0.626889, 0.165991, -0.704939}, Vec3{1.6045, 0.0194308, -0.857605}, Vec3{2.60436, 0.0013143, -0.871851}, Vec3{3.60443, 5.71085e-05, -0.872724}, Vec3{4.60446, 3.10509e-06, -0.872761}},
        {0.744963, 0.250899, 0.129737, 0.0751343, 0.0253434},
        {0.000744963, 0.000250899, 0.000129737, 7.51343e-05, 2.53434e-05},
        0.744963, 0.000744963, 0.205903, 0},
    FrameBaseline{
        10.0,
        {Vec3{0, 0, 0}, Vec3{0.338976, 0.1615, -0.928561}, Vec3{1.08928, 0.116639, -1.58927}, Vec3{2.07332, 0.0243139, -1.74317}, Vec3{3.07299, 0.00280885, -1.76409}, Vec3{4.07303, 0.00037704, -1.76604}},
        {1.60524, 0.750787, 0.275004, 0.124645, 0.0389369},
        {0.00160524, 0.000750787, 0.000275004, 0.000124645, 3.89369e-05},
        1.60524, 0.00160524, 0.211529, 0},
    FrameBaseline{
        15.0,
        {Vec3{0, -0.5, 0}, Vec3{0.257344, -0.324335, -0.952698}, Vec3{0.662057, -0.114596, -1.84438}, Vec3{1.44136, 0.0275767, -2.45574}, Vec3{2.42673, 0.0168266, -2.62701}, Vec3{3.42636, 0.00499474, -2.65321}},
        {2.35645, 1.43462, 0.645051, 0.203673, 0.0476667},
        {0.00235645, 0.00143462, 0.000645051, 0.000203673, 4.76667e-05},
        2.35645, 0.00235645, 0.215133, 0},
    FrameBaseline{
        20.0,
        {Vec3{0, 0, 0}, Vec3{0.205112, -0.137401, -0.97236}, Vec3{0.4909, -0.173184, -1.93232}, Vec3{0.942872, -0.140924, -2.82523}, Vec3{1.77677, -0.0195807, -3.36461}, Vec3{2.76705, 0.00565808, -3.50217}},
        {3.21152, 2.23905, 1.29984, 0.516522, 0.108838},
        {0.00321152, 0.00223905, 0.00129984, 0.000516522, 0.000108838},
        3.21152, 0.00321152, 0.216634, 0},
    FrameBaseline{
        50.0,
        {Vec3{0, 0, 0}, Vec3{0.00827472, 0.137341, -0.995047}, Vec3{0.017682, 0.202812, -1.99638}, Vec3{0.0288936, 0.225919, -2.99856}, Vec3{0.0415177, 0.230715, -3.99998}, Vec3{0.0684084, 0.165741, -4.998}},
        {4.51484, 3.51462, 2.51106, 1.50621, 0.501541},
        {0.00451484, 0.00351462, 0.00251106, 0.00150621, 0.000501541},
        4.51484, 0.00451484, 0.15708, 0},
    FrameBaseline{
        100.0,
        {Vec3{0, 0, 0}, Vec3{4.77701e-08, -0.136787, -0.995158}, Vec3{1.02669e-07, -0.201735, -1.99657}, Vec3{1.70335e-07, -0.224453, -2.99882}, Vec3{2.38506e-07, -0.230286, -4.00031}, Vec3{4.11913e-07, -0.164406, -4.99864}},
        {4.51458, 3.51434, 2.51084, 1.50606, 0.501473},
        {0.00451458, 0.00351434, 0.00251084, 0.00150606, 0.000501473},
        4.51458, 0.00451458, 0.15708, 0},
}};

const MotionBaseline kSinusoidalDerAxialBaseline{{
    FrameBaseline{
        0.0,
        {Vec3{0, 0, 0}, Vec3{1, 0, 0}, Vec3{2, 0, 0}, Vec3{3, 0, 0}, Vec3{4, 0, 0}, Vec3{5, 0, 0}},
        {0, 0, 0, 0, 0},
        {0, 0, 0, 0, 0},
        0, 0, 0, 0},
    FrameBaseline{
        5.0,
        {Vec3{0, 0.5, 0}, Vec3{0.626884, 0.165987, -0.704941}, Vec3{1.60449, 0.0194299, -0.857605}, Vec3{2.60436, 0.00131434, -0.871851}, Vec3{3.60443, 5.7122e-05, -0.872724}, Vec3{4.60445, 3.1068e-06, -0.872761}},
        {0.74497, 0.25162, 0.129819, 0.0742575, 0.0246359},
        {0.00074497, 0.00025162, 0.000129819, 7.42575e-05, 2.46359e-05},
        0.74497, 0.00074497, 0.205892, 0},
    FrameBaseline{
        10.0,
        {Vec3{0, 0, 0}, Vec3{0.338975, 0.161499, -0.928559}, Vec3{1.08927, 0.116637, -1.58927}, Vec3{2.07331, 0.0243135, -1.74317}, Vec3{3.07299, 0.00280882, -1.76409}, Vec3{4.07302, 0.000377042, -1.76604}},
        {1.60282, 0.750103, 0.274216, 0.124273, 0.0388246},
        {0.00160282, 0.000750103, 0.000274216, 0.000124273, 3.88246e-05},
        1.60282, 0.00160282, 0.211528, 0},
    FrameBaseline{
        15.0,
        {Vec3{0, -0.5, 0}, Vec3{0.257343, -0.324335, -0.952697}, Vec3{0.662054, -0.114598, -1.84437}, Vec3{1.44135, 0.0275756, -2.45574}, Vec3{2.42672, 0.0168264, -2.62701}, Vec3{3.42636, 0.00499467, -2.65321}},
        {2.35496, 1.43314, 0.644687, 0.203474, 0.0476221},
        {0.00235496, 0.00143314, 0.000644687, 0.000203474, 4.76221e-05},
        2.35496, 0.00235496, 0.215133, 0},
    FrameBaseline{
        20.0,
        {Vec3{0, 0, 0}, Vec3{0.205111, -0.137401, -0.972359}, Vec3{0.490898, -0.173184, -1.93232}, Vec3{0.942869, -0.140925, -2.82523}, Vec3{1.77676, -0.0195815, -3.36461}, Vec3{2.76704, 0.00565778, -3.50217}},
        {3.21021, 2.23772, 1.29889, 0.516268, 0.108754},
        {0.00321021, 0.00223772, 0.00129889, 0.000516268, 0.000108754},
        3.21021, 0.00321021, 0.216634, 0},
    FrameBaseline{
        50.0,
        {Vec3{0, 0, 0}, Vec3{0.00827469, 0.137342, -0.995048}, Vec3{0.0176819, 0.202812, -1.99638}, Vec3{0.0288935, 0.225919, -2.99856}, Vec3{0.0415176, 0.230715, -3.99998}, Vec3{0.0684082, 0.165741, -4.99801}},
        {4.51537, 3.51504, 2.51139, 1.50643, 0.501696},
        {0.00451537, 0.00351504, 0.00251139, 0.00150643, 0.000501696},
        4.51537, 0.00451537, 0.15708, 0},
    FrameBaseline{
        100.0,
        {Vec3{0, 0, 0}, Vec3{4.77708e-08, -0.136787, -0.995159}, Vec3{1.0267e-07, -0.201735, -1.99657}, Vec3{1.70337e-07, -0.224453, -2.99882}, Vec3{2.38509e-07, -0.230286, -4.00031}, Vec3{4.11919e-07, -0.164406, -4.99864}},
        {4.51567, 3.51528, 2.51159, 1.50657, 0.501726},
        {0.00451567, 0.00351528, 0.00251159, 0.00150657, 0.000501726},
        4.51567, 0.00451567, 0.15708, 0},
}};

const MotionBaseline kSinusoidalDerBendingBaseline{{
    FrameBaseline{
        0.0,
        {Vec3{0, 0, 0}, Vec3{1, 0, 0}, Vec3{2, 0, 0}, Vec3{3, 0, 0}, Vec3{4, 0, 0}, Vec3{5, 0, 0}},
        {0, 0, 0, 0, 0},
        {0, 0, 0, 0, 0},
        0, 0, 0, 0},
    FrameBaseline{
        5.0,
        {Vec3{0, 0.5, 0}, Vec3{0.643568, 0.177107, -0.695002}, Vec3{1.61626, 0.0153583, -0.86291}, Vec3{2.61619, -0.00137273, -0.87343}, Vec3{3.61625, -0.000275769, -0.872865}, Vec3{4.61628, 1.22762e-05, -0.872763}},
        {0.733281, 0.242386, 0.120812, 0.0699188, 0.0233696},
        {0.000733281, 0.000242386, 0.000120812, 6.99188e-05, 2.33696e-05},
        0.733281, 0.000733281, 0.204317, 0.0621551},
    FrameBaseline{
        10.0,
        {Vec3{0, 0, 0}, Vec3{0.366782, 0.151489, -0.919652}, Vec3{1.10994, 0.120737, -1.5892}, Vec3{2.09201, 0.0219276, -1.75147}, Vec3{3.09177, -0.000525308, -1.76669}, Vec3{4.09181, -0.000852333, -1.76664}},
        {1.61789, 0.764295, 0.281206, 0.127526, 0.0404664},
        {0.00161789, 0.000764295, 0.000281206, 0.000127526, 4.04664e-05},
        1.61789, 0.00161789, 0.213727, 0.0302992},
    FrameBaseline{
        15.0,
        {Vec3{0, -0.5, 0}, Vec3{0.264341, -0.326495, -0.951182}, Vec3{0.684379, -0.120172, -1.83655}, Vec3{1.45604, 0.0254817, -2.45673}, Vec3{2.44014, 0.0181984, -2.63538}, Vec3{3.43978, 0.00197142, -2.65884}},
        {2.36029, 1.43972, 0.64932, 0.203809, 0.0470654},
        {0.00236029, 0.00143972, 0.00064932, 0.000203809, 4.70654e-05},
        2.36029, 0.00236029, 0.217315, 0.0252333},
    FrameBaseline{
        20.0,
        {Vec3{0, 0, 0}, Vec3{0.207634, -0.136134, -0.972007}, Vec3{0.497368, -0.173915, -1.93071}, Vec3{0.963724, -0.142861, -2.81624}, Vec3{1.79108, -0.0242686, -3.36622}, Vec3{2.77894, 0.00972784, -3.51851}},
        {3.21603, 2.24384, 1.30606, 0.525272, 0.114049},
        {0.00321603, 0.00224384, 0.00130606, 0.000525272, 0.000114049},
        3.21603, 0.00321603, 0.217884, 0.02351},
    FrameBaseline{
        50.0,
        {Vec3{0, 0, 0}, Vec3{0.00860762, 0.136747, -0.995127}, Vec3{0.018451, 0.20258, -1.99643}, Vec3{0.0299709, 0.22628, -2.9986}, Vec3{0.0431706, 0.228612, -4.00001}, Vec3{0.0712144, 0.167116, -4.99823}},
        {4.51553, 3.51515, 2.51153, 1.50652, 0.502},
        {0.00451553, 0.00351515, 0.00251153, 0.00150652, 0.000502},
        4.51553, 0.00451553, 0.15708, 0.00550146},
    FrameBaseline{
        100.0,
        {Vec3{0, 0, 0}, Vec3{5.51069e-08, -0.136216, -0.995237}, Vec3{1.18973e-07, -0.201559, -1.99662}, Vec3{1.94666e-07, -0.224977, -2.99886}, Vec3{2.74268e-07, -0.228492, -4.00036}, Vec3{4.71739e-07, -0.166132, -4.99892}},
        {4.51586, 3.51541, 2.51175, 1.50665, 0.502041},
        {0.00451586, 0.00351541, 0.00251175, 0.00150665, 0.000502041},
        4.51586, 0.00451586, 0.15708, 0.00559654},
}};

void runToEnd(DynamicsSolver& solver, const SolverCase& cfg, const std::string& label) {
    while (solver.state().time < cfg.t_end && solver.diagnostics().step_count < cfg.max_steps) {
        const StepResult result = solver.step();
        require(result.status == SolverStatus::Ok, label + " must accept every step");
    }
    require(solver.diagnostics().step_count == cfg.max_steps, label + " must run the expected step count");
    requireNear(solver.state().time, cfg.t_end, label + " final time", 1e-9);
}

void requireFiniteState(const SimulationState& state, const std::string& label) {
    for (std::size_t i = 0; i < state.nodeCount(); ++i) {
        require(std::isfinite(state.position[i].x) && std::isfinite(state.position[i].y) &&
                    std::isfinite(state.position[i].z),
                label + " node position must be finite");
        require(std::isfinite(state.velocity[i].x) && std::isfinite(state.velocity[i].y) &&
                    std::isfinite(state.velocity[i].z),
                label + " node velocity must be finite");
    }
    for (double tension : state.tension) {
        require(std::isfinite(tension), label + " tension must be finite");
    }
    for (double strain : state.strain) {
        require(std::isfinite(strain), label + " strain must be finite");
    }
}

void requireTensionMatchesCurrentStrain(const SimulationState& state, const std::string& label) {
    for (std::size_t e = 0; e < state.edgeCount(); ++e) {
        const double expected = std::max(0.0, state.edge_EA[e] * state.strain[e]);
        requireNear(state.tension[e], expected, label + " current tension/strain edge " + std::to_string(e), 1e-10);
    }
}

double maxSpeed(const SimulationState& state) {
    double value = 0.0;
    for (const Vec3& velocity : state.velocity) {
        value = std::max(value, velocity.norm());
    }
    return value;
}

double maxValue(const std::vector<double>& values) {
    return values.empty() ? 0.0 : *std::max_element(values.begin(), values.end());
}

double maxVecNorm(const std::vector<Vec3>& values) {
    double value = 0.0;
    for (const Vec3& item : values) {
        value = std::max(value, item.norm());
    }
    return value;
}

SolverCase sinusoidalRunCase() {
    SolverCase cfg = baseRunCaseMotionCase();
    cfg.tow_point_motion = TowPointMotionKind::Sinusoidal;
    cfg.tow_point_motion_amplitude = {0.0, 0.5, 0.0};
    cfg.tow_point_motion_frequency_hz = 0.05;
    return cfg;
}

void requireFrameMatchesBaseline(
    const SimulationState& state,
    const FrameBaseline& expected,
    const std::string& label) {
    requireNear(state.time, expected.time, label + " time", 1e-9);
    for (std::size_t i = 0; i < kBaselineNodeCount; ++i) {
        requireNearVec(state.position[i], expected.position[i], label + " node position " + std::to_string(i), 5e-5);
    }
    for (std::size_t e = 0; e < kBaselineEdgeCount; ++e) {
        requireNear(state.tension[e], expected.tension[e], label + " edge tension " + std::to_string(e), 5e-5);
        requireNear(state.strain[e], expected.strain[e], label + " edge strain " + std::to_string(e), 5e-8);
    }
    requireNear(maxValue(state.tension), expected.max_tension, label + " max tension", 5e-5);
    requireNear(maxValue(state.strain), expected.max_strain, label + " max strain", 5e-8);
    requireNear(maxSpeed(state), expected.max_speed, label + " max speed", 5e-5);
    requireNear(maxVecNorm(state.bending_force), expected.max_bending_force, label + " max bending force", 5e-5);
    requireTensionMatchesCurrentStrain(state, label);
}

void runAndCheckSampledBaseline(
    DynamicsSolver& solver,
    const SolverCase& cfg,
    const MotionBaseline& baseline,
    const std::string& label) {
    for (const FrameBaseline& expected : baseline) {
        const int target_step = static_cast<int>(std::llround(expected.time / cfg.dt));
        while (solver.diagnostics().step_count < target_step) {
            const StepResult result = solver.step();
            require(result.status == SolverStatus::Ok, label + " must accept every sampled-baseline step");
        }
        requireFrameMatchesBaseline(solver.state(), expected, label);
    }
    require(solver.diagnostics().step_count == cfg.max_steps, label + " must reach the final sampled frame");
}

double maxFramePositionDiff(const FrameBaseline& a, const FrameBaseline& b) {
    double value = 0.0;
    for (std::size_t i = 0; i < kBaselineNodeCount; ++i) {
        value = std::max(value, (a.position[i] - b.position[i]).norm());
    }
    return value;
}

void testSinusoidalSampledBaselines() {
    SolverCase centerline_cfg = sinusoidalRunCase();
    centerline_cfg.element_model = ElementModelKind::CenterlineLumped;
    centerline_cfg.integrator = IntegratorKind::SemiImplicitEuler;
    auto centerline = makeRunCaseLikeMotionSolver(
        centerline_cfg,
        std::make_unique<CenterlineLumpedModel>(),
        std::make_unique<SemiImplicitEulerIntegrator>());
    runAndCheckSampledBaseline(centerline, centerline_cfg, kSinusoidalCenterlineBaseline, "centerline sinusoidal sampled baseline");

    SolverCase axial_cfg = sinusoidalRunCase();
    axial_cfg.element_model = ElementModelKind::DerAxial;
    axial_cfg.integrator = IntegratorKind::ImexAxial;
    auto axial = makeRunCaseLikeMotionSolver(
        axial_cfg,
        std::make_unique<DerAxialModel>(),
        std::make_unique<ImexAxialIntegrator>());
    runAndCheckSampledBaseline(axial, axial_cfg, kSinusoidalDerAxialBaseline, "der axial sinusoidal sampled baseline");

    SolverCase bending_cfg = sinusoidalRunCase();
    bending_cfg.element_model = ElementModelKind::DerAxialBending;
    bending_cfg.integrator = IntegratorKind::ImexAxial;
    auto bending = makeRunCaseLikeMotionSolver(
        bending_cfg,
        std::make_unique<DerAxialBendingModel>(),
        std::make_unique<ImexAxialIntegrator>());
    runAndCheckSampledBaseline(bending, bending_cfg, kSinusoidalDerBendingBaseline, "der axial bending sinusoidal sampled baseline");
}

void testSinusoidalCenterlineAndDerAxialStayComparable() {
    for (std::size_t frame = 0; frame < kBaselineFrameCount; ++frame) {
        const double position_diff =
            maxFramePositionDiff(kSinusoidalCenterlineBaseline[frame], kSinusoidalDerAxialBaseline[frame]);
        require(position_diff <= 0.005, "centerline and der axial sinusoidal shapes should remain comparable");

        const double centerline_tension = kSinusoidalCenterlineBaseline[frame].max_tension;
        const double der_tension = kSinusoidalDerAxialBaseline[frame].max_tension;
        if (std::max(centerline_tension, der_tension) > 1e-12) {
            const double rel_diff =
                std::abs(centerline_tension - der_tension) / std::max(centerline_tension, 1e-12);
            require(rel_diff <= 0.20, "centerline and der axial sinusoidal max tension should remain same order");
        }
    }
}

void testConstantVelocityBoundaryKinematics() {
    SolverCase cfg;
    cfg.boundary = BoundaryConditionKind::PrescribedMotion;
    cfg.tow_point_motion = TowPointMotionKind::ConstantVelocity;
    cfg.tow_point_position = {1.0, 2.0, 3.0};
    cfg.tow_point_velocity = {0.5, -0.25, 0.1};

    SimulationState state;
    state.resizeNodes(1);

    PrescribedTowPointBoundary boundary(cfg);
    boundary.markConstrainedDofs(state);
    const bool changed = boundary.syncKnownDofs(state, 2.0);
    boundary.prepareStepKnownDofs(state, 2.0, 0.4);

    require(changed, "prescribed boundary must update node state");
    require(state.constrained[0] == 1, "prescribed tow point must constrain node 0");
    requireNearVec(state.position[0], {2.0, 1.5, 3.2}, "constant velocity position");
    requireNearVec(state.velocity[0], {0.5, -0.25, 0.1}, "constant velocity velocity");
    requireNearVec(state.acceleration[0], {}, "constant velocity acceleration");
    requireNearVec(state.constrained_displacement[0], {0.2, -0.1, 0.04}, "known step displacement");
}

void testSinusoidalBoundaryKinematics() {
    SolverCase cfg;
    cfg.boundary = BoundaryConditionKind::PrescribedMotion;
    cfg.tow_point_motion = TowPointMotionKind::Sinusoidal;
    cfg.tow_point_motion_amplitude = {2.0, 0.0, 0.0};
    cfg.tow_point_motion_frequency_hz = 0.25;

    PrescribedTowPointBoundary boundary(cfg);
    const TowPointKinematics k = boundary.evaluate(1.0);

    requireNearVec(k.position, {2.0, 0.0, 0.0}, "sinusoidal position", 1e-12);
    require(std::abs(k.velocity.x) < 1e-12, "sinusoidal velocity should be zero at quarter period");
    requireNear(k.acceleration.x, -2.0 * std::pow(2.0 * 3.14159265358979323846 * 0.25, 2.0),
                "sinusoidal acceleration", 1e-12);
}

void testCsvBoundaryKinematics() {
    const std::filesystem::path path = std::filesystem::temp_directory_path() / "dynamics_solver_tow_trajectory_test.csv";
    {
        std::ofstream out(path);
        out << "time,x,y,z\n";
        out << "0,0,0,0\n";
        out << "1,1,0,0\n";
        out << "2,1,1,0\n";
    }

    SolverCase cfg;
    cfg.boundary = BoundaryConditionKind::PrescribedMotion;
    cfg.tow_point_motion = TowPointMotionKind::Table;
    cfg.tow_point_motion_csv = path.string();

    PrescribedTowPointBoundary boundary(cfg);
    const TowPointKinematics mid_first = boundary.evaluate(0.5);
    const TowPointKinematics mid_second = boundary.evaluate(1.5);

    requireNearVec(mid_first.position, {0.5, 0.0, 0.0}, "csv first segment position");
    requireNearVec(mid_first.velocity, {1.0, 0.0, 0.0}, "csv first segment velocity");
    requireNearVec(mid_first.acceleration, {}, "csv fallback acceleration");
    requireNearVec(mid_second.position, {1.0, 0.5, 0.0}, "csv second segment position");
    requireNearVec(mid_second.velocity, {0.0, 1.0, 0.0}, "csv second segment velocity");

    std::filesystem::remove(path);
}

void testImexUsesKnownConstrainedDisplacement() {
    SolverCase cfg;
    cfg.dt = 1.0;
    cfg.line.EA = 100.0;

    SimulationState state;
    state.resizeNodes(2);
    state.resizeEdges(1);
    state.position[0] = {0.0, 0.0, 0.0};
    state.position[1] = {1.0, 0.0, 0.0};
    state.edge_i[0] = 0;
    state.edge_j[0] = 1;
    state.rest_length[0] = 1.0;
    state.edge_EA[0] = 100.0;
    state.inverse_mass[0] = 0.0;
    state.inverse_mass[1] = 1.0;
    state.mass_inertia[1] = 1.0;
    state.constrained[0] = 1;
    state.constrained_displacement[0] = {0.1, 0.0, 0.0};
    state.markKinematicsDirty();

    ForceBuffer external;
    external.resize(2);
    DerAxialModel model;
    ImexAxialIntegrator integrator;
    const StepResult result = integrator.step(cfg, state, external, model, cfg.dt);

    require(result.status == SolverStatus::Ok, "imex step with known boundary displacement must succeed");
    require(state.position[1].x > 1.05, "known tow point displacement must pull the free node");
    require(state.position[1].x < 1.1, "free node displacement should remain below prescribed tow displacement");
}

void runAndRequireTowPointTracking(DynamicsSolver& solver, const SolverCase& cfg) {
    while (solver.state().time < cfg.t_end && solver.diagnostics().step_count < cfg.max_steps) {
        const StepResult result = solver.step();
        require(result.status == SolverStatus::Ok, "motion boundary combo step must succeed");
    }

    const double time = solver.state().time;
    const Vec3 expected = cfg.tow_point_position + cfg.tow_point_velocity * time;
    requireNearVec(solver.state().position[0], expected, "tow point final position", 1e-12);
    requireNearVec(solver.state().velocity[0], cfg.tow_point_velocity, "tow point final velocity", 1e-12);
}

void testMotionBoundaryCombinationMatrix() {
    const SolverCase cfg = baseMotionCase();

    auto centerline = makeMotionSolver(
        cfg,
        std::make_unique<CenterlineLumpedModel>(),
        std::make_unique<SemiImplicitEulerIntegrator>());
    runAndRequireTowPointTracking(centerline, cfg);

    auto axial = makeMotionSolver(
        cfg,
        std::make_unique<DerAxialModel>(),
        std::make_unique<ImexAxialIntegrator>());
    runAndRequireTowPointTracking(axial, cfg);

    auto bending = makeMotionSolver(
        cfg,
        std::make_unique<DerAxialBendingModel>(),
        std::make_unique<ImexAxialIntegrator>());
    runAndRequireTowPointTracking(bending, cfg);
}

void testConstantVelocityRunCase100s() {
    SolverCase cfg = baseRunCaseMotionCase();
    cfg.element_model = ElementModelKind::DerAxial;
    cfg.integrator = IntegratorKind::ImexAxial;
    cfg.tow_point_motion = TowPointMotionKind::ConstantVelocity;
    cfg.tow_point_velocity = {0.2, 0.0, 0.0};

    auto solver = makeRunCaseLikeMotionSolver(
        cfg,
        std::make_unique<DerAxialModel>(),
        std::make_unique<ImexAxialIntegrator>());
    runToEnd(solver, cfg, "constant velocity 100s motion boundary case");

    requireNearVec(solver.state().position[0], {20.0, 0.0, 0.0}, "constant velocity 100s tow point position", 1e-9);
    requireNearVec(solver.state().velocity[0], {0.2, 0.0, 0.0}, "constant velocity 100s tow point velocity", 1e-12);
    requireFiniteState(solver.state(), "constant velocity 100s motion boundary case");
    requireTensionMatchesCurrentStrain(solver.state(), "constant velocity 100s motion boundary case");
    require(!solver.state().tension.empty(), "constant velocity 100s case must produce tension diagnostics");
}

void testSinusoidalRunCase100s() {
    SolverCase cfg = baseRunCaseMotionCase();
    cfg.element_model = ElementModelKind::DerAxialBending;
    cfg.integrator = IntegratorKind::ImexAxial;
    cfg.tow_point_motion = TowPointMotionKind::Sinusoidal;
    cfg.tow_point_motion_amplitude = {0.0, 0.5, 0.0};
    cfg.tow_point_motion_frequency_hz = 0.05;
    cfg.line.EI = 0.05;

    auto solver = makeRunCaseLikeMotionSolver(
        cfg,
        std::make_unique<DerAxialBendingModel>(),
        std::make_unique<ImexAxialIntegrator>());
    runToEnd(solver, cfg, "sinusoidal 100s motion boundary case");

    PrescribedTowPointBoundary boundary(cfg);
    const TowPointKinematics expected = boundary.evaluate(solver.state().time);
    requireNearVec(solver.state().position[0], expected.position, "sinusoidal 100s tow point position", 1e-9);
    requireNearVec(solver.state().velocity[0], expected.velocity, "sinusoidal 100s tow point velocity", 1e-9);
    requireFiniteState(solver.state(), "sinusoidal 100s motion boundary case");
    requireTensionMatchesCurrentStrain(solver.state(), "sinusoidal 100s motion boundary case");
    require(!solver.state().bending_force.empty(), "sinusoidal 100s case must produce bending diagnostics");
}

}  // namespace

int main() {
    testConstantVelocityBoundaryKinematics();
    testSinusoidalBoundaryKinematics();
    testCsvBoundaryKinematics();
    testImexUsesKnownConstrainedDisplacement();
    testMotionBoundaryCombinationMatrix();
    testConstantVelocityRunCase100s();
    testSinusoidalRunCase100s();
    testSinusoidalSampledBaselines();
    testSinusoidalCenterlineAndDerAxialStayComparable();
    std::cout << "dynamics_solver_motion_boundary_tests_ok\n";
    return 0;
}
