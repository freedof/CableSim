#include "dynamics_solver/time/quadratic_axial_step.h"

#include <stdexcept>
#include "dynamics_solver/time/block_tridiagonal_solver.h"

namespace dynamics_solver {

QuadraticAxialSegment stepQuadraticAxial(const QuadraticAxialSegment& s,double dt,
                                         Vec3 loads,bool fixed_left,bool fixed_right) {
    return stepQuadraticAxialChain({s},dt,{loads.x,loads.y},{loads.z},fixed_left,fixed_right).front();
}

std::vector<QuadraticAxialSegment> stepQuadraticAxialChain(
    const std::vector<QuadraticAxialSegment>& segments,double dt,const std::vector<double>& loads,
    const std::vector<double>& internal,bool fixed_left,bool fixed_right) {
    const auto n=segments.size();
    if (!(dt>0 && std::isfinite(dt)) || n==0 || loads.size()!=n+1 || internal.size()!=n ||
        (fixed_left && segments.front().velocity().x!=0.) || (fixed_right && segments.back().velocity().y!=0.))
        throw std::invalid_argument("invalid axial chain, loads or fixed endpoint");
    std::vector<double> diag(n+1),off(n),rhs=loads;
    for (auto& f:rhs) {
        if (!std::isfinite(f)) throw std::invalid_argument("invalid axial node load");
        f*=dt;
    }
    std::vector<Vec3> recovery(n);
    for (size_t i=0;i<n;++i) {
        const auto& s=segments[i];
        const auto u=s.displacement(),v=s.velocity();
        if (i && (segments[i-1].displacement().y!=u.x || segments[i-1].velocity().y!=v.x))
            throw std::invalid_argument("discontinuous axial chain");
        if (!std::isfinite(internal[i])) throw std::invalid_argument("invalid axial mode load");
        const auto k=s.stiffness(),a=s.mass()+k*(.25*dt*dt);
        const Vec3 b=(Vec3{0,0,internal[i]}-k*(u+v*(.5*dt)))*dt;
        // Eliminate only the local mode from the midpoint equations, not from the dynamics.
        recovery[i]={a.v[2][0]/a.v[2][2],a.v[2][1]/a.v[2][2],b.z/a.v[2][2]};
        const auto g=recovery[i];
        diag[i]+=a.v[0][0]-a.v[0][2]*g.x;
        diag[i+1]+=a.v[1][1]-a.v[1][2]*g.y;
        off[i]=a.v[0][1]-a.v[0][2]*g.y;
        rhs[i]+=b.x-a.v[0][2]*g.z;
        rhs[i+1]+=b.y-a.v[1][2]*g.z;
    }
    if (fixed_left) { diag[0]=1.;rhs[0]=0.;off[0]=0.; }
    if (fixed_right) { diag[n]=1.;rhs[n]=0.;off[n-1]=0.; }
    // Symmetric positive definite tridiagonal endpoint system.
    for (size_t i=0;i<n;++i) {
        const double w=off[i]/diag[i];
        diag[i+1]-=w*off[i];rhs[i+1]-=w*rhs[i];
    }
    rhs[n]/=diag[n];
    for (size_t i=n;i-->0;) rhs[i]=(rhs[i]-off[i]*rhs[i+1])/diag[i];
    std::vector<QuadraticAxialSegment> next;
    next.reserve(n);
    for (size_t i=0;i<n;++i) {
        const auto& s=segments[i];const auto g=recovery[i];
        const Vec3 dv{rhs[i],rhs[i+1],g.z-g.x*rhs[i]-g.y*rhs[i+1]};
        next.push_back(s.withState(s.displacement()+(s.velocity()+.5*dv)*dt,s.velocity()+dv));
    }
    return next;
}

}  // namespace dynamics_solver
