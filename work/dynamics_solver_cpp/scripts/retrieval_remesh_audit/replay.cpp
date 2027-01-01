// Offline, planar, homogeneous, unattached cable only. Not a solver policy.
#include "dynamics_solver/dynamics_solver.h"
#include "dynamics_solver/model/der_axial_model.h"
#include "dynamics_solver/model/line_inertia.h"
#include "dynamics_solver/model/mass_properties.h"
#include "dynamics_solver/model/payout_retrieval_topology.h"
#include "dynamics_solver/model/uniform_property_field.h"
#include "dynamics_solver/physics/basic_force_models.h"
#include "dynamics_solver/physics/constant_environment_field.h"
#include "dynamics_solver/physics/fixed_tow_point_boundary.h"
#include "dynamics_solver/time/imex_axial.h"

#include <algorithm>
#include <array>
#include <cmath>
#include <filesystem>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <limits>
#include <stdexcept>
#include <string>

using namespace dynamics_solver;
using State = SimulationState;
namespace fs = std::filesystem;
namespace {
void require(bool ok, const char* msg) { if (!ok) throw std::runtime_error(msg); }
struct Point { size_t edge; double frac; };
Point locate(const State& s, double m) {
    size_t e=0;
    while (e+1<s.edgeCount() && s.s[e+1]<m) ++e;
    return {e,std::clamp((m-s.s[e])/s.rest_length[e],0.,1.)};
}
Vec3 at(const std::vector<Vec3>& v, Point p) {
    return v[p.edge]*(1-p.frac)+v[p.edge+1]*p.frac;
}
double oldArc(const State& s, Point p) {
    double l=0.;
    for (size_t i=0;i<p.edge;++i) l+=s.edge_length[i];
    return l+p.frac*s.edge_length[p.edge];
}
struct Candidate { double cut=0, error=std::numeric_limits<double>::infinity(); Vec3 pos; };

// Intersect two circles in the case plane. Their radii are the old deformed
// arc lengths on either side of the trial material cut, not the rest lengths.
Candidate choose(const State& s,double minimum) {
    Vec3 A=s.position[0], D=s.position[3], axis=normalized(D-A);
    const double chord=(D-A).norm(), S=s.s[3], total=oldArc(s,{2,1});
    require(chord>1e-8 && std::abs(axis.y)<1e-14,"not a planar nondegenerate patch");
    const Vec3 perp{-axis.z,0,axis.x};
    Candidate best;
    const double lo=minimum+s.rest_length[1]/2, hi=S-minimum;
    require(hi>=lo,"no admissible material cut");
    for(int k=0;k<=512;++k) {
        double q=lo+(hi-lo)*k/512.;
        double a=oldArc(s,locate(s,q)), b=total-a;
        if (std::abs(a-b)>chord+1e-12 || a+b<chord-1e-12) continue;
        double x=(chord*chord+(a-b)*(a+b))/(2*chord);
        double h=std::sqrt(std::max(0.,(a-x)*(a+x)));
        for(double sign:{-1.,1.}) {
            Vec3 Q=A+axis*x+perp*(sign*h);
            double error=0.;
            for(double m:{s.s[1],s.s[2],q}) {
                Vec3 newpos=m<=q ? A+(Q-A)*(m/q) : Q+(D-Q)*((m-q)/(S-q));
                error=std::max(error,(newpos-at(s.position,locate(s,m))).norm());
            }
            if(error<best.error) best={q,error,Q};
        }
    }
    require(std::isfinite(best.error),"no feasible two-edge geometry");
    return best;
}

void remesh(const SolverCase& c,const State& old,State& s,double t) {
    require(!c.seabed_enabled && !c.line.added_mass_enabled && c.line.EI==0 &&
            c.nodal_forces.empty() && c.spring_dampers.empty() && c.distributed_forces.empty(),
            "candidate is only defined for the unattached axial audit case");
    const Candidate q=choose(old,c.payout_min_first_edge_length);
    const double S=old.s[3];
    s.position[1]=q.pos;
    s.node_id[1]=s.next_node_id++; // Q is not the old material particle C.
    s.rest_length[0]=q.cut; s.rest_length[1]=S-q.cut;
    s.s[1]=q.cut;
    s.payout_first_edge_rest_length=q.cut;
    s.payout_first_edge_at_min=std::abs(q.cut-s.payout_min_first_edge_length)<1e-12;
    s.payout_first_edge_at_max=std::abs(q.cut-s.rest_length[1])<1e-12;
    auto v=old.velocity;
    v[0]=inletMaterialVelocity(c,old,t);
    s.velocity[1]=at(v,locate(old,q.cut));
    for(size_t i=0;i<=2;++i) {
        const double w=.5*((i ? s.rest_length[i-1]:0.)+(i<s.edgeCount()?s.rest_length[i]:0.));
        s.representative_length[i]=w;
        s.mass_inertia[i]=s.mass_gravity[i]=w*c.line.mass_per_length;
        s.inverse_mass[i]=s.constrained[i]?0.:1./s.mass_inertia[i];
    }
    refreshNodeMassMatrices(c,s);
    s.markKinematicsDirty();
    const auto before=integrateMaterialMoments(c,old,t);
    const auto after=integrateMaterialMoments(c,s,t);
    s.velocity[1]+=(before.momentum-after.momentum)*(2./(c.line.mass_per_length*S));
    require(std::abs(before.mass-after.mass)<1e-12 &&
            (before.momentum-integrateMaterialMoments(c,s,t).momentum).norm()<1e-12,"bad projection");
    const double poly=(s.position[1]-s.position[0]).norm()+(s.position[2]-s.position[1]).norm();
    require(std::abs(poly-oldArc(old,{2,1}))<1e-11,"lost arc length");
}

struct Recorder final : LineTopology {
    PayoutRetrievalTopology inner;
    std::array<State,3>& snapshots;
    int target; // 0: capture direct; 1..3: intervene only at this event.
    Recorder(std::array<State,3>& a,int n): snapshots(a),target(n) {}
    double recommendedStepSize(const SolverCase& c,const State& s,double h) const override {
        return inner.recommendedStepSize(c,s,h);
    }
    bool updateActiveSet(const SolverCase& c,State& s,double h) override {return inner.updateActiveSet(c,s,h);}
    bool stageStartEvent(const SolverCase& c,const State& s,double h) override {return inner.stageStartEvent(c,s,h);}
    TopologyEventKind pendingEventKind() const override {return inner.pendingEventKind();}
    bool eventRefinementActive() const override {return inner.eventRefinementActive();}
    bool finalizeStep(const SolverCase& c,State& s,double t) override {
        if(inner.pendingEventKind()!=TopologyEventKind::Retrieval) return inner.finalizeStep(c,s,t);
        const int n=s.payout_node_retrieval_count+1;
        auto& saved=snapshots.at(n-1);
        if(target==0) saved=s;
        if(target==n) {
            require(saved.rest_length==s.rest_length && saved.tension==s.tension &&
                    saved.node_id==s.node_id && saved.time==s.time,"different pre-event state");
            for(size_t i=0;i<s.nodeCount();++i)
                require((s.position[i]-saved.position[i]).norm()==0 && (s.velocity[i]-saved.velocity[i]).norm()==0 &&
                        (s.acceleration[i]-saved.acceleration[i]).norm()==0,"different pre-event kinematics");
            s=saved;
        }
        bool changed=inner.finalizeStep(c,s,t);
        require(changed,"merge not performed");
        if(target==n) remesh(c,saved,s,t);
        return true;
    }
};

SolverCase config(double ds) {
    SolverCase c;
    c.line_length=3.; c.ds=ds; c.dt=.00125*ds/.5; c.t_end=26.103; c.max_steps=2000000;
    c.element_model=ElementModelKind::DerAxial; c.integrator=IntegratorKind::ImexAxial;
    c.topology=TopologyMode::PayoutRetrieval; c.payout_speed=-.05;
    auto& f=c.payout_speed_time_function;
    f.kind=LoadTimeFunctionKind::Ramp; f.ramp_t0=0.; f.ramp_t1=2.; f.ramp_start_scale=0.; f.ramp_end_scale=1.;
    c.payout_material_transport_enabled=c.bidirectional_transport_enabled=c.payout_event_substepping_enabled=true;
    c.payout_event_step_safety_factor=.175; c.payout_initial_first_edge_length=ds; c.payout_min_first_edge_length=ds/2;
    c.line.mass_per_length=.5; c.line.wet_weight_per_length=1.; c.line.diameter=.05;
    c.line.EA=10000.; c.line.EI=0.; c.line.Cd_n=1.2; c.line.Cd_t=.05; c.line.damping_per_length=2.;
    return c;
}
double meanT(const State& s,double a,double b) {
    double integral=0;
    for(size_t i=0;i<s.edgeCount();++i)
        integral+=std::max(0.,std::min(b,s.s[i+1])-std::max(a,s.s[i]))*s.tension[i];
    return integral/(b-a);
}
void run(double ds,int target,const std::string& name,std::array<State,3>& saved,
         std::ostream& trace,std::ostream& events,const std::array<double,3>* clock=nullptr) {
    auto c=config(ds);
    const bool coarse=ds==.5;
    if(target) c.t_end=6+10*(target-1)+.103;
    std::unique_ptr<LineTopology> topo;
    if(clock) {
        c.t_end=clock->back()+.103;
        if(name=="adaptive") c.retrieval_merge_policy=RetrievalMergePolicy::AdaptiveArc;
    }
    if(coarse && !clock) topo=std::make_unique<Recorder>(saved,target);
    else topo=std::make_unique<PayoutRetrievalTopology>();
    ForceAssembler F;
    F.addModel(std::make_unique<WetWeightForce>()); F.addModel(std::make_unique<MorisonDragForce>());
    F.addModel(std::make_unique<LinearDampingForce>());
    DynamicsSolver solver(c,makePayoutRetrievalInitialState(c),std::move(topo),std::make_unique<UniformPropertyField>(),
        std::make_unique<ConstantEnvironmentField>(Vec3{}),std::make_unique<FixedTowPointBoundary>(Vec3{}),
        std::make_unique<DerAxialModel>(),std::make_unique<ImexAxialIntegrator>(),std::move(F));
    int count=0;
    while(solver.state().time<c.t_end) {
        const auto step=solver.step();
        if(step.status!=SolverStatus::Ok || !(step.dt>0)) throw std::runtime_error(name+": "+step.message);
        const auto& s=solver.state(); const auto& d=solver.diagnostics();
        for(int i=1;i<=3;++i) {
            double te=clock ? clock->at(i-1) : 6.+10*(i-1), tau=s.time-te;
            if((target && target!=i) || tau<-.002 || tau>.102) continue;
            // Fixed free-tip material labels; the first band's inlet end is clipped
            // as material exits the water. All meshes see the same physical bands.
            double offset=s.payout_deployed_length-(3.-.05*(te-1));
            double tip=s.payout_deployed_length;
            require(std::abs(tip-(3.-.05*(s.time-1)))<1e-9,"wrong wet length");
            trace<<name<<','<<i<<','<<tau<<','<<s.tension[0]<<','<<meanT(s,std::max(0.,offset),.75+offset)
                 <<','<<meanT(s,.75+offset,1.25+offset);
            for(int j=1;j<=5;++j) {
                Vec3 x=at(s.position,locate(s,.25*j+offset)); trace<<','<<x.x<<','<<x.z;
            }
            trace<<'\n';
            if(clock || !coarse || count==s.payout_node_retrieval_count || std::abs(tau)>1e-8) continue;
            const auto& old=saved[i-1];
            double shape=0;
            for(double m:{old.s[1],old.s[2],s.s[1]})
                shape=std::max(shape,(at(s.position,locate(s,m))-at(old.position,locate(old,m))).norm());
            double dlen=(s.position[1]-s.position[0]).norm()+(s.position[2]-s.position[1]).norm()-oldArc(old,{2,1});
            require((old.position[0]-s.position[0]).norm()==0 && (old.position[3]-s.position[2]).norm()==0 &&
                    std::abs(old.s[3]-s.s[2])<1e-12 && d.topology_event_material_momentum_jump.norm()<1e-12,
                    "patch endpoints, material length or momentum changed");
            events<<name<<','<<i<<','<<s.s[1]<<','<<shape<<','<<dlen<<','<<s.tension[0]<<','<<s.tension[1]
                  <<','<<d.topology_event_material_momentum_jump.norm()<<','<<d.topology_event_material_kinetic_energy_jump
                  <<','<<d.topology_event_elastic_energy_jump<<','<<d.topology_event_wet_weight_potential_jump<<'\n';
        }
        count=s.payout_node_retrieval_count;
    }
    if(coarse && (!clock || name=="adaptive")) require(count==(target?target:3),"unexpected extra/missing event");
}
}
int main(int argc,char** argv) {
    try {
        if(argc!=2 && argc!=5) throw std::runtime_error("usage: dynamics_solver_retrieval_remesh_audit OUTPUT_DIR [t1 t2 t3]");
        fs::path dir=argv[1]; fs::create_directories(dir);
        std::ofstream trace(dir/"traces.csv"), events(dir/"events.csv");
        trace.exceptions(std::ios::badbit|std::ios::failbit); events.exceptions(std::ios::badbit|std::ios::failbit);
        trace<<std::setprecision(16)<<"method,event,tau_s,first_N,near_N,far_N,x1,z1,x2,z2,x3,z3,x4,z4,x5,z5\n";
        events<<std::setprecision(16)<<"method,event,cut_m,shape_change_m,arc_change_m,T1_N,T2_N,dP_kg_m_s,dK_J,dU_J,dV_J\n";
        std::array<State,3> snapshots;
        if(argc==5) {
            std::array<double,3> clock{std::stod(argv[2]),std::stod(argv[3]),std::stod(argv[4])};
            for(auto name : {"adaptive","direct","ref125","ref0625"})
                run(std::string(name)=="ref125"?.125:std::string(name)=="ref0625"?.0625:.5,
                    0,name,snapshots,trace,events,&clock);
            return 0;
        }
        run(.5,0,"direct",snapshots,trace,events);
        std::ofstream pre(dir/"pre_event_nodes.csv");
        pre.exceptions(std::ios::badbit|std::ios::failbit);
        pre<<std::setprecision(17)<<"event,node,id,material_s,x,y,z,vx,vy,vz,ax,ay,az,outgoing_rest_m,outgoing_T_N\n";
        for(size_t k=0;k<snapshots.size();++k) {
            const auto& s=snapshots[k];
            require(s.nodeCount()>=4,"missing full patch");
            for(size_t j=0;j<s.nodeCount();++j) {
                pre<<k+1<<','<<j<<','<<s.node_id[j]<<','<<s.s[j];
                for(Vec3 v:{s.position[j],s.velocity[j],s.acceleration[j]}) pre<<','<<v.x<<','<<v.y<<','<<v.z;
                if(j<s.edgeCount()) pre<<','<<s.rest_length[j]<<','<<s.tension[j]; else pre<<",,";
                pre<<'\n';
            }
        }
        pre.close();
        for(int i=1;i<=3;++i) run(.5,i,"local",snapshots,trace,events);
        for(auto ds:{.125,.0625}) run(ds,0,ds==.125?"ref125":"ref0625",snapshots,trace,events);
        return 0;
    } catch(const std::exception& e) {std::cerr<<e.what()<<'\n'; return 1;}
}
