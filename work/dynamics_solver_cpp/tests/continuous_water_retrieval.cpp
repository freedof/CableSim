#include <algorithm>
#include <array>
#include <cmath>
#include <filesystem>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <memory>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

#include "dynamics_solver/dynamics_solver.h"
#include "dynamics_solver/model/der_axial_model.h"
#include "dynamics_solver/model/line_inertia.h"
#include "dynamics_solver/model/payout_retrieval_topology.h"
#include "dynamics_solver/model/uniform_property_field.h"
#include "dynamics_solver/physics/basic_force_models.h"
#include "dynamics_solver/physics/constant_environment_field.h"
#include "dynamics_solver/physics/prescribed_tow_point_boundary.h"
#include "dynamics_solver/time/imex_axial.h"
#include "../src/model/local_arc_candidate.h"

using namespace dynamics_solver;
namespace {
constexpr double length=6.75, speed=.05, stretch=1.0002, sampleLength=.01;
struct Stroke {
    int samples;
    double withdrawal() const { return sampleLength*samples; }
    double duration() const { return withdrawal()/speed; }
};
constexpr Stroke shortStroke{52},longStroke{240};
void require(bool b,const std::string& msg) { if(!b) throw std::runtime_error(msg); }
void near(double a,double b,double tol,const char* msg) { require(std::abs(a-b)<=tol,msg); }

struct Value { double tension; Vec3 p; double k; };
struct Frame { Value value; int count; double edgeMax; Vec3 sumDp; double sumDk,sumDT,absDp,absDk,absDT;
    int deleted{},kept{}; double second{},peakSecond{}; };
struct Decision { bool deleted=true; const char* reason="prescribed"; double reserve{},angle{},score{}; };
using Series=std::vector<Frame>;
struct Tables {
    std::ofstream frames,events,fields,eventFields,rejected;
    explicit Tables(const char* dir,bool tail=false,bool trace=false) {
        if(!dir) return;
        std::filesystem::create_directories(dir);
        frames.open(std::filesystem::path(dir)/"frames.csv"); events.open(std::filesystem::path(dir)/"events.csv");
        require(frames && events,"cannot create audit files");
        if(tail || trace) {
            fields.open(std::filesystem::path(dir)/"material_nodes.csv");
            require(fields.is_open(),"cannot create field audit");
            fields<<std::setprecision(17)<<"time,mesh,dt,from_tip,x,y,z,vx,vy,vz,normal_added_mass_per_m\n";
        }
        if(trace) {
            eventFields.open(std::filesystem::path(dir)/"event_nodes.csv");
            require(eventFields.is_open(),"cannot create pre/post audit");
            eventFields<<std::setprecision(17)<<"event,side,time,mesh,dt,from_tip,x,y,z,vx,vy,vz,normal_added_mass_per_m\n";
        }
        frames<<std::setprecision(12)<<"direction,mesh,cut,timestep,time,retrieved,events,max_edge,T,Px,Py,Pz,K,"
            "ref_T,ref_Px,ref_Py,ref_Pz,ref_K,dT,dP,dK,sum_jump_T,sum_jump_P_norm,sum_jump_K,sum_abs_T,sum_abs_P,sum_abs_K,"
            "policy,deleted,kept,second,peak_second\n";
        events<<std::setprecision(12)<<"direction,mesh,cut,timestep,index,time,retrieved,wet_length,first_before,first_after,second_after,"
            "T_before,T_after,Px_before,Py_before,Pz_before,Px_after,Py_after,Pz_after,K_before,K_after,dT,dP,dK,"
            "policy,action,reason,required_reserve,old_max_angle_deg,score,remaining_withdrawal\n";
    }
};
void writeField(std::ofstream& out,const SolverCase& c,const SimulationState& s,int index=0,const char* side="") {
    const double mu=.25*std::acos(-1.)*c.rho_water*c.line.diameter*c.line.diameter*c.line.Ca_n;
    for(size_t i=0;i<s.nodeCount();++i) {
        const auto x=s.position[i], v=i?s.velocity[i]:inletMaterialVelocity(c,s,s.time);
        if(index) out<<index<<','<<side<<',';
        out<<s.time<<','<<c.ds<<','<<c.dt<<','<<s.s.back()-s.s[i]<<','<<x.x<<','<<x.y<<','<<x.z
           <<','<<v.x<<','<<v.y<<','<<v.z<<','<<mu<<'\n';
    }
}
Value read(const SolverCase& c,const SimulationState& s) {
    // Same near-inlet reference interval on every mesh, not just edge zero.
    double t=0.;
    for(size_t e=0;e<s.edgeCount() && s.s[e]<.25;++e)
        t+=s.tension[e]*(std::min(.25,s.s[e+1])-s.s[e])/.25;
    const auto w=sampleConsistentWaterInertia(c,s,s.time);
    require(std::isfinite(t+w.momentum.norm()+w.kinetic_energy),"nonfinite sample");
    return {t,w.momentum,w.kinetic_energy};
}
void refresh(const SolverCase& c,SimulationState& s) {
    s.s[0]=0.;
    for(size_t i=0;i<s.edgeCount();++i) s.s[i+1]=s.s[i]+s.rest_length[i];
    for(size_t i=0;i<s.nodeCount();++i) {
        const double rep=.5*((i?s.rest_length[i-1]:0.)+(i<s.edgeCount()?s.rest_length[i]:0.));
        s.representative_length[i]=rep;
        s.mass_gravity[i]=s.mass_inertia[i]=c.line.mass_per_length*rep;
        s.inverse_mass[i]=1./s.mass_inertia[i];
    }
    s.payout_deployed_length=s.s.back(); s.payout_first_edge_rest_length=s.rest_length[0];
    UniformPropertyField{}.updateEdgeProperties(c,s); s.markKinematicsDirty();
    SolverDiagnostics diag; DerAxialModel{}.updateDiagnostics(c,s,diag);
}

// Generate connectivity on a copy. Only this test accepts a wet candidate;
// no call to the production wet finalizeStep bypasses its admissibility checks.
void remap(const SolverCase& c,SimulationState& state,double cut,const detail::ArcMerge* proposed=nullptr) {
    auto next=state;
    const auto m0=integrateMaterialMoments(c,state,state.time);
    const double patch=state.rest_length[0]+state.rest_length[1]+state.rest_length[2];
    detail::ArcMerge q{};
    if(proposed) q=*proposed;
    else if (cut>0.) {
        const std::string kind=detail::proposeLocalArc(c,state,state.time,q,cut);
        require(kind=="local-arc","candidate rejected at t="+std::to_string(state.time)+": "+kind);
    }
    auto dry=c; dry.line.added_mass_enabled=false;
    PayoutRetrievalTopology topo;
    require(topo.stageStartEvent(dry,next,c.dt) && topo.finalizeStep(dry,next,next.time),"missing dry retrieval");
    if(cut>0.) {
        next.position[1]=q.position; next.velocity[1]=q.velocity; next.acceleration[1]=q.acceleration;
        next.node_id[1]=next.next_node_id++;
        next.rest_length[0]=q.cut; next.rest_length[1]=patch-q.cut;
    }
    refresh(c,next);
    near(next.s.back(),state.s.back(),2e-11,"event changed deployed length");
    const auto m1=integrateMaterialMoments(c,next,next.time);
    near((m1.momentum-m0.momentum).norm(),0.,1e-10,"event changed material momentum");
    state=std::move(next);
}

// Redistribute A-B-C into A-Q-C, keeping C-D unchanged. The two lengths
// follow the old stretched material path; of the circle intersections choose
// the one on the old side of AC. Only B is replaced by a new material point.
bool redistribute(const SolverCase& c,const SimulationState& old,double q,SimulationState& s) {
    const double l=old.rest_length[0], L=old.s[2], f=(q-l)/old.rest_length[1];
    if(f<0 || f>=1) return false;
    const Vec3 ab=old.position[1]-old.position[0],bc=old.position[2]-old.position[1],ac=ab+bc;
    const double a=ab.norm()+f*bc.norm(),b=(1-f)*bc.norm(),d=ac.norm(),eps=1e-12*L;
    if(d<eps || std::abs(a-b)>d+eps || a+b<d-eps) return false;
    const Vec3 axis=ac*(1./d), radial=ab-axis*dot(axis,ab);
    const double x=.5*(d+(a-b)*(a+b)/d);
    Vec3 aq=axis*x;
    if(radial.norm()>eps) aq+=normalized(radial)*std::sqrt(std::max(0.,(a-x)*(a+x)));
    else if(std::abs(a+b-d)>eps) return false;
    const Vec3 old2p=(inletMaterialVelocity(c,old,old.time)+old.velocity[1])*l+
        (old.velocity[1]+old.velocity[2])*(L-l);
    const Vec3 inlet=old.velocity[0]+aq*(payoutInstantaneousSpeed(c,old.time)/q);
    s=old; s.rest_length[0]=q; s.rest_length[1]=L-q;
    s.position[1]=old.position[0]+aq; s.velocity[1]=(old2p-inlet*q-old.velocity[2]*(L-q))*(1./L);
    s.acceleration[1]=old.acceleration[1]*(1-f)+old.acceleration[2]*f;
    s.node_id[1]=s.next_node_id++;
    refresh(c,s); return true;
}

// Compare material fields on the union of old/new knots; identical downstream
// fields cancel in the water integrals. Normalize using only the local patch.
double quality(const SolverCase& c,const SimulationState& a,const SimulationState& b,int n,const Value& wa) {
    const double S=a.s[3], h=c.ds;
    std::vector<double> knots{0.,S};
    for(int i=1;i<3;++i) knots.push_back(a.s[i]);
    for(int i=1;i<n;++i) knots.push_back(b.s[i]);
    std::sort(knots.begin(),knots.end());
    auto edge=[](const SimulationState& s,int n,double x) {
        int e=0; while(e+1<n && x>s.s[e+1]) ++e; return e;
    };
    auto point=[&](const SimulationState& s,int n,double x) {
        const int e=edge(s,n,x);
        return s.position[e]+(s.position[e+1]-s.position[e])*((x-s.s[e])/s.rest_length[e]);
    };
    double err=0;
    for(size_t i=1;i<knots.size();++i) {
        const double x=knots[i], mid=.5*(x+knots[i-1]);
        if(x-knots[i-1]<1e-12*h) continue;
        err=std::max(err,(point(a,3,x)-point(b,n,x)).norm()/(.02*h));
        const double ta=a.tension[edge(a,3,mid)],tb=b.tension[edge(b,n,mid)];
        if(ta>1e-5 && tb<=0.) return 1e20;
        err=std::max(err,std::abs(ta-tb)/(.01+.10*std::max(ta,tb)));
    }
    const auto w=read(c,b);
    const double vmax=std::max({.01,inletMaterialVelocity(c,a,a.time).norm(),
            a.velocity[1].norm(),a.velocity[2].norm(),a.velocity[3].norm()});
    const double added=c.rho_water*.25*std::acos(-1.)*c.line.diameter*c.line.diameter*
        std::max(c.line.Ca_n,c.line.Ca_t)*S;
    return std::max({err,(w.p-wa.p).norm()/(.02*added*vmax+1e-12),
                     std::abs(w.k-wa.k)/(.02*.5*added*vmax*vmax+1e-12)});
}

Decision adaptiveRemap(const SolverCase& c,SimulationState& s,double remainingWithdrawal) {
    require(s.edgeCount()>=3,"insufficient wet patch");
    require(remainingWithdrawal>0.,"no remaining retrieval");
    for(const auto& load:c.nodal_forces) require(s.nodeIndexForInitialId(load.node)>2,"attached patch node");
    for(const auto& spring:c.spring_dampers) require(s.nodeIndexForInitialId(spring.node)>2,"attached patch spring");
    require(s.active[1] && s.active[2] && !s.constrained[1] && !s.constrained[2],"inactive or constrained patch");
    const double h=c.ds,min=c.payout_min_first_edge_length,max=1.2*h;
    // Keep two seconds of travel (at least 0.1 h), unless the prescribed
    // stroke will end sooner. The sampling interval does not enter this rule.
    const double reserve=std::min(remainingWithdrawal,std::max(.10*h,2.*std::abs(c.payout_speed)));
    const auto w=read(c,s); const auto m=integrateMaterialMoments(c,s,s.time);
    const auto oldNodes=s.nodeCount(); const double wet=s.s.back();
    const double angle=std::acos(std::clamp(std::min(dot(s.edge_tangent[0],s.edge_tangent[1]),
                    dot(s.edge_tangent[1],s.edge_tangent[2])),-1.,1.))*180./std::acos(-1.);
    const char* keepReason="delete-length-or-reserve";
    for(int n:{2,3}) {
        const double L=s.s[n==2?3:2]; // length shared by the first two candidate edges
        const double lo=std::max(min+reserve,L-max),hi=std::min(max,L-min);
        if(hi<lo-1e-12*h) continue;
        SimulationState best; double bestScore=2.;
        for(int i=0;i<=16;++i) {
            const double q=lo+std::max(0.,hi-lo)*i/16.,second=L-q;
            std::vector<double> sizes{q,second};
            if(n==3) sizes.push_back(s.rest_length[2]);
            if(s.edgeCount()>3) sizes.push_back(s.rest_length[3]);
            bool admissible=true;
            for(size_t j=0;j<sizes.size();++j)
                if(sizes[j]<min-1e-10 || sizes[j]>max+1e-10 ||
                   (j && std::max(sizes[j],sizes[j-1])>2*std::min(sizes[j],sizes[j-1])+1e-10)) admissible=false;
            if(!admissible) continue;
            SimulationState trial;
            if(n==2) {
                keepReason="delete-shape-or-physics";
                detail::ArcMerge arc{};
                const std::string result=detail::proposeLocalArc(c,s,s.time,arc,q);
                if(result=="direct-degenerate" && (s.edge_tangent[0]-s.edge_tangent[1]).norm()<1e-12 &&
                   (s.edge_tangent[1]-s.edge_tangent[2]).norm()<1e-12) {
                    // Straight patch: the two arc intersections coincide.
                    int e=q<=s.s[1]?0:q<=s.s[2]?1:2;
                    const double f=(q-s.s[e])/s.rest_length[e];
                    arc.cut=q; arc.position=s.position[e]+(s.position[e+1]-s.position[e])*f;
                    arc.acceleration=s.acceleration[e]+(s.acceleration[e+1]-s.acceleration[e])*f;
                    Vec3 p2{};
                    for(int j=0;j<3;++j) p2+=((j?s.velocity[j]:inletMaterialVelocity(c,s,s.time))+s.velocity[j+1])*s.rest_length[j];
                    const Vec3 inlet=s.velocity[0]+(arc.position-s.position[0])*(c.payout_speed/q);
                    arc.velocity=(p2-inlet*q-s.velocity[3]*(L-q))*(1./L);
                } else if(result!="local-arc") continue;
                trial=s; remap(c,trial,q,&arc);
            } else if(!redistribute(c,s,q,trial)) continue;
            const double score=quality(c,s,trial,n,w);
            if(std::isfinite(score) && score<=1 && score<bestScore) { bestScore=score; best=std::move(trial); }
        }
        if(bestScore<=1.) {
            near(best.s.back(),wet,2e-11,"adaptive event length");
            const auto after=integrateMaterialMoments(c,best,best.time);
            near(after.mass,m.mass,1e-11,"adaptive event mass");
            near((after.momentum-m.momentum).norm(),0.,1e-10,"adaptive event momentum");
            require(best.nodeCount()==oldNodes-(n==2?1:0),"wrong adaptive node count");
            s=std::move(best); return {n==2,n==2?"delete-admissible":keepReason,reserve,angle,bestScore};
        }
    }
    throw std::runtime_error("no admissible adaptive patch: h="+std::to_string(h)+" t="+std::to_string(s.time));
}

void checkShapeSelection(const SolverCase& c,const SimulationState& base) {
    // Same lengths and drive in all cases. Moving B along straight AC is
    // harmless; deleting C can destroy the bend even when two edges fit.
    for(double degrees:{0.,2.,60.}) {
        auto s=base;
        s.rest_length[1]=.8*c.ds;
        const double rad=degrees*std::acos(-1.)/180.;
        for(size_t e=0;e<s.edgeCount();++e)
            s.position[e+1]=s.position[e]+(e<2 ? Vec3{1,0,0}:Vec3{std::cos(rad),0,-std::sin(rad)})*(stretch*s.rest_length[e]);
        refresh(c,s);
        auto d=adaptiveRemap(c,s,shortStroke.withdrawal());
        require(d.deleted==(degrees!=60.),"shape sensitivity failure at "+std::to_string(degrees)+" degrees: "+d.reason);
        if(!d.deleted) require(std::string(d.reason)=="delete-shape-or-physics","incorrect shape rejection");
    }
}

std::pair<SolverCase,SimulationState> makeFixture(bool normal,double ds,double dt,bool coarse,double bend=.25,int divisions=1) {
    SolverCase c;
    c.ds=ds; c.dt=dt; c.max_steps=100000; c.integrator=IntegratorKind::ImexAxial; c.element_model=ElementModelKind::DerAxial;
    c.topology=TopologyMode::PayoutRetrieval; c.payout_speed=-speed;
    c.bidirectional_transport_enabled=c.payout_material_transport_enabled=c.payout_event_substepping_enabled=true;
    c.payout_event_refinement_wave_periods=0.;
    c.line_length=coarse ? length+ds*divisions-.25 : length;
    const double threshold=.5*ds;
    c.payout_initial_first_edge_length=coarse ? bend/divisions : ds;
    c.payout_min_first_edge_length=threshold;
    c.line.mass_per_length=.5; c.line.EA=10000.; c.line.EI=0.; c.line.diameter=.05;
    c.line.added_mass_enabled=true; c.line.Ca_n=1.; c.line.Ca_t=0.; c.line.wet_weight_per_length=.03;
    c.line.Cd_n=c.line.Cd_t=c.line.damping_per_length=0.;
    const double rad=2.*std::acos(-1.)/180.;
    const Vec3 x{1,0,0}, tangent{std::cos(rad),0,-std::sin(rad)};
    const Vec3 v=normal ? Vec3{0,.2,0} : normalized(x*.25+tangent*.5)*.2;
    c.tow_point_motion=TowPointMotionKind::ConstantVelocity;
    c.tow_point_velocity=v+x*(stretch*speed);
    auto s=makePayoutRetrievalInitialState(c);
    if(coarse && (bend!=.25 || divisions!=1)) {
        // Bisect every original B edge equally, including the two fitted to the corner.
        const double second=.25+ds*divisions-bend;
        for(int j=0;j<divisions;++j) {
            s.rest_length[j]=bend/divisions;
            s.rest_length[divisions+j]=second/divisions;
        }
        for(size_t e=0;e<s.edgeCount();++e) s.s[e+1]=s.s[e]+s.rest_length[e];
    }
    for(size_t i=0;i<s.nodeCount();++i) {
        s.position[i]=(x*std::min(bend,s.s[i])+tangent*std::max(0.,s.s[i]-bend))*stretch;
        s.velocity[i]=i?v:c.tow_point_velocity;
    }
    c.nodal_forces.push_back({s.node_id.back(),tangent*2.,{}});
    refresh(c,s);
    near(s.s.back(),length,1e-12,"initial geometry length");
    return {std::move(c),std::move(s)};
}

DynamicsSolver wetSolver(const SolverCase& c,const SimulationState& s) {
    ForceAssembler loads; loads.addModel(std::make_unique<WetWeightForce>());
    loads.addModel(std::make_unique<NodalExternalForce>());
    return DynamicsSolver(c,s,std::make_unique<PayoutRetrievalTopology>(),std::make_unique<UniformPropertyField>(),
        std::make_unique<ConstantEnvironmentField>(Vec3{}),std::make_unique<PrescribedTowPointBoundary>(c),
        std::make_unique<DerAxialModel>(),std::make_unique<ImexAxialIntegrator>(),std::move(loads));
}

Series simulate(bool normal,double ds,double cut,double dt,Tables& out,bool adaptive=false,Stroke stroke=shortStroke,bool uniformStart=false) {
    const int samples=stroke.samples; const double commandedWithdrawal=stroke.withdrawal(),end=stroke.duration();
    const bool coarse=cut>0 || adaptive;
    auto [c,s]=makeFixture(normal,ds,dt,coarse && !uniformStart);
    const double threshold=c.payout_min_first_edge_length;
    if(adaptive && ds==.5 && !normal) checkShapeSelection(c,s);
    if(coarse && s.rest_length[0]<=threshold+1e-10) {
        auto wet=c; wet.water_collinear_events_enabled=wet.water_bent_release_enabled=true;
        auto probe=s; PayoutRetrievalTopology topo;
        require(topo.stageStartEvent(wet,probe,dt),"guard check not staged");
        bool rejected=false;
        try { topo.finalizeStep(wet,probe,0.); }
        catch(const std::runtime_error& e) { rejected=std::string(e.what()).find("collinear")!=std::string::npos; }
        require(rejected && probe.node_id==s.node_id,"production accepted a bent wet retrieval");
    }
    Series series; Frame f{}; f.peakSecond=s.rest_length[1];
    const char* dir=normal?"normal":"chord";
    for(int sample=0;sample<=samples;++sample) {
        const double target=end*sample/samples;
        for(;;) {
            const double remaining=commandedWithdrawal-(length-s.s.back());
            if (s.rest_length[0]<=threshold+1e-10 && (!adaptive || remaining>1e-10)) {
                near(s.rest_length[0],threshold,1e-10,"missed retrieval threshold");
                const auto b=read(c,s);
                Decision choice;
                const bool eventAudit=adaptive && out.eventFields.is_open();
                if(eventAudit) writeField(out.eventFields,c,s,f.count+1,"before");
                if(adaptive) {
                    try { choice=adaptiveRemap(c,s,remaining); }
                    catch(const std::runtime_error& e) {
                        if(out.rejected.is_open())
                            out.rejected<<dir<<','<<ds<<','<<s.time<<','<<length-s.s.back()<<','<<remaining
                                        <<','<<s.rest_length[0]<<','<<f.count<<','<<e.what()<<'\n';
                        throw;
                    }
                } else remap(c,s,cut);
                if(eventAudit) writeField(out.eventFields,c,s,f.count+1,"after");
                if(choice.deleted) ++f.deleted; else ++f.kept;
                f.peakSecond=std::max(f.peakSecond,s.rest_length[1]);
                const auto a=read(c,s);
                const auto dp=a.p-b.p; const double dk=a.k-b.k, dT=a.tension-b.tension;
                ++f.count; f.sumDp+=dp; f.sumDk+=dk; f.sumDT+=dT;
                f.absDp+=dp.norm(); f.absDk+=std::abs(dk); f.absDT+=std::abs(dT);
                if(out.events.is_open()) out.events<<dir<<','<<ds<<','<<cut<<','<<dt<<','<<f.count<<','<<s.time<<','
                    <<s.time*speed<<','<<s.s.back()<<','<<threshold<<','<<s.rest_length[0]<<','<<s.rest_length[1]<<','<<b.tension<<','<<a.tension
                    <<','<<b.p.x<<','<<b.p.y<<','<<b.p.z<<','<<a.p.x<<','<<a.p.y<<','<<a.p.z
                    <<','<<b.k<<','<<a.k<<','<<dT<<','<<dp.norm()<<','<<dk<<','<<(adaptive?"adaptive":cut>0?"fixed":"reference")
                    <<','<<(!adaptive && cut==0.?"direct-merge":choice.deleted?"3-to-2":"3-to-3")<<','<<choice.reason<<','<<choice.reserve<<','<<choice.angle<<','<<choice.score<<','<<remaining<<'\n';
            }
            if(s.time>=target-1e-12) break;
            auto seg=c;
            const double crossing=s.time+(s.rest_length[0]-threshold)/speed;
            seg.t_end=(adaptive && remaining<=1e-10) || std::abs(crossing-target)<1e-10
                      ? target : std::min(target,crossing);
            require(seg.t_end>s.time,"no time progress at retrieval threshold");
            // The harness stops exactly at the audit threshold. The real solver
            // advances the wet line normally and must NOT process events itself.
            seg.payout_min_first_edge_length=threshold*.5;
            auto run=wetSolver(seg,s);
            if(out.eventFields.is_open() && s.time==0.) {
                // Observe existing steps without changing segment ends or the accepted step sequence.
                for(int k=1;k<20;++k) {
                    const double t=.01*k;
                    while(run.state().time<t-1e-12)
                        require(run.step().status==SolverStatus::Ok,"first-interval observation failed");
                    near(run.state().time,t,1e-10,"first-interval field time mismatch");
                    writeField(out.fields,c,run.state());
                }
            }
            const auto result=run.run();
            require(result.status==SolverStatus::Ok && run.diagnostics().topology_event_count==0,
                    "wet interval failed: "+result.message);
            const double start=s.time;
            s=run.state(); near(s.time,seg.t_end,1e-12,"incomplete interval");
            require(s.time>start,"retrieval interval did not advance");
        }
        near(s.s.back(),length-target*speed,2e-9,"withdrawal mismatch");
        f.value=read(c,s); f.edgeMax=*std::max_element(s.rest_length.begin(),s.rest_length.end()); f.second=s.rest_length[1];
        if(out.fields.is_open() && (target>=42.-1e-10 || out.eventFields.is_open())) {
            require(c.line.Ca_t==0.,"field audit assumes still water and normal-only added mass");
            writeField(out.fields,c,s);
        }
        if(adaptive) require(f.edgeMax<=1.2*ds+1e-10 && f.second>=threshold-1e-10 && s.rest_length[0]>=threshold-1e-10,"adaptive size bounds");
        series.push_back(f);
    }
    if(cut>0.) require(f.count==1+int(std::floor((end*speed-(.25-threshold)+1e-10)/(cut-threshold))),"incorrect event count");
    if(adaptive && ds==.5 && samples==shortStroke.samples) near(s.rest_length[0],threshold,1e-9,"unnecessary remesh at end of stroke");
    if(adaptive && samples==longStroke.samples)
        require(f.count>=10 && f.deleted>0 && f.kept>0,"long stroke needs at least ten real remesh events");
    return series;
}

void runEarlyPair(const std::filesystem::path& dir,bool meshSweep=false) {
    std::filesystem::create_directories(dir);
    std::ofstream audit(dir/"audit.csv");
    require(audit.is_open(),"cannot write paired audit");
    audit<<std::setprecision(17)<<"arm,time,mesh,dt,first,second,wet,nodes,early_remaps,T,Px,Py,Pz,K\n";
    auto observe=[&](const char* arm,SolverCase c,SimulationState s,bool early) {
        c.t_end=.30;
        if(early) {
            const double initial=s.rest_length[0];
            const auto choice=adaptiveRemap(c,s,longStroke.withdrawal());
            require(!choice.deleted && s.rest_length[0]>initial,"paired test did not redistribute the first edge");
        }
        const auto ids=s.node_id;
        std::ofstream nodes(dir/(std::string(arm)+".csv"));
        require(nodes.is_open(),"cannot write paired fields");
        nodes<<std::setprecision(17)<<"time,mesh,dt,from_tip,x,y,z,vx,vy,vz,normal_added_mass_per_m\n";
        auto run=wetSolver(c,s);
        for(int i=0;i<=30;++i) {
            const double t=.01*i;
            while(run.state().time<t-1e-12) {
                require(run.step().status==SolverStatus::Ok,"paired retrieval interval failed");
                require(run.state().rest_length[0]>c.payout_min_first_edge_length,"paired arm reached its minimum length");
            }
            const auto& state=run.state();
            near(state.time,t,1e-10,"paired time mismatch");
            near(state.s.back(),length-t*speed,2e-10,"paired wet length mismatch");
            require(state.node_id==ids && run.diagnostics().topology_event_count==0,"unplanned paired event");
            writeField(nodes,c,state);
            const auto w=read(c,state);
            audit<<arm<<','<<t<<','<<c.ds<<','<<c.dt<<','<<state.rest_length[0]<<','<<state.rest_length[1]<<','
                 <<state.s.back()<<','<<state.nodeCount()<<','<<early<<','<<w.tension<<','<<w.p.x<<','<<w.p.y<<','<<w.p.z<<','<<w.k<<'\n';
        }
    };
    constexpr double bend=.3125;
    if(meshSweep) {
        for(int divisions:{1,2,4}) {
            auto [c,s]=makeFixture(false,.5/divisions,.00125,true,bend,divisions);
            near(s.s[divisions],bend,1e-12,"coarse corner is not on a node");
            observe(divisions==1?"B":divisions==2?"B2":"B4",c,s,false);
        }
        auto [c,s]=makeFixture(false,.03125,.00125,false,bend);
        near(s.s[10],bend,1e-12,"reference corner is not on a node");
        observe("F",c,s,false);
        return;
    }
    for(bool half:{false,true}) {
        const double dt=half?.000625:.00125;
        auto [c,s]=makeFixture(false,.5,dt,true,bend);
        observe(half?"A_half":"A",c,s,true);
        observe(half?"B_half":"B",c,s,false);
        auto [fc,fs]=makeFixture(false,.03125,dt,false,bend);
        observe(half?"F_half":"F",fc,fs,false);
    }
    auto [mc,ms]=makeFixture(false,.0625,.00125,false,bend);
    observe("M",mc,ms,false);
}

void compare(const Series& run,const Series& ref,bool normal,double ds,double cut,double dt,Tables& out,bool adaptive=false) {
    require(run.size()==ref.size() && run.size()>1,"unmatched retrieval samples");
    const int samples=static_cast<int>(run.size())-1; const double end=Stroke{samples}.duration();
    double peakT=0,peakP=0,peakK=0,rmsT=0,rmsP=0,rmsK=0;
    for(int i=0;i<=samples;++i) {
        const auto& f=run[i]; const auto& v=f.value; const auto& r=ref[i].value;
        const double dT=v.tension-r.tension,dp=(v.p-r.p).norm(),dk=v.k-r.k;
        // Baselines describe this experiment, not engineering acceptance limits.
        if(adaptive && dt==.00125 && i==samples && samples==shortStroke.samples) {
            const bool coarse=ds==.5;
            require(f.deleted==(coarse?1:2) && f.kept==2,"adaptive event sequence counts");
            near(f.peakSecond,coarse?.55:.29638672,1e-6,"adaptive maximum second edge");
            near(dT,coarse?-.003568:.001988,3e-4,"adaptive final tension");
            near(dp,coarse?(normal?.004028:.004252):.001680,4e-5,"adaptive final water momentum");
            near(dk,coarse?(normal?-.00008340:-.00021003):(normal?.00001424:.00006463),4e-6,"adaptive final water energy");
            near(f.sumDk,coarse?(normal?-6.74e-6:-6.45e-6):(normal?-4.00e-7:-5.22e-7),2e-7,"cumulative water energy jump");
            near(f.sumDp.norm(),coarse?(normal?1.49e-6:1.62e-6):6.20e-7,1e-7,"cumulative water momentum jump");
        }
        if(ds==.5 && cut>0 && dt==.00125 && i==samples && samples==shortStroke.samples) {
            const int j=cut==.30?0:cut==.35?1:2;
            const double et[]={-.025955,-.006901,-.004755};
            const double ep[]={.054978,.001316,.005292,.040704,.001027,.005267};
            const double ek[]={.00240744,.00028017,.00003485,.00204181,.00030179,-.00009606};
            near(dT,et[j],3e-4,"final near-patch tension regression");
            near(dp,ep[j+(normal?3:0)],3e-5,"final water momentum regression");
            near(dk,ek[j+(normal?3:0)],4e-6,"final water energy regression");
            near(f.edgeMax,j==0?5.45:j==1?2.90:1.25,1e-9,"unexpected coarsening");
        }
        if(cut==.30 && dt==.00125 && !normal && i==25) {
            near(dp,.006612,4e-5,"mid-retrieval water momentum");
            near(f.sumDp.norm(),.00093330,2e-5,"mid-retrieval cumulative jump");
        }
        peakT=std::max(peakT,std::abs(dT)); peakP=std::max(peakP,dp); peakK=std::max(peakK,std::abs(dk));
        rmsT+=dT*dT; rmsP+=dp*dp; rmsK+=dk*dk;
        if(out.frames.is_open()) out.frames<<(normal?"normal":"chord")<<','<<ds<<','<<cut<<','<<dt<<','<<end*i/samples<<','
            <<.01*i<<','<<f.count<<','<<f.edgeMax<<','<<v.tension<<','<<v.p.x<<','<<v.p.y<<','<<v.p.z<<','<<v.k<<','
            <<r.tension<<','<<r.p.x<<','<<r.p.y<<','<<r.p.z<<','<<r.k<<','<<dT<<','<<dp<<','<<dk<<','<<f.sumDT<<','
            <<f.sumDp.norm()<<','<<f.sumDk<<','<<f.absDT<<','<<f.absDp<<','<<f.absDk<<','
            <<(adaptive?"adaptive":cut>0?"fixed":"reference")<<','<<f.deleted<<','<<f.kept<<','<<f.second<<','<<f.peakSecond<<'\n';
        if(i==samples) std::cout<<(normal?"normal":"chord")<<" ds="<<ds<<" cut="<<cut<<" dt="<<dt<<" N="<<f.count
            <<" final(T,P,K)="<<dT<<','<<dp<<','<<dk<<" peak="<<peakT<<','<<peakP<<','<<peakK
            <<" rms="<<std::sqrt(rmsT/(samples+1))<<','<<std::sqrt(rmsP/(samples+1))<<','<<std::sqrt(rmsK/(samples+1))
            <<" cumulative_event="<<f.sumDT<<','<<f.sumDp.norm()<<','<<f.sumDk
            <<" delete/keep="<<f.deleted<<'/'<<f.kept<<" peak_second="<<f.peakSecond<<'\n';
    }
}
}
int main(int argc,char** argv) {
    try {
        const std::string mode=argc>=2?argv[1]:"";
        if(mode=="--long-mesh") {
            require(argc==3,"usage: continuous_water_retrieval --long-mesh output-dir");
            bool incomplete=false;
            for(bool normal:{false,true}) {
                const auto dir=std::filesystem::path(argv[2])/(normal?"normal":"chord");
                Tables out(dir.string().c_str(),true);
                out.rejected.open(dir/"rejected.csv");
                require(out.rejected.is_open(),"cannot write rejection audit");
                out.rejected<<std::setprecision(17)<<"direction,mesh,time,retrieved,remaining,first,accepted_events,reason\n";
                constexpr double dt=.00125;
                const auto ref=simulate(normal,.03125,0.,dt,out,false,longStroke);
                compare(ref,ref,normal,.03125,0.,dt,out);
                for(double h:{.5,.25,.125}) {
                    try {
                        // The original 0.25 m corner is exactly the second knot of a uniform 0.125 m mesh.
                        auto series=simulate(normal,h,0.,dt,out,true,longStroke,h==.125);
                        compare(series,ref,normal,h,0.,dt,out,true);
                    } catch(const std::runtime_error& e) {
                        if(std::string(e.what()).rfind("no admissible adaptive patch:",0)!=0) throw;
                        std::cerr<<(normal?"normal":"chord")<<": "<<e.what()<<'\n';
                        incomplete=true;
                    }
                }
            }
            return incomplete?2:0;
        }
        if(mode=="--early-pair" || mode=="--early-mesh") {
            require(argc==3,"usage: continuous_water_retrieval --early-pair|--early-mesh output-dir");
            runEarlyPair(argv[2],mode=="--early-mesh"); return 0;
        }
        const bool trace=mode=="--event-fields",tail=mode=="--tail-fields" || trace;
        const bool extended=mode=="--adaptive-long" || tail,adaptive=mode=="--adaptive" || extended;
        const int arg=adaptive?2:1;
        require(argc<=arg+1 && (!tail || argc==arg+1) && (adaptive || mode.rfind("--",0)!=0),
                "usage: continuous_water_retrieval [--adaptive|--adaptive-long] [output-dir] or --tail-fields|--event-fields output-dir");
        Tables out(argc==arg+1?argv[arg]:nullptr,tail,trace);
        for(bool normal:{false,true}) {
            const Stroke stroke=extended?longStroke:shortStroke;
            const auto ref=simulate(normal,.03125,0.,.00125,out,false,stroke);
            compare(ref,ref,normal,.03125,0.,.00125,out);
            if(tail) {
                compare(simulate(false,.5,0.,.00125,out,true,stroke),ref,false,.5,0.,.00125,out,true);
                compare(simulate(false,.03125,0.,.000625,out,false,stroke),ref,false,.03125,0.,.000625,out);
                break;
            }
            if(extended) {
                compare(simulate(normal,.0625,0.,.00125,out,false,stroke),ref,normal,.0625,0.,.00125,out);
                compare(simulate(normal,.03125,0.,.000625,out,false,stroke),ref,normal,.03125,0.,.000625,out);
                for(double h:{.5,.25})
                    compare(simulate(normal,h,0.,.00125,out,true,stroke),ref,normal,h,0.,.00125,out,true);
                continue;
            }
            if(adaptive) {
                for(double h:{.5,.25}) {
                    compare(simulate(normal,h,h,.00125,out),ref,normal,h,h,.00125,out);
                    for(double dt:{.0025,.00125})
                        compare(simulate(normal,h,0.,dt,out,true),ref,normal,h,0.,dt,out,true);
                }
                continue;
            }
            compare(simulate(normal,.03125,0.,.0025,out),ref,normal,.03125,0.,.0025,out);
            compare(simulate(normal,.0625,0.,.00125,out),ref,normal,.0625,0.,.00125,out);
            compare(simulate(normal,.125,0.,.0025,out),ref,normal,.125,0.,.0025,out);
            for(double cut:{.30,.35,.50}) for(double dt:{.0025,.00125})
                compare(simulate(normal,.5,cut,dt,out),ref,normal,.5,cut,dt,out);
        }
    } catch(const std::exception& e) { std::cerr<<e.what()<<'\n'; return 1; }
}
