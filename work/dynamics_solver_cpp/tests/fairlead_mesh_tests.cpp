#include "dynamics_solver/model/payout_retrieval_topology.h"
#include "dynamics_solver/model/line_inertia.h"
#include "dynamics_solver/model/der_axial_model.h"
#include "dynamics_solver/model/uniform_property_field.h"
#include <algorithm>
#include <cmath>
#include <iostream>
#include <stdexcept>

using namespace dynamics_solver;
namespace {
void check(bool ok,const char* msg) { if (!ok) throw std::runtime_error(msg); }
void near(double a,double b,double tol=1e-11) { check(std::abs(a-b)<=tol,"numeric mismatch"); }
SolverCase config() {
    SolverCase c;
    c.topology=TopologyMode::PayoutRetrieval; c.integrator=IntegratorKind::ImexAxial;
    c.element_model=ElementModelKind::DerAxial; c.line_length=6; c.ds=.5;
    c.payout_material_transport_enabled=c.bidirectional_transport_enabled=c.payout_event_substepping_enabled=true;
    c.fairlead_mesh={true,.1,2.}; c.payout_min_first_edge_length=.04;
    c.payout_event_refinement_wave_periods=0.;
    c.line.EI=0; c.line.EA=10000; c.line.mass_per_length=.5; c.line.diameter=.05;
    c.line.added_mass_enabled=c.water_collinear_events_enabled=true;
    c.line.Ca_n=1; c.line.Ca_t=.25;
    return c;
}
void refresh(const SolverCase& c,SimulationState& s) {
    UniformPropertyField{}.updateEdgeProperties(c,s);
    s.markKinematicsDirty();
    SolverDiagnostics d; DerAxialModel{}.updateDiagnostics(c,s,d);
}
// Material translates uniformly sideways; the fairlead also moves along the cable.
void cycle() {
    auto c=config();
    auto s=makePayoutRetrievalInitialState(c);
    near(s.s.back(),6.); near(s.rest_length.front(),.1);
    const auto initial=s;
    for (size_t e=1;e<s.edgeCount();++e) {
        check(s.rest_length[e]>=s.rest_length[e-1]-1e-12,"initial grading is not monotone");
        if (s.s[e]>=2.-1e-12) near(s.rest_length[e],.5);
    }
    const Vec3 v{.16,.2,-.08}, stretch{1.0002,0,0};
    for (size_t i=0;i<s.nodeCount();++i) { s.position[i]=stretch*s.s[i]; s.velocity[i]=v; }
    refresh(c,s);
    PayoutRetrievalTopology topo;
    for (double u:{.2,-.2}) {
        c.payout_speed=u;
        s.velocity[0]=v-stretch*u;
        const double end=s.time+9.; // 1.80 m each way.
        while (end-s.time>1e-12) {
            const double dt=topo.recommendedStepSize(c,s,std::min(.01,end-s.time));
            const auto beforeIds=s.node_id;
            topo.updateActiveSet(c,s,dt);
            s.position[0]+=s.velocity[0]*dt;
            for (size_t i=1;i<s.nodeCount();++i) s.position[i]+=s.velocity[i]*dt;
            s.time+=dt; refresh(c,s);
            if (topo.pendingEventKind()==TopologyEventKind::None) {
                check(beforeIds==s.node_id,"ordinary step changed the mesh");
                continue;
            }
            const auto before=s;
            const auto m=integrateMaterialMoments(c,s,s.time);
            const auto w=sampleConsistentWaterInertia(c,s,s.time);
            check(topo.finalizeStep(c,s,s.time),"missing event");
            refresh(c,s);
            const auto n=integrateMaterialMoments(c,s,s.time);
            const auto z=sampleConsistentWaterInertia(c,s,s.time);
            near(s.s.back(),before.s.back()); near(n.mass,m.mass);
            near((m.momentum-n.momentum).norm(),0); near(m.kinetic_energy,n.kinetic_energy);
            near((w.momentum-z.momentum).norm(),0); near(w.kinetic_energy,z.kinetic_energy);
            for (double t:s.tension) near(t,2.,2e-7);
            for (size_t i=1;i<before.nodeCount();++i) if (before.s[i]>=c.fairlead_mesh.radius) {
                const auto it=std::find(s.node_id.begin(),s.node_id.end(),before.node_id[i]);
                check(it!=s.node_id.end(),"far node removed");
                const auto j=static_cast<size_t>(it-s.node_id.begin());
                near((s.position[j]-before.position[i]).norm(),0.,0.);
                near((s.velocity[j]-before.velocity[i]).norm(),0.,0.);
                if (before.s[i-1]>=c.fairlead_mesh.radius)
                    near(s.rest_length[j-1],before.rest_length[i-1],0.);
            }
        }
    }
    near(s.s.back(),initial.s.back());
    check(s.payout_node_release_count>=17 && s.payout_node_retrieval_count>=17,"insufficient inlet events");
    check(s.fairlead_window_splits>0 && s.fairlead_window_merges>0,"transition did not adapt in both directions");
    std::cout<<"inlet releases/retrievals "<<s.payout_node_release_count<<"/"<<s.payout_node_retrieval_count
             <<", window splits/merges "<<s.fairlead_window_splits<<"/"<<s.fairlead_window_merges<<"\n";
}
double arcLoss(SolverCase c) {
    // Freeze a smooth arc of radius 15 m, with 2 N tension on every chord.
    auto s=makePayoutRetrievalInitialState(c);
    double theta=0.;
    for (size_t e=0;e<s.edgeCount();++e) {
        const double angle=2.*std::asin(1.0002*s.rest_length[e]/30.);
        s.position[e+1]=s.position[e]+Vec3{std::cos(theta+.5*angle),std::sin(theta+.5*angle),0}*
            (1.0002*s.rest_length[e]); theta+=angle;
    }
    refresh(c,s);
    const double total=s.rest_length[0]+s.rest_length[1];
    near(s.tension[0],2.); near(s.tension[1],2.);
    return 2.-std::max(0.,c.line.EA*((s.position[2]-s.position[0]).norm()/total-1.));
}
void shape() {
    auto c=config(); auto coarse=c; coarse.fairlead_mesh.enabled=false;
    const double a=arcLoss(coarse),b=arcLoss(c);
    check(b>0 && b<a*.1,"smooth bend not better resolved");
    std::cout<<"frozen smooth arc, predicted direct-merge tension losses (N): "<<a<<", "<<b<<"\n";
    c.payout_initial_first_edge_length=c.payout_min_first_edge_length;
    c.payout_speed=-.2;
    auto s=makePayoutRetrievalInitialState(c);
    const double angle=2.*std::acos(-1.)/180;
    for (size_t e=0;e<s.edgeCount();++e)
        s.position[e+1]=s.position[e]+(e ? Vec3{std::cos(angle),std::sin(angle),0} : Vec3{1,0,0})*
            (1.0002*s.rest_length[e]);
    PayoutRetrievalTopology topo;
    refresh(c,s);
    check(topo.stageStartEvent(c,s,.001),"corner event not staged");
    const auto ids=s.node_id;
    try { topo.finalizeStep(c,s,0.); }
    catch (const std::runtime_error& e) {
        check(std::string(e.what()).find("collinear")!=std::string::npos && s.node_id==ids,
              "water corner guard changed");
        return;
    }
    throw std::runtime_error("corner incorrectly opened for wet retrieval");
}

void windowGuards() {
    for (int mode:{0,1,2,3}) {
        auto c=config(); c.payout_speed=0.;
        auto s=makePayoutRetrievalInitialState(c);
        s.rest_length[0]=.14; s.rest_length[4]=s.rest_length[5]=.06;
        for (int id:{4,6}) { NodalForceSpec f; f.node=id; c.nodal_forces.push_back(f); }
        if (mode==1) { SpringDamperSpec spring; spring.node=5; c.spring_dampers.push_back(spring); }
        for (size_t e=0;e<s.edgeCount();++e) {
            const Vec3 direction=mode==2 && e>=5 ? Vec3{0,1,0} : Vec3{1,0,0};
            s.position[e+1]=s.position[e]+direction*s.rest_length[e];
        }
        refresh(c,s);
        if (mode==3) s.edge_EA[5]*=2.;
        auto trigger=c; trigger.payout_speed=.1;
        PayoutRetrievalTopology topo;
        check(topo.stageStartEvent(trigger,s,.001) && topo.finalizeStep(c,s,0.),"window guard fixture");
        const bool kept=s.nodeIndexForInitialId(5)!=s.nodeCount();
        check(kept==(mode!=0),"optional merge did not respect shape, attachment or material interface");
    }
}
}
int main() {
    try { cycle(); shape(); windowGuards(); return 0; }
    catch (const std::exception& e) { std::cerr<<e.what()<<"\n"; return 1; }
}
