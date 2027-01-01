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
void check(bool ok, const char* message) {
    if (!ok) { std::cerr << message << '\n'; std::exit(1); }
}
void near(double a, double b, double tolerance, const char* message) {
    if (!std::isfinite(a) || !std::isfinite(b) || std::abs(a-b) > tolerance) {
        std::cerr << a << " != " << b << " : "; check(false, message);
    }
}
void near(Vec3 a, Vec3 b, double tolerance, const char* message) {
    near((a-b).norm(), 0, tolerance, message);
}
SolverCase config() {
    SolverCase c;
    c.element_model = ElementModelKind::DerAxial;
    c.integrator = IntegratorKind::ImexAxial;
    c.topology = TopologyMode::PayoutRetrieval;
    c.line_length = 3; c.ds = .5; c.dt = .001; c.t_end = .25; c.max_steps = 100000;
    c.payout_material_transport_enabled = true;
    c.payout_event_substepping_enabled = true;
    c.payout_initial_first_edge_length = c.payout_min_first_edge_length = .25;
    c.payout_speed = .05;
    c.line.mass_per_length = 1; c.line.EA = 10000;
    c.line.wet_weight_per_length = c.line.damping_per_length = 0;
    c.line.Cd_n = c.line.Cd_t = 0;
    return c;
}
DynamicsSolver solver(SolverCase c, SimulationState state,
                      std::unique_ptr<BoundaryCondition> boundary = nullptr) {
    ForceAssembler f;
    f.addModel(std::make_unique<NodalExternalForce>());
    f.addModel(std::make_unique<SpringDamperForce>());
    std::unique_ptr<LineTopology> topology;
    if (c.topology == TopologyMode::PayoutRetrieval) topology = std::make_unique<PayoutRetrievalTopology>();
    else topology = std::make_unique<FixedLengthTopology>();
    if (!boundary) boundary = std::make_unique<FixedTowPointBoundary>(c.tow_point_position);
    return DynamicsSolver(c, std::move(state), std::move(topology), std::make_unique<UniformPropertyField>(),
        std::make_unique<ConstantEnvironmentField>(Vec3{}), std::move(boundary),
        std::make_unique<DerAxialModel>(), std::make_unique<ImexAxialIntegrator>(), std::move(f));
}
class AcceleratingTrajectory final : public TowPointTrajectory {
public:
    explicit AcceleratingTrajectory(Vec3 acceleration = {0,0,2}) : acceleration_(acceleration) {}
    TowPointKinematics evaluate(double t) const override {
        TowPointKinematics k;
        k.position = acceleration_*(.5*t*t); k.velocity = acceleration_*t; k.acceleration = acceleration_;
        return k;
    }
private:
    Vec3 acceleration_;
};

