#include <algorithm>
#include <array>
#include <cmath>
#include <filesystem>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <stdexcept>
#include <string>

#include "dynamics_solver/dynamics_solver.h"
#include "../apps/run_case_driver.h"
#include "dynamics_solver/core/piecewise_linear.h"
#include "dynamics_solver/model/der_axial_model.h"
#include "dynamics_solver/model/line_inertia.h"
#include "dynamics_solver/model/payout_retrieval_topology.h"
#include "dynamics_solver/model/uniform_property_field.h"
#include "dynamics_solver/physics/basic_force_models.h"
#include "dynamics_solver/physics/constant_environment_field.h"
#include "dynamics_solver/physics/fixed_tow_point_boundary.h"
#include "dynamics_solver/time/imex_axial.h"

using namespace dynamics_solver;
namespace {
void require(bool condition, const char* message) {
    if (!condition) throw std::runtime_error(message);
}
void near(double x, double expected, double tol, const char* message) {
    require(std::abs(x-expected)<=tol, message);
}

double lengthAt(double t, double hold, bool rampStart) {
    if (rampStart && t<.4) return 1.+.3125*t*t;
    if (rampStart) t-=.2;  // Same travel after replacing 0.2 s at full speed by a 0.4 s ramp.
    if (t<=1.2) return 1.+.25*t;
    if (t<1.6) { const double q=t-1.2; return 1.3+.25*q-.3125*q*q; }
    if (t<=1.6+hold) return 1.35;
    if (t<2.+hold) { const double q=t-1.6-hold; return 1.35-.3125*q*q; }
    return 1.30-.25*(t-2.-hold);
}

struct Attempt {
    bool seen=false;
    double time=0., geometry_error=0., geometry_limit=0., velocity_error=0.;
};
struct Snapshot {
    SolverCase cfg;
    SimulationState state;
};
// Observe the actual pre-merge state before the production guard can reject
// it and DynamicsSolver rolls back. All topology operations are delegated.
class ObservedTopology final : public LineTopology {
public:
    explicit ObservedTopology(Attempt& attempt, Snapshot* snapshot) : attempt_(attempt), snapshot_(snapshot) {}
    double recommendedStepSize(const SolverCase& c,const SimulationState& s,double h) const override {
        return impl_.recommendedStepSize(c,s,h);
    }
    bool updateActiveSet(const SolverCase& c,SimulationState& s,double h) override {
        return impl_.updateActiveSet(c,s,h);
    }
    bool stageStartEvent(const SolverCase& c,const SimulationState& s,double h) override {
        return impl_.stageStartEvent(c,s,h);
    }
    bool eventRefinementActive() const override { return impl_.eventRefinementActive(); }
    TopologyEventKind pendingEventKind() const override { return impl_.pendingEventKind(); }
    bool finalizeStep(const SolverCase& c,SimulationState& s,double t) override {
        if (pendingEventKind()==TopologyEventKind::Retrieval) {
            if (snapshot_) {
                *snapshot_={c,s};
                snapshot_->state.time=t; // Kinematics are at the event; the step clock is not committed yet.
            }
            const auto a=s.position.at(1)-s.position.at(0), b=s.position.at(2)-s.position.at(1);
            const double l0=s.rest_length.at(0), l1=s.rest_length.at(1), f=l0/(l0+l1);
            const auto v0=inletMaterialVelocity(c,s,t), dv=s.velocity[2]-v0;
            attempt_={true,t,(a-(a+b)*f).norm(),1e-11*std::min(a.norm(),b.norm()),
                      (s.velocity[1]-v0-dv*f).norm()};
            auto tension=[&](double ratio){return c.line.EA*std::max(0.,ratio-1.);};
            std::cout<<"attempt t="<<t<<" material_length="<<s.payout_deployed_length
                     <<" T_near="<<tension(a.norm()/l0)<<" T_far="<<tension(b.norm()/l1)
                     <<" stretch_difference="<<std::abs(a.norm()/l0-b.norm()/l1)
                     <<" geometry_error_m="<<attempt_.geometry_error<<" limit_m="<<attempt_.geometry_limit
                     <<" velocity_error_m_s="<<attempt_.velocity_error<<" limit_m_s="<<1e-11*(1.+dv.norm())<<'\n';
        }
        return impl_.finalizeStep(c,s,t);
    }
private:
    PayoutRetrievalTopology impl_;
    Attempt& attempt_;
    Snapshot* snapshot_;
};

SolverCase config(double dt) {
    SolverCase c;
    c.dt=dt; c.t_end=3.2; c.max_steps=20000; c.ds=.5; c.line_length=1.;
    c.element_model=ElementModelKind::DerAxial; c.integrator=IntegratorKind::ImexAxial;
    c.topology=TopologyMode::PayoutRetrieval;
    c.water_collinear_events_enabled=c.bidirectional_transport_enabled=true;
    c.payout_material_transport_enabled=c.payout_event_substepping_enabled=true;
    c.payout_speed=.25; c.payout_initial_first_edge_length=.5; c.payout_min_first_edge_length=.25;
    auto& f=c.payout_speed_time_function;
    f.kind=LoadTimeFunctionKind::Ramp; f.ramp_t0=1.2; f.ramp_t1=2.;
    f.ramp_start_scale=1.; f.ramp_end_scale=-1.;
    c.line.mass_per_length=.5; c.line.diameter=.05; c.line.EA=10000.; c.line.EI=0.;
    c.line.Cd_n=c.line.Cd_t=c.line.damping_per_length=c.line.wet_weight_per_length=0.;
    c.line.added_mass_enabled=true; c.line.Ca_n=1.; c.line.Ca_t=.25;
    c.nodal_forces.push_back({2,{2.,0.,0.},{}});
    return c;
}

DynamicsSolver wetSolver(const SolverCase& c,const SimulationState& s,std::unique_ptr<LineTopology> topology) {
    ForceAssembler forces;
    forces.addModel(std::make_unique<WetWeightForce>());
    forces.addModel(std::make_unique<MorisonDragForce>());
    forces.addModel(std::make_unique<LinearDampingForce>());
    forces.addModel(std::make_unique<NodalExternalForce>());
    return DynamicsSolver(c,s,std::move(topology),
        std::make_unique<UniformPropertyField>(),std::make_unique<ConstantEnvironmentField>(Vec3{}),
        std::make_unique<FixedTowPointBoundary>(c.tow_point_position),std::make_unique<DerAxialModel>(),
        std::make_unique<ImexAxialIntegrator>(),std::move(forces));
}

void experiment(double hold,double dt,bool rampStart=false,Snapshot* snapshot=nullptr) {
    auto c=config(dt);
    auto state=makePayoutRetrievalInitialState(c);
    Attempt attempt;
    std::cout<<"hold_s="<<hold<<" dt_s="<<dt<<" ramp_start="<<rampStart<<'\n';
    const int phases=hold>0 ? 2 : 1;
    const double shift=rampStart ? .2 : 0.;
    double max_length_error=0., held_time=0.;
    for (int phase=rampStart ? -1 : 0;phase<phases;++phase) {
        auto& f=c.payout_speed_time_function;
        if (phase==-1) {
            f.ramp_t0=0.; f.ramp_t1=.4; f.ramp_start_scale=0.; f.ramp_end_scale=1.; c.t_end=.6;
        } else if (hold>0) {
            if (phase==0) {
                f.ramp_t0=1.2+shift; f.ramp_t1=1.6+shift; f.ramp_start_scale=1.; f.ramp_end_scale=0.;
                c.t_end=1.6+shift+hold;
            }
            else {
                f.ramp_t0=1.6+shift+hold; f.ramp_t1=2.+shift+hold;
                f.ramp_start_scale=0.; f.ramp_end_scale=-1.; c.t_end=3.2+shift+hold;
            }
        }
        auto solver=wetSolver(c,state,std::make_unique<ObservedTopology>(attempt,snapshot));
        while (solver.state().time<c.t_end) {
            const auto& s=solver.state();
            const auto n=s.nodeCount(); const double t=s.time;
            const auto step=solver.step();
            if (step.status!=SolverStatus::Ok) {
                require(attempt.seen && step.message.find("unequal material stretches")!=std::string::npos,
                        step.message.c_str());
                near(attempt.time,2.2+shift+hold,1e-9,"wrong retrieval time");
                require(attempt.geometry_error>attempt.geometry_limit,"unsupported rejection");
                require(s.time==t && s.nodeCount()==n && s.payout_node_release_count==1 &&
                        s.payout_node_retrieval_count==0,"failed step not rolled back");
                near(held_time,hold,1e-10,"did not complete the requested dwell");
                std::cout<<"rejected: "<<step.message<<"; last_accepted="<<t
                         <<" nodes="<<n<<" held_time="<<held_time<<" max_length_error_m="<<max_length_error<<"\n";
                return;
            }
            require(s.time>t,"no time advance");
            const double err=std::abs(s.payout_deployed_length-lengthAt(s.time,hold,rampStart));
            require(err<1e-10,"material length inconsistent with speed integral");
            max_length_error=std::max(err,max_length_error);
            if (hold>0 && phase==0 && s.time>1.6+shift) {
                held_time+=s.time-std::max(t,1.6+shift);
                near(s.payout_speed,0.,1e-12,"nonzero stopped speed");
                require(s.nodeCount()==4 && s.payout_node_release_count==1 &&
                        s.payout_node_retrieval_count==0,"unexpected dwell event");
            }
            if (s.nodeCount()>n) {
                const auto& d=solver.diagnostics();
                near(d.topology_event_time,1.+shift,1e-9,"wrong release time");
                std::cout<<"release t="<<d.topology_event_time<<" T_parent="<<d.release_parent_tension
                         <<" T_near="<<d.release_near_tension<<" T_far="<<d.release_far_tension
                         <<" body_dP="<<d.topology_event_material_momentum_jump.norm()
                         <<" body_dK="<<d.topology_event_material_kinetic_energy_jump
                         <<" water_dP="<<d.topology_event_water_momentum_jump.norm()
                         <<" water_dK="<<d.topology_event_water_kinetic_energy_jump<<'\n';
                near(d.release_near_tension,d.release_parent_tension,1e-9,"near tension jump");
                near(d.release_far_tension,d.release_parent_tension,1e-9,"far tension jump");
                for (double jump:{d.topology_event_material_momentum_jump.norm(),d.topology_event_water_momentum_jump.norm(),
                                  d.topology_event_material_kinetic_energy_jump,d.topology_event_water_kinetic_energy_jump})
                    near(jump,0.,1e-12,"moment or energy jump at release");
            }
        }
        state=solver.state();
        if (phase==0 && hold>0) std::cout<<"end of hold t="<<state.time<<" length="<<state.payout_deployed_length
                                    <<" T_first="<<state.tension.at(0)<<" nodes="<<state.nodeCount()<<'\n';
    }
    throw std::runtime_error("retrieval was not rejected: reassess the documented acceptance boundary");
}

double intervalTension(const SimulationState& s,double lo,double hi) {
    // Rest length measured from the free tip identifies the same material even as the inlet moves.
    double fromTip=0., weighted=0., covered=0.;
    for (size_t i=s.edgeCount();i-- > 0;) {
        const double end=fromTip+s.rest_length[i];
        const double overlap=std::max(0.,std::min(end,hi)-std::max(fromTip,lo));
        weighted+=overlap*s.tension[i]; covered+=overlap; fromTip=end;
    }
    near(covered,hi-lo,1e-10,"material interval has left the water");
    return weighted/(hi-lo);
}

double elasticEnergy(const SimulationState& s) {
    double energy=0.;
    for (size_t i=0;i<s.edgeCount();++i) energy+=.5*s.rest_length[i]*s.strain[i]*s.tension[i];
    return energy;
}

SimulationState trialMerge(const Snapshot& snap) {
    const auto& cfg=snap.cfg;
    const auto& old=snap.state;
    auto next=old;
    // Reuse the direct geometric merge and its material-momentum velocity projection on a copy.
    // No dry time step: all physical budgets and both continuations use the same wet model.
    auto dry=cfg; dry.line.added_mass_enabled=false; dry.water_collinear_events_enabled=false;
    PayoutRetrievalTopology topo;
    require(topo.stageStartEvent(dry,next,cfg.dt) && topo.finalizeStep(dry,next,next.time),"trial merge not staged");
    UniformPropertyField{}.updateEdgeProperties(cfg,next); next.markKinematicsDirty();
    SolverDiagnostics diag; DerAxialModel{}.updateDiagnostics(cfg,next,diag);
    require(old.nodeCount()==4 && next.nodeCount()==3 &&
            old.node_id.front()==next.node_id.front() && old.node_id[2]==next.node_id[1] &&
            old.node_id.back()==next.node_id.back(),"trial merge changed surviving identities");
    near((next.position[1]-old.position[2]).norm(),0.,1e-14,"merge moved the far end of the patch");
    near(next.payout_deployed_length,old.payout_deployed_length,1e-12,"merge changed material length");
    return next;
}

struct Peak { double abs=0.,time=0.; };
std::array<Peak,3> compare(const Snapshot& snap,double dt) {
    const auto& a=snap.state; const auto b=trialMerge(snap);
    auto c=snap.cfg; const double start=a.time;
    near(start,2.9,1e-10,"wrong snapshot");
    const auto p0=integrateMaterialMoments(c,a,start),p1=integrateMaterialMoments(c,b,start);
    const auto w0=sampleConsistentWaterInertia(c,a,start),w1=sampleConsistentWaterInertia(c,b,start);
    const double dp=(p1.momentum-p0.momentum).norm(),dw=(w1.momentum-w0.momentum).norm();
    const double de=elasticEnergy(b)-elasticEnergy(a);
    const double l=a.rest_length[0],h=a.rest_length[1], strainDiff=a.strain[0]-a.strain[1];
    near(de,-.5*c.line.EA*l*h/(l+h)*strainDiff*strainDiff,2e-14,"elastic energy variance identity");
    near(b.tension[0],(l*a.tension[0]+h*a.tension[1])/(l+h),1e-9,"merged mean tension");
    near(p1.mass,p0.mass,1e-12,"structural mass jump");
    near(dp,0.,1e-12,"body momentum not preserved"); near(dw,0.,1e-12,"water momentum not preserved");
    std::cout<<"capture_dt="<<c.dt<<" follow_dt="<<dt<<" T_near="<<a.tension[0]<<" T_far="<<a.tension[1]
             <<" merged_T="<<b.tension[0]<<" body_dP="<<dp<<" water_dP="<<dw
             <<" body_K0="<<p0.kinetic_energy<<" body_dK="<<p1.kinetic_energy-p0.kinetic_energy
             <<" water_K0="<<w0.kinetic_energy<<" water_dK="<<w1.kinetic_energy-w0.kinetic_energy
             <<" elastic_E0="<<elasticEnergy(a)<<" elastic_dE="<<de<<'\n';

    // Defer any further topology events in both arms, without stopping physical retrieval.
    // A's first edge remains >= 0.225 m, above this observation-only 0.20 m threshold.
    c.dt=dt; c.t_end=start+.100; c.payout_min_first_edge_length=.20;
    c.payout_event_refinement_wave_periods=0.;
    auto A=wetSolver(c,a,std::make_unique<PayoutRetrievalTopology>());
    auto B=wetSolver(c,b,std::make_unique<PayoutRetrievalTopology>());
    const int steps=static_cast<int>(std::lround(.100/dt));
    std::array<Peak,3> peaks{};
    std::array<double,3> squares{};
    const std::array<double,3> lo={.5,1.,.5}, hi={1.225,1.225,1.};
    for (int i=0;i<=steps;++i) {
        if (i>0) {
            const auto sa=A.step(),sb=B.step();
            require(sa.status==SolverStatus::Ok,sa.message.c_str());
            require(sb.status==SolverStatus::Ok,sb.message.c_str());
        }
        const auto& x=A.state(); const auto& y=B.state(); const double elapsed=i*dt;
        for (const auto* s:{&x,&y}) {
            near(s->time,start+elapsed,1e-11,"unaligned sample");
            near(s->payout_deployed_length,1.25-.25*elapsed,1e-11,"different command integral");
        }
        require(x.node_id==a.node_id && y.node_id==b.node_id,"extra event in comparison");
        const bool print=i==0 || i==steps/20 || i==steps/10 || i==steps/4 || i==steps/2 || i==steps;
        if (print) std::cout<<"elapsed_ms="<<1000.*elapsed;
        for (size_t j=0;j<peaks.size();++j) {
            const double ta=intervalTension(x,lo[j],hi[j]),tb=intervalTension(y,lo[j],hi[j]);
            const double d=tb-ta;
            require(std::isfinite(d),"nonfinite tension difference");
            if (std::abs(d)>peaks[j].abs) peaks[j]={std::abs(d),elapsed};
            squares[j]+=(i==0||i==steps?.5:1.)*d*d;
            if (print) std::cout<<" A"<<j<<'='<<ta<<" B"<<j<<'='<<tb;
        }
        if (print) std::cout<<'\n';
    }
    for (size_t j=0;j<peaks.size();++j)
        std::cout<<"band="<<j<<" peak_abs_N="<<peaks[j].abs<<" peak_ms="<<1000.*peaks[j].time
                 <<" rms_N="<<std::sqrt(squares[j]/steps)<<'\n';
    return peaks;
}

// Validation only: normal wet release in both arms. On retrieval the candidate
// borrows the direct connectivity/velocity projection, never a dry mechanics step.
struct WetJump {double dp=0., dK=0.;};
class CycleTopology final : public LineTopology {
public:
    CycleTopology(const SolverCase& c,bool keep,WetJump& jump) : deferred_(c),keep_(keep),jump_(jump) {
        deferred_.payout_min_first_edge_length=.01;
    }
    double recommendedStepSize(const SolverCase& c,const SimulationState& s,double h) const override {
        return impl_.recommendedStepSize(select(c),s,h);
    }
    bool stageStartEvent(const SolverCase& c,const SimulationState& s,double h) override {
        return impl_.stageStartEvent(select(c),s,h);
    }
    bool updateActiveSet(const SolverCase& c,SimulationState& s,double h) override {
        return impl_.updateActiveSet(select(c),s,h);
    }
    bool eventRefinementActive() const override {return impl_.eventRefinementActive();}
    TopologyEventKind pendingEventKind() const override {return impl_.pendingEventKind();}
    bool finalizeStep(const SolverCase& c,SimulationState& s,double t) override {
        const auto event=pendingEventKind();
        if (event==TopologyEventKind::None) return false;
        auto v=select(c);
        const auto before=sampleConsistentWaterInertia(c,s,t);
        if (event==TopologyEventKind::Retrieval) {
            require(!keep_,"deferred reference reached its guard");
            v.line.added_mass_enabled=false;
        } else v.water_collinear_events_enabled=true;
        const bool changed=impl_.finalizeStep(v,s,t);
        UniformPropertyField{}.updateEdgeProperties(c,s);
        const auto after=sampleConsistentWaterInertia(c,s,t);
        jump_={(after.momentum-before.momentum).norm(),after.kinetic_energy-before.kinetic_energy};
        if (changed && event==TopologyEventKind::PayoutRelease) released_=true;
        return changed;
    }
private:
    const SolverCase& select(const SolverCase& c) const {return keep_&&released_?deferred_:c;}
    PayoutRetrievalTopology impl_;
    SolverCase deferred_;
    bool keep_,released_=false;
    WetJump& jump_;
};

struct CycleFrame {
    double t,length,nearT,wholeT,inletT,bodyP,waterP,bodyK,waterK,U;
};
enum class CycleArm { Guard, Candidate, InitialMesh, KeepReleased };

std::vector<CycleFrame> cycleArm(SolverCase c,CycleArm arm) {
    const bool candidate=arm==CycleArm::Candidate,keep=arm==CycleArm::KeepReleased;
    const bool guard=arm==CycleArm::Guard,initial=arm==CycleArm::InitialMesh;
    if (initial) c.payout_min_first_edge_length=.45; // 0.50..0.85 throughout; no event.
    if (keep) c.t_end=3.90; // 0.0125 m left. At 4.1 s the original node is exactly at the inlet.
    if (candidate) c.water_collinear_events_enabled=false; // Audit approximate jumps instead of the exact wet guard.
    std::unique_ptr<LineTopology> topo;
    WetJump jump;
    if (keep || candidate) topo=std::make_unique<CycleTopology>(c,keep,jump);
    else topo=std::make_unique<PayoutRetrievalTopology>();
    auto solver=wetSolver(c,makePayoutRetrievalInitialState(c),std::move(topo));
    std::vector<CycleFrame> frames;
    unsigned sample=0; bool rejected=false;
    while (true) {
        const auto& s=solver.state();
        if (s.time+1e-11>=sample*.01) {
            near(s.time,sample*.01,1e-10,"unaligned cycle observation");
            const double target=s.time<=3.7 ? lengthAt(s.time,.5,true) :
                1.+.3125*(4.1-s.time)*(4.1-s.time);
            near(s.payout_deployed_length,target,1e-10,"cycle length differs from prescribed integral");
            if (s.time>=1.8-1e-11 && s.time<=2.3+1e-11) {
                near(payoutInstantaneousSpeed(c,s.time),0.,1e-10,"dwell speed");
                require(s.nodeCount()==(initial?3:4),"unexpected event during dwell");
            }
            const auto body=integrateMaterialMoments(c,s,s.time);
            const auto water=sampleConsistentWaterInertia(c,s,s.time);
            frames.push_back({s.time,s.payout_deployed_length,intervalTension(s,.5,1.),
                intervalTension(s,0.,1.),s.tension[0],body.momentum.x,water.momentum.x,
                body.kinetic_energy,water.kinetic_energy,elasticEnergy(s)});
            ++sample;
        }
        if (s.time>=c.t_end) break;
        const auto n=s.nodeCount(); const auto result=solver.step();
        if (result.status!=SolverStatus::Ok) {
            require(guard && result.message.find("unequal material stretches")!=std::string::npos,result.message.c_str());
            require(s.time<2.9 && s.time>=2.9-c.dt-1e-10 && s.nodeCount()==4 &&
                s.payout_node_retrieval_count==0,"guard did not roll back first retrieval");
            rejected=true; break;
        }
        if (s.nodeCount()!=n) {
            const auto& d=solver.diagnostics(); const bool released=s.nodeCount()>n;
            near(d.topology_event_time,released?1.2:2.9,1e-10,"unexpected cycle event time");
            near(d.topology_event_material_momentum_jump.norm(),0.,1e-12,"cycle remesh body impulse");
            near(candidate ? jump.dp : d.topology_event_water_momentum_jump.norm(),0.,1e-12,"cycle remesh water impulse");
            if (released) {
                near(d.topology_event_material_kinetic_energy_jump,0.,1e-12,"release body energy");
                near(candidate ? jump.dK : d.topology_event_water_kinetic_energy_jump,0.,1e-12,"release water energy");
            } else std::cout<<"candidate merge near/far/merged="<<d.retrieval_near_tension<<'/'<<d.retrieval_far_tension
                       <<'/'<<d.retrieval_merged_tension<<" dK_body/water/U="<<d.topology_event_material_kinetic_energy_jump
                       <<'/'<<jump.dK<<'/'<<d.topology_event_elastic_energy_jump<<'\n';
        }
    }
    const auto& last=solver.state();
    require(last.payout_node_release_count==(initial?0:1) && last.payout_node_retrieval_count==(candidate?1:0)
        && rejected==guard,"wrong terminal status or event counts");
    if (!keep && !guard) {
        near(last.payout_deployed_length,1.,1e-10,"did not return to 1 m");
        near(payoutInstantaneousSpeed(c,last.time),0.,1e-12,"command did not stop");
        near(last.time,4.1,1e-10,"did not finish full cycle");
    }
    return frames;
}

void fullCycle(SolverCase c,const std::filesystem::path& dir) {
    const auto& f=c.payout_speed_time_function;
    require(f.kind==LoadTimeFunctionKind::PiecewiseLinear && c.water_collinear_events_enabled,"expected wet full-cycle config");
    near(c.payout_speed*tableIntegral(f.points,0.,1.8),.35,1e-12,"prescribed payout");
    near(c.payout_speed*tableIntegral(f.points,2.3,4.1),-.35,1e-12,"prescribed retrieval");
    std::ofstream csv;
    if (!dir.empty()) {
        std::filesystem::create_directories(dir); csv.open(dir/"cycle_frames.csv");
        require(csv.is_open(),"cannot open cycle output");
        csv<<std::setprecision(16)<<"arm,dt,time,length,near_T,whole_T,inlet_T,body_Px,water_Px,body_K,water_K,elastic_U\n";
    }
    for (int k=0;k<2;++k,c.dt*=.5,c.max_steps*=2) {
        std::cout<<"full cycle dt="<<c.dt<<'\n';
        const auto g=cycleArm(c,CycleArm::Guard),b=cycleArm(c,CycleArm::Candidate);
        const auto r=cycleArm(c,CycleArm::InitialMesh),a=cycleArm(c,CycleArm::KeepReleased);
        auto save=[&](const char* arm,const std::vector<CycleFrame>& frames) {
            if (csv.is_open()) for (const auto& x:frames)
                csv<<arm<<','<<c.dt<<','<<x.t<<','<<x.length<<','<<x.nearT<<','<<x.wholeT<<','<<x.inletT<<','
                   <<x.bodyP<<','<<x.waterP<<','<<x.bodyK<<','<<x.waterK<<','<<x.U<<'\n';
        };
        save("guard",g); save("candidate",b); save("initial_mesh",r); save("keep_released",a);
        require(b.size()==411 && r.size()==411 && a.size()==391 && g.size()==290,"missing cycle observations");
        double peak=0.,lastQuarter=0.,earlyBand=0.,lateBand=0.;
        for (size_t i=0;i<a.size();++i) {
            if (i<290) {
                near(a[i].inletT,b[i].inletT,1e-8,"unequal pre-merge trajectory");
                near(g[i].nearT,b[i].nearT,1e-8,"pre-merge disagreement with production");
            } else {
                const double d=std::abs(b[i].inletT-a[i].inletT);
                peak=std::max(peak,d); if (i>=365) lastQuarter=std::max(lastQuarter,d);
                const double band=std::abs(b[i].nearT-a[i].nearT);
                if (i<=300) earlyBand=std::max(earlyBand,band);
                if (i>=365) lateBand=std::max(lateBand,band);
            }
        }
        std::cout<<"paired fairlead peak, 2.9..3.9 / last 0.25s="<<peak<<'/'<<lastQuarter<<" N\n";
        std::cout<<"paired material-band peak, first 0.10s / last 0.25s="<<earlyBand<<'/'<<lateBand<<" N\n";
        // Numerical fingerprints for this fixture, not admission tolerances for production merges.
        if (c.dt==.00025 || c.dt==.000125) {
            const bool coarse=c.dt==.00025;
            near(lateBand,coarse?.048505:.165938,1e-3,"late material-band regression");
            near(b.back().wholeT-r.back().wholeT,coarse?-.004436:-.054940,1e-3,"terminal mean tension regression");
            near(b.back().bodyP-r.back().bodyP,coarse?.00004038:.00050440,2e-6,"terminal body momentum regression");
            near(b.back().waterP-r.back().waterP,coarse?.00004063:.00050758,2e-6,"terminal water momentum regression");
            near(b.back().U-r.back().U,coarse?-7.780e-7:-1.1161e-5,2e-7,"terminal elastic energy regression");
        }
        for (size_t i:{290u,300u,350u,390u,410u}) {
            const auto& x=b[i]; const auto& ref=r[i];
            std::cout<<"t="<<x.t<<" L="<<x.length<<" candidate: near/whole/inlet="<<x.nearT<<'/'<<x.wholeT<<'/'<<x.inletT
                     <<" B-initial: near/whole="<<x.nearT-ref.nearT<<'/'<<x.wholeT-ref.wholeT;
            if (i<a.size()) std::cout<<" B-retained: near/whole/inlet="<<x.nearT-a[i].nearT<<'/'<<x.wholeT-a[i].wholeT
                <<'/'<<x.inletT-a[i].inletT<<" dP_body/water="<<x.bodyP-a[i].bodyP<<'/'<<x.waterP-a[i].waterP
                <<" dK_body/water/U="<<x.bodyK-a[i].bodyK<<'/'<<x.waterK-a[i].waterK<<'/'<<x.U-a[i].U;
            std::cout<<" B-initial: dP_body/water="<<x.bodyP-ref.bodyP<<'/'<<x.waterP-ref.waterP
                     <<" dK_body/water/U="<<x.bodyK-ref.bodyK<<'/'<<x.waterK-ref.waterK<<'/'<<x.U-ref.U<<'\n';
        }
    }
}
}

