#include "combination_round2/probe.h"
#include "observed_payout_topology.h"

using namespace round2;
namespace {
void near(double x,double ref,double tol,const char* msg) { require(std::abs(x-ref)<=tol,msg); }
size_t material(const SimulationState& s,int id) {
    auto it=std::find(s.node_id.begin(),s.node_id.end(),id);
    require(it!=s.node_id.end(),"material ID lost");
    return static_cast<size_t>(it-s.node_id.begin());
}
double xy(Vec3 v) {return std::hypot(v.x,v.y);}

void singleImpulse(SolverCase c) {
    c.line_length=1.; c.ds=.5; c.seabed_z=-.9999; c.contact_damping=0.;
    auto s=makePayoutRetrievalInitialState(c);
    s.constrained[0]=1; s.velocity[2].x=1.;
    const auto positions=s.position;
    ConstantEnvironmentField env({},true,c.seabed_z);
    const double dt=.001, N=c.contact_stiffness*(c.seabed_z-s.position[2].z);
    const double J=-c.seabed_dynamic_friction_coefficient*N*dt;
    const double ms=c.ds*c.line.mass_per_length;
    const double m=ms+c.ds*c.rho_water*.25*std::acos(-1.)*c.line.diameter*c.line.diameter*c.line.Ca_n;
    // In the transverse direction M_free = m/6 * [[4,1],[1,2]].
    const double dv1=-6.*J/(7.*m), dv2=24.*J/(7.*m);
    const auto transfer=solveSeabedContactConstraints(c,s,env,dt);
    require(s.contact_slipping[2] && !s.contact_sticking[2],"expected sliding");
    near(s.contact_friction_force[2].x,J/dt,1e-12,"dynamic friction cap");
    near(s.velocity[0].x,0.,1e-14,"tow point moved under impulse");
    near(s.velocity[1].x,dv1,1e-14,"missing consistent neighbor response");
    near(s.velocity[2].x,1.+dv2,1e-14,"incorrect consistent tip response");
    near(s.position[1].x-positions[1].x,dv1*dt,1e-14,"neighbor correction");
    near(transfer.impulse.x,ms*(dv1+.5*dv2),1e-14,"cable-only impulse accounting");
    const double v=1.+dv2, dK=ms/6.*(2.*dv1*dv1+dv1*v+v*v-1.);
    near(transfer.work,dK,1e-14,"cable-only work accounting");
    require(transfer.work<0. && J*(1.+.5*dv2)<0.,"friction injected energy");
}

void multiContactGuard(SolverCase c) {
    c.seabed_z=-1.99;
    auto s=makePayoutRetrievalInitialState(c);
    auto run=make(c,s);
    auto result=run.step();
    require(result.status!=SolverStatus::Ok && result.message.find("more than two")!=std::string::npos &&
            s.time==run.state().time && s.node_id==run.state().node_id &&
            (s.position.back()-run.state().position.back()).norm()==0.,"unsupported multi-contact did not roll back");
}

void cycle(SolverCase c) {
    auto initial=makePayoutRetrievalInitialState(c);
    const int id=initial.node_id.back();
    auto observer=std::make_unique<payout_test::Observer>(); auto* obs=observer.get();
    auto run=make(c,initial,{},{},std::move(observer));
    double drift=0., speed=0., error=0., staticWork=0.;
    Vec3 anchor{};
    bool held=false;
    size_t seen=0;
    int inserted=-1;
    while(run.state().time<c.t_end) {
        step(run);
        const auto& s=run.state();
        const auto i=material(s,id);
        for (size_t j=0;j<s.nodeCount();++j) if (j!=i)
            require(!s.contact_sticking[j] && !s.contact_slipping[j] && s.contact_stick_anchor[j].norm()==0.,
                    "stick history attached to wrong material node");
        if(s.time>=1.90 && s.time<=4.22) {
            if(!held) {anchor=s.contact_stick_anchor[i];held=true;}
            require(s.contact_sticking[i] && !s.contact_slipping[i] && anchor.x>.99 &&
                    (s.contact_stick_anchor[i]-anchor).norm()<1e-12,"anchor reset or contact slipped");
            require(s.contact_friction_force[i].norm()<=c.seabed_static_friction_coefficient*
                    s.contact_normal_force[i].norm()+1e-10,"static friction cone exceeded");
            drift=std::max(drift,xy(s.position[i]-anchor));
            speed=std::max(speed,xy(s.velocity[i]));
            error=std::max(error,(s.contact_friction_force[i]-Vec3{-.04,0,0}).norm());
            staticWork+=std::abs(dot(s.contact_friction_force[i],s.velocity[i]))*run.diagnostics().last_dt;
        }
        if(obs->events.size()!=seen) {
            require(obs->events.size()==seen+1 && seen<2,"unexpected event count");
            const auto& ev=obs->events[seen]; const bool split=seen==0;
            near(ev.time,split?2.:4.,1e-9,"event time");
            const auto& a=ev.before;const auto& b=ev.after;
            const size_t j=material(a,id),k=material(b,id);
            require(j==(split?6u:7u) && k==(split?7u:6u) && a.contact_sticking[j] && b.contact_sticking[k] &&
                    ev.kind==(split?TopologyEventKind::PayoutRelease:TopologyEventKind::Retrieval),"wrong material/event");
            if(split) inserted=b.node_id.at(1);
            else require(a.node_id.at(1)==inserted && b.node_id==initial.node_id,"wrong material retrieved");
            require((a.contact_stick_anchor[j]-b.contact_stick_anchor[k]).norm()<1e-13 &&
                    (a.contact_friction_force[j]-b.contact_friction_force[k]).norm()<1e-10 &&
                    (a.contact_normal_force[j]-b.contact_normal_force[k]).norm()<1e-10 &&
                    xy(a.position[j]-b.position[k])<1e-12,"frozen contact jump");
            std::cout<<"event="<<ev.time<<" ID="<<id<<" index="<<j<<"->"<<k<<" N="<<b.contact_normal_force[k].z
                     <<" Ft_x="<<b.contact_friction_force[k].x<<" anchor_x="<<b.contact_stick_anchor[k].x<<'\n';
            ++seen;
        }
    }
    std::cout<<"dt="<<c.dt<<" events="<<seen<<" drift="<<drift<<" v_t="<<speed
             <<" force error="<<error<<" absolute stick work="<<staticWork<<'\n';
    require(seen==2 && run.state().node_id==initial.node_id && held && drift<1e-10 && speed<1e-7 &&
            error<1e-4 && staticWork<1e-10,"stick failed under transverse load");
    near(run.state().s.back(),3.,1e-10,"stroke not closed");
    require(!run.state().contact_sticking.back() && run.state().contact_stick_anchor.back().norm()==0. &&
            run.state().contact_friction_force.back().norm()==0. && run.state().position.back().z>c.seabed_z,
            "stale anchor or friction after lift-off");
    c.seabed_friction_enabled=false; c.t_end=2.10;
    auto free=make(c,initial); while(free.state().time<c.t_end)step(free);
    const double dx=free.state().position.back().x-initial.position.back().x;
    require(dx>.001 && free.diagnostics().topology_event_count==1,"zero friction negative control did not move");
    std::cout<<"frictionless dx at 2.1 s="<<dx<<'\n';
}
}

int main(int argc,char** argv) {
    try {
        require(argc==2,"provide stick-pair case"); auto c=load(argv[1]);
        std::cout<<std::setprecision(12);
        singleImpulse(c); multiContactGuard(c);
        c.max_steps*=2; cycle(c); c.dt*=.5; cycle(c);
        return 0;
    } catch(const std::exception& e) {std::cerr<<e.what()<<'\n';return 1;}
}
