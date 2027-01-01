#pragma once

#include "combination_round2/probe.h"
#include "dynamics_solver/model/quadratic_rod.h"
#include "f18_fade_period.h"
#include "f18_release_balance.h"
#include <array>

namespace release_abc {
using namespace round2;
enum class Probe { None, ABC, Fade, Cycle16, CycleAuto, FirstAuto, ThirdBalance, ThirdJoint,
                   CycleReference, CycleSingle, CycleJoint };

// Inserting a knot maps parent controls P to Q0=P0, Q1=(1-a)P0+aP1,
// Q2=(1-b)P1+bP2, Q3=P2. Eliminate P1 to constrain just the three
// new coordinates. Recompute this row for the MOVING inlet every step.
struct ParentSpace {
    std::array<double,4> row;
    explicit ParentSpace(const std::vector<double>& k){
        const double a=(k[1]-k[0])/(k[2]-k[0]),b=(k[1]-k[0])/(k[3]-k[0]);
        row={(1.-a)*(1.-b),-(1.-b),a,-a*b};
    }
    Vec3 gap(const QuadraticRod& rod) const {
        Vec3 g{};
        for(size_t i=0;i<4;++i)g+=rod.controlPositions()[i]*row[i];
        return g;
    }
    void apply(RodWetTerms& loads,Vec3 lambda) const {
        for(size_t i=0;i<4;++i)loads.forces[i]+=lambda*row[i];
    }
};

inline ParentSpace endSpace(const QuadraticRod& rod,double h,double speed){
    auto knots=rod.cuts();
    knots.front()-=.5*h*(rod.inletSpeed()+speed);
    return ParentSpace(knots);
}

// C uses the same wet step and both child constitutive laws as B. Solve for
// a constraint reaction H^T lambda, retrying from the same unadvanced state.
// It does no virtual work on parent-space displacements (H P = 0).
inline Vec3 constrainedStep(QuadraticRod& rod,const RodWetTerms& wet,double h,double speed){
    const auto H=endSpace(rod,h,speed);
    auto trial=[&](Vec3 lambda){
        auto state=rod;
        auto loads=wet;
        H.apply(loads,lambda);
        state.stepMovingWet(h,speed,loads);
        return state;
    };
    Vec3 lambda{};
    for(int it=0;it<6;++it){
        auto state=trial(lambda);
        const auto g=H.gap(state);
        if(g.norm()<1e-13){
            rod=std::move(state);
            return lambda;
        }
        const double delta=.01; // N, numerical Jacobian of final gap w.r.t. multiplier
        auto column=[&](Vec3 d){return (H.gap(trial(lambda+d))-g)*(1./delta);};
        const Vec3 x=column({delta,0,0}),y=column({0,delta,0}),z=column({0,0,delta});
        const double det=dot(x,cross(y,z));
        require(std::abs(det)>1e-10*x.norm()*y.norm()*z.norm(),"singular child constraint");
        lambda-=Vec3{dot(g,cross(y,z)),dot(g,cross(z,x)),dot(g,cross(x,y))}*(1./det);
    }
    throw std::runtime_error("C: failed to suppress the added motion");
}

// Integrate 1-3u^2+2u^3 only over the active part of the step. Keep the
// original clock for all branches even when the cutoff falls inside a step.
inline double averageWeight(double start,double end,double duration){
    if(duration<=0. || start>=duration)return 0.;
    auto integral=[&](double t){
        const double u=std::clamp(t/duration,0.,1.);
        return duration*(u-u*u*u*(1.-.5*u));
    };
    return (integral(end)-integral(start))/(end-start);
}

inline std::ofstream workLog(const fs::path& path){
    auto work=csv(path/"work.csv","branch,start_ms,end_ms,mean_weight,lambda_x_N,lambda_y_N,lambda_z_N,control_work_J,relative_work_J");
    work<<std::setprecision(17);
    return work;
}

inline std::ofstream modeLog(const fs::path& path){
    auto log=csv(path/"modes.csv","release,time_s,near_m,far_m,cable_kg,water_kg,stiffness_Npm,period_ms,fade_ms,steps_per_period");
    log<<std::setprecision(17);
    return log;
}

inline double autoDuration(const QuadraticRod& rod,const RodWetTerms& wet,double density,double dt,
                           int release,double time,std::ostream& log){
    const auto& k=rod.cuts();
    const auto mode=estimateMode(rod,wet,density,ParentSpace(k).row,dt);
    log<<release<<','<<time<<','<<k[1]-k[0]<<','<<k[2]-k[1]<<','<<mode.materialMass<<','
       <<mode.waterMass<<','<<mode.stiffness<<','<<mode.period*1000<<','<<mode.fade*1000<<','
       <<mode.period/dt<<'\n';
    return mode.fade;
}

inline double fadingStep(QuadraticRod& r,RodWetTerms& wet,double h,double speed,
                         double start,double end,double stop,Vec3 lambda0,
                         std::ostream& work,const std::string& branch){
    const auto H=endSpace(r,h,speed);
    const double w=averageWeight(start,end,stop);
    const Vec3 lambda=lambda0*w;
    const auto old=H.gap(r),relativeOld=ParentSpace(r.cuts()).gap(r);
    if(w>0.)H.apply(wet,lambda);
    r.stepMovingWet(h,speed,wet);
    const auto now=H.gap(r);
    // Actual generalized load times control displacement, and separately
    // the change of the moving constraint coordinate.
    work<<branch<<','<<1000*start<<','<<1000*end<<','<<w<<','
        <<lambda.x<<','<<lambda.y<<','<<lambda.z<<','<<dot(lambda,now-old)
        <<','<<dot(lambda,now-relativeOld)<<'\n';
    return now.norm();
}

// Independent geometric check: fit a single quadratic through the original
// span endpoints and midpoint, then inspect the child curve at other sites.
inline double departure(const QuadraticRod& r,double end){
    const double start=r.cuts().front();
    const Vec3 a=r.sample(start).position,m=r.sample(.5*(start+end)).position,b=r.sample(end).position;
    double worst=0.;
    for(int i=1;i<24;++i){
        const double u=i/24.;
        const auto p=a*((1.-u)*(1.-2.*u))+m*(4.*u*(1.-u))+b*(u*(2.*u-1.));
        worst=std::max(worst,(r.sample(start+u*(end-start)).position-p).norm());
    }
    return worst;
}

inline void compare(const SolverCase& c,const EnvironmentField& env,int tip,DynamicsSolver& clock,
                    const QuadraticRod& parent,double cut,const fs::path& path,Probe probe){
    const bool first=probe==Probe::FirstAuto;
    const bool joint=probe==Probe::ThirdJoint;
    const bool balance=probe==Probe::ThirdBalance || joint;
    const bool fade=probe==Probe::Fade || first || probe==Probe::ThirdBalance;
    const bool abc=probe==Probe::ABC;
    const double duration=abc?.025:.100;
    const double t0=clock.state().time,left=parent.cuts()[0],right=parent.cuts()[1];
    if(!first)require(std::abs(cut-left-.25)<1e-9 && std::abs(right-left-.75)<1e-9,"wrong material window");
    auto saved=csv(path/"start.csv","time_s,speed_mps,control,knot_m,x,y,z,vx,vy,vz");
    saved<<std::setprecision(17);
    for(size_t j=0;j<parent.controlPositions().size();++j){
        const auto p=parent.controlPositions()[j],v=parent.controlVelocities()[j];
        saved<<t0<<','<<parent.inletSpeed()<<','<<j<<',';
        if(j<parent.cuts().size())saved<<parent.cuts()[j];
        saved<<','<<p.x<<','<<p.y<<','<<p.z<<','<<v.x<<','<<v.y<<','<<v.z<<'\n';
    }
    auto a=parent,b=parent;
    b.split(cut);
    auto locked=b;
    double posErr=0.,velErr=0.;
    for(int j=0;j<=512;++j){
        const double s=left+(parent.cuts().back()-left)*j/512.;
        const auto p=a.sample(s),q=b.sample(s);
        posErr=std::max(posErr,(p.position-q.position).norm());
        velErr=std::max(velErr,(p.material_velocity-q.material_velocity).norm());
    }
    require(posErr<1e-11 && velErr<1e-10,"split failed to preserve initial material fields");
    auto log=csv(path/(abc?"abc.csv":(joint?"joint.csv":"fade.csv")),"branch,phase,time_s,ms,spans,length_m,inlet_N,inlet_strain,band_N,local_axial_J,total_axial_J,total_bending_J,cut_axial_acc_mps2,cut_acc_mps2,departure_m,constraint_gap_m");
    log<<std::setprecision(17);
    auto record=[&](const QuadraticRod& r,const std::string& branch,double t,const Vec3& previous,double h,double gap){
        const auto& k=r.cuts();
        const auto inlet=r.sample(k.front());
        const auto total=r.integrate(k.front(),k.back());
        const double offset=departure(r,right);
        if(branch=="P" || branch=="A" || branch=="C")require(offset<1e-11,"left original quadratic motion space");
        require(inlet.axial_force>0.,"inlet strain conversion assumes positive tension");
        log<<branch<<','<<(branch=="P"?"before":(h==0.?"after":"step"))<<','<<t<<','<<1000*(t-t0)
           <<','<<k.size()-1<<','<<k.back()-k.front()<<','<<inlet.tension<<','<<inlet.axial_force/c.line.EA
           <<','<<r.integrate(left,cut).tension/(cut-left)<<','<<r.integrate(left,right).axial
           <<','<<total.axial<<','<<total.bending<<',';
        if(h>0.){
            const auto acc=(r.sample(cut).material_velocity-previous)*(1./h);
            const auto tangent=normalized(r.sample(cut+1e-6).position-r.sample(cut-1e-6).position);
            log<<dot(acc,tangent)<<','<<acc.norm();
        }else log<<',';
        log<<','<<offset<<','<<gap<<'\n';
    };
    record(parent,"P",t0,{},0.,0.);
    if(abc)record(a,"A",t0,{},0.,0.);
    const char* normal=balance?"normal":"B";
    record(b,normal,t0,{},0.,0.);
    struct Ramp { const char* name; double stop; QuadraticRod rod; };
    std::vector<Ramp> ramps;
    std::ofstream work,budget;
    auto jointRod=b;
    if(joint){
        budget=csv(path/"budget.csv","ms,comparison,max_dx_m,delta_arc_m,delta_momentum_kgms,delta_water_momentum_kgms,delta_axial_J,delta_bending_J,delta_kinetic_J,delta_water_J");
        budget<<std::setprecision(17);
    }
    Vec3 lambda0{};
    if(fade){
        if(balance)ramps={{"auto",0.,b}};
        else if(first)ramps={{"Auto",0.,b},{"D16",.016,b}};
        else ramps={{"D4",.004,b},{"D8",.008,b},{"D16",.016,b}};
        for(const auto& r:ramps)record(r.rod,r.name,t0,{},0.,ParentSpace(r.rod.cuts()).gap(r.rod).norm());
        work=workLog(path);
    }else if(abc)record(locked,"C",t0,{},0.,ParentSpace(locked.cuts()).gap(locked).norm());
    int steps=0;
    while(clock.state().time<t0+duration-1e-10){
        const double start=clock.state().time;
        step(clock);
        const double t=clock.state().time,h=t-start,speed=payoutInstantaneousSpeed(c,t);
        require(std::abs(speed-parent.inletSpeed())<1e-10 && h>0. && t<t0+duration+1e-9,"unexpected release window");
        if(balance && steps==0){
            a=balanceInlet(parent,b,c,env,tip,t0,h,speed,path,joint?&jointRod:nullptr);
            record(a,"balanced",t0,{},0.,ParentSpace(a.cuts()).gap(a).norm());
            if(joint){
                record(jointRod,"joint",t0,{},0.,ParentSpace(jointRod.cuts()).gap(jointRod).norm());
                compareBalanceStates(budget,0.,"single-parent",parent,a,c,env,t0,tip);
                compareBalanceStates(budget,0.,"joint-parent",parent,jointRod,c,env,t0,tip);
                compareBalanceStates(budget,0.,"joint-single",a,jointRod,c,env,t0,tip);
            }
        }
        if(fade && steps==0){
            // One fully constrained C trial, starting from the unadvanced
            // split state. Never use its trajectory to drive the D branches.
            const auto wet=ForceAssembler::assembleWetRod(locked,c,env,start,(speed-locked.inletSpeed())/h,tip);
            if(first || balance){
                auto modes=modeLog(path);
                ramps.front().stop=autoDuration(locked,wet,c.line.mass_per_length,h,first?1:3,t0,modes);
                require(ramps.front().stop<duration,"observation window shorter than fade");
            }
            lambda0=constrainedStep(locked,wet,h,speed);
        }
        auto advance=[&](QuadraticRod& r,const std::string& branch,double stop=0.){
            const Vec3 previous=r.sample(cut).material_velocity;
            auto wet=ForceAssembler::assembleWetRod(r,c,env,start,(speed-r.inletSpeed())/h,tip);
            double gap=0.;
            if(branch=="C"){
                constrainedStep(r,wet,h,speed);
                gap=ParentSpace(r.cuts()).gap(r).norm();
            }else if(stop>0.){
                gap=fadingStep(r,wet,h,speed,start-t0,t-t0,stop,lambda0,work,branch);
            }else r.stepMovingWet(h,speed,wet);
            if(joint)gap=ParentSpace(r.cuts()).gap(r).norm();
            require(std::abs(r.cuts().front()-left+parent.inletSpeed()*(t-t0))<1e-10,"payout mismatch");
            record(r,branch,t,previous,h,gap);
        };
        if(abc)advance(a,"A");
        if(balance)advance(a,"balanced");
        advance(b,normal);
        if(fade)for(auto& r:ramps)advance(r.rod,r.name,r.stop);
        else if(abc)advance(locked,"C");
        if(joint){
            advance(jointRod,"joint");
            compareBalanceStates(budget,1000*(t-t0),"joint-single",a,jointRod,c,env,t,tip);
        }
        ++steps;
    }
    require(std::abs(clock.state().time-t0-duration)<1e-9,"incomplete window");
    std::cout<<std::setprecision(12)<<"t0="<<t0<<" steps="<<steps<<" initial dx="<<posErr
             <<" dv="<<velErr<<" final time="<<clock.state().time<<'\n';
}
} // namespace release_abc
