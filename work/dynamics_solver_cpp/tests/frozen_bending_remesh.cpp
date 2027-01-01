// 8B-1: pure remeshing at one physical instant. The curvature candidate is
// experimental; this test does not enable bending in the transport integrator.
#include "dynamics_solver/model/der_axial_bending_model.h"
#include "dynamics_solver/model/centerline_lumped_model.h"
#include "dynamics_solver/model/der_axial_model.h"
#include "dynamics_solver/time/semi_implicit_euler.h"
#include "dynamics_solver/model/line_inertia.h"
#include "dynamics_solver/model/mass_properties.h"
#include "dynamics_solver/model/payout_retrieval_topology.h"
#include "dynamics_solver/model/release_split_balance.h"
#include "dynamics_solver/model/uniform_property_field.h"
#include "f09_moving_split.h"
#include "f09_case_replay.h"
#include "f09_retry_window.h"
#include "f09_band_refinement.h"
#include "dynamics_solver/time/imex_axial.h"

#include <algorithm>
#include <cmath>
#include <iomanip>
#include <iostream>
#include <stdexcept>
#include <string>

using namespace dynamics_solver;
namespace {
constexpr double length=3.25, bandEnd=1.25, stretch=1.02;
enum class Shape { Straight, Circle, Variable };
void check(bool ok,const char* msg) { if (!ok) throw std::runtime_error(msg); }

// Analytic material tangent sampled independently of either remeshing method.
Vec3 fixture(Shape shape,double s) {
    const Vec3 t=normalized(Vec3{2.,1.,0.}), n=normalized(Vec3{-1.,2.,2.});
    Vec3 sum{};
    for (int i=0;i<=128;++i) {
        const double x=s*i/128.;
        const double angle=shape==Shape::Straight ? 0. :
            (shape==Shape::Circle ? .4*x : .35*x+.2*std::sin(1.6*x));
        sum+=(t*std::cos(angle)+n*std::sin(angle))*(i==0 || i==128 ? 1. : i%2 ? 4. : 2.);
    }
    return sum*(stretch*s/(3.*128));
}

SimulationState mesh(Shape shape,const std::vector<double>& m) {
    SimulationState s;
    s.resizeNodes(m.size()); s.resizeEdges(m.size()-1); s.s=m;
    for (size_t i=0;i<m.size();++i) {
        s.position[i]=fixture(shape,m[i]); s.active[i]=1;
        if (i+1==m.size()) continue;
        s.edge_i[i]=static_cast<int>(i); s.edge_j[i]=static_cast<int>(i+1);
        s.rest_length[i]=m[i+1]-m[i];
    }
    s.constrained[0]=1;
    return s;
}
SimulationState fine(Shape shape,int subdivisions) {
    std::vector<double> m;
    for (int i=0;i<=static_cast<int>(length*subdivisions);++i) m.push_back(double(i)/subdivisions);
    return mesh(shape,m);
}
void assemble(const SolverCase& c,SimulationState& s,InternalModel* activeModel=nullptr) {
    UniformPropertyField{}.updateEdgeProperties(c,s);
    for (size_t i=0;i<s.nodeCount();++i) {
        const double rep=.5*((i ? s.rest_length[i-1] : 0.)+(i<s.edgeCount() ? s.rest_length[i] : 0.));
        s.representative_length[i]=rep;
        s.mass_inertia[i]=s.mass_gravity[i]=rep*c.line.mass_per_length;
    }
    refreshNodeMassMatrices(c,s);
    s.markKinematicsDirty();
    DerAxialBendingModel model;
    ForceBuffer f; f.resize(s.nodeCount()); f.clear();
    (activeModel?*activeModel:static_cast<InternalModel&>(model)).addExplicitInternalForces(c,s,f);
}

void setMovingInitialState(const SolverCase& c,SimulationState& s,double firstCoarseLength,InternalModel* activeModel=nullptr) {
    const auto inlet=normalized(Vec3{2.,1.,0.})*(stretch*c.payout_speed);
    for (size_t i=1;i<s.nodeCount();++i)
        s.velocity[i]=Vec3{.08,.03,-.045}*s.s[i]+inlet*std::max(0.,1.-s.s[i]/firstCoarseLength);
    assemble(c,s,activeModel);
}
SimulationState event(const SolverCase& c,const SimulationState& before,bool release) {
    SimulationState s=before;
    PayoutRetrievalTopology topology;
    SolverCase trigger=c; trigger.payout_speed=release ? .05 : -.05;
    check(topology.stageStartEvent(trigger,s,.001),"could not queue event");
    check(topology.finalizeStep(c,s,before.time),"frozen event not executed");
    check(s.payout_node_release_count==int(release) && s.payout_node_retrieval_count==int(!release),
          "incorrect frozen event count");
    return s;
}

// Estimate an osculating circle from three OLD nodes. Interpolate angle
// within the bracketing chord in proportion to material distance. The audit
// only uses smooth turns (minor arcs); no access to the oracle curve.
Vec3 curvedPoint(const SimulationState& s,double q) {
    const Vec3 u=s.position[1]-s.position[0], v=s.position[2]-s.position[1];
    const Vec3 binormal=cross(u,v);
    const int e=q<=s.s[1] ? 0 : 1;
    const double f=(q-s.s[e])/s.rest_length[e];
    check(f>=0 && f<=1,"trial point outside source stencil");
    const Vec3 chord=s.position[e+1]-s.position[e];
    if (binormal.norm()<1e-10*u.norm()*v.norm()) return s.position[e]+chord*f;
    const double radius=u.norm()*v.norm()*(u+v).norm()/(2*binormal.norm());
    const Vec3 axis=normalized(chord), inward=cross(normalized(binormal),axis);
    const double half=std::asin(std::min(1.,chord.norm()/(2*radius)));
    const double alpha=(2*f-1)*half;
    return s.position[e]+axis*(.5*chord.norm()+radius*std::sin(alpha))
        -inward*(2*radius*std::sin(.5*(half+alpha))*std::sin(.5*(half-alpha)));
}
void mapCandidate(const SimulationState& pre,SimulationState& post,bool release) {
    double q=post.s[1];
    if (!release) {
        // One fewer DOF: keeping C and both its neighbours fixed would give
        // exactly the direct merge. Move the sample to the midpoint of A-D.
        q=.5*pre.s[3];
        post.rest_length[0]=q; post.rest_length[1]=pre.s[3]-q;
        post.s[1]=q; post.node_id[1]=post.next_node_id++;
        post.payout_first_edge_rest_length=q;
    }
    post.position[1]=curvedPoint(pre,q);
}
Vec3 positionAt(const SimulationState& s,double m) {
    auto it=std::upper_bound(s.s.begin()+1,s.s.end(),m);
    const size_t i=std::min(size_t(it-s.s.begin()-1),s.edgeCount()-1);
    return s.position[i]+(s.position[i+1]-s.position[i])*((m-s.s[i])/s.rest_length[i]);
}
double dual(const SimulationState& s,size_t i) { return .5*(s.rest_length[i-1]+s.rest_length[i]); }
double probeWeight(double m) {
    const double z=std::min(1.,m/bandEnd);
    return (256./27.)*z*std::pow(1.-z,3);
}
struct Measures {
    double energy=0., axialEnergy=0., bandEnergy=0., shapeError=0., netForce=0., netMoment=0.;
    Vec3 probe{};
};
Measures measure(const SimulationState& s,const SimulationState& ref) {
    Measures a;
    Vec3 net{},torque{};
    for (size_t i=0;i<s.nodeCount();++i) {
        if (i<s.edgeCount()) a.axialEnergy+=.5*s.tension[i]*s.strain[i]*s.rest_length[i];
        const Vec3 f=s.bending_force[i];
        net+=f; torque+=cross(s.position[i]-s.position[0],f);
        // Generalized bending force for the SAME virtual displacement field
        // at every resolution. Smooth compact support, unit maximum.
        a.probe+=f*probeWeight(s.s[i]);
        if (i==0 || i+1==s.nodeCount()) continue;
        const double density=.25*(s.edge_EI[i-1]+s.edge_EI[i])*s.curvature[i]*s.curvature[i];
        a.energy+=density*dual(s,i);
        // Common interior material interval, excluding unsupported end halves.
        const double left=std::max(.375,.5*(s.s[i-1]+s.s[i]));
        const double right=std::min(bandEnd,.5*(s.s[i]+s.s[i+1]));
        a.bandEnergy+=density*std::max(0.,right-left);
    }
    a.netForce=net.norm(); a.netMoment=torque.norm();
    // Both curves are piecewise linear; maximum distance is at a knot
    // of either mesh or at the end of the observation interval.
    auto sample=[&](double m) {
        a.shapeError=std::max(a.shapeError,(positionAt(s,m)-positionAt(ref,m)).norm());
    };
    for (const auto* knots : {&s.s,&ref.s})
        for (double m : *knots) { if (m>bandEnd) break; sample(m); }
    sample(bandEnd);
    return a;
}

// Independent sign/magnitude check: the generalized bending force is the
// negative directional derivative of the DER bending energy, not a point load.
void checkProbe(const SolverCase& c,const SimulationState& s,const Vec3& probe) {
    constexpr double eps=1e-6;
    for (Vec3 dir:{Vec3{1,0,0},Vec3{0,1,0},Vec3{0,0,1}}) {
        auto energy=[&](double shift) {
            auto trial=s;
            for (size_t i=0;i<trial.nodeCount();++i) trial.position[i]+=dir*(shift*probeWeight(s.s[i]));
            assemble(c,trial);
            return measure(trial,trial).energy;
        };
        check(std::abs((energy(eps)-energy(-eps))/(2*eps)+dot(probe,dir))<1e-7,
              "assembled bending probe not conjugate to bending energy");
    }
}
void run(const SolverCase& c,Shape shape,bool release) {
    std::vector<double> m{0.,.75,1.25,1.75,2.25,2.75,length};
    if (!release) m.insert(m.begin()+1,.25);
    auto pre=mesh(shape,m);
    assemble(c,pre);
    auto base=event(c,pre,release), candidate=base;
    mapCandidate(pre,candidate,release);
    assemble(c,base); assemble(c,candidate);
    // Isolate the effect of redistributing the first two material lengths
    // from that of fitting curvature in retrieval (they otherwise co-vary).
    auto recut=candidate;
    recut.position[1]=positionAt(pre,recut.s[1]);
    assemble(c,recut);
    auto ref=fine(shape,1024), crosscheck=fine(shape,512);
    assemble(c,ref); assemble(c,crosscheck);
    const auto oracle=measure(ref,ref);
    const auto old=measure(pre,ref), direct=measure(base,ref), curved=measure(candidate,ref);
    const auto coarseRef=measure(crosscheck,ref);
    const auto initial=integrateMaterialMoments(c,pre,0);
    for (const auto* s : {&pre,&base,&recut,&candidate,&crosscheck,&ref}) {
        if (s==&recut && release) continue; // identical to base on release
        const auto a=measure(*s,ref);
        const auto moments=integrateMaterialMoments(c,*s,0);
        check(s->time==pre.time && std::abs(moments.mass-initial.mass)<1e-12 &&
              (moments.momentum-initial.momentum).norm()<1e-12 && moments.kinetic_energy==0.,
              "not a stationary material-preserving comparison");
        for (size_t e=0;e<s->edgeCount();++e)
            check(s->rest_length[e]>0 && std::abs(s->s[e+1]-s->s[e]-s->rest_length[e])<1e-12,
                  "inconsistent material coordinates");
        check(a.netForce<1e-9 && a.netMoment<1e-9,"unbalanced internal bending forces");
        check((s->position.front()-pre.position.front()).norm()<1e-12 &&
              (s->position.back()-pre.position.back()).norm()<1e-12,"patch endpoints moved");
        if (shape==Shape::Straight) {
            check(a.energy<1e-18 && a.probe.norm()<1e-9 && a.shapeError<1e-12,"bending straight line");
            for (auto f:s->bending_force) check(f.norm()<1e-8,"spurious straight-line force");
        }
        if (s!=&crosscheck && s!=&ref) checkProbe(c,*s,a.probe);
        std::cout<<(shape==Shape::Straight?"straight":shape==Shape::Circle?"circle":"variable")<<','
            <<(release?"split":"merge")<<','<<(s==&pre?"before":s==&base?"direct":s==&recut?"linear-recut":s==&candidate?"candidate":
            s==&ref?"ref1024":"ref512")<<','<<1000*a.shapeError<<','<<s->curvature[1]<<','<<a.energy<<','
            <<a.energy-old.energy<<','<<a.bandEnergy<<','<<(a.probe-oracle.probe).norm()<<','
            <<(a.probe-old.probe).norm()<<','<<s->tension[0]<<','<<a.axialEnergy-old.axialEnergy<<','
            <<(a.axialEnergy-old.axialEnergy)+(a.energy-old.energy)<<'\n';
    }
    check(std::abs(oracle.bandEnergy-coarseRef.bandEnergy)<.001 &&
          (oracle.probe-coarseRef.probe).norm()<.02,"fine references disagree");
    if (shape!=Shape::Straight) {
        check(curved.shapeError<direct.shapeError,"candidate did not improve local geometry");
        check((curved.probe-oracle.probe).norm()<(direct.probe-oracle.probe).norm(),
              "candidate did not improve the adjacent force observable");
        const double continuumTension=(stretch-1.)*c.line.EA;
        check(std::abs(candidate.tension[0]-continuumTension)<std::abs(base.tension[0]-continuumTension),
              "first tension moved away from reference");
        if (release || shape==Shape::Variable) {
            check(std::abs(curved.bandEnergy-oracle.bandEnergy)<std::abs(direct.bandEnergy-oracle.bandEnergy),
                  "wrong interior energy response");
        }
        if (release) check(base.curvature[1]<1e-10 && candidate.curvature[1]>.1,"missing inserted curvature");
        else check(std::abs(curved.energy-old.energy)<std::abs(direct.energy-old.energy),"larger merge energy jump");
    }
    if (shape==Shape::Circle) {
        check(std::abs(oracle.bandEnergy-.5*c.line.EI*.4*.4*(bandEnd-.375))<1e-7,
              "fine circular arc differs from analytical bending energy");
        check(std::abs(candidate.curvature[1]-.4)<.003,"circle lost its material curvature");
    }
}
// F09-1: change only the position of the inserted node, at the same
// material coordinate and with the same two natural lengths in every trial.
void circleSplitSweep(const SolverCase& c) {
    auto pre=mesh(Shape::Circle,{0.,.75,1.25,1.75,2.25,2.75,length});
    assemble(c,pre);
    const auto direct=event(c,pre,true);
    const Vec3 chord=direct.position[1], arc=curvedPoint(pre,direct.s[1]);
    auto ref=fine(Shape::Circle,1024);
    assemble(c,ref);
    const auto old=measure(pre,ref);
    const double parent=pre.tension[0];
    check(std::abs(direct.rest_length[0]-.25)<1e-12 && std::abs(direct.rest_length[1]-.50)<1e-12 &&
          (arc-chord).norm()>.001,"not a curved 0.25/0.50 m split");
    auto referenceTension=[&](double a,double b) {
        double sum=0.;
        for (size_t i=0;i<ref.edgeCount();++i)
            sum+=ref.tension[i]*std::max(0.,std::min(b,ref.s[i+1])-std::max(a,ref.s[i]));
        return sum/(b-a);
    };
    const double nearRef=referenceTension(0.,direct.s[1]), farRef=referenceTension(direct.s[1],pre.s[1]);
    const double continuum=c.line.EA*(stretch-1.);
    check(std::abs(nearRef-continuum)<1e-5 && std::abs(farRef-continuum)<1e-5,
          "reference tension does not match circular fixture prestrain");
    std::cout<<"alpha,shape_error_mm,parent_N,near_N,far_N,near_jump_N,far_jump_N,near_ref_N,far_ref_N,"
               "delta_axial_mJ,delta_bending_mJ,delta_total_mJ\n";
    Measures chordMeasure{};
    for (int k=0;k<=100;++k) {
        const double alpha=k/100.;
        auto trial=direct;
        trial.position[1]=chord+(arc-chord)*alpha;
        assemble(c,trial);
        const auto m=measure(trial,ref);
        const double nearJump=trial.tension[0]-parent, farJump=trial.tension[1]-parent;
        const double axial=1000.*(m.axialEnergy-old.axialEnergy), bend=1000.*(m.energy-old.energy);
        if (k==0) {
            chordMeasure=m;
            check(std::abs(nearJump)+std::abs(farJump)<1e-10 && std::abs(axial)<1e-8,
                  "chord split changed parent strain");
        }
        const double chordJump=1000.*(chordMeasure.energy-old.energy);
        if (k==35) check(m.shapeError<chordMeasure.shapeError &&
                          std::abs(trial.tension[0]-nearRef)<std::abs(parent-nearRef) &&
                          std::abs(trial.tension[1]-farRef)<std::abs(parent-farRef) &&
                          std::abs(axial+bend)<std::abs(chordJump),
                          "intermediate circle split lost the observed tradeoff");
        if (k==100) check(m.shapeError<chordMeasure.shapeError && axial+bend>chordJump,
                           "full arc no longer reproduces frozen split comparison");
        for (size_t i=0;i<pre.nodeCount();++i)
            check((trial.position[i==0 ? 0 : i+1]-pre.position[i]).norm()<1e-12,
                  "sweep moved an old node");
        std::cout<<alpha<<','<<1000.*m.shapeError<<','<<parent<<','<<trial.tension[0]<<','<<trial.tension[1]
                 <<','<<nearJump<<','<<farJump<<','<<nearRef<<','<<farRef<<','<<axial<<','<<bend<<','<<axial+bend<<'\n';
    }
}
// Long moving-arc component experiment. Keep the same state and integrator through all crossings.
void multiRelease(SolverCase c,const std::string& scheme,double dt,const std::string& dir,double ds,double endTime,bool sample5ms=false,
                  int retryStart=0,int retryCount=0,bool bandAudit=false) {
    const bool balanced=scheme=="load-balanced";
    check(scheme=="arc" || scheme=="chord" || balanced,"expected arc, chord or load-balanced");
    check(!balanced || c.line.EI==0.,"this load-balanced comparison requires EI=0");
    if (balanced) c.release_split_policy=ReleaseSplitPolicy::LoadBalanced;
    check(std::isfinite(dt) && dt>0 && dt<=50e-6 && std::abs(.0005/dt-std::round(.0005/dt))<1e-8,
          "step must divide the 0.5 ms sampling interval");
    c.dt=dt; c.t_end=endTime; c.payout_speed=.05;
    c.ds=ds; c.payout_min_first_edge_length=.5*ds;
    const double lead=.010, spacing=c.ds/c.payout_speed, shift=c.payout_speed*lead;
    check(std::isfinite(ds) && ds>2*shift && 3.5*ds<length &&
          std::isfinite(endTime) && endTime>=lead && endTime/dt<2e9 &&
          std::abs(endTime/dt-std::round(endTime/dt))<1e-6,"invalid fixture mesh or duration");
    std::vector<double> knots={0.,1.5*ds-shift,2.5*ds-shift};
    for(int i=3;(i+.5)*ds<length-1e-12;++i) knots.push_back((i+.5)*ds);
    knots.push_back(length);
    auto s=mesh(Shape::Circle,knots);
    DerAxialBendingModel bending; DerAxialModel axial; CenterlineLumpedModel lumped;
    InternalModel* selected=&bending;
    if(c.element_model==ElementModelKind::DerAxial)selected=&axial;
    if(c.element_model==ElementModelKind::CenterlineLumped)selected=&lumped;
    InternalModel& model=*selected;
    // Sample the original physical velocity field even when its mesh is refined.
    setMovingInitialState(c,s,.75-shift,&model);
    const auto initialNodes=s.nodeCount();
    F09CaseReplay replay(dir);
    replay.finish(c,c.t_end,lead,scheme); // Record the requested case even if a later step is rejected.
    const auto outcome=[&](const char* status,double accepted,double attempted,const std::string& reason) {
        std::ofstream out; out.exceptions(std::ios::badbit|std::ios::failbit);
        out.open(std::filesystem::path(dir)/"outcome.csv");
        out<<"status,accepted_until_s,attempted_until_s,message\n"<<std::setprecision(16)
           <<status<<','<<accepted<<','<<attempted<<','<<std::quoted(reason)<<'\n';
    };
    outcome("incomplete",0.,0.,"");
    replay.frame(0,s);
    std::ofstream events; events.exceptions(std::ios::badbit|std::ios::failbit);
    events.open(std::filesystem::path(dir)/"events.csv"); events<<std::setprecision(15)
        <<"release,time_s,nodes_pre,nodes_post,length_m,angle_deg,parent_N,near_N,far_N,split_result,tangent_shift_m\n";
    PayoutRetrievalTopology topology; ImexAxialIntegrator imex; SemiImplicitEulerIntegrator euler;
    TimeIntegrator& integrator=c.integrator==IntegratorKind::SemiImplicitEuler?static_cast<TimeIntegrator&>(euler):imex;
    UniformPropertyField props; SolverDiagnostics diag;
    ForceBuffer external; external.resize(s.nodeCount()); external.clear();
    const auto steps=[&](double seconds){return int(std::lround(seconds/dt));};
    for (int step=1;step<=steps(c.t_end);++step) {
        if(step==retryStart) {
            check(selected==&bending,"retry window requires the bending fixture");
            auditRetryWindow(c,s,topology,bending,external,dir,step,retryCount);
            outcome("window-audit",s.time,step*dt,"branch outcomes in window_macro.csv");
            return;
        }
        topology.updateActiveSet(c,s,dt);
        props.updateEdgeProperties(c,s);
        const auto status=integrator.step(c,s,external,model,dt);
        if (status.status!=SolverStatus::Ok) {
            outcome("failed",s.time,step*dt,status.message);
            throw std::runtime_error("step rejected at t="+std::to_string(step*dt)+" s: "+status.message);
        }
        s.time=step*dt;
        const double expected=lead+spacing*s.payout_node_release_count;
        // Save the old mesh before finalizeStep inserts a node; let the topology decide when it crosses.
        const bool pending=s.rest_length[0]>=s.rest_length[1]+c.payout_min_first_edge_length-1e-12;
        if (pending) {
            model.updateDiagnostics(c,s,diag);
            replay.frame(step,s);
            const auto oldCount=s.nodeCount();
            const double parent=s.tension[0], angle=std::acos(std::clamp(dot(s.edge_tangent[0],s.edge_tangent[1]),-1.,1.))*180./std::acos(-1.);
            const auto candidate=scheme=="arc" ? curvedPoint(s,s.rest_length[0]-s.rest_length[1]) : Vec3{};
            const auto oldIDs=s.node_id;
            check(topology.finalizeStep(c,s,s.time) && s.nodeCount()==oldCount+1 &&
                  std::abs(s.time-expected)<=dt*1.01,"missing or mistimed release");
            check(s.node_id[0]==oldIDs[0] && std::equal(oldIDs.begin()+1,oldIDs.end(),s.node_id.begin()+2),
                  "release changed surviving material identities");
            if (scheme=="arc") s.position[1]=candidate;
            s.markKinematicsDirty(); assemble(c,s,&model);
            external.resize(s.nodeCount()); external.clear();
            double shiftAlong=0.;
            const char* result=scheme=="arc"?"arc":"equal-tension";
            if (balanced) {
                auto assembleForces=[&](SimulationState& trial) {
                    model.ensureKinematics(trial);
                    refreshNodeMassMatrices(c,trial);
                    auto total=external;
                    model.addExplicitInternalForces(c,trial,total);
                    return total;
                };
                auto total=assembleForces(s);
                result=balanceReleaseSplit(c,s,s.time,total,shiftAlong,assembleForces);
            }
            events<<s.payout_node_release_count<<','<<s.time<<','<<oldCount<<','<<s.nodeCount()<<','<<s.s.back()<<','
                  <<angle<<','<<parent<<','<<s.tension[0]<<','<<s.tension[1]<<','<<result<<','<<shiftAlong<<'\n';
            replay.frame(step,s);
            if (bandAudit) {
                check(f09_band::run(c,s,topology,dir),"a band-refinement branch stopped; see band_outcomes.csv");
                outcome("completed",c.t_end,c.t_end,"local band branches in band_history.csv"); return;
            }
        } else {
            check(!topology.finalizeStep(c,s,s.time),"unrecorded release");
            const double rel=s.time-(lead+spacing*std::round((s.time-lead)/spacing));
            if (step==steps(c.t_end) || step%steps(sample5ms?.005:.1)==0 || (rel>=-.010-dt*1.01 && rel<=.060+dt*1.01 && step%steps(.0005)==0)) {
                model.updateDiagnostics(c,s,diag); replay.frame(step,s);
            }
        }
        check(std::abs(s.s.back()-length-c.payout_speed*s.time)<1e-8 &&
              s.position.front().norm()<1e-12 && s.velocity.front().norm()<1e-12,
              "wrong material stroke or inlet motion");
        for (size_t i=0;i<s.nodeCount();++i)
            check(std::isfinite(s.position[i].norm2()) && std::isfinite(s.velocity[i].norm2()),"nonfinite trajectory");
    }
    const int expectedCount=1+static_cast<int>(std::floor((endTime-lead)/spacing+1e-12));
    check(s.payout_node_release_count==expectedCount && !s.payout_node_retrieval_count &&
          s.nodeCount()==initialNodes+expectedCount,"incorrect final release or node count");
    outcome("completed",s.time,s.time,"");
    std::cout<<scheme<<" end_s="<<s.time<<" deployed_m="<<s.s.back()<<" nodes="<<s.nodeCount()<<"\n";
}
} // namespace

