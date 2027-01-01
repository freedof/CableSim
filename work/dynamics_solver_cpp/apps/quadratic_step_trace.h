#pragma once

#include "dynamics_solver/time/quadratic_retry.h"
#include <algorithm>
#include <array>
#include <filesystem>
#include <fstream>
#include <iomanip>
#include <limits>

namespace dynamics_solver {
// An output-only recorder. Checkpoints store the actual spline coefficients,
// not sampled positions that would need another interpolation to restart.
class QuadraticStepTrace {
public:
    explicit QuadraticStepTrace(const std::filesystem::path& dir) {
        auto open=[&](std::ofstream& f,const char* name){
            f.exceptions(std::ios::badbit|std::ios::failbit); f.open(dir/name);
            f<<std::setprecision(std::numeric_limits<double>::max_digits10);
        };
        open(knots_,"trace_knots.csv"); open(controls_,"trace_controls.csv"); open(rows_,"trace_iterations.csv");
        knots_<<"attempt,index,material_m\n";
        controls_<<"attempt,index,x,y,z,control_vx,control_vy,control_vz\n";
        rows_<<"attempt,start_s,dt_s,depth,iter,raw_error_ms2,worst_control,lag1_m,lag2_m,min_stretch,location_from_inlet_m,min_tangent_chord_projection,inlet_Fx_N,inlet_Fy_N,inlet_Fz_N\n";
    }
    RodIterationObserver begin(const QuadraticRod& rod,double t,double dt,int depth,double speed) {
        const auto id=++attempt_;
        const auto& c=rod.cuts();const auto& x=rod.controlPositions();const auto& v=rod.controlVelocities();
        for(size_t i=0;i<c.size();++i)knots_<<id<<','<<i<<','<<c[i]<<'\n';
        for(size_t i=0;i<x.size();++i)controls_<<id<<','<<i<<','<<x[i].x<<','<<x[i].y<<','<<x[i].z
            <<','<<v[i].x<<','<<v[i].y<<','<<v[i].z<<'\n';
        const double inlet=c.front()-dt*speed,h=c[1]-inlet,den=c[std::min(size_t(2),c.size()-1)]-inlet;
        std::array<Vec3,3> base;
        for(size_t i=0;i<base.size();++i)base[i]=x[i]+v[i]*dt;
        return [this,id,t,dt,depth,h,den,base,prev=std::vector<Vec3>{},older=std::vector<Vec3>{}]
            (int iter,double error,Vec3 f,const auto& dq,const auto& next) mutable {
            double worst=-1.,lag1=0.,lag2=0.;size_t control=0;
            for(size_t i=0;i<dq.size();++i){
                const double e=(next[i]-dq[i]).norm2();if(e>worst){worst=e;control=i;}
                if(!prev.empty())lag1=std::max(lag1,(dq[i]-prev[i]).norm());
                if(!older.empty())lag2=std::max(lag2,(dq[i]-older[i]).norm());
            }
            // On the clamped first quadratic span the material tangent is affine.
            const auto p0=base[0]+dq[0],p1=base[1]+dq[1],p2=base[2]+dq[2];
            const auto left=(p1-p0)*(2./h),right=(p2-p1)*(2./den),d=right-left;
            const double z=d.norm2()>0.?std::clamp(-dot(left,d)/d.norm2(),0.,1.):0.;
            const auto chord=(left+right)*.5;
            rows_<<id<<','<<t<<','<<dt<<','<<depth<<','<<iter<<','<<error<<','<<control<<',';
            if(!prev.empty())rows_<<lag1;rows_<<',';if(!older.empty())rows_<<lag2;
            rows_<<','<<(left+d*z).norm()<<','<<h*z<<',';
            if(chord.norm()>0.)rows_<<std::min(dot(left,chord),dot(right,chord))/chord.norm();
            rows_<<','<<f.x<<','<<f.y<<','<<f.z<<'\n';
            older=std::move(prev);prev=dq;
        };
    }
private:
    size_t attempt_=0;
    std::ofstream knots_,controls_,rows_;
};
}
