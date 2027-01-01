#include "dynamics_solver/model/axial_force_curve.h"
#include "dynamics_solver/model/quadratic_rod.h"
#include <algorithm>
#include <cmath>
#include <iostream>
#include <stdexcept>
#include <string>

using namespace dynamics_solver;
namespace {
const std::vector<ForceStrainPoint> points={{0.,0.},{.01,100.},{.02,250.},{.03,500.},{.05,1200.}};
const auto curve=std::make_shared<const AxialForceCurve>(points);

void near(double actual,double expected,double tolerance,const char* name) {
    if(!std::isfinite(actual) || std::abs(actual-expected)>tolerance)
        throw std::runtime_error(std::string(name)+": "+std::to_string(actual)+" vs "+std::to_string(expected));
}
template<class F> void reject(F f,const char* reason) {
    try {f();}
    catch(const std::exception& e) {
        if(std::string(e.what()).find(reason)!=std::string::npos)return;
        throw;
    }
    throw std::runtime_error(std::string("expected rejection: ")+reason);
}
QuadraticRod makeRod(std::vector<double> cuts={0.,1.},double ei=0.,double speed=0.,
                     RodAxialStrain strain=RodAxialStrain::Pointwise, double tol=1e-7) {
    return QuadraticRod(cuts,0.,ei,1.,speed,100,false,RodBendingQuadrature::LocalGauss5,.5,
                        RodBendingCoordinates::NeighborDifferences,tol,RodAxialLaw::TensionOnly,0.,strain,curve);
}
// A one-span quadratic Bezier curve has the prescribed end derivatives.
void shape(QuadraticRod& rod,Vec3 a,Vec3 b) {
    rod.restoreControls({{},a*.5,(a+b)*.5},std::vector<Vec3>(3));
}
void analytical() {
    auto rod=makeRod({0.,2.,5.,10.});
    std::vector<Vec3> p;
    for(double s:rod.sites())p.push_back({1.025*s,0.,0.});
    rod.initialize(p,std::vector<Vec3>(p.size()));
    const auto f=rod.internalForces();
    for(size_t i=0;i<f.size();++i)
        near(f[i].x,i==0?375.:i+1==f.size()?-375.:0.,2e-10,"uniform force");
    near(rod.integrate(0.,10.).axial,38.125,1e-10,"uniform energy");
    for(double s : {0.,2.,4.,10.})near(rod.sample(s).tension,375.,1e-10,"uniform tension");

    auto r=makeRod();
    shape(r,{.99,0.,0.},{1.04,0.,0.});
    near(r.sample(0.).tension,0.,0.,"slack inlet");
    near(r.sample(1.).tension,850.,1e-10,"stretched end");
    near(r.meanSpanTension(0),255.,1e-10,"multiple knots");
    shape(r,{.901,0.,0.},{1.001,0.,0.});
    near(r.meanSpanTension(0),.05,1e-12,"narrow tensile tail");
    near(r.integrate(0.,1.).axial,.005*.01/3.,1e-14,"tail energy");
    shape(r,{1.05,0.,0.},{1.05,0.,0.});
    near(r.sample(1.).tension,1200.,1e-10,"table endpoint");
    std::cout<<"uniform 375 N, 38.125 J; multi-knot mean 255 N; tensile tail 0.05 N\n";
}

// Independent reference: midpoint sum of trapezoids, not the solver curve evaluator.
void curved(Vec3 a,Vec3 b) {
    auto rod=makeRod({0.,1.},.1);
    shape(rod,a,b);
    constexpr int count=200000;
    double denseForce=0.,denseEnergy=0.;
    for(int j=0;j<count;++j) {
        const double e=(a+(b-a)*((j+.5)/count)).norm()-1.;
        double force=0.,energy=0.;
        for(size_t n=1;n<points.size() && e>points[n-1].strain;++n){
            const auto l=points[n-1],r=points[n];
            const double de=std::min(r.strain,e)-l.strain;
            force=l.force+(r.force-l.force)*de/(r.strain-l.strain);
            energy+=.5*(l.force+force)*de;
        }
        denseForce+=force/count;denseEnergy+=energy/count;
    }
    const auto integral=rod.integrate(0.,1.);
    const auto left=rod.integrate(0.,.37),right=rod.integrate(.37,1.);
    near(rod.meanSpanTension(0),denseForce,2e-7,"dense mean");
    near(integral.axial,denseEnergy,1e-8,"dense energy");
    near(left.tension+right.tension,integral.tension,1e-9,"partial tension");
    near(left.axial+right.axial,integral.axial,1e-10,"partial energy");
    const auto f=rod.internalForces(),x=rod.controlPositions();
    double worst=0.;
    for(size_t j=0;j<f.size();++j)for(Vec3 axis : {Vec3{1.,0.,0.},Vec3{0.,1.,0.},Vec3{0.,0.,1.}}){
        auto energy=[&](double h){
            auto p=x;p[j]+=axis*h;
            rod.restoreControls(p,std::vector<Vec3>(p.size()));
            const auto v=rod.integrate(0.,1.);
            return v.axial+v.bending;
        };
        const double h=1e-7;
        const double error=dot(f[j],axis)+(energy(h)-energy(-h))/(2.*h);
        near(error,0.,2e-6,"force vs negative energy gradient");
        worst=std::max(worst,std::abs(error));
    }
    std::cout<<"mean_N="<<integral.tension<<" energy_J="<<integral.axial
             <<" dense_diff_N="<<std::abs(denseForce-integral.tension)
             <<" dense_diff_J="<<std::abs(denseEnergy-integral.axial)
             <<" gradient_diff_N="<<worst<<'\n';
}
void guards() {
    auto rod=makeRod();
    shape(rod,{1.,0.,0.},{1.,0.,0.});
    reject([&]{shape(rod,{1.051,0.,0.},{1.,0.,0.});},"material_s=0");
    reject([&]{shape(rod,{1.,0.,0.},{1.051,0.,0.});},"material_s=1");
    reject([&]{shape(rod,{1.,0.,0.},{-1.,0.,0.});},"degenerate");
    near(rod.sample(1.).position.x,1.,0.,"failed restore changed state");
    reject([&]{rod.split(.25);},"insertion");
    reject([&]{rod.removeFirstKnot();},"removal");
    reject([&]{rod.stepMovingWet(.01,.1,{});},"moving length");
    reject([]{makeRod({0.,1.},0.,.1);},"fixed length");
    reject([]{makeRod({0.,1.},0.,0.,RodAxialStrain::LinearProjection);},"pointwise");
    // A tip velocity pushes the predictor past 5%, but an exactly balancing
    // impulse -M*v and the static tip force leave the accepted geometry intact.
    const double dt=1e-4,stretch=1.0499;
    rod.restoreControls({{},{.5*stretch,0.,0.},{stretch,0.,0.}},{{},{},{1.,0.,0.}});
    const auto f=rod.internalForces();
    RodIterationStats stats;
    rod.step(dt,{{},{-f[1].x-.1/dt,0.,0.},{-f[2].x-.2/dt,0.,0.}},&stats);
    if(stats.iterations<2)throw std::runtime_error("invalid predictor not retried");
    near(rod.sample(1.).position.x,stretch,1e-13,"recovered position");
    near(rod.sample(1.).material_velocity.norm(),0.,1e-10,"recovered velocity");
    // Even a loose iteration criterion must not commit an out-of-range update.
    auto loose=makeRod({0.,1.},0.,0.,RodAxialStrain::Pointwise,1e8);
    shape(loose,{1.,0.,0.},{1.,0.,0.});
    reject([&]{loose.step(.01,{{},{},{100.,0.,0.}});},"exceeds maximum");
    near(loose.sample(1.).position.x,1.,0.,"failed step changed state");
    near(loose.sample(1.).material_velocity.norm(),0.,0.,"failed step changed velocity");
}
}
int main() {
    try {
        analytical();
        curved({1.012,-.04,.01},{1.012,.04,.01});
        curved({.99,-.32,0.},{.99,.32,0.});
        guards();
    }catch(const std::exception& e){std::cerr<<e.what()<<'\n';return 1;}
}
