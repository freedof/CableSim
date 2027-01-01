#include "combination_round2/probe.h"
#include "observed_payout_topology.h"
#include "dynamics_solver/model/line_inertia.h"

using namespace round2;
namespace {
using payout_test::Observer;

struct Reading {
    Vec3 p{};
    double waterK=0, length=0, nearT=0, farT=0, turn=0;
};
Reading read(const SolverCase& c,const SimulationState& s,double t) {
    Reading r;
    const auto pi=std::acos(-1.);
    const auto first=s.position[1]-s.position[0], second=s.position[2]-s.position[1];
    r.turn=std::atan2(cross(first,second).norm(),dot(first,second))*180./pi;
    for(size_t e=0;e<s.edgeCount();++e){
        const double L=s.rest_length[e];
        const Vec3 edge=s.position[e+1]-s.position[e], axis=normalized(edge);
        // The uniform material field is reapplied by the solver after finalizeStep.
        const double tension=c.line.EA*std::max(0.,edge.norm()/L-1.);
        if(e==0)r.nearT=tension;
        if(e==1)r.farT=tension;
        r.length+=L;
        Vec3 left=s.velocity[e];
        if(e==0)left+=edge*(payoutInstantaneousSpeed(c,t)/L);
        // Two-point Gauss integration is exact for the squared linear velocity field.
        for(double q:{.5-.5/std::sqrt(3.),.5+.5/std::sqrt(3.)}){
            const Vec3 v=left*(1.-q)+s.velocity[e+1]*q, u=v-c.current_velocity;
            const double axial=dot(u,axis);
            r.p+=v*(.5*L*c.line.mass_per_length);
            r.waterK+=.25*L*c.rho_water*(pi*.25*s.edge_diameter[e]*s.edge_diameter[e])*
                (s.edge_Ca_t[e]*axial*axial+s.edge_Ca_n[e]*cross(u,axis).norm2());
        }
    }
    return r;
}
void close(double x,double y,double tol,const char* why){require(std::abs(x-y)<=tol,why);}
struct HoldCycleReadings {
    double startupPeak=0.,startupTime=0.,recoveryPeak=0.,recoveryTime=0.,lengthError=0.;
    double stageTimes[4]={5.,35.,40.,70.};
    double best[4]={1.,1.,1.,1.}, time[4]{}, tension[4]{}, speed[4]{}, tipZ[4]{};
    void peak(double t,double T){
        if(t>=35. && t<=40. && T>recoveryPeak){recoveryPeak=T;recoveryTime=t;}
        if(t>=35. && t<=35.5 && T>startupPeak){startupPeak=T;startupTime=t;}
    }
    void sample(const SolverCase& c,const SimulationState& s,size_t events){
        const double t=s.time;
        const bool first=t>=5. && t<=35.,last=t>=40.;
        if(first || last){
            close(payoutInstantaneousSpeed(c,t),0.,1e-12,"nonzero hold command");
            lengthError=std::max(lengthError,std::abs(s.s.back()-(first?4.125:3.)));
            require(events==(first?3u:6u) && s.nodeCount()==(first?10u:7u),"topology changed during hold");
        }
        peak(t,s.tension.front());
        for(size_t i=0;i<4;++i){
            const double distance=std::abs(t-stageTimes[i]);
            if(distance>=best[i])continue;
            best[i]=distance;time[i]=t;tension[i]=s.tension.front();tipZ[i]=s.position.back().z;
            speed[i]=0.;for(const auto& v:s.velocity)speed[i]=std::max(speed[i],v.norm());
        }
    }
    void report(double dt) const{
        close(lengthError,0.,1e-10,"reference length drift during hold");
        require(speed[1]<1e-6 && speed[3]<1e-6,"hold end did not settle in this case");
        close(startupPeak,33.22,.1,"restart peak outside hold-cycle baseline");
        for(size_t i=0;i<4;++i){
            require(best[i]<dt,"missing stage endpoint");
            std::cout<<"stage_end="<<stageTimes[i]<<" actual_t="<<time[i]<<" T="<<tension[i]
                     <<" vmax="<<speed[i]<<" tip_z="<<tipZ[i]<<'\n';
        }
        std::cout<<"hold_max_length_error="<<lengthError<<" startup_peak="<<startupPeak<<" at="<<startupTime
                 <<" recovery_peak="<<recoveryPeak<<" at="<<recoveryTime<<'\n';
    }
};
void run(const SolverCase& c,const std::vector<double>& releaseTimes,double peakLength,std::ostream* table,
         bool holdCycle){
    require(c.current_velocity.x==.3 && c.current_velocity.y==0 && c.current_velocity.z==0,"wrong water velocity");
    const auto initial=makePayoutRetrievalInitialState(c);
    auto observer=std::make_unique<Observer>();
    auto* obs=observer.get();
    auto solver=make(c,initial,{},{},std::move(observer));
    size_t seen=0;
    double maxLength=initial.s.back();
    const size_t count=releaseTimes.size();
    auto expectedIds=initial.node_id;
    std::vector<int> released;
    double mergeSum=0.,firstMergeK=0.;
    HoldCycleReadings hold;
    while(solver.state().time<c.t_end){
        step(solver);
        if(holdCycle)hold.sample(c,solver.state(),obs->events.size());
        maxLength=std::max(maxLength,solver.state().s.back());
        if(obs->events.size()==seen)continue;
        require(obs->events.size()==seen+1 && seen<2*count,"unexpected event count");
        const auto& ev=obs->events[seen++];
        const bool split=seen<=count;
        const size_t material=split?seen-1:2*count-seen;
        const auto& d=solver.diagnostics();
        const auto& a=ev.before;const auto& b=ev.after;
        const auto pre=read(c,a,ev.time), post=read(c,b,ev.time);
        require(ev.kind==(split?TopologyEventKind::PayoutRelease:TopologyEventKind::Retrieval) &&
                ev.kind==d.last_topology_event_kind,"wrong event order");
        const double recoveryEnd=holdCycle?40.:c.t_end;
        close(ev.time,split?releaseTimes[material]:recoveryEnd-releaseTimes[material],1e-9,"event at wrong stroke");
        close(d.topology_event_time,ev.time,1e-13,"diagnostic event time mismatch");
        close(pre.length,3.1+.5*material,1e-10,"unexpected deployed length at event");
        close(pre.length,post.length,1e-13,"reference length jumped");
        require(a.node_id==expectedIds,"material nodes changed between events");
        const int id=(split?b:a).node_id.at(1);
        if(split){
            require(std::find(expectedIds.begin(),expectedIds.end(),id)==expectedIds.end(),"duplicate release ID");
            released.push_back(id);
            expectedIds.insert(expectedIds.begin()+1,id);
        }else{
            require(id==released.at(material),"retrieval did not remove last released node");
            expectedIds.erase(expectedIds.begin()+1);
        }
        require(b.node_id==expectedIds,"other material nodes changed at event");
        const Vec3 dp=post.p-pre.p;
        const double dk=post.waterK-pre.waterK;
        require(dp.norm()<1e-12 && (dp-d.topology_event_material_momentum_jump).norm()<1e-12,"material momentum jump");
        close(dk,d.topology_event_water_kinetic_energy_jump,1e-12,"relative water energy mismatch");
        require(pre.nearT>1. && post.nearT>1. && pre.waterK>.001,"trivial event");
        if(split){
            if(count==1)close(pre.nearT,27.7,.2,"split tension outside case baseline");
            close(pre.nearT,d.release_parent_tension,1e-8,"parent tension");
            close(post.nearT,d.release_near_tension,1e-8,"near child tension");
            close(post.farT,d.release_far_tension,1e-8,"far child tension");
            close(post.nearT,pre.nearT,1e-8,"near child tension jump");
            close(post.farT,pre.nearT,1e-8,"far child tension jump");
            close(dk,0.,1e-12,"split water energy jump");
        }else{
            close(pre.nearT,d.retrieval_near_tension,1e-8,"near tension before merge");
            close(pre.farT,d.retrieval_far_tension,1e-8,"far tension before merge");
            close(post.nearT,d.retrieval_merged_tension,1e-8,"chord tension");
            require(pre.turn>0. && pre.turn<=2. && b.last_retrieval_merge=="direct-2deg","wrong merge");
            if(seen==count+1)firstMergeK=pre.waterK;
            if(holdCycle)hold.peak(ev.time,pre.nearT);
            mergeSum+=dk; // Signed, not an assumption that remeshing dissipates energy.
            if(count==1){
                close(post.nearT,30.02,.1,"merged tension outside case baseline");
                close(pre.nearT-post.nearT,.502,.015,"unexpected inlet tension change");
                close(dk,-7.0e-5,5e-6,"unexpected water energy change");
            }else{
                const double tensionDrops[]={.487,.516,.520};
                const double waterJumps[]={6.87e-6,4.70e-6,3.94e-6};
                const double holdWaterJumps[]={4.95e-6,4.81e-6,3.93e-6};
                const size_t i=seen-count-1;
                close(pre.nearT-post.nearT,tensionDrops[i],.015,"three-node inlet tension change");
                close(dk,holdCycle?holdWaterJumps[i]:waterJumps[i],2e-7,"three-node signed water energy change");
            }
        }
        if(table)*table<<c.dt<<','<<seen<<','<<(split?"split":"merge")<<','<<ev.time<<','<<id
            <<','<<a.nodeCount()<<','<<b.nodeCount()<<','<<pre.turn<<','<<pre.nearT<<','<<post.nearT
            <<','<<(split?post.farT:pre.farT)<<','<<pre.p.x<<','<<pre.p.y<<','<<pre.p.z
            <<','<<post.p.x<<','<<post.p.y<<','<<post.p.z<<','<<dp.norm()<<','<<pre.waterK<<','<<post.waterK
            <<','<<dk<<','<<mergeSum<<'\n';
        std::cout<<std::setprecision(12)<<"dt="<<c.dt<<" "<<(split?"split":"merge")<<" t="<<ev.time
            <<" id="<<id<<" turn_deg="<<pre.turn<<" near_before="<<pre.nearT
            <<" near_after="<<post.nearT<<" second="<<(split?post.farT:pre.farT)
            <<" P_before=("<<pre.p.x<<","<<pre.p.y<<","<<pre.p.z<<") P_after=("
            <<post.p.x<<","<<post.p.y<<","<<post.p.z<<") |dP|="<<dp.norm()
            <<" K_before="<<pre.waterK<<" K_after="<<post.waterK<<" dK="<<dk<<'\n';
    }
    require(seen==2*count && solver.diagnostics().topology_event_count==2*count && solver.state().node_id==initial.node_id,
            "incomplete round trip");
    if(count==3)close(mergeSum,holdCycle?1.37e-5:1.55e-5,4e-7,"cumulative merge water energy outside case baseline");
    if(holdCycle)hold.report(c.dt);
    std::cout<<"merge_sum_J="<<mergeSum<<" first_premerge_K_J="<<firstMergeK<<'\n';
    close(solver.state().s.back(),initial.s.back(),1e-10,"stroke not closed");
    close(maxLength,peakLength,1e-8,"wrong maximum stroke");
}
void checkUnsupported(const SolverCase& c){
    for(bool graded:{false,true}){
        auto k=c;
        if(graded){k.payout_initial_first_edge_length=.2;k.fairlead_mesh={true,.2,1.5};}
        else k.release_split_policy=ReleaseSplitPolicy::LoadBalanced;
        try{validateLineInertia(k);}catch(const std::invalid_argument& e){
            require(std::string(e.what()).find("wet events in uniform current")!=std::string::npos,"wrong rejection");
            continue;
        }
        throw std::runtime_error("unverified wet event policy admitted");
    }
}
}
int main(int argc,char** argv){
    try{
        const bool hold=argc>=3 && std::string(argv[2])=="--hold-cycle";
        require(argc==2 || ((argc==3 || argc==4) && (std::string(argv[2])=="--three-nodes" || hold)),
                "usage: f02_event_pair case.json [--three-nodes|--hold-cycle [events.csv]]");
        const bool three=argc>=3;
        const std::vector<double> times=three?std::vector<double>{.65,2.65,5.-std::sqrt(.1)}:
            std::vector<double>{1.-std::sqrt(.1)};
        const double peakLength=three?4.125:3.125;
        std::ofstream file;
        if(argc==4)file=csv(argv[3],"dt_s,event,kind,time_s,material_id,n_before,n_after,turn_before_deg,T_near_before_N,T_near_after_N,T_far_split_after_or_merge_before_N,P_before_x,P_before_y,P_before_z,P_after_x,P_after_y,P_after_z,dP_norm_kg_m_s,K_before_J,K_after_J,dK_J,merge_sum_J");
        auto c=load(argv[1]);checkUnsupported(c);run(c,times,peakLength,argc==4?&file:nullptr,hold);
        c.dt*=.5;c.payout_event_step_safety_factor*=.5;run(c,times,peakLength,argc==4?&file:nullptr,hold);
        return 0;
    }catch(const std::exception& e){std::cerr<<e.what()<<'\n';return 1;}
}
