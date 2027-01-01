#include "combination_round2/probe.h"
#include "f08_retrieval_local_dt.h"

using namespace round2;
namespace {
struct Reading {
    double peak=0.,time=0.,rms=0.,maxNormal=0.;
    Vec3 atPeak{};
};

// Reuse both sides of ONE production map. The accepted side includes the
// solver's post-map dynamics refresh. Neither replay repeats the event.
std::array<Reading,2> replay(const SolverCase& cfg,const payout_test::Event& ev,
                             const SimulationState& accepted,
                             const std::array<int,2>& ids,const std::vector<double>& ends,int divide) {
    auto start=ev.before; start.time=ev.time;
    auto heldCfg=cfg;
    heldCfg.payout_min_first_edge_length=.025;
    heldCfg.water_collinear_events_enabled=false;
    heldCfg.retrieval_merge_policy=RetrievalMergePolicy::Direct;
    auto mc=std::make_unique<payout_test::ReferenceClock>(); auto* mclock=mc.get();
    auto hc=std::make_unique<payout_test::ReferenceClock>(); auto* hclock=hc.get();
    auto merged=make(cfg,accepted,{},{},std::move(mc));
    auto held=make(heldCfg,start,{},{},std::move(hc));
    std::array<Reading,2> reads{};
    std::array<size_t,2> oldIdx{},newIdx{};
    auto index=[](const SimulationState& s,int id) {
        const auto it=std::find(s.node_id.begin(),s.node_id.end(),id);
        require(it!=s.node_id.end(),"missing material ID in replay");
        return static_cast<size_t>(it-s.node_id.begin());
    };
    for(size_t k=0;k<2;++k) {oldIdx[k]=index(start,ids[k]);newIdx[k]=index(ev.after,ids[k]);}
    double last=ev.time, maxDt=0., drift=0.;
    for(const double end:ends) {
        const double h=(end-last)/divide;
        require(h>0.,"non-increasing replay clock");
        for(int j=1;j<=divide;++j) {
            mclock->dt=hclock->dt=h;
            step(merged); step(held);
            const auto& a=merged.state();const auto& b=held.state();
            require(std::abs(a.time-(last+j*h))<1e-11 && a.time==b.time &&
                    merged.diagnostics().last_dt==h && held.diagnostics().last_dt==h &&
                    std::abs(a.s.back()-b.s.back())<1e-10,"branches differ in accepted clock or material length");
            require(a.node_id==ev.after.node_id && b.node_id==start.node_id,"replay remeshed differently");
            maxDt=std::max(maxDt,merged.diagnostics().last_dt);
            for(size_t k=0;k<2;++k) {
                const size_t i=newIdx[k],n=oldIdx[k];
                const Vec3 anchor=start.contact_stick_anchor[n];
                auto check=[&](const SimulationState& s,size_t idx) {
                    const auto f=s.contact_friction_force[idx];const auto N=s.contact_normal_force[idx].z;
                    require(s.contact_sticking[idx] && !s.contact_slipping[idx] && N>.2 &&
                            f.norm()<=cfg.seabed_static_friction_coefficient*N+1e-10 &&
                            (s.contact_stick_anchor[idx]-anchor).norm()<1e-12,"lost loaded anchor in replay");
                    const auto delta=s.position[idx]-anchor;
                    drift=std::max(drift,std::hypot(delta.x,delta.y));
                };
                check(a,i);check(b,n);
                const auto delta=a.contact_friction_force[i]-b.contact_friction_force[n];
                auto& v=reads[k];
                if(delta.norm()>v.peak) {
                    v.peak=delta.norm();v.time=a.time-ev.time;v.atPeak=delta;
                }
                v.rms+=h*delta.norm2();
                v.maxNormal=std::max(v.maxNormal,std::abs(a.contact_normal_force[i].z-b.contact_normal_force[n].z));
            }
        }
        last=end;
    }
    require(std::abs(last-ev.time-.1)<1e-11 && mclock->events.empty() &&
            hclock->events.empty() && drift<1e-10,"incomplete or shifted retrieval replay");
    for(size_t k=0;k<2;++k) {
        auto& v=reads[k];v.rms=std::sqrt(v.rms/(last-ev.time));
        std::cout<<"local dt sweep: /"<<divide<<" steps="<<merged.diagnostics().step_count
                 <<" max_dt_us="<<1e6*maxDt<<" ID="<<ids[k]<<" peak_N="<<v.peak
                 <<" peak_ms="<<1e3*v.time<<" dFx_N="<<v.atPeak.x<<" dFy_N="<<v.atPeak.y
                 <<" rms_N="<<v.rms<<" max_dN_N="<<v.maxNormal<<" drift_m="<<drift<<'\n';
    }
    return reads;
}
}

void checkRetrievalLocalDt(const SolverCase& c,const payout_test::Event& ev,const SimulationState& accepted,
                           const std::array<int,2>& ids,
                           const std::vector<double>& ends,const std::array<double,2>& reference) {
    require(!ends.empty() && ev.kind==TopologyEventKind::Retrieval,"missing retrieval window");
    std::array<Reading,2> prev{};
    for(int d:{1,2,4,8,16,32}) {
        const auto now=replay(c,ev,accepted,ids,ends,d);
        if(d==1) for(size_t k=0;k<2;++k)
            require(std::abs(now[k].peak-reference[k])<1e-7,"replay does not reproduce uninterrupted peak");
        if(d==32) {
            require(std::abs(now[0].peak-prev[0].peak)<.0004 && std::abs(now[0].time-prev[0].time)<.00005 &&
                    now[0].peak<.043 && now[1].peak<1e-5,"fine local-step response changed");
        }
        prev=now;
    }
}
