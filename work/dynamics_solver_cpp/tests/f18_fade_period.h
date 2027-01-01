#pragma once

#include "dynamics_solver/model/quadratic_rod.h"
#include "dynamics_solver/time/block_tridiagonal_solver.h"
#include <algorithm>
#include <array>
#include <cmath>
#include <stdexcept>

namespace release_abc {
using namespace dynamics_solver;

struct LocalMode {
    double materialMass,waterMass,stiffness,period,fade;
};

// Scalar axial amplitudes of the first three free spline controls. The
// fixed fairlead and more distant controls have zero virtual displacement.
inline LocalMode estimateMode(const QuadraticRod& rod,const RodWetTerms& wet,double density,
                              const std::array<double,4>& constraint,double dt){
    const auto& x=rod.controlPositions();
    const auto& k=rod.cuts();
    if(k.size()<4 || x.size()!=wet.added_mass.size())
        throw std::invalid_argument("auto fade requires a split inlet and its neighbor");
    const Vec3 tangent=normalized(x[2]-x[1]); // spline tangent at the inserted knot
    if(tangent.norm2()<.99)throw std::runtime_error("degenerate split tangent");
    Mat3 cable{},water{};
    for(const auto& q:rod.wetLoadPoints(0.)){
        if(q.span>3)break;
        for(size_t a=0;a<3;++a)for(size_t b=0;b<3;++b){
            const size_t i=q.span+a,j=q.span+b;
            if(i>=1 && i<=3 && j>=1 && j<=3)
                cable.v[i-1][j-1]+=density*q.weight*q.basis[a]*q.basis[b];
        }
    }
    for(size_t i=1;i<=3;++i)for(size_t j=1;j<=i;++j)
        water.v[i-1][j-1]=water.v[j-1][i-1]=dot(tangent,wet.added_mass[i][i-j]*tangent);

    // An impulse in the added coordinate Hq gives a displacement direction
    // proportional to M^-1 H^T. Normalize to unit Euclidean amplitude.
    const Mat3 mass=cable+water;
    const double scale=mass.v[0][0]+mass.v[1][1]+mass.v[2][2];
    if(!(scale>0.))throw std::runtime_error("invalid inlet inertia");
    const Vec3 g{constraint[1],constraint[2],constraint[3]};
    const Vec3 phi=normalized(inverse(mass*(1./scale))*g);
    const double mc=dot(phi,cable*phi),mw=dot(phi,water*phi);
    const std::array<Vec3,3> direction{tangent*phi.x,tangent*phi.y,tangent*phi.z};
    auto force=[&](double offset){
        auto probe=rod;
        auto positions=x;
        for(size_t i=0;i<3;++i)positions[i+1]+=direction[i]*offset;
        probe.restoreControls(positions,rod.controlVelocities());
        const auto f=probe.internalForces();
        double projected=0.;
        for(size_t i=0;i<3;++i)projected+=dot(direction[i],f[i+1]);
        return projected;
    };
    const double delta=1e-6*std::min(k[1]-k[0],k[2]-k[1]);
    const double f0=force(0.);
    const double plus=(f0-force(delta))/delta,minus=(force(-delta)-f0)/delta;
    const double stiffness=.5*(plus+minus);
    // A slack span or a change of constitutive branch can invalidate a
    // small-vibration estimate. Do not substitute a fixed number of ms.
    if(!(mc>0. && mw>=0. && stiffness>0. && std::abs(plus-minus)<.01*stiffness))
        throw std::runtime_error("auto fade requires a smooth positive tangent stiffness");
    const double period=2.*std::acos(-1.)*std::sqrt((mc+mw)/stiffness);
    if(!std::isfinite(period) || !(dt>0. && period>=8.*dt))
        throw std::runtime_error("unresolved local mode; reduce the time step");
    return {mc,mw,stiffness,period,2.*period};
}
} // namespace release_abc
