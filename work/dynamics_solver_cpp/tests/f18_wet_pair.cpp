#include "combination_round2/probe.h"
#include "observed_payout_topology.h"
#include "dynamics_solver/model/line_inertia.h"
#include "dynamics_solver/model/quadratic_rod.h"
#include "f18_release_abc.h"
#include <optional>

using namespace round2;
namespace {
struct Frame {
    std::vector<double> knots;
    std::function<Vec3(double)> position; // Distance from fairlead at the frozen time.
    double inlet,band,water;
    Vec3 momentum;
};
Frame measure(const SolverCase& c,const SimulationState& s,double time,double band){
    Frame f{};f.knots={0.};
    for(auto h:s.rest_length)f.knots.push_back(f.knots.back()+h);
    f.position=[k=f.knots,&s](double x){
        const size_t i=std::min(k.size()-2,size_t(std::upper_bound(k.begin()+1,k.end(),x)-k.begin()-1));
        return s.position[i]+(s.position[i+1]-s.position[i])*((x-k[i])/s.rest_length[i]);
    };
    for(size_t i=0;i<s.edgeCount();++i){
        const double T=c.line.EA*std::max(0.,(s.position[i+1]-s.position[i]).norm()/s.rest_length[i]-1.);
        if(!i)f.inlet=T;
        f.band+=T*std::max(0.,std::min(band,f.knots[i+1])-f.knots[i])/band;
    }
    f.water=sampleConsistentWaterInertia(c,s,time).kinetic_energy;
    f.momentum=integrateMaterialMoments(c,s,time).momentum;
    return f;
}
Frame measure(const SolverCase& c,const QuadraticRod& r,double time,double band,const EnvironmentField& env,int tip){
    Frame f{};const auto& k=r.cuts();
    for(auto s:k)f.knots.push_back(s-k.front());
    f.position=[&r](double x){const auto& k=r.cuts();return r.sample(std::clamp(k.front()+x,k.front(),k.back())).position;};
    f.inlet=r.sample(k.front()).tension;f.band=r.integrate(k.front(),k.front()+band).tension/band;
    f.water=ForceAssembler::assembleWetRod(r,c,env,time,0.,tip).water_kinetic;
    f.momentum=r.integrate(k.front(),k.back()).momentum;
    return f;
}
struct Output {
    std::ofstream history,shape,events,profile,comparison;
    explicit Output(const fs::path& p):
        history(csv(p/"history.csv","model,time,phase,spans,length,inlet_N,band_N,water_J,tip_z")),
        shape(csv(p/"shape.csv","model,time,phase,distance_m,x,y,z")),
        events(csv(p/"events.csv","model,time,event,pre_spans,post_spans,pre_inlet_N,post_inlet_N,pre_band_N,post_band_N,pre_water_J,post_water_J,delta_water_J,shape_jump_m,momentum_jump_kgms")),
        profile(csv(p/"event_profile.csv","model,event,time,distance_m,displacement_mm")),
        comparison(csv(p/"comparison.csv","time,phase,deployed_m,max_material_separation_m,tip_separation_m,rod_minus_der_band_N,rod_minus_der_water_J")){}
    void compare(double t,const char* phase,const Frame& der,const Frame& rod){
        const double L=der.knots.back();
        require(std::abs(L-rod.knots.back())<2e-8,"different active material");
        auto sep=[&](double s){return (der.position(s)-rod.position(s)).norm();};
        double d=0.;
        for(double s:der.knots)d=std::max(d,sep(s));
        for(double s:rod.knots)d=std::max(d,sep(s));
        for(int j=0;j<=512;++j)d=std::max(d,sep(L*j/512.));
        comparison<<t<<','<<phase<<','<<L<<','<<d<<','<<sep(L)<<','<<rod.band-der.band
                  <<','<<rod.water-der.water<<'\n';
    }
    void write(const char* tag,double t,const char* phase,const Frame& f,bool geometry){
        const auto L=f.knots.back();
        history<<tag<<','<<t<<','<<phase<<','<<f.knots.size()-1<<','<<L<<','<<f.inlet<<','<<f.band
               <<','<<f.water<<','<<f.position(L).z<<'\n';
        if(!geometry)return;
        for(size_t i=1;i<f.knots.size();++i)for(int j=0;j<=(i+1==f.knots.size()?12:11);++j){
            const double s=f.knots[i-1]+(f.knots[i]-f.knots[i-1])*j/12.;const auto x=f.position(s);
            shape<<tag<<','<<t<<','<<phase<<','<<s<<','<<x.x<<','<<x.y<<','<<x.z<<'\n';
        }
    }
    void event(const char* tag,double t,bool split,const Frame& a,const Frame& b,bool adjusted=false){
        require(std::abs(a.knots.back()-b.knots.back())<1e-11,"reference length jumped");
        auto points=a.knots;points.insert(points.end(),b.knots.begin(),b.knots.end());
        for(int j=0;j<=512;++j)points.push_back(a.knots.back()*j/512.);
        std::sort(points.begin(),points.end());
        points.erase(std::unique(points.begin(),points.end()),points.end());
        double jump=0.;for(double s:points){
            const auto d=(a.position(s)-b.position(s)).norm();jump=std::max(jump,d);
            profile<<tag<<','<<(split?"release":"retrieval")<<','<<t<<','<<s<<','<<1000*d<<'\n';
        }
        const auto dp=(a.momentum-b.momentum).norm();
        events<<tag<<','<<t<<','<<(split?"release":"retrieval")<<','<<a.knots.size()-1<<','<<b.knots.size()-1
              <<','<<a.inlet<<','<<b.inlet<<','<<a.band<<','<<b.band<<','<<a.water<<','<<b.water<<','<<b.water-a.water<<','<<jump<<','<<dp<<'\n';
        write(tag,t,"before",a,true);write(tag,t,"after",b,true);
        require(dp<1e-9 && std::isfinite(a.water+b.water+jump) && a.water>0.,"invalid frozen event budget");
        if(split && !adjusted)require(jump<1e-10 && std::abs(a.water-b.water)<1e-9,"geometry/water energy jumped on insertion");
    }
};

void cycle(const SolverCase& c,const fs::path& path,int count,RodAxialStrain strain,release_abc::Probe probe,
           bool rampScan) {
    const bool first=probe==release_abc::Probe::FirstAuto;
    const bool branch=first || probe==release_abc::Probe::ABC || probe==release_abc::Probe::Fade ||
        probe==release_abc::Probe::ThirdBalance || probe==release_abc::Probe::ThirdJoint;
    const bool automatic=probe==release_abc::Probe::CycleAuto;
    const bool fadeCycle=automatic || probe==release_abc::Probe::Cycle16;
    const bool joint=probe==release_abc::Probe::CycleJoint;
    const bool balance=joint || probe==release_abc::Probe::CycleSingle;
    const bool audit=balance || probe==release_abc::Probe::CycleReference;
    const auto history=branch?path/"warmup":path;
    fs::create_directories(history);Output out(history);
    const auto initial=makePayoutRetrievalInitialState(c);
    auto obs=std::make_unique<payout_test::Observer>();auto* log=obs.get();
    auto der=make(c,initial,{},{},std::move(obs));
    ConstantEnvironmentField env(c.current_velocity);
    const auto tip=initial.node_id.back();
    // Both discretizations share material properties, boundary data, stroke and accepted clock only.
    QuadraticRod rod(initial.s,c.line.EA,c.line.EI,c.line.mass_per_length,0.,100,false,
        RodBendingQuadrature::LocalGauss5,.5,RodBendingCoordinates::NeighborDifferences,1e-7,
        RodAxialLaw::ElasticRod,c.compression_ratio,strain);
    std::vector<Vec3> pos;
    for(double s:rod.sites())pos.push_back(initial.position.front()+normalized(initial.position.back()-initial.position.front())*s);
    rod.initialize(pos,std::vector<Vec3>(pos.size()));
    const double ds=payoutNominalFirstEdgeLength(c),minimum=payoutResolvedMinFirstEdgeLength(c,ds);
    const double band=rampScan ? .25 : minimum; // Same material width on every mesh.
    const double travel=rampScan?1.35:.35+(count-1)*ds;
    if(rampScan){
        const double first=initial.rest_length.front();
        count=static_cast<int>(std::floor((first+travel-minimum)/ds+1e-10));
        require(count>0 && std::abs(first+travel-minimum-count*ds)>1e-9,
                "ramp scan requires a stroke ending between knot crossings");
    }
    std::ofstream budget,trace;
    if(rampScan){
        trace=csv(path/"inlet_steps.csv","time_s,speed_mps,length_m,inlet_N");
        trace<<std::setprecision(17);
    }
    auto recordInlet=[&](double t){
        const auto& cuts=rod.cuts();
        trace<<t<<','<<rod.inletSpeed()<<','<<cuts.back()-cuts.front()<<','<<rod.sample(cuts.front()).tension<<'\n';
    };
    if(rampScan)recordInlet(0.);
    if(audit){
        require(c.current_velocity.norm2()==0.,"cycle budget assumes still water");
        budget=csv(path/"cycle_budget.csv","time,phase,arc_m,px,py,pz,wx,wy,wz,axial_J,bending_J,kinetic_J,water_J,potential_J,near_axial_J");
        budget<<std::setprecision(17);
    }
    auto frame=[&](double t,bool geometry){
        out.write("DER",t,"step",measure(c,der.state(),t,band),geometry);
        const auto m=measure(c,rod,t,band,env,tip);
        out.write("rod",t,"step",m,geometry);
        if(audit)release_abc::budgetFrame(budget,rod,c,env,t,"step",m.water);
    };
    frame(0.,true);int nr=0,nm=0;size_t seen=0;double next=.025,nextShape=.25,peakLength=0.;
    std::vector<double> rodStack;
    std::vector<int> derStack;
    std::optional<QuadraticRod> pendingBefore;
    bool pendingSplit=false;
    auto compareEvent=[&](double time,bool release,const Frame& pre,const Frame& post){
        require(log->events.size()==seen+1,"DER and rod event clocks disagree");
        const auto& e=log->events[seen];
        require(std::abs(e.time-time)<1e-8 && (e.kind==TopologyEventKind::PayoutRelease)==release,"wrong paired event");
        out.compare(time,"before",measure(c,e.before,e.time,band),pre);
        out.compare(time,"after",measure(c,e.after,e.time,band),post);
    };
    double fadeTime=0.;
    double releaseTime=0.;
    Vec3 lambda0{};
    std::ofstream work,modes;
    if(fadeCycle)work=release_abc::workLog(path);
    if(automatic)modes=release_abc::modeLog(path);
    while(der.state().time<c.t_end){
        const double start=der.state().time;step(der);const double t=der.state().time,h=t-start;
        if(pendingBefore){
            // Only the comparison waits: both rod frames are still at the previous clock.
            compareEvent(start,pendingSplit,measure(c,*pendingBefore,start,band,env,tip),
                         measure(c,rod,start,band,env,tip));
            pendingBefore.reset();
        }
        const auto v=payoutInstantaneousSpeed(c,t),rate=(v-rod.inletSpeed())/h;
        auto wet=ForceAssembler::assembleWetRod(rod,c,env,start,rate,tip);
        if(fadeCycle && nr>0 && (start==releaseTime || start-releaseTime<fadeTime)){
            if(start==releaseTime){
                fadeTime=automatic?release_abc::autoDuration(rod,wet,c.line.mass_per_length,h,nr,start,modes):.016;
                auto locked=rod;
                lambda0=release_abc::constrainedStep(locked,wet,h,v);
            }
            release_abc::fadingStep(rod,wet,h,v,start-releaseTime,t-releaseTime,fadeTime,
                                    lambda0,work,"release"+std::to_string(nr));
        }else rod.stepMovingWet(h,v,wet);
        const auto& k=rod.cuts();const double front=k[1]-k[0],length=k.back()-k.front();
        peakLength=std::max(peakLength,length);
        const bool split=v>0. && front>=ds+minimum-1e-10;
        const bool merge=v<0. && front<=minimum+1e-10;
        if(split || merge){
            if(branch && split && nr==(first?0:2)){
                require(nm==0 && (first || std::abs(t-7.375)<1e-9),"unexpected release clock");
                release_abc::compare(c,env,tip,der,rod,k[1]-ds,path,probe);
                return;
            }
            auto before=rod;
            if(fadeCycle && nr>0)require(t-releaseTime>=fadeTime,"overlapping fade and mesh event");
            if(split){rod.split(k[1]-ds);rodStack.push_back(rod.cuts()[1]);++nr;releaseTime=t;}
            else{
                require(!rodStack.empty() && std::abs(rodStack.back()-k[1])<1e-11,"wrong retrieved rod material");
                rodStack.pop_back();rod.removeFirstKnot();++nm;
            }
            const auto pre=measure(c,before,t,band,env,tip);
            if(balance && split){
                const auto raw=measure(c,rod,t,band,env,tip);
                require(std::abs(pre.water-raw.water)<1e-9 && (pre.momentum-raw.momentum).norm()<1e-9,
                        "raw insertion changed kinetic data");
                for(int j=0;j<=512;++j){
                    const double s=pre.knots.back()*j/512.;
                    require((pre.position(s)-raw.position(s)).norm()<1e-10,"raw insertion changed geometry");
                }
                const auto dir=path/("release"+std::to_string(nr));
                fs::create_directories(dir);
                const double nextSpeed=payoutInstantaneousSpeed(c,t+h);
                // The ramp scan can insert a knot while slowing down. balanceInlet
                // uses this same speed increment for the forecast and transport terms.
                if(!rampScan)require(std::abs(nextSpeed-v)<1e-10,"expected constant payout across release");
                auto coupled=rod;
                auto single=release_abc::balanceInlet(before,rod,c,env,tip,t,h,nextSpeed,dir,joint?&coupled:nullptr);
                rod=joint?std::move(coupled):std::move(single);
            }
            const auto post=measure(c,rod,t,band,env,tip);
            out.event("rod",t,split,pre,post,balance && split);
            if(audit){
                // Use identical material bounds on either side of each topology change.
                const double end=split?before.cuts()[1]:rod.cuts()[1];
                release_abc::budgetFrame(budget,before,c,env,t,"before",pre.water,end);
                release_abc::budgetFrame(budget,rod,c,env,t,"after",post.water,end);
            }
            if(split && strain==RodAxialStrain::Pointwise)
                require(std::abs(pre.inlet-post.inlet)<1e-8,"pointwise inlet tension changed on insertion");
            // A speed breakpoint can split the DER clock just before its crossing.
            // Require the same event on the next step with the original time tolerance.
            if(rampScan && log->events.size()==seen){
                pendingBefore=std::move(before);
                pendingSplit=split;
            }else compareEvent(t,split,pre,post);
        }
        if(log->events.size()>seen){
            const auto& e=log->events[seen++];
            if(e.kind==TopologyEventKind::PayoutRelease)derStack.push_back(e.after.node_id[1]);
            else{
                require(!derStack.empty() && derStack.back()==e.before.node_id[1],"wrong retrieved DER material");
                derStack.pop_back();
            }
            out.event("DER",e.time,e.kind==TopologyEventKind::PayoutRelease,
                      measure(c,e.before,e.time,band),measure(c,e.after,e.time,band));
        }
        require(std::abs(length-der.state().s.back())<2e-8,"stroke disagrees with reference clock");
        if(rampScan)recordInlet(t); // Post-event value; events.csv retains both sides.
        const bool geo=t>=nextShape-1e-10,regular=t>=next-1e-10;
        if(geo)nextShape+=.25;if(regular)next+=.025;
        if(geo || regular || (std::abs(v)>.01 && std::min(std::abs(front-minimum),std::abs(front-minimum-ds))<.021))
            frame(t,geo);
    }
    require(!branch,"did not reach the requested release");
    const double end=der.state().time;
    out.compare(end,"final",measure(c,der.state(),end,band),measure(c,rod,end,band,env,tip));
    require(!pendingBefore && nr==count && nm==count && seen==size_t(2*count) && der.state().payout_node_release_count==count &&
            der.state().payout_node_retrieval_count==count && rodStack.empty() && derStack.empty() &&
            der.state().node_id==initial.node_id,"incomplete matched event sequence");
    require(std::abs(rod.cuts().back()-rod.cuts().front()-c.line_length)<1e-8 &&
            std::abs(peakLength-c.line_length-travel)<1e-8,"stroke did not close");
}
}
int main(int argc,char** argv){
    try{
        const std::string mode=argc==4?argv[3]:"";
        auto strain=RodAxialStrain::TwoPointLinear;
        auto probe=release_abc::Probe::None;
        if(mode=="--third-release-abc")probe=release_abc::Probe::ABC;
        if(mode=="--third-release-fade")probe=release_abc::Probe::Fade;
        if(mode=="--three-fade16")probe=release_abc::Probe::Cycle16;
        if(mode=="--three-fade-auto")probe=release_abc::Probe::CycleAuto;
        if(mode=="--first-fade-scan")probe=release_abc::Probe::FirstAuto;
        if(mode=="--third-release-balance")probe=release_abc::Probe::ThirdBalance;
        if(mode=="--third-release-joint")probe=release_abc::Probe::ThirdJoint;
        if(mode=="--three-budget")probe=release_abc::Probe::CycleReference;
        if(mode=="--three-single")probe=release_abc::Probe::CycleSingle;
        const bool rampScan=mode=="--three-joint-ramp";
        if(mode=="--three-joint" || rampScan)probe=release_abc::Probe::CycleJoint;
        if(mode=="--three-pointwise")strain=RodAxialStrain::Pointwise;
        else if(mode=="--three-projection" || probe!=release_abc::Probe::None)strain=RodAxialStrain::LinearProjection;
        else require(argc==3 || mode=="--three",
                     "usage: f18_wet_pair common_der_case.json output_folder [--three|--three-pointwise|--three-projection|--third-release-abc|--third-release-fade|--three-fade16|--three-fade-auto|--first-fade-scan|--third-release-balance|--third-release-joint|--three-budget|--three-single|--three-joint|--three-joint-ramp]");
        cycle(load(argv[1]),argv[2],argc==4?3:1,strain,probe,rampScan);return 0;
    }catch(const std::exception& e){std::cerr<<e.what()<<'\n';return 1;}
}
