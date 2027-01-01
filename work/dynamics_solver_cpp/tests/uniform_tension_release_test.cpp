#include <algorithm>
#include <cmath>
#include <iomanip>
#include <iostream>
#include <memory>
#include <stdexcept>

#include "dynamics_solver/dynamics_solver.h"
#include "dynamics_solver/model/der_axial_model.h"
#include "dynamics_solver/model/line_inertia.h"
#include "dynamics_solver/model/payout_retrieval_topology.h"
#include "dynamics_solver/model/uniform_property_field.h"
#include "dynamics_solver/physics/basic_force_models.h"
#include "dynamics_solver/physics/constant_environment_field.h"
#include "dynamics_solver/physics/fixed_tow_point_boundary.h"
#include "dynamics_solver/time/imex_axial.h"

using namespace dynamics_solver;

namespace {
void check(bool ok, const char* why) {
    if (!ok) throw std::runtime_error(why);
}

void close(double value, double expected, double tol, const char* why) {
    if (!(std::abs(value-expected)<=tol)) {
        std::cerr << std::setprecision(16) << why << ": got " << value << ", expected " << expected << '\n';
        throw std::runtime_error(why);
    }
}

// Acts only on the newly inserted node. This probe ensures the production mapping
// sees the registered ForceAssembler models, not a hard-coded list of cable forces.
class InsertionLoad final : public ForceModel {
public:
    InsertionLoad(size_t n,double f) : nodes(n),load(f) {}
    void addForces(const SolverCase&,const SimulationState& s,const EnvironmentField&,ForceBuffer& b) override {
        if (s.nodeCount()==nodes+1) b.values[1].x+=load;
    }
private:
    size_t nodes;
    double load;
};

void uniformTensionRelease(double probe=0.) {
    constexpr double T=2., tension_tol=1e-8, speed_tol=1e-9, position_tol=1e-12;
    SolverCase c;
    c.topology=TopologyMode::PayoutRetrieval;
    c.integrator=IntegratorKind::ImexAxial;
    c.element_model=ElementModelKind::DerAxial;
    c.consistent_mass_enabled=c.imex_axial_nonlinear_enabled=c.payout_material_transport_enabled=true;
    c.release_split_policy=ReleaseSplitPolicy::LoadBalanced;
    c.payout_event_substepping_enabled=true;
    c.line_length=2.5; c.ds=.5; c.payout_min_first_edge_length=.25; c.payout_speed=0;
    c.line.EA=10000; c.line.mass_per_length=.5;
    c.line.EI=c.line.wet_weight_per_length=c.line.damping_per_length=c.line.Cd_t=c.line.Cd_n=0;
    c.dt=.0001; c.t_end=.2+c.dt; c.max_steps=10000;
    auto s=makePayoutRetrievalInitialState(c);
    const auto initial_nodes=s.nodeCount();
    c.nodal_forces.push_back({s.node_id.back(),{T,0,0},{}});
    auto topology=std::make_unique<PayoutRetrievalTopology>();

    // Stage exactly one geometrical split at its threshold; no payout or impulse.
    s.rest_length[0]=.75;
    double arc=0;
    for (size_t e=0;e<s.edgeCount();++e) {
        arc+=s.rest_length[e];
        s.position[e+1]={arc*(1+T/c.line.EA),0,0};
    }
    s.markKinematicsDirty();
    UniformPropertyField properties;
    DerAxialModel axial;
    auto refresh=[&](SimulationState& state) {
        properties.updateEdgeProperties(c,state);
        SolverDiagnostics diagnostics;
        axial.updateDiagnostics(c,state,diagnostics);
    };
    refresh(s);
    for (double value:s.tension) close(value,T,tension_tol,"unequal initial tension");
    const double parent=s.tension.front();
    const Vec3 expected=s.position[0]+(s.position[1]-s.position[0])*(.25/.75);
    ForceAssembler forces;
    forces.addModel(std::make_unique<NodalExternalForce>());
    if (probe!=0) forces.addModel(std::make_unique<InsertionLoad>(initial_nodes,probe));
    DynamicsSolver solver(c,std::move(s),std::move(topology),std::make_unique<UniformPropertyField>(),
        std::make_unique<ConstantEnvironmentField>(Vec3{}),std::make_unique<FixedTowPointBoundary>(Vec3{}),
        std::make_unique<DerAxialModel>(),std::make_unique<ImexAxialIntegrator>(),std::move(forces));
    const auto first=solver.step();
    check(first.status==SolverStatus::Ok && solver.diagnostics().topology_event_count==1 &&
          solver.state().nodeCount()==initial_nodes+1,"not a single production release");
    const auto& d=solver.diagnostics();
    const auto& split=solver.state();
    close(split.rest_length[0],.25,position_tol,"near reference length");
    close(split.rest_length[1],.50,position_tol,"far reference length");
    close(d.release_parent_tension,parent,tension_tol,"production parent tension");
    const double shift=d.release_split_shift, left=split.tension[0], right=split.tension[1];
    if (probe==.06) {
        check(d.release_split_result=="load-balanced","ignored nonzero assembled load");
        close(shift,1e-6,position_tol,"expected extra shift under probe load");
        close(left,2.04,tension_tol,"loaded near child"); close(right,1.98,tension_tol,"loaded far child");
        return;
    }
    check(d.release_split_result==(probe==0 ? "already-balanced" : "fallback-slack"),"incorrect split outcome");
    close(shift,0,position_tol,"unexpected extra shift");
    close((split.position[1]-expected).norm(),0,position_tol,"new node not at proportional split");
    close(left,parent,tension_tol,"near child tension jump");
    close(right,parent,tension_tol,"far child tension jump");
    if (probe!=0) return;
    const auto equilibrium=split.position;
    const double event_time=split.time;
    double peak_T=0,peak_v=0,peak_dx=0;
    auto inspect=[&] {
        const auto& state=solver.state();
        check(state.nodeCount()==equilibrium.size(),"another topology change");
        for (double value:state.tension) {
            close(value,T,tension_tol,"tension excursion");
            peak_T=std::max(peak_T,std::abs(value-T));
        }
        for (size_t i=0;i<state.nodeCount();++i) {
            const double v=state.velocity[i].norm(),dx=(state.position[i]-equilibrium[i]).norm();
            close(v,0,speed_tol,"spurious velocity"); close(dx,0,position_tol,"spurious displacement");
            peak_v=std::max(peak_v,v); peak_dx=std::max(peak_dx,dx);
        }
    };
    inspect();
    while (solver.state().time<c.t_end) {
        const auto step=solver.step();
        check(step.status==SolverStatus::Ok && step.dt>0,"IMEX step failed");
        inspect();
    }
    close(solver.state().time,c.t_end,1e-12,"incomplete observation window");
    check(solver.diagnostics().topology_event_count==1,"unexpected subsequent event");
    check(solver.state().time-event_time>=.2-1e-12,"short post-event window");
    std::cout << std::setprecision(12) << "parent_N=" << parent << " children_N=" << left << "," << right
              << " extra_shift_m=" << shift << " peak_abs_T_minus_2_N=" << peak_T
              << " peak_speed_m_s=" << peak_v << " peak_displacement_m=" << peak_dx
              << " window_s=" << solver.state().time-event_time << " accepted_steps=" << solver.diagnostics().step_count << '\n';
}
void uniformTensionRetrieval(RetrievalMergePolicy policy) {
    constexpr double T = 2.;
    SolverCase c;
    c.topology = TopologyMode::PayoutRetrieval;
    c.integrator = IntegratorKind::ImexAxial;
    c.element_model = ElementModelKind::DerAxial;
    c.payout_event_substepping_enabled = c.payout_material_transport_enabled = c.bidirectional_transport_enabled = true;
    c.retrieval_merge_policy = policy;
    c.line_length = 2.5; c.ds = .5;
    c.payout_initial_first_edge_length = c.payout_min_first_edge_length = .25;
    c.line.EA = 10000; c.line.mass_per_length = .5;
    c.line.EI = c.line.wet_weight_per_length = c.line.damping_per_length = c.line.Cd_t = c.line.Cd_n = 0;
    c.dt = .0001; c.t_end = .2 + c.dt; c.max_steps = 10000;
    auto s = makePayoutRetrievalInitialState(c);
    c.nodal_forces.push_back({s.node_id.back(), {T,0,0}, {}});
    for (auto& p : s.position) p = p * (1 + T/c.line.EA);
    s.markKinematicsDirty();
    auto expected = s.position;
    auto ids = s.node_id;
    expected.erase(expected.begin()+1);
    ids.erase(ids.begin()+1);
    const double wet_length = s.payout_deployed_length;
    auto topology = std::make_unique<PayoutRetrievalTopology>();
    // Queue the real coarsening at its threshold without advancing material.
    // The solver itself sees u=0 throughout, including both event audits.
    auto trigger = c;
    trigger.payout_speed = -.05;
    check(topology->stageStartEvent(trigger,s,c.dt), "could not stage threshold merge");
    ForceAssembler forces;
    forces.addModel(std::make_unique<NodalExternalForce>());
    DynamicsSolver solver(c,std::move(s),std::move(topology),std::make_unique<UniformPropertyField>(),
        std::make_unique<ConstantEnvironmentField>(Vec3{}),std::make_unique<FixedTowPointBoundary>(Vec3{}),
        std::make_unique<DerAxialModel>(),std::make_unique<ImexAxialIntegrator>(),std::move(forces));
    double peak_T = 0, peak_v = 0, peak_dx = 0;
    while (solver.state().time < c.t_end) {
        const auto step = solver.step();
        if (step.status != SolverStatus::Ok) throw std::runtime_error(step.message);
        check(step.status == SolverStatus::Ok && step.dt > 0, "retrieval IMEX step failed");
        const auto& state = solver.state();
        const auto& d = solver.diagnostics();
        check(state.node_id == ids && state.payout_node_retrieval_count == 1 &&
              d.topology_event_count == 1 && d.last_topology_event_kind == TopologyEventKind::Retrieval,
              "expected one merge, preserving material identities");
        close(state.rest_length.front(), .75, 1e-12, "merged rest length");
        close(state.payout_deployed_length, wet_length, 1e-12, "wet length jump");
        for (double t : state.tension) {
            close(t,T,1e-8,"retrieval excited tension");
            peak_T = std::max(peak_T,std::abs(t-T));
        }
        for (size_t i=0; i<expected.size(); ++i) {
            const double v=state.velocity[i].norm(), dx=(state.position[i]-expected[i]).norm();
            close(v,0,1e-9,"retrieval excited velocity");
            close(dx,0,1e-12,"retrieval shifted a surviving node");
            peak_v=std::max(peak_v,v); peak_dx=std::max(peak_dx,dx);
        }
    }
    const auto& d = solver.diagnostics();
    check(solver.state().last_retrieval_merge==(policy==RetrievalMergePolicy::Direct ? "direct" : "direct-no-risk"),
          "unexpected straight-cable merge policy");
    for (double t : {d.retrieval_near_tension,d.retrieval_far_tension,d.retrieval_merged_tension})
        close(t,T,1e-8,"instantaneous merge tension");
    close(d.topology_event_material_momentum_jump.norm(),0,1e-12,"material momentum jump");
    close(d.topology_event_material_kinetic_energy_jump,0,1e-12,"material kinetic energy jump");
    close(d.topology_event_elastic_energy_jump,0,1e-12,"strain energy jump");
    check(solver.state().time-d.topology_event_time >= .2-1e-12, "short merge observation");
    std::cout << std::setprecision(12) << "merge_T_N=" << d.retrieval_near_tension << ','
              << d.retrieval_far_tension << " -> " << d.retrieval_merged_tension
              << " peak_abs_T_minus_2_N=" << peak_T << " peak_speed_m_s=" << peak_v
              << " peak_displacement_m=" << peak_dx << '\n';
}
void tiltedRetrieval(const std::string& expected) {
    SolverCase c;
    c.topology=TopologyMode::PayoutRetrieval;
    c.retrieval_merge_policy=RetrievalMergePolicy::AdaptiveArc;
    c.payout_event_substepping_enabled=c.payout_material_transport_enabled=c.bidirectional_transport_enabled=true;
    c.line_length=2.; c.ds=.5; c.line.EA=10000; c.line.mass_per_length=.5;
    c.payout_initial_first_edge_length=c.payout_min_first_edge_length=.25;
    c.payout_speed=-.05;
    auto s=makePayoutRetrievalInitialState(c);
    const Vec3 along=normalized(Vec3{1,2,0}), side=normalized(Vec3{-2,1,2});
    for (size_t i=1;i<s.nodeCount();++i) {
        Vec3 direction=i==1 ? normalized(along+side*.4) : along;
        if (i==3 && expected=="direct-nonplanar") direction=normalized(along+cross(along,side)*.2);
        s.position[i]=s.position[i-1]+direction*(s.rest_length[i-1]*1.0002);
        s.velocity[i]={.1*i,-.2*i,.05*i*i};
    }
    if (expected=="direct-attached") c.nodal_forces.push_back({2,{0.,0.,-1.},{}});
    UniformPropertyField{}.updateEdgeProperties(c,s);
    s.markKinematicsDirty();
    DerAxialModel model;
    SolverDiagnostics diag;
    model.ensureKinematics(s); model.updateDiagnostics(c,s,diag);
    const auto old=s;
    auto momentum=integrateMaterialMoments(c,s,0).momentum;
    PayoutRetrievalTopology topo;
    check(topo.stageStartEvent(c,s,.001) && topo.finalizeStep(c,s,0),"synthetic merge not staged");
    check(s.last_retrieval_merge==expected,"unexpected tilted-patch decision");
    close((integrateMaterialMoments(c,s,0).momentum-momentum).norm(),0,1e-12,"tilted patch momentum");
    close(s.payout_deployed_length,old.payout_deployed_length,1e-12,"tilted patch material");
    for (size_t i=2;i<s.nodeCount();++i) {
        close((s.position[i]-old.position[i+1]).norm(),0,0,"outer geometry moved");
        check(s.node_id[i]==old.node_id[i+1],"outer material ID changed");
    }
    if (expected=="local-arc") {
        check(s.node_id[1]==old.next_node_id,"new particle reused C identity");
        close((s.position[1]-s.position[0]).norm(),s.rest_length[0]*1.0002,1e-12,"Q lost near strain");
        close((s.position[2]-s.position[1]).norm(),s.rest_length[1]*1.0002,1e-12,"Q lost far strain");
    } else {
        check(s.node_id[1]==old.node_id[2],"fallback moved attachment identity");
        close((s.position[1]-old.position[2]).norm(),0,0,"fallback shifted C");
    }
}
} // namespace

int main(int argc, char** argv) {
    try {
        if (argc == 2 && std::string(argv[1]) == "retrieval") uniformTensionRetrieval(RetrievalMergePolicy::Direct);
        else if (argc == 2 && std::string(argv[1]) == "adaptive-retrieval") {
            uniformTensionRetrieval(RetrievalMergePolicy::AdaptiveArc);
            for (const auto* branch : {"local-arc","direct-attached","direct-nonplanar"}) tiltedRetrieval(branch);
        }
        else if (argc == 1) { uniformTensionRelease(); uniformTensionRelease(.06); uniformTensionRelease(12.); }
        else throw std::runtime_error("unknown test selection");
        return 0;
    }
    catch (const std::exception& e) { std::cerr << e.what() << '\n'; return 1; }
}
