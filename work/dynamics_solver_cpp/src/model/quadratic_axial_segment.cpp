#include "dynamics_solver/model/quadratic_axial_segment.h"

#include <algorithm>
#include <stdexcept>
#include "dynamics_solver/time/block_tridiagonal_solver.h"

namespace dynamics_solver {
namespace {
double mean(Vec3 q) { return (q.x+q.y)*.5 + (2./3.)*q.z; }
bool finite(Vec3 q) { return std::isfinite(q.x) && std::isfinite(q.y) && std::isfinite(q.z); }

std::pair<Vec3,Vec3> restrictField(Vec3 q,double f) {
    const double mid=q.x+(q.y-q.x)*f+4*f*(1-f)*q.z;
    return {{q.x,mid,q.z*f*f},{mid,q.y,q.z*(1-f)*(1-f)}};
}

// With fixed endpoints, matching the integral of displacement is equivalent
// (integration by parts) to the L2 projection of its material derivative.
Vec3 project(Vec3 a,Vec3 b,double f) {
    if (a.y!=b.x) throw std::invalid_argument("discontinuous axial interface field");
    const double offset=.75*((a.y-a.x)-f*(b.y-a.x));
    return {a.x,b.y,offset+f*a.z+(1-f)*b.z};
}
}

QuadraticAxialSegment::QuadraticAxialSegment(double L,double ea,double density,Vec3 u,Vec3 v)
    : length_(L), ea_(ea), density_(density), u_(u), v_(v) {
    if (!(std::isfinite(L) && L>0 && std::isfinite(ea) && ea>0 &&
          std::isfinite(density) && density>0 && finite(u) && finite(v)))
        throw std::invalid_argument("invalid quadratic axial material or coefficients");
    if (u.y-u.x < 4*std::abs(u.z))
        throw std::domain_error("quadratic axial field leaves tensile branch");
}

double QuadraticAxialSegment::tension(double xi) const {
    if (!(xi>=0 && xi<=1)) throw std::out_of_range("invalid axial material coordinate");
    return ea_/length_*((u_.y-u_.x)+4*(1-2*xi)*u_.z);
}

Mat3 QuadraticAxialSegment::mass() const {
    const Mat3 m{{{1./3,1./6,1./3},{1./6,1./3,1./3},{1./3,1./3,8./15}}};
    return m*(density_*length_);
}

Mat3 QuadraticAxialSegment::stiffness() const {
    const Mat3 k{{{1,-1,0},{-1,1,0},{0,0,16./3}}};
    return k*(ea_/length_);
}

double QuadraticAxialSegment::momentum() const { return density_*length_*mean(v_); }
double QuadraticAxialSegment::kineticEnergy() const { return .5*dot(v_,mass()*v_); }
double QuadraticAxialSegment::elasticEnergy() const {
    const double d=u_.y-u_.x;
    return .5*ea_/length_*(d*d+(16./3)*u_.z*u_.z);
}

std::pair<QuadraticAxialSegment,QuadraticAxialSegment> QuadraticAxialSegment::split(double left) const {
    if (!(left>0 && left<length_)) throw std::invalid_argument("split must be inside segment");
    const auto u=restrictField(u_,left/length_), v=restrictField(v_,left/length_);
    return {{left,ea_,density_,u.first,v.first},{length_-left,ea_,density_,u.second,v.second}};
}

QuadraticAxialSegment QuadraticAxialSegment::merge(const QuadraticAxialSegment& a,const QuadraticAxialSegment& b) {
    if (a.ea_!=b.ea_ || a.density_!=b.density_)
        throw std::invalid_argument("quadratic axial merge requires homogeneous material");
    const double L=a.length_+b.length_,f=a.length_/L;
    QuadraticAxialSegment out(L,a.ea_,a.density_,project(a.u_,b.u_,f),project(a.v_,b.v_,f));
    // Momentum is conserved; remove a common translation before comparing kinetic energies.
    const Vec3 translation{a.v_.x,a.v_.x,0};
    auto relativeEnergy=[&](const QuadraticAxialSegment& e) {
        const Vec3 v=e.v_-translation;
        return .5*dot(v,e.mass()*v);
    };
    const double before=relativeEnergy(a)+relativeEnergy(b),after=relativeEnergy(out);
    if (after-before>1e-12*std::max(before,after))
        throw std::domain_error("quadratic axial merge would add kinetic energy");
    return out;
}

}  // namespace dynamics_solver
