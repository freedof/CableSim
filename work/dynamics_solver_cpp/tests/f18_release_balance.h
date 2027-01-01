#pragma once

#include "combination_round2/probe.h"
#include "dynamics_solver/model/mass_properties.h"
#include "dynamics_solver/model/quadratic_rod.h"
#include "dynamics_solver/time/block_tridiagonal_solver.h"
#include <optional>

namespace release_abc {
using namespace round2;

// Compare the single Q1 correction to a coupled Q1-Q3 fit in the same
// insertion-tangent direction. Both use the same unsplit forecast.
inline QuadraticRod balanceInlet(const QuadraticRod& parent,const QuadraticRod& split,
                                const SolverCase& c,const EnvironmentField& env,int tip,
                                double time,double h,double speed,const fs::path& path,
                                QuadraticRod* joint=nullptr){
    const auto& k=split.cuts();
    const auto& x=split.controlPositions();
    const auto& v=split.controlVelocities();
    const Vec3 axis=normalized(x[2]-x[1]);
    const double length=k[2]-k.front(),density=c.line.mass_per_length;
    require(k.size()>=5 && axis.norm2()>.99 && h>0. && length>0.,"invalid axial balance geometry");
    auto loads=[&](const QuadraticRod& r){
        return ForceAssembler::assembleWetRod(r,c,env,time,(speed-r.inletSpeed())/h,tip);
    };
    // Forecast the unsplit motion once. Map BOTH endpoints of this step to
    // the child basis before differencing velocities (the inlet knot moves).
    auto predicted=parent;
    const auto oldWet=loads(parent);
    predicted.stepMovingWet(h,speed,oldWet);
    predicted.split(k[1]);
    std::vector<Vec3> acc(v.size());
    for(size_t j=0;j<v.size();++j)acc[j]=(predicted.controlVelocities()[j]-v[j])*(1./h);

    auto shifted=[&](double ds,double ds2=0.,double ds3=0.){
        auto r=split;
        auto p=x,u=v;
        p[1]+=axis*ds;
        p[2]+=axis*ds2;
        p[3]+=axis*ds3;
        // Integral of each quadratic basis = its support length / 3.
        // N1 and N2 start at the moving inlet, N3 starts at fixed k[1].
        u[1]-=axis*(ds*split.inletSpeed()/length);
        u[2]-=axis*(ds2*split.inletSpeed()/(k[3]-k[0]));
        r.restoreControls(p,u);
        return r;
    };
    auto residual=[&](const QuadraticRod& r){
        const auto wet=loads(r);
        auto f=r.internalForces();
        for(size_t i=0;i<f.size();++i){
            f[i]+=wet.forces[i]; // Includes water transport terms.
            for(size_t d=0;d<3 && d<=i;++d){
                const auto& block=wet.added_mass[i][d];
                f[i]-=block*acc[i-d];
                if(d)f[i-d]-=block*acc[i]; // symmetric directional inertia
            }
        }
        for(const auto& q:r.wetLoadPoints((speed-r.inletSpeed())/h)){
            Vec3 a=q.transport_acceleration;
            for(size_t j=0;j<3;++j)a+=acc[q.span+j]*q.basis[j];
            for(size_t j=0;j<3;++j)f[q.span+j]-=a*(density*q.weight*q.basis[j]);
        }
        return f;
    };
    auto axial=[&](double ds){return dot(axis,residual(shifted(ds))[1]);};
    const double delta=1e-6*std::min(k[1]-k[0],k[2]-k[1]);
    double offset=0.;
    for(int i=0;i<8;++i){
        const double f=axial(offset);
        if(std::abs(f)<1e-9)break;
        const double slope=(axial(offset+delta)-axial(offset-delta))/(2.*delta);
        require(slope<0. && std::isfinite(slope),"non-restoring axial response");
        offset-=f/slope;
        require(std::abs(offset)<.01*length,"axial balance left the small-shift regime");
    }
    require(std::abs(axial(offset))<1e-9,"unbalanced new axial coordinate");
    auto result=shifted(offset);
    Vec3 shifts{};
    if(joint){
        // Start at the unmodified split, not at the single-point solution.
        auto projected=[&](Vec3 d){
            const auto f=residual(shifted(d.x,d.y,d.z));
            return Vec3{dot(axis,f[1]),dot(axis,f[2]),dot(axis,f[3])};
        };
        for(int i=0;i<8;++i){
            const Vec3 f=projected(shifts);
            if(f.norm()<1e-9)break;
            Mat3 jac{};
            const Vec3 directions[3]={{delta,0,0},{0,delta,0},{0,0,delta}};
            for(int j=0;j<3;++j){
                const auto d=directions[j];
                const Vec3 col=(projected(shifts+d)-projected(shifts-d))*(.5/delta);
                jac.v[0][j]=col.x;jac.v[1][j]=col.y;jac.v[2][j]=col.z;
                require(jac.v[j][j]<0.,"non-restoring joint response");
            }
            shifts-=inverse(jac)*f;
            require(shifts.norm()<.01*length,"joint balance left the small-shift regime");
        }
        require(projected(shifts).norm()<1e-9,"unbalanced Q1-Q3 axial coordinates");
        *joint=shifted(shifts.x,shifts.y,shifts.z);
    }
    const auto original=parent.integrate(k.front(),k.back());
    auto out=csv(path/"initialization.csv","branch,control_shift_m,axial_residual_N,transverse_residual_N,q2_axial_residual_N,q3_axial_residual_N,max_dx_m,max_dv_mps,delta_momentum_kgms,delta_arc_m,delta_axial_J,delta_bending_J,delta_kinetic_J,delta_water_J");
    out<<std::setprecision(17);
    std::ofstream forces,shape;
    if(joint){
        forces=csv(path/"residuals.csv","branch,control,shift_m,axial_N,transverse_N");
        shape=csv(path/"shape_change.csv","branch,distance_m,dx_m,dy_m,dz_m,displacement_m");
        forces<<std::setprecision(17);
        shape<<std::setprecision(17);
    }
    auto audit=[&](const char* name,const QuadraticRod& r,double ds){
        double dx=0.,dv=0.;
        const int intervals=joint?4096:1024;
        for(int i=0;i<=intervals;++i){
            const double s=joint?std::min(k.back(),k.front()+(k.back()-k.front())*i/intervals)
                                :k.front()+length*i/intervals;
            const auto a=parent.sample(s),b=r.sample(s);
            const Vec3 dp=b.position-a.position;
            if(joint)shape<<name<<','<<s-k.front()<<','<<dp.x<<','<<dp.y<<','<<dp.z<<','<<dp.norm()<<'\n';
            dx=std::max(dx,dp.norm());
            dv=std::max(dv,(a.material_velocity-b.material_velocity).norm());
            if(joint && s>=k[4])require(dp.norm()<1e-11,"shape changed outside Q1-Q3 support");
        }
        const auto m=r.integrate(k.front(),k.back());
        const double dp=(m.momentum-original.momentum).norm();
        const auto f=residual(r);
        if(joint)for(size_t j=1;j<f.size();++j){
            const double along=dot(axis,f[j]);
            forces<<name<<','<<j<<','<<dot(axis,r.controlPositions()[j]-x[j])<<','
                  <<along<<','<<(f[j]-axis*along).norm()<<'\n';
        }
        const double fa=dot(axis,f[1]);
        out<<name<<','<<ds<<','<<fa<<','<<(f[1]-axis*fa).norm()<<','<<dot(axis,f[2])<<','
           <<dot(axis,f[3])<<','<<dx<<','<<dv<<','<<dp<<','<<m.length-original.length<<','
           <<m.axial-original.axial<<','<<m.bending-original.bending<<','<<m.kinetic-original.kinetic
           <<','<<loads(r).water_kinetic-oldWet.water_kinetic<<'\n';
        require(dp<1e-10,"initialization changed material momentum");
    };
    audit("normal",split,0.);
    audit("balanced",result,offset);
    if(joint)audit("joint",*joint,shifts.x);
    return result;
}

inline Vec3 waterMomentum(const QuadraticRod& rod,const SolverCase& c,
                          const EnvironmentField& env,double t){
    if(!c.line.added_mass_enabled)return {};
    const double displaced=c.rho_water*.25*std::acos(-1.)*c.line.diameter*c.line.diameter;
    Vec3 p{};
    for(const auto& q:rod.wetLoadPoints(0.)){
        const auto mass=directionalAddedMass(q.tangent,displaced*c.line.Ca_n,displaced*c.line.Ca_t);
        p+=(mass*(q.velocity-env.sample(q.position,t).current_velocity))*q.weight;
    }
    return p;
}

// Preserve signed components: summing norms hides cancellation between events.
inline void budgetFrame(std::ostream& out,const QuadraticRod& r,const SolverCase& c,
                        const EnvironmentField& env,double t,const char* phase,double waterJ,
                        std::optional<double> localEnd=std::nullopt){
    const auto& k=r.cuts();
    const auto m=r.integrate(k.front(),k.back());
    const Vec3 p=waterMomentum(r,c,env,t);
    double potential=0.;
    for(const auto& q:r.wetLoadPoints(0.))
        potential+=q.weight*c.line.wet_weight_per_length*q.position.z;
    out<<t<<','<<phase<<','<<m.length<<','<<m.momentum.x<<','<<m.momentum.y<<','<<m.momentum.z
       <<','<<p.x<<','<<p.y<<','<<p.z<<','<<m.axial<<','<<m.bending<<','<<m.kinetic<<','
       <<waterJ<<','<<potential<<',';
    if(localEnd)out<<r.integrate(k.front(),*localEnd).axial;
    out<<'\n';
}

// At t=0 these are jumps from the common parent. Later they compare the two
// freely evolving solutions; they are not conservation errors under loading.
inline void compareBalanceStates(std::ostream& out,double ms,const char* name,
                                 const QuadraticRod& from,const QuadraticRod& to,
                                 const SolverCase& c,const EnvironmentField& env,double t,int tip){
    const double a=from.cuts().front(),b=from.cuts().back();
    require(a==to.cuts().front() && b==to.cuts().back(),"different active material");
    const auto l=from.integrate(a,b),r=to.integrate(a,b);
    double worst=0.;
    const int intervals=ms==0.?4096:1024;
    for(int i=0;i<=intervals;++i){
        const double s=std::min(b,a+(b-a)*i/intervals);
        worst=std::max(worst,(from.sample(s).position-to.sample(s).position).norm());
    }
    const auto left=ForceAssembler::assembleWetRod(from,c,env,t,0.,tip);
    const auto right=ForceAssembler::assembleWetRod(to,c,env,t,0.,tip);
    out<<ms<<','<<name<<','<<worst<<','<<r.length-l.length<<','<<(r.momentum-l.momentum).norm()
       <<','<<(waterMomentum(to,c,env,t)-waterMomentum(from,c,env,t)).norm()<<','<<r.axial-l.axial<<','
       <<r.bending-l.bending<<','<<r.kinetic-l.kinetic<<','<<right.water_kinetic-left.water_kinetic<<'\n';
}
} // namespace release_abc