void testMotion() {
    // No axial force: M11*a1 + M10*a0 = 0 gives a1 = -a0/2.
    for (bool nonlinear : {false, true}) for (bool consistent : {false, true}) {
        auto c = config(); c.topology = TopologyMode::FixedLength;
        c.payout_material_transport_enabled = false;
        c.consistent_mass_enabled = consistent; c.imex_axial_nonlinear_enabled = nonlinear;
        c.line_length = c.ds = 1; c.line.EA = 0; c.dt = .01; c.t_end = .1;
        auto run = solver(c, makeFixedLengthInitialState(c),
            std::make_unique<PrescribedTowPointBoundary>(std::make_unique<AcceleratingTrajectory>()));
        check(run.run().status == SolverStatus::Ok, "accelerating boundary solve");
        const double a = consistent ? -1.0 : 0.0;
        near(run.state().velocity[1].z, a*c.t_end, 1e-11, "known acceleration enters off-diagonal mass exactly");
        near(run.state().position[1].z, .5*a*c.t_end*(c.t_end+c.dt), 1e-11,
             "free node keeps backward Euler position update");
        near(run.state().acceleration[0].z, 2, 1e-12, "boundary retains analytic acceleration");
    }
    for (bool nonlinear : {false,true}) {
        auto c = config(); c.topology = TopologyMode::FixedLength;
        c.payout_material_transport_enabled = false; c.consistent_mass_enabled = true;
        c.imex_axial_nonlinear_enabled = nonlinear;
        c.line_length = c.ds = 1; c.line.EA = 1000; c.dt = c.t_end = .01;
        const double a0 = -2, dx0 = .5*a0*c.dt*c.dt;
        const double dx1 = (c.line.EA*dx0-a0/6)/(1/(3*c.dt*c.dt)+c.line.EA);
        auto run = solver(c,makeFixedLengthInitialState(c),
            std::make_unique<PrescribedTowPointBoundary>(std::make_unique<AcceleratingTrajectory>(Vec3{a0,0,0})));
        check(run.run().status == SolverStatus::Ok,"accelerating boundary with taut edge");
        near(run.state().position[1].x,1+dx1,1e-11,"known acceleration and stiffness displacement are independent");
        near(run.state().tension[0],c.line.EA*(dx1-dx0),1e-8,"tension retains geometric boundary coupling");
    }
    // Independent RK4 solution of the one-element moving-domain ODE, h=1.25e-5.
    // L=.5+.05t, a1=3F1/(rho L)-a0/2-u(v1-v0)/L+u^2(x1-x0)/L^2.
    const Vec3 reference_position{.500152439024388, 0, .029911110429629413};
    const Vec3 reference_velocity{.0012046400951814394, 0, .32099720580486885};
    double previous_error = 1;
    for (double dt : {.002, .001, .0005}) {
        auto c = config(); c.line_length = c.ds = 1;
        c.payout_initial_first_edge_length = .5; c.dt = dt;
        c.tow_point_motion = TowPointMotionKind::Sinusoidal;
        c.tow_point_motion_amplitude = {0, 0, .1}; c.tow_point_motion_frequency_hz = 1;
        auto run = solver(c, makePayoutRetrievalInitialState(c), std::make_unique<PrescribedTowPointBoundary>(c));
        check(run.run().status == SolverStatus::Ok, "payout with accelerating tow point");
        const double error = (run.state().velocity[1]-reference_velocity).norm();
        near(run.state().position[1], reference_position, .001, "payout position agrees with independent ODE");
        check(error < .001 && error < .7*previous_error, "payout velocity converges to independent ODE");
        check(run.diagnostics().material_momentum_balance_error < .001, "moving boundary momentum balance");
        std::cout << "motion dt=" << dt << " velocity_error=" << error << '\n';
        previous_error = error;
    }
}