int main(int argc,char** argv) {
    try {
        std::cout<<std::setprecision(12);
        if (argc>=4 && std::string(argv[1])=="--full-cycle") {
            const bool save=argc>=6 && std::string(argv[2])=="--results-dir";
            const int skip=save ? 3 : 1;
            fullCycle(readRunCaseConfig(argc-skip,argv+skip),save?argv[3]:"");
            return 0;
        }
        if (argc==2 && std::string(argv[1])=="--compare-merge") {
            for (double captureDt:{.00125,.000625}) {
                Snapshot snap; experiment(.50,captureDt,true,&snap);
                for (double followDt:{.00025,.000125,.0000625}) {
                    const auto peaks=compare(snap,followDt);
                    if (followDt==.0000625) {
                        const std::array<double,3> reference=captureDt==.00125 ?
                            std::array<double,3>{.010635,.034758,.018145} :
                            std::array<double,3>{.012359,.040055,.020850};
                        for (size_t j=0;j<peaks.size();++j)
                            near(peaks[j].abs,reference[j],3e-4,"material-band tension regression");
                    }
                }
            }
            return 0;
        }
        for (double dt:{.00125,.000625}) {
            for (double hold:{0.,.50}) experiment(hold,dt);
            experiment(.50,dt,true);
        }
    } catch (const std::exception& e) { std::cerr<<e.what()<<'\n'; return 1; }
    return 0;
}
