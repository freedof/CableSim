#include "combination_round2/probe.h"
#include "observed_payout_topology.h"
#include "f08_retrieval_local_dt.h"
#include <array>

using namespace round2;
namespace {
size_t material(const SimulationState& s,int id) {
    const auto it=std::find(s.node_id.begin(),s.node_id.end(),id);
    require(it!=s.node_id.end(),"lost material ID");
    return static_cast<size_t>(it-s.node_id.begin());
}

void rejectSlidingPair(const SolverCase& c,const payout_test::Event& ev,int slippingId) {
    auto s=ev.before;
    s.time=ev.time;
    // A fresh DynamicsSolver refreshes contact diagnostics at construction.
    // Test the guard itself with intact history, using both sides of its decision.
    auto map=[&](SimulationState& snapshot) {
        PayoutRetrievalTopology topology;
        require(topology.stageStartEvent(c,snapshot,c.dt),"missing event for frozen guard check");
        return topology.finalizeStep(c,snapshot,ev.time);
    };
    auto sticking=s;
    require(map(sticking) && sticking.node_id==ev.after.node_id,"genuine sticking pair rejected");
    const auto i=material(s,slippingId);
    s.contact_sticking[i]=0; s.contact_slipping[i]=1; s.contact_mode[i]=2;
    s.contact_stick_anchor[i]={}; s.velocity[i].y=.1;
    auto sliding=s;
    bool rejected=false;
    try { map(sliding); }
    catch(const std::runtime_error& e) {
        rejected=std::string(e.what()).find("both adjacent contacts to be sticking")!=std::string::npos;
    }
    require(rejected && sliding.node_id==s.node_id,"genuine sliding pair not rejected");
    auto trial=make(c,s);
    const auto r=trial.step();
    const auto& rolled=trial.state();
    require(r.status!=SolverStatus::Ok && r.message.find("both adjacent contacts to be sticking")!=std::string::npos &&
            rolled.time==s.time && rolled.node_id==s.node_id && rolled.rest_length==s.rest_length &&
            rolled.contact_mode==s.contact_mode && trial.diagnostics().topology_event_count==0,
            "wet event with a sliding pair not rejected and rolled back");
}

struct Window {
    int samples=0;
    double friction=0.,normal=0.,lateral=0.,local=0.,time=0.,capacity=0.;
};
void cycle(SolverCase c, bool sweep=false) {
    const auto initial=makePayoutRetrievalInitialState(c);
    SolverCase ref=c;
    ref.water_collinear_events_enabled=false;
    ref.retrieval_merge_policy=RetrievalMergePolicy::Direct;
    ref.payout_min_first_edge_length=.10; // Same initial mesh and stroke, just below the split threshold.
    auto observer=std::make_unique<payout_test::Observer>(); auto* events=observer.get();
    auto clock=std::make_unique<payout_test::ReferenceClock>(); auto* replay=clock.get();
    auto run=make(c,initial,{},{},std::move(observer));
    auto control=make(ref,makePayoutRetrievalInitialState(ref),{},{},std::move(clock));
    const std::array<int,2> ids={initial.node_id.at(5),initial.node_id.at(6)};
    std::array<Vec3,2> anchors{};
    std::array<std::array<Window,2>,2> windows{};
    std::unique_ptr<DynamicsSolver> unmerged;
    std::vector<double> endTimes;
    SimulationState acceptedAfterRetrieval;
    payout_test::ReferenceClock* unmergedClock=nullptr;
    size_t seen=0; int added=-1;
    double drift=0.,preDiff=0.,maxLength=0.;
    bool captured=false;
    while(run.state().time<c.t_end) {
        step(run); replay->dt=run.diagnostics().last_dt; step(control);
        const auto& s=run.state(); const auto& base=control.state();
        if(sweep && unmerged && (endTimes.empty() || endTimes.back()<events->events.back().time+.1))
            endTimes.push_back(std::min(s.time,events->events.back().time+.1));
        if(unmerged && s.time<=24.1+1e-12) {
            unmergedClock->dt=replay->dt;
            step(*unmerged);
            require(std::abs(unmerged->state().time-s.time)<1e-12 &&
                    std::abs(unmerged->state().s.back()-s.s.back())<1e-10 &&
                    unmerged->diagnostics().topology_event_count==0,"local control lost sync");
        }
        require(std::abs(s.time-base.time)<1e-12 && std::abs(s.s.back()-base.s.back())<1e-10,"control lost sync");
        maxLength=std::max(maxLength,s.s.back());
        if(s.time<21.5) continue;
        for(size_t k=0;k<ids.size();++k) {
            const auto i=material(s,ids[k]), b=material(base,ids[k]);
            if(!captured) anchors[k]=s.contact_stick_anchor[i];
            require(s.contact_sticking[i] && !s.contact_slipping[i] && base.contact_sticking[b] &&
                    s.contact_normal_force[i].z>.20 && -s.contact_friction_force[i].y>.03 &&
                    s.contact_friction_force[i].norm()<=c.seabed_static_friction_coefficient*s.contact_normal_force[i].z+1e-10,
                    "remote point lost its loaded static contact");
            require((s.contact_stick_anchor[i]-anchors[k]).norm()<1e-12 &&
                    (base.contact_stick_anchor[b]-anchors[k]).norm()<1e-12,"anchor changed or differs from control");
            const auto offset=s.position[i]-anchors[k];
            drift=std::max(drift,std::hypot(offset.x,offset.y));
            const double dF=(s.contact_friction_force[i]-base.contact_friction_force[b]).norm();
            const double dN=std::abs(s.contact_normal_force[i].z-base.contact_normal_force[b].z);
            if(events->events.empty()) preDiff=std::max({preDiff,dF,dN});
            for(size_t e=0;e<events->events.size();++e) {
                require(e<2,"extra event");
                if(s.time-events->events[e].time>.1+1e-12)continue;
                auto& w=windows[e][k]; ++w.samples;
                if(dF>w.friction) {
                    w.friction=dF; w.time=s.time;
                    w.capacity=c.seabed_static_friction_coefficient*s.contact_normal_force[i].z;
                }
                w.normal=std::max(w.normal,dN);
                w.lateral=std::max(w.lateral,std::abs(s.contact_friction_force[i].y-base.contact_friction_force[b].y));
                if(e==1 && unmerged) {
                    const auto& u=unmerged->state(); const auto n=material(u,ids[k]);
                    require(u.contact_sticking[n] && (u.contact_stick_anchor[n]-anchors[k]).norm()<1e-12,
                            "unmerged control slipped");
                    w.local=std::max(w.local,(s.contact_friction_force[i]-u.contact_friction_force[n]).norm());
                }
            }
        }
        captured=true;
        if(events->events.size()==seen)continue;
        require(seen<2 && events->events.size()==seen+1,"wrong event sequence");
        const auto& ev=events->events[seen]; const bool split=seen==0;
        const auto& a=ev.before; const auto& b=ev.after;
        require(ev.kind==(split?TopologyEventKind::PayoutRelease:TopologyEventKind::Retrieval) &&
                std::abs(ev.time-(split?22.:24.))<1e-9,"wrong event or time");
        for(size_t j=0;j<(split?2u:3u);++j)require(a.position[j].z>c.seabed_z,"remesh patch touches bed");
        if(split) {
            added=b.node_id.at(1);
            require(std::find(initial.node_id.begin(),initial.node_id.end(),added)==initial.node_id.end(),"reused ID");
        } else require(a.node_id.at(1)==added && b.node_id==initial.node_id,"wrong retrieved node");
        for(size_t k=0;k<ids.size();++k) {
            const auto i=material(a,ids[k]),j=material(b,ids[k]);
            require(j==(split?i+1:i-1) && a.contact_sticking[i] && b.contact_sticking[j] &&
                    (a.position[i]-b.position[j]).norm()<1e-13 && (a.velocity[i]-b.velocity[j]).norm()<1e-13 &&
                    (a.contact_stick_anchor[i]-b.contact_stick_anchor[j]).norm()<1e-13 &&
                    (a.contact_friction_force[i]-b.contact_friction_force[j]).norm()<1e-10 &&
                    (a.contact_normal_force[i]-b.contact_normal_force[j]).norm()<1e-10,"frozen contact jumped");
            std::cout<<"t="<<ev.time<<" ID="<<ids[k]<<" index="<<i<<"->"<<j
                     <<" N="<<b.contact_normal_force[j].z<<" Ft_y="<<b.contact_friction_force[j].y<<'\n';
        }
        for (size_t j=0;j<b.nodeCount();++j) if(b.node_id[j]!=ids[0] && b.node_id[j]!=ids[1])
            require(!b.contact_sticking[j] && !b.contact_slipping[j] && b.contact_stick_anchor[j].norm()==0.,
                    "stick history leaked to another node");
        rejectSlidingPair(c,ev,ids[seen]);
        if(!split) {
            if(sweep) {
                require(std::abs(s.time-ev.time)<1e-12,"no accepted snapshot at retrieval");
                acceptedAfterRetrieval=s;
            }
            auto before=a; before.time=ev.time;
            auto localCfg=ref; localCfg.payout_min_first_edge_length=.025;
            auto localClock=std::make_unique<payout_test::ReferenceClock>(); unmergedClock=localClock.get();
            unmerged=std::make_unique<DynamicsSolver>(make(localCfg,before,{},{},std::move(localClock)));
        }
        ++seen;
    }
    require(seen==2 && run.diagnostics().topology_event_count==2 && control.diagnostics().topology_event_count==0 &&
            run.state().node_id==initial.node_id && std::abs(maxLength-3.06)<1e-10 &&
            std::abs(run.state().s.back()-3.)<1e-10 && preDiff<1e-10 && drift<1e-10,"incomplete cycle or drift");
    for(size_t e=0;e<2;++e) for(size_t k=0;k<2;++k) {
        const auto& w=windows[e][k];
        std::cout<<"dt="<<c.dt<<" event="<<e<<" ID="<<ids[k]<<" samples="<<w.samples
                 <<" max |dFt|="<<w.friction<<" |dN|="<<w.normal<<" |dFy|="<<w.lateral<<" tPeak="<<w.time
                 <<" staticCap="<<w.capacity<<" vs unmerged="<<w.local<<" drift="<<drift<<'\n';
        // Regression ceilings on observed differences, not accuracy against a physical reference.
        // The 0.03 N screening target for the upstream retrieval transient remains open.
        const double ceiling=e==0 ? (k==0?.008:.000025) : (k==0?.037:.00012);
        require(w.samples>100 && w.friction<ceiling && w.local<ceiling &&
                w.lateral<.0002 && w.normal<.003,"post-event contact response regressed");
    }
    if(sweep) checkRetrievalLocalDt(c,events->events.at(1),acceptedAfterRetrieval,ids,endTimes,
                                     {windows[1][0].local,windows[1][1].local});
}
}

int main(int argc,char** argv) {
    try {
        require(argc==2,"provide adjacent stick event case");
        auto c=load(argv[1]); c.max_steps*=4;
        std::cout<<std::setprecision(12);
        cycle(c); c.dt*=.5; cycle(c,true);
        return 0;
    } catch(const std::exception& e) {std::cerr<<e.what()<<'\n';return 1;}
}
