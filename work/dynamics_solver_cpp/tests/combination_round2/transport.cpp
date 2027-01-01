#include "probe.h"
#include "dynamics_solver/model/line_inertia.h"
namespace round2 {
namespace {
SolverCase wet(const fs::path& p){auto c=load(p/"8c_fairlead_mesh/physical_hold30s.json");c.max_steps=1500000;return c;}
SimulationState initial(const SolverCase& c){return makePayoutRetrievalInitialState(c);}
double materialT(const SimulationState& s,double lo,double hi){
    // q increases from the free end and labels the same material across events.
    double sum=0,len=0,L=s.s.back();
    for(size_t i=0;i<s.edgeCount();++i){double w=std::max(0.,std::min(hi,L-s.s[i])-std::max(lo,L-s.s[i+1]));
        sum+=w*s.tension[i];len+=w;}require(std::abs(len-(hi-lo))<1e-9,"material window not fully deployed");return sum/len;
}
void t02(const fs::path& cases,const fs::path& out,bool postmerge){
    auto f=csv(out/"T02.csv","near_ds,dt,t,L,qmean,T0");
    auto e=csv(out/"T02_events.csv","near_ds,dt,t,L,near,far,merged,dP,dPwater,dK,dKwater");
    for(double ds:{.1,.075,.05})for(double dt:{.001,.0005,.00025,.000125,.0000625}){
        if(ds<.1 && dt!=.00025)continue;
        if(postmerge && (ds!=.1 || dt>.000125))continue;
        // Stop when the outer material marker reaches the fairlead.
        auto c=wet(cases);c.dt=dt;c.fairlead_mesh.near_ds=ds;c.payout_min_first_edge_length=.4*ds;c.t_end=postmerge?39.8:39.402;
        auto s=initial(c);c.nodal_forces.at(0).node=int(s.nodeCount()-1);
        auto d=make(c,s);int events=0;
        while(d.state().time<c.t_end){step(d);auto& q=d.state();auto& g=d.diagnostics();
            if(q.payout_node_retrieval_count!=events){events=q.payout_node_retrieval_count;
                e<<ds<<','<<dt<<','<<q.time<<','<<q.s.back()<<','<<g.retrieval_near_tension<<','<<g.retrieval_far_tension<<','<<g.retrieval_merged_tension<<','
                 <<g.topology_event_material_momentum_jump.norm()<<','<<g.topology_event_water_momentum_jump.norm()<<','<<g.topology_event_material_kinetic_energy_jump<<','<<g.topology_event_water_kinetic_energy_jump<<'\n';}
            if(q.time>=39.298)f<<ds<<','<<dt<<','<<q.time<<','<<q.s.back()<<','<<materialT(q,6.24,6.34)<<','<<q.tension[0]<<'\n';
        }
    }
}
struct Track{std::vector<TimeScalePoint> commands;std::vector<double> t0,len;};
struct TensionSample{double time,tension;};
double settledTime(const std::vector<TensionSample>& series,double start,double end,double target){
    double entered=-1.;
    for(auto p:series){
        if(p.time<start-1e-9 || p.time>end+1e-9)continue;
        if(std::abs(p.tension-target)>.02)entered=-1.;
        else if(entered<0.)entered=std::max(p.time,start);
    }
    return entered;
}
void t09(const fs::path& cases,const fs::path& out,double dt){
    auto f=csv(out/"T09.csv","wet,mode,rels,rets,maxT,minT,maxV,minL,maxL,sample_error,peak_accel,recovery_load_s,recovery_unload_s,late_T,replay_T_diff,replay_L_diff");
    auto events=csv(out/"T09_events.csv","wet,mode,time,kind,T_near,T_far,Tmerged_or_parent");
    auto response=csv(out/"T09_response.csv","wet,mode,dt,peak_N,peak_s,min_N,min_first_s,zero_intervals,zero_sample_span_s,zero_outer_bound_s,load_settled_at_s,unload_settled_at_s");
    auto slack=csv(out/"T09_slack.csv","wet,mode,dt,last_positive_s,first_zero_s,last_zero_s,next_positive_s");
    for(bool water:{false,true}){
        auto base=load(cases/"8a4_tension_disturbance/case.json");base.max_steps=int(std::ceil(base.t_end/dt))+10000;base.dt=dt;
        // A 12 N perturbation needs about 0.30 m extra line at this anchor stiffness.
        for(auto& n:base.nodal_forces)n.force=n.force*12.;
        base.line.added_mass_enabled=water;base.water_collinear_events_enabled=water;
        base.release_split_policy=ReleaseSplitPolicy::EqualTension;
        base.line.Cd_n=1.2;base.line.Cd_t=.05;base.line.Ca_n=1.;base.line.Ca_t=.25;
        if(water)base.retrieval_merge_policy=RetrievalMergePolicy::DirectTwoDegrees;
        Track track;
        for(std::string mode:{"closed","locked","replay"}){
            auto c=base;c.tension_control.enabled=mode=="closed";
            if(mode=="replay"){c.payout_speed=1.;auto& law=c.payout_speed_time_function;law.kind=LoadTimeFunctionKind::PiecewiseLinear;law.points=track.commands;}
            auto d=make(c,initial(c));double mx=0,mn=1e30,maxv=0,lmin=1e30,lmax=0,sampleErr=0,acc=0,lastcmd=0;
            double lastOutsideA=3,lastOutsideB=34,errT=0,errL=0;size_t frame=0;int updates=0;
            std::vector<TensionSample> series;
            while(d.state().time<c.t_end){
                double prevT=d.state().tension[0],prevTime=d.state().time;int count=d.diagnostics().topology_event_count;
                step(d);auto& s=d.state();auto& g=d.diagnostics();
                if(g.tension_control_updates!=updates){
                    updates=g.tension_control_updates;sampleErr=std::max({sampleErr,std::abs(g.control_sample_time-prevTime),std::abs(g.control_sample_tension-prevT)});
                    if(track.commands.empty())track.commands.push_back({0,0});
                    track.commands.push_back({g.control_sample_time+c.tension_control.period,g.control_speed_command});
                    acc=std::max(acc,std::abs(g.control_speed_command-lastcmd)/c.tension_control.period);lastcmd=g.control_speed_command;
                }
                if(g.topology_event_count!=count){bool r=g.last_topology_event_kind==TopologyEventKind::Retrieval;
                    events<<water<<','<<mode<<','<<s.time<<','<<topologyEventKindName(g.last_topology_event_kind)<<','
                        <<(r?g.retrieval_near_tension:g.release_near_tension)<<','<<(r?g.retrieval_far_tension:g.release_far_tension)<<','
                        <<(r?g.retrieval_merged_tension:g.release_parent_tension)<<'\n';}
                const double t=s.tension[0];mx=std::max(mx,t);mn=std::min(mn,t);maxv=std::max(maxv,std::abs(s.payout_speed));
                require(std::isfinite(t) && t>=0.,"T09 invalid tension-only reading");
                series.push_back({s.time,t});
                lmin=std::min(lmin,s.s.back());lmax=std::max(lmax,s.s.back());
                if(std::abs(t-2.)>.02){if(s.time>=3 && s.time<=33)lastOutsideA=s.time;if(s.time>=34)lastOutsideB=s.time;}
                // Shared 0.05 s controller boundaries, not raw solver-step indices.
                if(std::abs(s.time-(frame+1)*.05)<1e-8){
                    if(mode=="closed"){track.t0.push_back(t);track.len.push_back(s.s.back());}
                    if(mode=="replay"){errT=std::max(errT,std::abs(t-track.t0.at(frame)));errL=std::max(errL,std::abs(s.s.back()-track.len.at(frame)));}
                    ++frame;
                }
            }
            if(mode!="locked")require(frame==1280,"missing matched controller times");
            auto& s=d.state();
            require(!series.empty() && std::abs(s.time-c.t_end)<1e-8,"T09 incomplete run");
            auto lessT=[](auto a,auto b){return a.tension<b.tension;};
            const auto peak=*std::max_element(series.begin(),series.end(),lessT);
            const auto low=*std::min_element(series.begin(),series.end(),lessT);
            double span=0.,outer=0.;size_t runs=0;
            for(size_t i=0;i<series.size();){
                if(series[i].tension!=0.){++i;continue;}
                const size_t first=i;
                while(i<series.size() && series[i].tension==0.)++i;
                require(first>0 && i<series.size(),"T09 slack interval not bracketed");
                span+=series[i-1].time-series[first].time;outer+=series[i].time-series[first-1].time;++runs;
                slack<<water<<','<<mode<<','<<dt<<','<<series[first-1].time<<','<<series[first].time<<','
                     <<series[i-1].time<<','<<series[i].time<<'\n';
            }
            const double target=c.tension_control.target;
            const double held=settledTime(series,3.,33.,target),unloaded=settledTime(series,34.,64.,target);
            response<<water<<','<<mode<<','<<dt<<','<<peak.tension<<','<<peak.time<<','<<low.tension<<','<<low.time
                    <<','<<runs<<','<<span<<','<<outer<<','<<held<<','<<unloaded<<'\n';
            require((mode=="locked" ? held<0. : held>=3.) && unloaded>=34., "T09 unexpected sustained recovery");
            if(mode=="closed")require(sampleErr<1e-9 && maxv<=c.tension_control.max_speed+1e-9
                && acc<=c.tension_control.max_acceleration+1e-9,"T09 controller sampling or limit mismatch");
            if(mode=="replay")require(errT<1e-8 && errL<1e-10,"T09 command replay mismatch");
            f<<water<<','<<mode<<','<<s.payout_node_release_count<<','<<s.payout_node_retrieval_count<<','<<mx<<','<<mn<<','<<maxv<<','<<lmin<<','<<lmax<<','
             <<sampleErr<<','<<acc<<','<<(lastOutsideA>=33-.002?-1:lastOutsideA-3)<<','<<(lastOutsideB>=64-.002?-1:lastOutsideB-34)<<','<<s.tension[0]<<','<<errT<<','<<errL<<'\n';
        }
    }
}
SolverCase t10Case(const fs::path& cases,ReleaseSplitPolicy policy,double current,double speed,double end){
    auto c=wet(cases);c.line.added_mass_enabled=c.water_collinear_events_enabled=c.fairlead_mesh.enabled=false;
    c.retrieval_merge_policy=RetrievalMergePolicy::Direct;c.release_split_policy=policy;
    c.payout_speed_time_function={};c.payout_speed=speed;c.line_length=2;c.ds=.25;c.dt=.001;c.t_end=end;
    c.payout_initial_first_edge_length=.24;c.payout_min_first_edge_length=.10;c.current_velocity={current,0,0};
    return c;
}
void t10(const fs::path& cases,const fs::path& out){
    auto f=csv(out/"T10.csv","policy,current,payout,split_result,events,deltaL,force_x_at_start,max_inlet_drag_error,max_mass_jump,max_dP");
    for(auto policy:{ReleaseSplitPolicy::EqualTension,ReleaseSplitPolicy::LoadBalanced})for(double cur:{0.,.3})for(double speed:{0.,.1}){
        auto c=t10Case(cases,policy,cur,speed,4.);
        auto s=initial(c);c.nodal_forces[0].node=int(s.nodeCount()-1);auto d=make(c,s);
        double err=0,jump=0,dm=0,first=0;ConstantEnvironmentField env(c.current_velocity);
        int count=0;
        for(;;){auto& q=d.state();ForceBuffer force;force.resize(q.nodeCount());MorisonDragForce{}.addForces(c,q,env,force);
            auto edge=q.position[1]-q.position[0];auto axis=normalized(edge);
            auto rel=c.current_velocity-q.velocity[0]-axis*(speed*edge.norm()/q.rest_length[0]);
            auto ut=axis*dot(axis,rel),un=rel-ut;
            auto expected=(un*(c.line.Cd_n*un.norm())+ut*(std::acos(-1.)*c.line.Cd_t*ut.norm()))*
                (.5*c.rho_water*c.line.diameter*q.representative_length[0]);
            err=std::max(err,(force.values[0]-expected).norm());if(q.time==0)first=force.values[0].x;
            if(q.time>=c.t_end)break;step(d);auto& g=d.diagnostics();if(count!=g.topology_event_count){count=g.topology_event_count;
                jump=std::max(jump,g.topology_event_material_momentum_jump.norm());dm=std::max(dm,std::abs(g.topology_event_material_mass_jump));}
        }
        f<<releaseSplitPolicyName(policy)<<','<<cur<<','<<speed<<','<<d.diagnostics().release_split_result<<','<<count<<','<<d.state().s.back()-s.s.back()<<','<<first<<','<<err<<','<<dm<<','<<jump<<'\n';
    }
}
void writeXYZ(std::ostream& out,const Vec3& v){out<<','<<v.x<<','<<v.y<<','<<v.z;}
void t10Long(const fs::path& cases,const fs::path& out){
    auto ev=csv(out/"T10_long_events.csv","policy,current,n,t,paid_m,split_result,dm_kg,dPx,dPy,dPz,dP_norm,cum_x,cum_y,cum_z,cum_norm,sum_norms,inlet_x,inlet_y,inlet_z,inlet_sum_norms");
    auto summary=csv(out/"T10_long.csv","policy,current,t,paid_m,inlet_mass_kg,events,max_dP,cum_x,cum_y,cum_z,cum_norm,sum_norms,inlet_x,inlet_y,inlet_z,inlet_norm,inlet_sum_norms,max_abs_dm");
    for(auto policy:{ReleaseSplitPolicy::EqualTension,ReleaseSplitPolicy::LoadBalanced})for(double cur:{0.,.3}){
        auto c=t10Case(cases,policy,cur,.1,50.);
        auto s=initial(c);c.nodal_forces.at(0).node=int(s.nodeCount()-1);const double L0=s.s.back();
        auto d=make(c,s);Vec3 sum{},inlet{};
        double absSum=0,inletAbs=0,maxJump=0,maxMassJump=0,massIn=0;int n=0;
        while(d.state().time<c.t_end){
            const auto& before=d.state();
            const auto v0=inletMaterialVelocity(c,before,before.time);
            const double L=before.s.back();const auto oldFirstId=before.node_id.at(1);
            step(d);const auto& q=d.state();const auto& g=d.diagnostics();
            const bool event=g.topology_event_count!=n;
            Vec3 v1=inletMaterialVelocity(c,q,q.time);
            if(event){
                require(g.topology_event_count==n+1 && g.last_topology_event_kind==TopologyEventKind::PayoutRelease
                        && q.node_id.at(2)==oldFirstId,"unexpected T10 topology event");
                // End the flux integral on the pre-split parent, not the shifted new node.
                v1=q.velocity[0]+(q.position[2]-q.position[0])*
                    (payoutInstantaneousSpeed(c,q.time)/(q.rest_length[0]+q.rest_length[1]));
            }
            const double deltaL=q.s.back()-L;
            require(std::abs(deltaL-c.payout_speed*g.last_dt)<1e-11,"T10 payout increment mismatch");
            const double dm=c.line.mass_per_length*deltaL;
            inlet+=(v0+v1)*(.5*dm);inletAbs+=.5*dm*(v0.norm()+v1.norm());massIn+=dm;
            if(!event)continue;
            ++n;const auto dp=g.topology_event_material_momentum_jump;
            sum+=dp;absSum+=dp.norm();maxJump=std::max(maxJump,dp.norm());
            maxMassJump=std::max(maxMassJump,std::abs(g.topology_event_material_mass_jump));
            ev<<releaseSplitPolicyName(policy)<<','<<cur<<','<<n<<','<<q.time<<','<<q.s.back()-L0<<','<<g.release_split_result<<','<<g.topology_event_material_mass_jump;
            writeXYZ(ev,dp);ev<<','<<dp.norm();writeXYZ(ev,sum);ev<<','<<sum.norm()<<','<<absSum;
            writeXYZ(ev,inlet);ev<<','<<inletAbs<<'\n';
        }
        const auto& q=d.state();const double paid=q.s.back()-L0;
        require(n==20 && q.payout_node_release_count==20 && std::abs(paid-5.)<1e-9 &&
                std::abs(massIn-c.line.mass_per_length*5.)<1e-8,"T10 long travel or mass mismatch");
        summary<<releaseSplitPolicyName(policy)<<','<<cur<<','<<q.time<<','<<paid<<','<<massIn<<','<<n<<','<<maxJump;
        writeXYZ(summary,sum);summary<<','<<sum.norm()<<','<<absSum;
        writeXYZ(summary,inlet);summary<<','<<inlet.norm()<<','<<inletAbs<<','<<maxMassJump<<'\n';
    }
}
double stillWaterDragLossRate(const SolverCase& c,const SimulationState& s,const ConstantEnvironmentField& env){
    ForceBuffer drag;drag.resize(s.nodeCount());MorisonDragForce{}.addForces(c,s,env,drag);
    double loss=0.;
    for(size_t i=0;i<s.nodeCount();++i)loss-=dot(drag.values[i],forceSamplingVelocity(c,s,i));
    require(std::isfinite(loss) && loss>=0.,"unexpected drag power in still water");
    return loss;
}
void t11(const fs::path& cases,const fs::path& out){
    auto c=wet(cases);auto& pts=c.payout_speed_time_function.points;const auto pattern=pts;
    for(int i:{1,2})for(auto k:pattern)if(k.time>0.)pts.push_back({42*i+k.time,k.scale});
    auto f=csv(out/"T11.csv","dt,cycle,t,length,rels,rets,tip_id,tip_load_s,tip_z,T0,sum_abs_dP,sum_abs_dPw,sum_dK,sum_dKw,max_water_dP,max_water_dK,budget_P,budget_E,previous_shape_rms");
    auto energy=csv(out/"T11_energy.csv","dt,cycle,t,energy_J,initial_energy_J,net_budget_work_J,cycle_residual_J,cum_residual_J,cycle_drag_loss_J,cum_drag_loss_J,cycle_abs_net_step_work_J,cum_abs_net_step_work_J,cycle_residual_pct_drag,cum_residual_pct_drag");
    for(double dt:{.001,.0005}){
    c.dt=dt;c.t_end=126.;auto s=initial(c);const int tip=int(s.nodeCount()-1);auto d=make(c,s);
    require(c.current_velocity.norm()==0.,"T11 drag normalization assumes still water");
    ConstantEnvironmentField env(c.current_velocity);
    double lastPower=stillWaterDragLossRate(c,d.state(),env),dragLoss=0.,absWork=0.;
    double prevDrag=0.,prevWork=0.,prevResidual=0.;
    std::vector<Vec3> prev;
    double absP=0,absPw=0,k=0,kw=0,maxW=0,maxK=0;int count=0,next=1;
    while(d.state().time<c.t_end){
        const double t0=d.state().time,w0=d.diagnostics().material_external_work;
        step(d);auto& q=d.state();auto& g=d.diagnostics();
        const double power=stillWaterDragLossRate(c,q,env);
        dragLoss+=(q.time-t0)*.5*(lastPower+power);lastPower=power;
        absWork+=std::abs(g.material_external_work-w0);
        if(count!=g.topology_event_count){count=g.topology_event_count;absP+=g.topology_event_material_momentum_jump.norm();
            auto pw=g.topology_event_water_momentum_jump.norm();absPw+=pw;k+=g.topology_event_material_kinetic_energy_jump;
            kw+=g.topology_event_water_kinetic_energy_jump;maxW=std::max(maxW,pw);maxK=std::max(maxK,std::abs(g.topology_event_water_kinetic_energy_jump));}
        if(q.time>=42*next-1e-9){
            require(std::abs(q.time-42*next)<1e-8 && q.payout_node_release_count==10*next
                    && q.payout_node_retrieval_count==10*next,"T11 unmatched cycle");
            const double r=g.material_energy_balance_error,dr=r-prevResidual,dd=dragLoss-prevDrag;
            require(g.material_balance_initialized && dd>0. && std::abs(
                (g.material_energy-g.material_initial_energy-g.material_external_work)-r)<1e-12,
                "T11 budget unavailable or inconsistent");
            energy<<dt<<','<<next<<','<<q.time<<','<<g.material_energy<<','<<g.material_initial_energy<<','<<g.material_external_work
                  <<','<<dr<<','<<r<<','<<dd<<','<<dragLoss<<','<<absWork-prevWork<<','<<absWork
                  <<','<<100*std::abs(dr)/dd<<','<<100*std::abs(r)/dragLoss<<'\n';
            prevResidual=r;prevDrag=dragLoss;prevWork=absWork;
            const size_t j=q.nodeIndexForInitialId(tip);require(j==q.nodeCount()-1,"tip attachment lost");
            ForceBuffer b;b.resize(q.nodeCount());ConstantEnvironmentField env;NodalExternalForce{}.addForces(c,q,env,b);
            require((b.values[j]-Vec3{2,0,0}).norm()<1e-10,"tip load lost");
            std::vector<Vec3> now;double rms=0;
            for(int i=0;i<=24;++i){double arc=std::clamp(q.s.back()-.25*i,0.,q.s.back());auto it=std::lower_bound(q.s.begin()+1,q.s.end(),arc);
                auto idx=size_t(it-q.s.begin());double w=(arc-q.s[idx-1])/(q.s[idx]-q.s[idx-1]);now.push_back(q.position[idx-1]*(1-w)+q.position[idx]*w);
                if(!prev.empty())rms+=(prev[i]-now.back()).norm2();}
            f<<dt<<','<<next<<','<<q.time<<','<<q.s.back()<<','<<q.payout_node_release_count<<','<<q.payout_node_retrieval_count<<','<<q.node_id[j]<<','<<q.s[j]<<','<<q.position[j].z<<','<<q.tension[0]<<','
             <<absP<<','<<absPw<<','<<k<<','<<kw<<','<<maxW<<','<<maxK<<','<<g.material_momentum_balance_error<<','<<g.material_energy_balance_error<<','<<(prev.empty()?-1.:std::sqrt(rms/now.size()))<<'\n';prev=now;++next;
        }
    }
    require(next==4,"T11 missing cycle");
    }
}
}
void transport(const std::string& id,const fs::path& cases,const fs::path& out){
    if(id=="T02"||id=="T02-window")t02(cases,out,id=="T02-window");
    else if(id=="T09")t09(cases,out,.00125);
    else if(id=="T09-fine")t09(cases,out,.000625);
    else if(id=="T09-quarter")t09(cases,out,.0003125);
    else if(id=="T09-eighth")t09(cases,out,.00015625);
    else if(id=="T10")t10(cases,out);else if(id=="T10-long")t10Long(cases,out);else if(id=="T11")t11(cases,out);else throw std::runtime_error("unknown case");
}
}
