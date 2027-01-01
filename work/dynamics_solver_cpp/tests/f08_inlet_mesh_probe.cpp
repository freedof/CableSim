#include "combination_round2/probe.h"
#include "observed_payout_topology.h"
#include <array>

using namespace round2;
namespace {
// Only the first original half metre is partitioned. Original material IDs
// and their load specifications stay fixed; new interior stations get new IDs.
SimulationState initial(const SolverCase& c,double h) {
    auto s=makePayoutRetrievalInitialState(c);
    if(h==.5)return s;
    require(s.edgeCount()==6 && c.ds==.5 && c.line_length==3.,"expected the F08-5 initial mesh");
    std::vector<double> stations{0.,h};
    if(h==.125)stations.push_back(.25);
    for(int i=1;i<=6;++i)stations.push_back(.5*i);
    s.resizeNodes(stations.size()); s.resizeEdges(stations.size()-1); s.s=stations;
    int extra=7;
    for(size_t i=0;i<s.nodeCount();++i) {
        const double x=s.s[i];
        s.node_id[i]=x>0 && x<.5 ? extra++ : static_cast<int>(2*x);
        s.position[i]=c.tow_point_position+Vec3{x,0.,0.};
        const double rep=.5*((i?x-s.s[i-1]:0.)+(i+1<s.nodeCount()?s.s[i+1]-x:0.));
        s.representative_length[i]=rep;
        const double m=c.line.mass_per_length*rep;
        s.mass_gravity[i]=s.mass_inertia[i]=m;s.inverse_mass[i]=1./m;
        s.mass_matrix[i]=Mat3::identity(m);s.inverse_mass_matrix[i]=Mat3::identity(1./m);
        if(i==s.edgeCount())continue;
        s.edge_i[i]=static_cast<int>(i);s.edge_j[i]=static_cast<int>(i+1);
        s.rest_length[i]=s.edge_length[i]=s.s[i+1]-x; s.edge_tangent[i]={1.,0.,0.};
        s.edge_diameter[i]=c.line.diameter;s.edge_Ca_n[i]=c.line.Ca_n;s.edge_Ca_t[i]=c.line.Ca_t;
    }
    s.payout_first_edge_rest_length=h;
    s.markKinematicsDirty();
    return s;
}

struct Files {
    std::ofstream traces,shapes,summary;
    explicit Files(const fs::path& p):
        traces(csv(p/"traces.csv","h,id,t_ms,merged_fx,merged_fy,held_fx,held_fy,delta_N")),
        shapes(csv(p/"shapes.csv","h,frame,t,id,s,x,y,z")),
        summary(csv(p/"summary.csv","h,dt_us,id,peak_N,peak_ms,dfx,dfy,rms_N,max_dN,drift_m,pre_fx,pre_fy,turn_deg")) {}
    void shape(double h,const char* frame,double t,const SimulationState& s) {
        for(size_t i=0;i<s.nodeCount();++i) {
            const auto p=s.position[i];
            shapes<<h<<','<<frame<<','<<t<<','<<s.node_id[i]<<','<<s.s[i]<<','<<p.x<<','<<p.y<<','<<p.z<<'\n';
        }
    }
    void sample(double h,int id,double ms,Vec3 a,Vec3 b) {
        traces<<h<<','<<id<<','<<ms<<','<<a.x<<','<<a.y<<','<<b.x<<','<<b.y<<','<<(a-b).norm()<<'\n';
    }
};
struct Peak {double force=0.,ms=0.,rms=0.,normal=0.,drift=0.;Vec3 delta{};};

void window(SolverCase c,const SimulationState& accepted,SimulationState before,double t,double h,
            int steps,Files& f,bool save) {
    before.time=t;
    const double dt=.1/steps; c.dt=dt;
    auto freeCfg=c;freeCfg.water_collinear_events_enabled=false;
    freeCfg.retrieval_merge_policy=RetrievalMergePolicy::Direct;freeCfg.payout_min_first_edge_length=.025;
    auto ac=std::make_unique<payout_test::ReferenceClock>();ac->dt=dt;
    auto bc=std::make_unique<payout_test::ReferenceClock>();bc->dt=dt;
    auto a=make(c,accepted,{},{},std::move(ac)),b=make(freeCfg,before,{},{},std::move(bc));
    std::array<Peak,2> peaks{};
    const auto u=normalized(before.position[1]-before.position[0]),v=normalized(before.position[2]-before.position[1]);
    const double turn=std::atan2(cross(u,v).norm(),dot(u,v))*180./std::acos(-1.);
    for(int n=1;n<=steps;++n) {
        step(a);step(b);
        require(a.diagnostics().last_dt==dt && b.diagnostics().last_dt==dt && a.state().time==b.state().time &&
                std::abs(a.state().s.back()-b.state().s.back())<1e-10,"clock/stroke mismatch");
        for(int id:{5,6}) {
            auto& p=peaks[id-5];const auto orig=before.nodeIndexForInitialId(id);
            const auto anchor=before.contact_stick_anchor[orig];
            auto read=[&](const SimulationState& s) {
                const size_t i=s.nodeIndexForInitialId(id);
                require(i<s.nodeCount() && s.contact_sticking[i] && !s.contact_slipping[i] &&
                        (s.contact_stick_anchor[i]-anchor).norm()<1e-12,"material point did not remain anchored");
                const auto offset=s.position[i]-anchor;
                p.drift=std::max(p.drift,std::hypot(offset.x,offset.y));
                const auto force=s.contact_friction_force[i];const double N=s.contact_normal_force[i].z;
                require(N>0. && force.norm()<=c.seabed_static_friction_coefficient*N+1e-10,"outside static cone");
                return std::make_pair(force,N);
            };
            const auto fa=read(a.state()),fb=read(b.state());const auto d=fa.first-fb.first;
            if(d.norm()>p.force){p.force=d.norm();p.ms=1000*n*dt;p.delta=d;}
            p.rms+=d.norm2()/steps;p.normal=std::max(p.normal,std::abs(fa.second-fb.second));
            if(save && n%(steps/1000)==0)f.sample(h,id,1000*n*dt,fa.first,fb.first);
        }
    }
    require(!a.diagnostics().topology_event_count && !b.diagnostics().topology_event_count &&
            std::abs(a.state().time-(t+.1))<1e-11 && std::abs(accepted.s.back()-a.state().s.back()-.004)<1e-10,
            "unexpected event or unclosed observation window");
    if(save){f.shape(h,"merged_end",t+.1,a.state());f.shape(h,"held_end",t+.1,b.state());}
    for(int id:{5,6}) {
        const auto& p=peaks[id-5];const auto pre=before.contact_friction_force[before.nodeIndexForInitialId(id)];
        require(p.drift<1e-10 && p.force>0. && std::isfinite(p.rms),"invalid response");
        f.summary<<h<<','<<dt*1e6<<','<<id<<','<<p.force<<','<<p.ms<<','<<p.delta.x<<','<<p.delta.y
                 <<','<<std::sqrt(p.rms)<<','<<p.normal<<','<<p.drift<<','<<pre.x<<','<<pre.y<<','<<turn<<'\n';
        std::cout<<"h="<<h<<" dt_us="<<dt*1e6<<" ID="<<id<<" peak="<<p.force<<" at "<<p.ms<<" ms\n";
    }
}
void run(const SolverCase& c,double h,std::vector<double>& clock,Files& f) {
    const auto init=initial(c,h);
    const bool baseline=h==.5;
    std::unique_ptr<payout_test::Observer> obs;
    payout_test::ReferenceClock* replay=nullptr;
    if(baseline)obs=std::make_unique<payout_test::Observer>();
    else {auto r=std::make_unique<payout_test::ReferenceClock>();replay=r.get();obs=std::move(r);}
    auto* events=obs.get();
    auto sim=make(c,init,{},{},std::move(obs));
    f.shape(h,"initial",0.,init);
    size_t n=0;
    while(events->events.size()<2) {
        if(replay)replay->dt=clock.at(n);
        step(sim);++n;
        if(baseline)clock.push_back(sim.diagnostics().last_dt);
        else require(sim.diagnostics().last_dt==replay->dt,"different prehistory time step");
        const auto& s=sim.state();
        require(s.time<24.001,"missed retrieval");
        if(s.time>=23.975 && s.time<24.-1e-10)for(int id:{5,6}) {
            const auto i=s.nodeIndexForInitialId(id);
            require(s.contact_sticking.at(i),"unsettled before event");
            f.sample(h,id,1000*(s.time-24.),s.contact_friction_force[i],s.contact_friction_force[i]);
        }
    }
    const auto& ev=events->events[1];const auto& s=sim.state();
    require(n==clock.size() && events->events[0].kind==TopologyEventKind::PayoutRelease &&
            std::abs(events->events[0].time-22.)<1e-9 && ev.kind==TopologyEventKind::Retrieval &&
            std::abs(ev.time-24.)<1e-9 && std::abs(s.time-ev.time)<1e-12 && s.node_id==init.node_id &&
            std::abs(ev.before.rest_length[0]-.05)<1e-10 && std::abs(ev.before.rest_length[1]-h)<1e-10,
            "different event history or material stroke");
    f.shape(h,"before",ev.time,ev.before);f.shape(h,"after",ev.time,s);
    for(int id:{5,6}) {
        const auto i=ev.before.nodeIndexForInitialId(id),j=s.nodeIndexForInitialId(id);
        require(i==j+1 && ev.before.contact_sticking[i] && s.contact_sticking[j] &&
                std::abs(init.s[init.nodeIndexForInitialId(id)]-.5*id)<1e-12 &&
                std::abs(s.s.back()-s.s[j]-(3.-.5*id))<1e-12 &&
                (s.contact_stick_anchor[j]-ev.before.contact_stick_anchor[i]).norm()<1e-13 &&
                (s.contact_friction_force[j]-ev.before.contact_friction_force[i]).norm()<1e-10,"frozen jump or wrong material");
        f.sample(h,id,0.,s.contact_friction_force[j],ev.before.contact_friction_force[i]);
    }
    window(c,s,ev.before,ev.time,h,25000,f,false);
    window(c,s,ev.before,ev.time,h,50000,f,true);
}
}
int main(int argc,char** argv) {
    try {
        require(argc==3,"usage: probe F08-5-case output-directory");
        auto c=load(argv[1]); c.dt=.00025;c.max_steps*=4;
        fs::create_directories(argv[2]);Files f(argv[2]);std::vector<double> clock;
        for(double h:{.5,.25,.125})run(c,h,clock,f);
        return 0;
    } catch(const std::exception& e){std::cerr<<e.what()<<'\n';return 1;}
}