int main(int argc,char** argv) {
    try {
        SolverCase c;
        c.element_model=ElementModelKind::DerAxialBending; c.integrator=IntegratorKind::ImexAxial;
        c.topology=TopologyMode::PayoutRetrieval; c.payout_speed=0.;
        c.payout_event_substepping_enabled=c.payout_material_transport_enabled=c.bidirectional_transport_enabled=true;
        c.ds=.5; c.payout_min_first_edge_length=.25; c.line_length=length;
        c.line.EA=1000.; c.line.EI=1.; c.line.mass_per_length=.5;
        c.line.wet_weight_per_length=c.line.Cd_n=c.line.Cd_t=c.line.damping_per_length=0.;
        if (argc==1) {
            auto s=mesh(Shape::Circle,{0.,.75,1.25,1.75,2.25,2.75,length});
            assemble(c,s);
            const auto storage=sampleDerBendingStorage(s);
            auto perturb=[&](double h) {
                auto q=s;
                q.rest_length[0]+=h;
                assemble(c,q);
                return sampleDerBendingStorage(q).energy;
            };
            check(storage.energy>0. && storage.inlet_length_derivative<0. &&
                std::abs((perturb(1e-5)-perturb(-1e-5))/2e-5-storage.inlet_length_derivative)<1e-9,
                "inlet bending power disagrees with frozen material-length perturbation");
        }
        std::cout<<std::setprecision(12);
        if((argc==6 || argc==7) && std::string(argv[1])=="--d2-element"){
            const std::string name=argv[2];
            if(name=="centerline-lumped"){
                c.element_model=ElementModelKind::CenterlineLumped;c.integrator=IntegratorKind::SemiImplicitEuler;
                c.payout_material_transport_enabled=c.bidirectional_transport_enabled=false;
                c.line.EI=0.;
            }else if(name=="der-axial"){
                c.element_model=ElementModelKind::DerAxial;c.line.EI=0.;
            }else check(name=="der-axial-bending","unknown straight-sided model");
            check(!std::filesystem::exists(argv[4]),"use a new output directory");
            c.compression=CompressionMode::Bilinear;c.compression_ratio=std::stod(argv[3]);
            validateAxialMaterial(c);
            const std::string split=argc==7?argv[6]:"arc";
            check(split=="arc" || split=="chord","D2 comparison expects arc or chord");
            multiRelease(c,split,.78125e-6,argv[4],.125,std::stod(argv[5]),true);return 0;
        }
        if(argc==5 && std::string(argv[1])=="--d2-compression-ratio"){
            check(!std::filesystem::exists(argv[3]),"use a new output directory");
            c.compression=CompressionMode::Bilinear; c.compression_ratio=std::stod(argv[2]);
            dynamics_solver::validateAxialMaterial(c);
            multiRelease(c,"arc",.78125*1e-6,argv[3],.125,std::stod(argv[4]),true); return 0;
        }
        if(argc==5 && std::string(argv[1])=="--d2-slack-law"){
            const std::string law=argv[2];
            check(law=="continuous-rod" || law=="tension-only","unknown axial law");
            check(!std::filesystem::exists(argv[3]),"use a new output directory");
            c.compression=law=="continuous-rod"?CompressionMode::LinearCompressionAllowed:CompressionMode::TensionOnly;
            multiRelease(c,"arc",.78125*1e-6,argv[3],.125,std::stod(argv[4]),true); return 0;
        }
        if(argc==3 && std::string(argv[1])=="--d2-band-refinement"){
            multiRelease(c,"arc",.78125*1e-6,argv[2],.125,.20,false,0,0,true); return 0;
        }
        if(argc==6 && std::string(argv[1])=="--retry-window"){
            const double dt=std::stod(argv[2])*1e-6;
            const int start=std::stoi(argv[4]), count=std::stoi(argv[5]);
            check(start>0 && count>0,"expected positive first step and window length");
            multiRelease(c,"arc",dt,argv[3],.125,(start-1.+count)*dt,dt>1e-5,start,count);
            return 0;
        }
        const bool sample5ms=argc==9 && std::string(argv[8])=="--sample-5ms";
        if ((argc==5 || argc==7 || argc==8 || sample5ms) && std::string(argv[1])=="--multi-release") {
            if (argc>=8) {
                c.line.EI=std::stod(argv[7]);
                check(std::isfinite(c.line.EI) && c.line.EI>=0.,"expected finite, nonnegative EI");
            }
            multiRelease(c,argv[2],std::stod(argv[3])*1e-6,argv[4],
                         argc>=7?std::stod(argv[5]):.5,argc>=7?std::stod(argv[6]):21.,sample5ms); return 0;
        }
        if (argc==2 && std::string(argv[1])=="--circle-split-sweep") { circleSplitSweep(c); return 0; }
        const bool leadIn=argc>=2 && std::string(argv[1])=="--material-reference-leadin";
        if (argc>=5 && argc<=7 && (std::string(argv[1])=="--material-reference" || leadIn)) {
            const std::string action=argv[2];
            check(action=="split" || action=="merge","expected split or merge");
            const bool split=action=="split";
            const int n=std::stoi(argv[3]);
            const double dt=1e-6*std::stod(argv[4]);
            check(n>=8 && n<=128 && n%4==0 && dt>=1e-6 && dt<=50e-6 &&
                  std::abs(.06/dt-std::round(.06/dt))<1e-7,"invalid reference mesh or time step");
            c.payout_speed=split ? .05 : -.05;
            std::vector<double> knots={0.,.75,1.25,1.75,2.25,2.75,length};
            if (!split) knots.insert(knots.begin()+1,.25);
            constexpr double lead=.010;
            if (leadIn) {
                // The second edge sets the nominal crossing spacing; keep it at 0.50 m.
                knots[1]-=c.payout_speed*lead;
                knots[2]-=c.payout_speed*lead;
            }
            auto pre=mesh(Shape::Circle,knots), ref=fine(Shape::Circle,n);
            // Common smooth inlet limit; at all coarse free nodes this is the F09-2 velocity.
            for (auto s:{&pre,&ref}) setMovingInitialState(c,*s,knots[1]);
            std::vector<SimulationState> approach;
            if (leadIn) {
                approach=f09Approach(c,pre,dt,lead);
                pre=approach.back();
            }
            auto mapped=event(c,pre,split);
            assemble(c,mapped);
            const auto m0=measure(pre,pre),m1=measure(mapped,pre);
            std::cout<<"event local T before="<<pre.tension[0]<<","<<pre.tension[1]
                     <<" after="<<mapped.tension[0]<<" dUax_J="<<m1.axialEnergy-m0.axialEnergy
                     <<" dUb_J="<<m1.energy-m0.energy<<'\n';
            verifyMaterialReference(c,pre,mapped,split ? curvedPoint(pre,mapped.s[1]) : Vec3{},ref,
                                    dt,argc>=6 ? argv[5] : "",argc==7 ? argv[6] : "",approach);
            return 0;
        }
        if ((argc==2 || argc==3) && std::string(argv[1])=="--moving-circle-split") {
            c.payout_speed=.05;
            auto pre=mesh(Shape::Circle,{0.,.75,1.25,1.75,2.25,2.75,length});
            for (size_t i=1;i<pre.nodeCount();++i) pre.velocity[i]=Vec3{.08,.03,-.045}*pre.s[i];
            assemble(c,pre);
            const auto direct=event(c,pre,true);
            verifyMovingSplit(c,pre,direct,curvedPoint(pre,direct.s[1]),argc==3 ? argv[2] : "");
            return 0;
        }
        check(argc==1,"unknown frozen remesh option");
        std::cout<<"shape,event,method,shape_error_mm,kappa_first_per_m,energy_J,"
                   "delta_energy_J,band_energy_J,probe_error_N,probe_change_N,first_tension_N,"
                   "delta_axial_energy_J,delta_total_elastic_J\n";
        for (const auto shape:{Shape::Straight,Shape::Circle,Shape::Variable})
            for (bool release:{true,false}) run(c,shape,release);
        return 0;
    } catch(const std::exception& ex) {std::cerr<<ex.what()<<'\n'; return 1;}
}