void testLoads() {
    auto c = config();
    auto s = makePayoutRetrievalInitialState(c);
    const std::size_t tip = s.nodeCount()-1;
    NodalForceSpec tip_force; tip_force.node = static_cast<int>(tip); tip_force.force = {0,0,-5};
    NodalForceSpec middle_force; middle_force.node = 3; middle_force.force = {0,2,0};
    NodalForceSpec inlet_force; inlet_force.node = 0; inlet_force.force = {1,0,0};
    NodalForceSpec invalid_force; invalid_force.node = static_cast<int>(s.nodeCount()); invalid_force.force = {100,0,0};
    c.nodal_forces = {tip_force, middle_force, inlet_force, invalid_force};
    SpringDamperSpec spring; spring.node = static_cast<int>(tip); spring.anchor = s.position.back();
    spring.stiffness = 100;
    auto invalid_spring = spring; invalid_spring.node = static_cast<int>(s.nodeCount());
    c.spring_dampers = {spring,invalid_spring};
    const Vec3 original_tip = s.position.back();
    PayoutRetrievalTopology topology;
    ConstantEnvironmentField environment(Vec3{});
    NodalExternalForce load; SpringDamperForce connector;
    auto verify = [&](std::size_t releases) {
        ForceBuffer f; f.resize(s.nodeCount()); load.addForces(c,s,environment,f);
        near(f.values.back(), {0,0,-5}, 1e-12, "tip load stays on same material node");
        near(f.values[3+releases], {0,2,0}, 1e-12, "interior load stays on same material node");
        near(f.values[0], {1,0,0}, 1e-12, "inlet load stays on geometric boundary");
        for (std::size_t i=1; i<=releases; ++i) near(f.values[i], {}, 1e-12, "new nodes inherit no attachment");
        ForceBuffer sf; sf.resize(s.nodeCount()); connector.addForces(c,s,environment,sf);
        for (const auto& value : sf.values) near(value, {}, 1e-12, "remesh cannot stretch tip spring");
        auto shifted = s; shifted.position.back().z -= .02;
        sf.resize(s.nodeCount()); connector.addForces(c,shifted,environment,sf);
        near(sf.values.back(), {0,0,2}, 1e-12, "spring responds at original attachment");
        for (std::size_t i=0; i+1<s.nodeCount(); ++i) near(sf.values[i], {}, 1e-12, "spring must not migrate");
        const auto summary = computeExternalLoadSummary(c,shifted);
        near(summary.nodal_total,{1,2,-5},1e-12,"load diagnostics use stable attachments");
        near(summary.spring_total,{0,0,2},1e-12,"spring diagnostics use stable attachments");
    };
    verify(0);
    for (std::size_t i=1; i<=3; ++i) {
        s.rest_length[0] = .75;
        s.position[0] = s.position[1]-Vec3{.75,0,0};
        check(topology.updateActiveSet(c,s,0) && topology.finalizeStep(c,s,0), "release with attachments");
        near(s.position.back(), original_tip, 1e-12, "remesh preserves tip position");
        verify(i);
    }
    auto retrieval = c;
    retrieval.payout_material_transport_enabled = false;
    retrieval.payout_speed = -.05;
    for (std::size_t remaining : {2u,1u,0u}) {
        s.rest_length[0] = .25;
        check(topology.updateActiveSet(retrieval,s,0) && topology.finalizeStep(retrieval,s,0),
              "retrieve unattached newly released node");
        verify(remaining);
    }
    // Retrieval of a node carrying an attachment has no defined deck-side model.
    // Fail transactionally rather than silently deleting or transferring its load.
    for (bool spring_attachment : {false,true}) {
        c = config(); c.payout_material_transport_enabled = false; c.payout_speed = -.05;
        c.payout_initial_first_edge_length = .251; c.dt = .01; c.t_end = .1;
        if (spring_attachment) {
            SpringDamperSpec blocked; blocked.node = 1; blocked.stiffness = 1;
            blocked.anchor = {.251,0,0}; c.spring_dampers = {blocked};
        } else {
            NodalForceSpec blocked; blocked.node = 1; blocked.force = {0,0,-1}; c.nodal_forces = {blocked};
        }
        auto run = solver(c,makePayoutRetrievalInitialState(c));
        StepResult result;
        while (run.state().time < c.t_end) {
            const auto before = run.state(); result = run.step();
            if (result.status == SolverStatus::Failed) {
                near(run.state().time,before.time,0,"loaded retrieval failure keeps accepted time");
                check(run.state().nodeCount()==before.nodeCount(), "loaded retrieval failure keeps nodes");
                check(run.state().node_id==before.node_id, "loaded retrieval failure keeps identities");
                break;
            }
        }
        check(result.status == SolverStatus::Failed && result.message.find("attached") != std::string::npos,
              "retrieving attached node must be explicit failure");
    }
}

void testEvents() {
    for (bool material : {false,true}) {
        auto c = config(); c.line.EA = 0; c.payout_speed = 1; c.dt = 1; c.t_end = 2;
        c.payout_material_transport_enabled = material;
        auto run = solver(c,makePayoutRetrievalInitialState(c));
        int events = 0;
        while (run.state().time < c.t_end) {
            check(run.step().status == SolverStatus::Ok, "zero EA multi-event solve");
            near(run.state().payout_deployed_length,2.75+run.state().time,1e-10,"zero EA preserves payout integral");
            if (run.state().payout_node_release_count != events) {
                ++events;
                near(run.state().time,.5*events,1e-10,"zero EA events remain time aligned");
            }
        }
        check(events==4,"zero EA resolves all four events");
        near(run.state().payout_deployed_length,4.75,1e-10,"zero EA final reference length");
    }
    // Legacy, non-substepped topology must preserve length even if one update spans several nodes.
    auto c = config(); c.payout_material_transport_enabled = false; c.payout_event_substepping_enabled = false;
    c.line.EA = 0; c.payout_speed = 1;
    auto s = makePayoutRetrievalInitialState(c);
    PayoutRetrievalTopology topology;
    check(topology.updateActiveSet(c,s,2),"coarse direct topology update");
    near(s.payout_deployed_length,4.75,1e-10,"unresolved exposed length must not be clamped away");
    check(s.payout_node_release_count==4,"coarse topology handles multiple releases");
}
} // namespace
int main(int argc, char** argv) {
    check(argc==2,"select motion, loads, or events");
    const std::string group=argv[1];
    if (group=="motion") testMotion();
    else if (group=="loads") testLoads();
    else if (group=="events") testEvents();
    else check(false,"unknown test group");
    std::cout << "payout_review_" << group << "_ok\n";
}
