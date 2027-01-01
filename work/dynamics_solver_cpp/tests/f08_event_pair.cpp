#include "combination_round2/probe.h"
#include "observed_payout_topology.h"
#include <array>

using namespace round2;
namespace {

void close(double a,double b,double tol,const char* why) { require(std::abs(a-b)<=tol,why); }
struct Contact { size_t index; double depth,force; };
Contact tip(const SolverCase& c,const SimulationState& s,int id) {
    const auto it=std::find(s.node_id.begin(),s.node_id.end(),id);
    require(it!=s.node_id.end(),"lost material tip");
    const size_t i=it-s.node_id.begin();
    const double depth=std::max(0.,c.seabed_z-s.position[i].z);
    const double force=depth>0. ? std::max(0.,c.contact_stiffness*depth-c.contact_damping*s.velocity[i].z) : 0.;
    close(depth,s.contact_penetration.at(i),1e-12,"stale penetration after renumbering");
    require((Vec3{0,0,force}-s.contact_force.at(i)).norm()<1e-10 &&
            (Vec3{0,0,force}-s.contact_normal_force.at(i)).norm()<1e-10,"wrong contact force for material ID");
    for (size_t j=0;j<s.nodeCount();++j)
        require(s.contact_friction_force[j].norm()==0. &&
                (j==i || (s.position[j].z>c.seabed_z && s.contact_force[j].norm()==0.)),
                "contact incorrectly assigned to another node");
    return {i,depth,force};
}

void rejectTouchingPatch(SolverCase c,const payout_test::Event& ev,bool split,ContactGeometry geometry) {
    auto s=ev.before;
    s.time=ev.time;
    // Put B (split) or C (merge) exactly on the bed at the pending event.
    c.contact_geometry=geometry;
    const double radius=geometry==ContactGeometry::Surface ? .5*c.line.diameter : 0.;
    c.seabed_z=s.position.at(split?1:2).z-radius;
    auto run=make(c,s);
    const auto result=run.step();
    require(result.status!=SolverStatus::Ok && result.message.find("fairlead remesh patch")!=std::string::npos &&
            run.state().time==s.time && run.state().node_id==s.node_id && run.state().rest_length==s.rest_length &&
            run.diagnostics().topology_event_count==0,"remeshing a touching patch not rejected/rolled back");
}

struct Window {double lo=1e20,hi=0.,maxDiff=0.; size_t samples=0;};
void runPair(SolverCase c,SolverCase ref) {
    const auto init=makePayoutRetrievalInitialState(c);
    const int tipId=init.node_id.back();
    auto observer=std::make_unique<payout_test::Observer>(); auto* obs=observer.get();
    auto clock=std::make_unique<payout_test::ReferenceClock>(); auto* replay=clock.get();
    auto run=make(c,init,{},{},std::move(observer));
    auto control=make(ref,makePayoutRetrievalInitialState(ref),{},{},std::move(clock));
    std::array<Window,2> windows{};
    size_t seen=0;
    int released=-1;
    double work=0.,prevPower=0.,maxLength=0.,beforeDiff=0.;
    while (run.state().time<c.t_end) {
        step(run);
        replay->dt=run.diagnostics().last_dt;
        step(control);
        const auto& s=run.state(); const auto& b=control.state();
        close(s.time,b.time,1e-12,"different comparison times");
        close(s.s.back(),b.s.back(),1e-10,"changed material stroke");
        maxLength=std::max(maxLength,s.s.back());
        const auto actual=tip(c,s,tipId),baseline=tip(ref,b,tipId);
        const double diff=std::abs(actual.force-baseline.force);
        const double power=actual.force*s.velocity[actual.index].z;
        work+=.5*(prevPower+power)*replay->dt; prevPower=power;
        if (!seen && obs->events.empty()) beforeDiff=std::max(beforeDiff,diff);
        if (obs->events.size()!=seen) {
            require(seen<2 && obs->events.size()==seen+1,"unexpected event count");
            const auto& ev=obs->events[seen]; const bool split=seen==0;
            close(ev.time,split?2.:4.,1e-9,"event time");
            require(ev.kind==(split?TopologyEventKind::PayoutRelease:TopologyEventKind::Retrieval),"wrong event type");
            const auto pre=tip(c,ev.before,tipId), post=tip(c,ev.after,tipId);
            require(pre.index==(split?6u:7u) && post.index==(split?7u:6u) &&
                    pre.depth>0. && pre.force>.15 && post.force>.15,"tip not supported across event");
            require((ev.before.position[pre.index]-ev.after.position[post.index]).norm()<1e-13 &&
                    (ev.before.velocity[pre.index]-ev.after.velocity[post.index]).norm()<1e-13,
                    "remote material position/velocity jumped");
            close(post.depth,pre.depth,1e-13,"frozen penetration jump");
            close(post.force,pre.force,1e-10,"frozen normal-force jump");
            if (split) {
                released=ev.after.node_id.at(1);
                require(std::find(init.node_id.begin(),init.node_id.end(),released)==init.node_id.end(),"reused ID");
            } else require(ev.before.node_id.at(1)==released && ev.after.node_id==init.node_id,"wrong retrieved ID");
            std::cout<<(split?"release":"retrieve")<<" t="<<ev.time<<" tip ID="<<tipId<<" index="<<pre.index
                     <<"->"<<post.index<<" bed force N="<<pre.force<<"->"<<post.force
                     <<" depth mm="<<1e3*pre.depth<<"->"<<1e3*post.depth<<"\n";
            rejectTouchingPatch(c,ev,split,ContactGeometry::Centerline);
            rejectTouchingPatch(c,ev,split,ContactGeometry::Surface);
            ++seen;
        }
        for (size_t k=0;k<seen;++k) {
            const double since=s.time-obs->events[k].time;
            if (since < -1e-12 || since > .1+1e-12) continue;
            auto& w=windows[k]; ++w.samples; w.lo=std::min(w.lo,actual.force);
            w.hi=std::max(w.hi,actual.force); w.maxDiff=std::max(w.maxDiff,diff);
        }
    }
    require(seen==2 && run.diagnostics().topology_event_count==2 && control.diagnostics().topology_event_count==0 &&
            run.state().node_id==init.node_id && run.state().position.back().z>c.seabed_z+.035 &&
            work<0., "incomplete stroke or net bed energy gain");
    close(maxLength,3.06,1e-10,"wrong maximum stroke");
    close(run.state().s.back(),3.,1e-10,"stroke did not close");
    close(beforeDiff,0.,1e-10,"reference differs before release");
    for (size_t k=0;k<windows.size();++k) {
        const auto& w=windows[k];
        require(w.samples>=100 && w.lo>.23 && w.hi<.28 &&
                w.maxDiff<(k==0?.0025:.00005),"unexpected post-event tip-force excursion");
        std::cout<<"next 100 ms: force range N=["<<w.lo<<","<<w.hi<<"] max difference vs no event N="
                 <<w.maxDiff<<'\n';
    }
    std::cout<<"contact work J="<<work<<"; pre-release control difference N="<<beforeDiff<<'\n';
}
}

int main(int argc,char** argv) {
    try {
        require(argc==3,"provide event and event-free case paths");
        auto c=load(argv[1]), ref=load(argv[2]);
        // Both runs use the event case's refined clock, also at half dt.
        c.max_steps*=2;
        ref.max_steps=c.max_steps;
        for (double dt:{c.dt,c.dt*.5}) {
            c.dt=ref.dt=dt;
            std::cout<<std::setprecision(12)<<"dt="<<dt<<'\n';
            runPair(c,ref);
        }
        return 0;
    } catch(const std::exception& e) {std::cerr<<e.what()<<'\n';return 1;}
}
