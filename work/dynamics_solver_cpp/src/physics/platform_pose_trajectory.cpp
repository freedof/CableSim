#include "dynamics_solver/physics/prescribed_tow_point_boundary.h"

#include <algorithm>
#include <cmath>
#include <limits>
#include <stdexcept>

namespace dynamics_solver {
namespace {
using Samples = std::vector<PlatformPoseSample>;
using Field = Vec3 PlatformPoseSample::*;

bool finite(Vec3 v) { return std::isfinite(v.x) && std::isfinite(v.y) && std::isfinite(v.z); }

// Natural cubic spline: solve once for second derivatives at the knots.
std::vector<Vec3> secondDerivatives(const Samples& s, Field field) {
    const size_t n=s.size();
    std::vector<Vec3> m(n);
    std::vector<double> upper(n);
    for (size_t i=1; i+1<n; ++i) {
        const double l=s[i].time-s[i-1].time, r=s[i+1].time-s[i].time;
        const Vec3 slopeL=(s[i].*field-s[i-1].*field)*(1./l);
        const Vec3 slopeR=(s[i+1].*field-s[i].*field)*(1./r);
        const double diag=2.*(l+r)-l*upper[i-1];
        upper[i]=r/diag;
        m[i]=((slopeR-slopeL)*6.-m[i-1]*l)*(1./diag);
    }
    for (size_t i=n-1; i>1; --i) m[i-1]-=m[i]*upper[i-1];
    return m;
}

TowPointKinematics interpolate(const Samples& s, Field field, const std::vector<Vec3>& m,
                               size_t i, double t) {
    const double h=s[i+1].time-s[i].time, b=(t-s[i].time)/h, a=1.-b;
    const Vec3 x=s[i].*field, y=s[i+1].*field;
    return {x*a+y*b+(m[i]*(a*a*a-a)+m[i+1]*(b*b*b-b))*(h*h/6.),
            (y-x)*(1./h)+(m[i]*(1.-3.*a*a)+m[i+1]*(3.*b*b-1.))*(h/6.),
            m[i]*a+m[i+1]*b};
}

// Compose one rotating axis with an already moving offset. Differentiating
// R*q twice includes both the centripetal and the mixed-axis velocity terms.
TowPointKinematics rotate(TowPointKinematics q, Vec3 axis, double angle, double rate, double acc) {
    const double c=std::cos(angle), s=std::sin(angle);
    auto R=[&](Vec3 v){return v*c+cross(axis,v)*s+axis*(dot(axis,v)*(1.-c));};
    const Vec3 p=R(q.position), v=R(q.velocity), w=axis*rate;
    return {p,v+cross(w,p),R(q.acceleration)+cross(w,v)*2.+cross(axis*acc,p)+cross(w,cross(w,p))};
}

class PlatformTrajectory final : public TowPointTrajectory {
    Samples samples_;
    Vec3 offset_;
    std::vector<Vec3> positionSecond_, angleSecond_;
public:
    explicit PlatformTrajectory(const SolverCase& cfg)
        : samples_(cfg.platform_pose_samples), offset_(cfg.fairlead_offset_body) {
        if (cfg.boundary!=BoundaryConditionKind::PrescribedMotion || samples_.size()<2 ||
            samples_.front().time!=0. || samples_.back().time<cfg.t_end || !finite(offset_))
            throw std::invalid_argument("platform-pose requires prescribed motion and at least two samples covering [0,t_end]");
        for (size_t i=0; i<samples_.size(); ++i) {
            const auto& s=samples_[i];
            if (!std::isfinite(s.time) || !finite(s.position) || !finite(s.rpy_rad) ||
                (i && s.time<=samples_[i-1].time))
                throw std::invalid_argument("platform-pose samples must be finite with strictly increasing time");
            if (i) {
                const Vec3 d=s.rpy_rad-samples_[i-1].rpy_rad;
                if (std::max({std::abs(d.x),std::abs(d.y),std::abs(d.z)})>=std::acos(-1.))
                    throw std::invalid_argument("platform-pose: unwrap angles and sample each rotation below pi radians");
            }
        }
        positionSecond_=secondDerivatives(samples_,&PlatformPoseSample::position);
        angleSecond_=secondDerivatives(samples_,&PlatformPoseSample::rpy_rad);
    }
    TowPointKinematics evaluate(double t) const override {
        const double end=samples_.back().time;
        const double eps=32.*std::numeric_limits<double>::epsilon()*std::max(1.,end);
        if (!std::isfinite(t) || t < -eps || t > end+eps)
            throw std::out_of_range("platform-pose time outside supplied trajectory");
        t=std::clamp(t,0.,end);
        auto next=std::upper_bound(samples_.begin()+1,samples_.end()-1,t,
                                   [](double x,const PlatformPoseSample& s){return x<s.time;});
        const size_t i=static_cast<size_t>(next-samples_.begin()-1);
        const auto origin=interpolate(samples_,&PlatformPoseSample::position,positionSecond_,i,t);
        const auto angles=interpolate(samples_,&PlatformPoseSample::rpy_rad,angleSecond_,i,t);
        const auto a=angles.position, v=angles.velocity, b=angles.acceleration;
        auto q=rotate({offset_,{},{}},{1,0,0},a.x,v.x,b.x);
        q=rotate(q,{0,1,0},a.y,v.y,b.y);
        q=rotate(q,{0,0,1},a.z,v.z,b.z);
        return {origin.position+q.position,origin.velocity+q.velocity,origin.acceleration+q.acceleration};
    }
};
} // namespace

std::unique_ptr<TowPointTrajectory> makePlatformPoseTrajectory(const SolverCase& cfg) {
    return std::make_unique<PlatformTrajectory>(cfg);
}

TowPointKinematics initialCableAnchor(const SolverCase& cfg) {
    if (cfg.tow_point_motion==TowPointMotionKind::PlatformPose)
        return makePlatformPoseTrajectory(cfg)->evaluate(0.);
    return {cfg.tow_point_position,{},{}};
}
} // namespace dynamics_solver
