#include <cmath>
#include <iomanip>
#include <iostream>
#include <stdexcept>
#include <string>

#include "dynamics_solver/model/der_axial_model.h"
#include "dynamics_solver/model/line_inertia.h"
#include "dynamics_solver/model/payout_retrieval_topology.h"
#include "dynamics_solver/model/uniform_property_field.h"
#include "../src/model/local_arc_candidate.h"

using namespace dynamics_solver;
namespace {
void check(bool ok, const char* what) { if (!ok) throw std::runtime_error(what); }
void near(double x, double y, const char* what, double tol=1e-11) {
    check(std::abs(x-y)<=tol,what);
}
void near(Vec3 x, Vec3 y, const char* what) { near((x-y).norm(),0.,what); }

SolverCase config(double speed) {
    SolverCase c;
    c.topology=TopologyMode::PayoutRetrieval; c.integrator=IntegratorKind::ImexAxial;
    c.element_model=ElementModelKind::DerAxial; c.line_length=1.5; c.ds=.5;
    c.payout_initial_first_edge_length=c.payout_min_first_edge_length=.25; c.payout_speed=speed;
    c.line.mass_per_length=.5; c.line.EA=10000; c.line.diameter=.05;
    c.line.Ca_t=0; c.line.Ca_n=1; c.line.EI=0; c.rho_water=1025.;
    c.bidirectional_transport_enabled=c.payout_material_transport_enabled=c.payout_event_substepping_enabled=true;
    c.line.added_mass_enabled=c.water_collinear_events_enabled=c.water_bent_release_enabled=true;
    validateLineInertia(c);
    return c;
}

void refresh(const SolverCase& c,SimulationState& s) {
    UniformPropertyField{}.updateEdgeProperties(c,s);
    s.markKinematicsDirty();
    SolverDiagnostics d;
    DerAxialModel{}.updateDiagnostics(c,s,d);
}

SimulationState corner(const SolverCase& c,double angle,bool release) {
    auto s=makePayoutRetrievalInitialState(c);
    s.rest_length[0]=release ? .75 : .25;
    const double rad=angle*std::acos(-1.)/180.;
    for (size_t e=0;e<3;++e) {
        const Vec3 dir=e==0 ? Vec3{1,0,0} : Vec3{std::cos(rad),std::sin(rad),0};
        const double stretch=1.+(release && e>0 ? .0004 : .0002);
        s.s[e+1]=s.s[e]+s.rest_length[e];
        s.position[e+1]=s.position[e]+dir*(s.rest_length[e]*stretch);
    }
    s.payout_first_edge_rest_length=s.rest_length[0];
    s.payout_deployed_length=s.s.back();
    refresh(c,s);
    return s;
}

void remesh(const SolverCase& c,SimulationState& s,bool release) {
    // Stage the chosen threshold even at u=0 to isolate pure geometry.
    // finalizeStep uses the actual frozen u for material-velocity mapping.
    auto trigger=c; trigger.payout_speed=release ? .05 : -.05;
    PayoutRetrievalTopology topo;
    check(topo.stageStartEvent(trigger,s,.001),"threshold not staged");
    check(topo.finalizeStep(c,s,s.time),"no topology event");
}

void mustReject(const SolverCase& c,SimulationState s,bool release,const char* reason) {
    const auto ids=s.node_id;
    try { remesh(c,s,release); }
    catch (const std::runtime_error& e) {
        check(std::string(e.what()).find(reason)!=std::string::npos && ids==s.node_id,"wrong rejection");
        return;
    }
    throw std::runtime_error("unexpectedly accepted water event");
}

void testProjectedRetrieval() {
    auto c=config(0.);
    c.water_retrieval_trial={true,.05,1e-8};
    auto s=corner(c,0.,false);
    s.position[1].x+=1e-7; // unequal positive strains, unchanged combined extension
    for (auto& v:s.velocity) v={.01,.02,.03};
    s.velocity[1].y+=1e-4;
    refresh(c,s);
    const auto old=s;
    auto rejected=[&](const SolverCase& cfg,const SimulationState& input,const std::string& reason) {
        auto trial=input;
        try { remesh(cfg,trial,false); }
        catch (const std::exception& e) {
            check(std::string(e.what()).find(reason)!=std::string::npos,"unexpected wet trial rejection");
            check(trial.node_id==input.node_id && trial.rest_length==input.rest_length &&
                trial.payout_node_retrieval_count==input.payout_node_retrieval_count,"rejection modified mesh");
            for(size_t i=0;i<input.nodeCount();++i) {
                near(trial.position[i],input.position[i],"rejected position"); near(trial.velocity[i],input.velocity[i],"rejected velocity");
            }
            return;
        }
        throw std::runtime_error("expected wet trial rejection: "+reason);
    };
    auto strict=c; strict.water_retrieval_trial.enabled=false;
    rejected(strict,s,"unequal material stretches");
    const auto m0=integrateMaterialMoments(c,s,0.);
    const auto w0=sampleConsistentWaterInertia(c,s,0.);
    remesh(c,s,false); refresh(c,s);
    check(s.last_retrieval_merge=="water-projected" && s.nodeCount()+1==old.nodeCount(),"no projected wet merge");
    near(s.tension[0],2.,"merged tension",1e-8);
    auto m1=integrateMaterialMoments(c,s,0.);
    auto w1=sampleConsistentWaterInertia(c,s,0.);
    near(m1.momentum,m0.momentum,"structure momentum"); near(w1.momentum,w0.momentum,"water momentum");
    const double dm=std::abs(m1.kinetic_energy-m0.kinetic_energy),dw=std::abs(w1.kinetic_energy-w0.kinetic_energy);
    check(dm>0 && dw>dm && dw<1e-8,"fixture must distinguish body and water energy budgets");
    auto tight=c; tight.water_retrieval_trial.max_kinetic_energy_change_j=.5*(dm+dw);
    rejected(tight,old,"kinetic energy");
    tight=c; tight.water_retrieval_trial.max_relative_tension_change=.0001;
    rejected(tight,old,"tension budget");
    rejected(c,corner(c,2.,false),"codirectional");
    auto unsupported=old; unsupported.edge_EA[1]*=2.; rejected(c,unsupported,"interface");
    unsupported=old; unsupported.position[1].x=.2499; rejected(c,unsupported,"taut edges");
    unsupported=old; unsupported.position[3]=old.position[2]+Vec3{0,.5001,0};
    rejected(c,unsupported,"momentum conservation");
    unsupported=old; unsupported.velocity[1].y+=1.; rejected(c,unsupported,"kinetic energy");
    auto attached=c; NodalForceSpec load; load.node=1; attached.nodal_forces.push_back(load);
    rejected(attached,old,"attached nodal force");
}

void testTwoDegreeDirectRetrieval() {
    auto c=config(-.05);
    c.retrieval_merge_policy=RetrievalMergePolicy::DirectTwoDegrees;
    validateLineInertia(c);
    for (const double angle:{0.,.0204,1.999999,2.,-2.}) {
        auto s=corner(c,angle,false);
        s.velocity[1]={.1,-.2,.3}; // Not an exactly representable velocity after deletion.
        const auto old=s;
        const auto w0=sampleConsistentWaterInertia(c,s,0.);
        remesh(c,s,false); refresh(c,s);
        check(s.nodeCount()+1==old.nodeCount() && s.node_id[1]==old.node_id[2] &&
              s.last_retrieval_merge=="direct-2deg","small turn not merged directly");
        near(s.rest_length[0],old.rest_length[0]+old.rest_length[1],"merged reference length");
        near(s.position[1],old.position[2],"moving the surviving node");
        near(s.tension[0],c.line.EA*((old.position[2]-old.position[0]).norm()/s.rest_length[0]-1.),
             "chord tension",1e-8);
        check(std::abs(w0.kinetic_energy-sampleConsistentWaterInertia(c,s,0.).kinetic_energy)>1e-8,
              "fixture must distinguish the angle rule from an energy gate");
    }
    for (const double angle:{2.000001,-2.000001,30.,180.})
        mustReject(c,corner(c,angle,false),false,"exceeds 2 degrees");
    auto s=corner(c,1.,false); s.edge_EA[1]*=2.;
    mustReject(c,s,false,"interface");
    auto attached=c; NodalForceSpec load; load.node=1; attached.nodal_forces.push_back(load);
    mustReject(attached,corner(c,1.,false),false,"attached nodal force");
}

void testRelease() {
    for (double angle:{2.,30.,90.}) {
        auto c=config(.05);
        auto s=corner(c,angle,true);
        s.velocity={{0,0,0},{.12,-.23,.07},{-.17,.03,.25},{.3,-.04,.07}};
        const auto old=s;
        const auto wb=sampleConsistentWaterInertia(c,old,0.);
        const auto mb=integrateMaterialMoments(c,old,0.);
        c.water_bent_release_enabled=false;
        auto disabled=c; disabled.water_collinear_events_enabled=false;
        mustReject(disabled,old,true,"does not support crossing");
        auto balanced=c; balanced.release_split_policy=ReleaseSplitPolicy::LoadBalanced;
        mustReject(balanced,old,true,"equal-tension");
        remesh(c,s,true); refresh(c,s);
        const auto wa=sampleConsistentWaterInertia(c,s,0.);
        const auto ma=integrateMaterialMoments(c,s,0.);
        check(s.nodeCount()==old.nodeCount()+1 && s.payout_node_release_count==1,"one node released");
        near(s.position[1],old.position[0]+(old.position[1]-old.position[0])*(1./3),"new point off AB");
        near(s.velocity[1],inletMaterialVelocity(c,old,0.)*(2./3)+old.velocity[1]*(1./3),"new point material speed");
        near(s.rest_length[0],.25,"near length"); near(s.rest_length[1],.5,"far length");
        near(s.tension[0],2.,"near tension"); near(s.tension[1],old.tension[0],"far tension");
        near(s.tension[2],4.,"corner neighbour tension");
        for (size_t i=1;i<old.nodeCount();++i) {
            near(s.position[i+1],old.position[i],"corner moved"); near(s.velocity[i+1],old.velocity[i],"old velocity changed");
            check(s.node_id[i+1]==old.node_id[i],"old material ID changed");
        }
        check(wb.kinetic_energy>.001 && wb.momentum.norm()>.01,"trivial water fixture");
        near(ma.mass,mb.mass,"body mass"); near(ma.momentum,mb.momentum,"body P"); near(ma.kinetic_energy,mb.kinetic_energy,"body K");
        near(wa.momentum,wb.momentum,"water P"); near(wa.kinetic_energy,wb.kinetic_energy,"water K");
    }
}

// The existing two geometry/velocity candidates do not use hydrodynamics.
// Generate them on dry COPIES; evaluate both with the original water model.
// No solver switch or callable production bypass for bent retrieval is added.
SimulationState candidate(SolverCase c,SimulationState s,RetrievalMergePolicy policy) {
    const auto wet=c;
    c.line.added_mass_enabled=c.water_collinear_events_enabled=c.water_bent_release_enabled=false;
    c.retrieval_merge_policy=policy;
    remesh(c,s,false); refresh(wet,s);
    return s;
}

// Measurement-only A-Q-D state. No removed or inserted node is accepted by the solver.
SimulationState patchAt(const SolverCase& c,const SimulationState& old,double cut,Vec3 position,Vec3 velocity) {
    SimulationState s;
    s.resizeNodes(3); s.resizeEdges(2); s.time=old.time;
    s.s={0.,cut,old.s.back()}; s.rest_length={cut,old.s.back()-cut};
    s.edge_i={0,1}; s.edge_j={1,2};
    s.position={old.position.front(),position,old.position.back()};
    s.velocity={old.velocity.front(),velocity,old.velocity.back()};
    refresh(c,s);
    return s;
}

SimulationState frozenArcPatch(const SolverCase& c,const SimulationState& old,std::optional<double> cut=std::nullopt) {
    detail::ArcMerge q{};
    check(old.edgeCount()==3,"expected the full three-edge patch");
    const std::string result=detail::proposeLocalArc(c,old,old.time,q,cut);
    check(result=="local-arc" && q.cut>0 && q.cut<old.s.back(),"forced arc was not constructed");
    return patchAt(c,old,q.cut,q.position,q.velocity);
}

template<class Print>
void compareCutPositions(const SolverCase& c,const SimulationState& old,bool normal,const Print& print) {
    const auto mb=integrateMaterialMoments(c,old,old.time);
    const auto wb=sampleConsistentWaterInertia(c,old,old.time);
    for (double cut:{.25,.30,.35,.50}) {
        const bool keep_b=cut==.25;
        const auto s=keep_b ? patchAt(c,old,old.s[1],old.position[1],old.velocity[1]) : frozenArcPatch(c,old,cut);
        const auto m=integrateMaterialMoments(c,s,s.time);
        const auto w=sampleConsistentWaterInertia(c,s,s.time);
        near(s.rest_length.front(),cut,"wrong first edge length");
        near(s.rest_length[0]+s.rest_length[1],old.s.back(),"changed AD reference length");
        near(s.tension[0],2.,"near tension",1e-8); near(s.tension[1],2.,"far tension",1e-8);
        near(m.mass,mb.mass,"material mass"); near(m.momentum,mb.momentum,"material momentum");
        check(std::isfinite((w.momentum-wb.momentum).norm()+w.kinetic_energy),"nonfinite water sample");
        if (keep_b) {
            near(w.momentum,wb.momentum,"deleting straight C changed water momentum");
            near(w.kinetic_energy,wb.kinetic_energy,"deleting straight C changed water energy");
        } else if (cut==.50) {
            const auto previous=frozenArcPatch(c,old);
            near(s.s[1],previous.s[1],"previous search cut");
            near(s.position[1],previous.position[1],"previous search position");
            near(s.velocity[1],previous.velocity[1],"previous search velocity");
        } else if (c.payout_speed<0.) {
            const bool close=cut==.30;
            const double dp=normal ? (close?1.1547297e-6:2.1827386e-6) : (close?1.1662856e-6:2.2031006e-6);
            const double dk=normal ? (close?2.3851949e-9:8.9955405e-9) : (close?-2.2835107e-7:-4.2721029e-7);
            near((w.momentum-wb.momentum).norm(),dp,"cut scan water momentum error",1e-10);
            near(w.kinetic_energy-wb.kinetic_energy,dk,"cut scan signed water energy change",1e-12);
        }
        if (c.payout_speed==0. && normal) {
            near(w.momentum,wb.momentum,"normal rigid translation momentum");
            near(w.kinetic_energy,wb.kinetic_energy,"normal rigid translation energy");
        }
        print(s,keep_b?"keep-B-delete-C":"fixed-cut",w);
    }
}

void auditRetrieval(bool two_degree,bool scan_cuts) {
    std::cout<<std::setprecision(12)<<"angle_deg,u,direction,map,T0,T1,T2,Px,Py,Pz,K,dP_norm,dK"
             <<(two_degree?",first_rest_m":"")<<'\n';
    for (double angle:{0.,2.,30.,90.}) for (double u:{0.,-.05}) for (bool normal:{false,true}) {
        if (two_degree && angle!=2) continue;
        auto c=config(u);
        auto old=corner(c,angle,false);
        const Vec3 v=normal ? Vec3{0,0,.2} : normalized(old.position[2]-old.position[0])*.2;
        for (auto& x:old.velocity) x=v;
        old.velocity[0]-=(old.position[1]-old.position[0])*(u/old.rest_length[0]);
        const auto wb=sampleConsistentWaterInertia(c,old,0.);
        const auto mb=integrateMaterialMoments(c,old,0.);
        auto print=[&](const SimulationState& s,const char* map,const WaterInertiaSample& w) {
            std::cout<<angle<<','<<u<<','<<(normal?"normal":"chord")<<','<<map<<','<<s.tension[0]<<','<<s.tension[1]<<',';
            if(s.edgeCount()==3) std::cout<<s.tension[2];
            std::cout<<','<<w.momentum.x<<','<<w.momentum.y<<','<<w.momentum.z<<','<<w.kinetic_energy
                     <<','<<(w.momentum-wb.momentum).norm()<<','<<w.kinetic_energy-wb.kinetic_energy;
            if (two_degree) std::cout<<','<<s.rest_length[0];
            std::cout<<'\n';
        };
        print(old,"before",wb);
        if (angle>0) {
            mustReject(c,old,false,"collinear");
            auto arc=c; arc.retrieval_merge_policy=RetrievalMergePolicy::AdaptiveArc;
            mustReject(arc,old,false,"direct retrieval");
        }
        if (scan_cuts) {
            compareCutPositions(c,old,normal,print);
            continue;
        }
        enum class Trial { Direct, Adaptive, Forced };
        for (auto trial:{Trial::Direct,Trial::Adaptive,Trial::Forced}) {
            const bool forced=trial==Trial::Forced;
            if (forced && !two_degree) continue;
            const auto policy=trial==Trial::Direct ? RetrievalMergePolicy::Direct : RetrievalMergePolicy::AdaptiveArc;
            const auto s=forced ? frozenArcPatch(c,old) : candidate(c,old,policy);
            const auto w=sampleConsistentWaterInertia(c,s,0.);
            const auto m=integrateMaterialMoments(c,s,0.);
            check(s.edgeCount()==2 && (forced || s.payout_node_retrieval_count==1),"not one coarsening");
            near(s.s.back(),old.s.back(),"changed material interval");
            near(s.position.front(),old.position.front(),"moved first endpoint");
            near(s.position.back(),old.position.back(),"moved last endpoint");
            near(m.mass,mb.mass,"lost material"); near(m.momentum,mb.momentum,"lost material momentum");
            const bool arc=forced || (angle>=30 && policy==RetrievalMergePolicy::AdaptiveArc);
            check(forced || s.last_retrieval_merge==(arc?"local-arc":policy==RetrievalMergePolicy::Direct?"direct":"direct-no-risk"),
                  "unexpected candidate selection");
            if (angle==30 && arc) {
                const auto preview=frozenArcPatch(c,old);
                near(preview.s[1],s.s[1],"preview material cut");
                near(preview.position[1],s.position[1],"preview position");
                near(preview.velocity[1],s.velocity[1],"preview velocity");
                near(sampleConsistentWaterInertia(c,preview,0.).kinetic_energy,w.kinetic_energy,"preview water energy");
            }
            if (angle>=30) near(s.tension[0],arc?2.:0.,"false slack vs restored tension",1e-8);
            if (angle==2) near(s.tension[0],forced?2.:.645919863,"small corner near tension",1e-7);
            if (two_degree) {
                near(s.s[1],forced?.5:.75,"material cut distinguishes forced candidate");
                if (u<0.) {
                    const double dp=normal ? (forced?4.6573494e-6:4.0874517e-6)
                                           : (forced?4.6981264e-6:8.5819085e-5);
                    const double dk=normal ? (forced?4.9140484e-8:3.4066119e-7)
                                           : (forced?-8.8181468e-7:-8.6498350e-6);
                    near((w.momentum-wb.momentum).norm(),dp,"two-degree water momentum change",1e-10);
                    near(w.kinetic_energy-wb.kinetic_energy,dk,"two-degree signed water energy change",1e-11);
                }
            }
            near(s.tension[1],2.,"distal edge tension",1e-8);
            if (u==0) {
                // Independent oracle: rigid translation of each edge has water P=L*j*v_normal.
                auto analytical=[&](const SimulationState& x,const WaterInertiaSample& sample) {
                    Vec3 p{};
                    const double j=c.rho_water*std::acos(-1.)*.25*c.line.diameter*c.line.diameter;
                    for(size_t e=0;e<x.edgeCount();++e) {
                        const auto t=normalized(x.position[e+1]-x.position[e]);
                        p+=(v-t*dot(v,t))*(j*x.rest_length[e]);
                    }
                    near(sample.momentum,p,"directional water momentum");
                    near(sample.kinetic_energy,.5*dot(v,p),"directional water energy");
                };
                analytical(old,wb); analytical(s,w);
                if(normal) { near(w.momentum,wb.momentum,"plane normal P"); near(w.kinetic_energy,wb.kinetic_energy,"plane normal K"); }
                if(!normal && angle==90 && !arc) check(w.kinetic_energy<.5*wb.kinetic_energy,"missing chord inertia loss");
            }
            check(std::isfinite((w.momentum-wb.momentum).norm()+w.kinetic_energy),"nonfinite comparison");
            if (angle==90 && u<0 && !normal) {
                near((w.momentum-wb.momentum).norm(),arc?.055235728:.130258196,"90 degree inlet momentum change",1e-7);
                near(w.kinetic_energy,arc?.016812076:.003574588,"90 degree inlet water energy",1e-8);
            }
            print(s,forced?"forced-local-arc":s.last_retrieval_merge.c_str(),w);
        }
    }
}
}
int main(int argc,char** argv) {
    try {
        if (argc==2 && std::string(argv[1])=="--direct-2deg") {
            testTwoDegreeDirectRetrieval(); return 0;
        }
        if (argc==2 && std::string(argv[1])=="--projected-retrieval") {
            testProjectedRetrieval(); return 0;
        }
        const bool scan=argc==2 && std::string(argv[1])=="--cut-scan";
        const bool small=scan || (argc==2 && std::string(argv[1])=="--two-degree");
        check(argc==1 || small,"unknown frozen audit option");
        if (!small) testRelease();
        auditRetrieval(small,scan);
    }
    catch(const std::exception& e) { std::cerr<<e.what()<<'\n'; return 1; }
}
