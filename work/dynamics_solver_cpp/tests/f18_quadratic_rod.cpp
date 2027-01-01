#include "dynamics_solver/model/quadratic_rod.h"
#include "dynamics_solver/physics/constant_environment_field.h"
#include "dynamics_solver/physics/force_assembler.h"
#include <cmath>
#include <iostream>
#include <stdexcept>

using namespace dynamics_solver;
namespace {
void check(bool ok,const char* msg){if(!ok)throw std::runtime_error(msg);}
Vec3 rotate(Vec3 v){return {-v.y,v.z,-v.x};}
void fixedWetAssembly(){
    // With x(s)=0.99s+0.01s^2 and EA=1000, tension rises from zero at
    // midspan to 10 N at the tip: its integral on the unit span is 2.5 N.
    QuadraticRod slack({0.,1.},1000.,0.,1.,0.);
    slack.initialize({{0,0,0},{.4975,0,0},{1,0,0}},std::vector<Vec3>(3));
    check(std::abs(slack.meanSpanTension(0)-2.5)<1e-10,"incorrect average on a partly slack span");
    SolverCase c;
    auto& l=c.line;
    l.mass_per_length=.5;l.wet_weight_per_length=1.3;l.damping_per_length=2.;
    l.added_mass_enabled=true;l.Ca_n=1.;l.Ca_t=.25;l.Cd_n=1.2;l.Cd_t=.05;l.diameter=.05;
    c.rho_water=1025.;c.nodal_forces.push_back({2,{2.,-1.,4.},{}});
    const double L=2.,pi=std::acos(-1.),water=c.rho_water*pi*l.diameter*l.diameter/4.;
    const Vec3 tangent{.6,0,.8},normal{0,1,0},tipVelocity=tangent*.3+normal*.2;
    ConstantEnvironmentField still(Vec3{});
    QuadraticRod rod({0,.75,L},1e-6,0.,l.mass_per_length,0.);
    std::vector<Vec3> x,v;
    for(double s:rod.sites()){x.push_back(tangent*s);v.push_back(tipVelocity*(s/L));}
    rod.initialize(x,v);
    auto terms=ForceAssembler::assembleFixedRod(rod,c,still,0.);
    const Vec3 drag=(tangent*(pi*l.Cd_t*.3*.3)+normal*(l.Cd_n*.2*.2))*(-c.rho_water*l.diameter*L/6.);
    Vec3 total{};for(auto f:terms.forces)total+=f;
    const auto expected=Vec3{0,0,-L*l.wet_weight_per_length}+drag-tipVelocity*(L*l.damping_per_length/2.)+c.nodal_forces[0].force;
    check((total-expected).norm()<1e-10 && (terms.drag-drag).norm()<1e-10,"incorrect integrated wet loads");
    // Manufacture the right hand side for a nonuniform acceleration in all three directions.
    // The tilted rod tests off-diagonal XYZ entries as well as neighboring-control coupling.
    std::vector<Vec3> a(x.size()),zero(x.size());
    for(size_t i=1;i<a.size();++i)a[i]={.3*i,-.1*i*i,.4/(1+i)};
    rod.initialize(x,zero);terms=ForceAssembler::assembleFixedRod(rod,c,still,0.);terms.forces=zero;
    for(const auto& q:rod.fixedLoadPoints()){
        Vec3 aq{};for(size_t k=0;k<3;++k)aq+=a[q.span+k]*q.basis[k];
        const auto at=tangent*dot(tangent,aq);
        const auto force=aq*l.mass_per_length+water*(at*l.Ca_t+(aq-at)*l.Ca_n);
        for(size_t k=0;k<3;++k)terms.forces[q.span+k]+=force*(q.weight*q.basis[k]);
    }
    const double dt=1e-4;rod.stepFixedWet(dt,terms);
    for(size_t i=0;i<a.size();++i)
        check((rod.controlVelocities()[i]*(1./dt)-a[i]).norm()<1e-9,"incorrect coupled directional wet acceleration");
}
void movingWetRod(RodAxialStrain strain){
    SolverCase c;
    auto& l=c.line;l.added_mass_enabled=true;l.diameter=.05;l.Ca_n=1.;l.Ca_t=.25;
    l.Cd_n=l.Cd_t=l.damping_per_length=l.wet_weight_per_length=0.;
    ConstantEnvironmentField water(Vec3{});const double u=.12,dt=1e-4;
    QuadraticRod rod({0.,.5,1.},1000.,.1,.5,u,100,false,RodBendingQuadrature::Gauss5,
                     .5,RodBendingCoordinates::Absolute,1e-7,RodAxialLaw::TensionOnly,1.,strain);
    std::vector<Vec3> x,v;
    for(double s:rod.sites()){x.push_back({s,0,0});v.push_back({u,0,0});}
    rod.initialize(x,v);
    auto wet=ForceAssembler::assembleWetRod(rod,c,water,0.,0.,2);
    const double density=c.rho_water*.25*std::acos(-1.)*l.diameter*l.diameter*l.Ca_t;
    check(std::abs(wet.water_kinetic-.5*density*u*u)<1e-12,"missing inlet material speed in water energy");
    rod.stepMovingWet(dt,u,wet);
    for(auto s:rod.sites()){
        const auto p=rod.sample(s);
        check(std::abs(p.position.x-(s+u*dt))<1e-11 && (p.material_velocity-Vec3{u,0,0}).norm()<1e-9,
              "uniform wet material translation developed spurious acceleration");
    }
    // Uniform material acceleration during a linear speed ramp requires
    // (structural + tangential water mass) * acceleration per material length.
    const double rate=-.8;
    auto ramp=ForceAssembler::assembleWetRod(rod,c,water,dt,rate,2);
    for(auto q:rod.wetLoadPoints(rate))for(size_t k=0;k<3;++k)
        ramp.forces[q.span+k].x+=(.5+density)*rate*q.weight*q.basis[k];
    rod.stepMovingWet(dt,u+rate*dt,ramp);
    check(std::abs(rod.sample(1.).material_velocity.x-(u+rate*dt))<2e-8,"incorrect accelerated inlet inertia");
    const auto base=rod;
    rod.split(.13);rod.removeFirstKnot();
    for(int i=0;i<=100;++i){
        const double s=rod.cuts().front()+(1.-rod.cuts().front())*i/100.;
        const auto a=base.sample(s),b=rod.sample(s);
        check((a.position-b.position).norm()<1e-12 && (a.material_velocity-b.material_velocity).norm()<1e-11,
              "exactly representable knot round trip changed material field");
    }
}
void axialCompression(){
    for(auto rule:{RodAxialStrain::TwoPointLinear,RodAxialStrain::Pointwise,RodAxialStrain::LinearProjection})
    for(auto law:{RodAxialLaw::TensionOnly,RodAxialLaw::ElasticRod})for(double ratio:{0.,.25,1.}){
        QuadraticRod rod({0.,.5,1.},1000.,1.,.5,0.,200,true,RodBendingQuadrature::LocalGauss5,
                         .25,RodBendingCoordinates::NeighborDifferences,5e-7,law,ratio,rule);
        for(double strain:{-.01,.01}){
            std::vector<Vec3> x;for(double s:rod.sites())x.push_back({s*(1.+strain),0.,0.});
            rod.initialize(x,std::vector<Vec3>(x.size()));
            const double n=1000.*strain*(strain>=0.?1.:(law==RodAxialLaw::ElasticRod?ratio:0.));
            const auto e=rod.integrate(0.,1.);
            check(std::abs(e.axial_force-n)<1e-9 && std::abs(e.tension-std::max(0.,n))<1e-9 &&
                  std::abs(e.axial-.5*n*strain)<1e-11,"signed force/positive tension/energy mismatch");
            check(std::abs(rod.internalForces().back().x+n)<1e-9,"incorrect end reaction");
            rod.split(.5*(rod.cuts()[0]+rod.cuts()[1]));
            check(std::abs(rod.sample(.12).axial_force-n)<1e-9,"split lost axial law");
        }
    }
}
void linearProjection(){
    const auto make=[](std::vector<double> knots,double ratio){
        return QuadraticRod(knots,1000.,.1,.5,0.,100,false,RodBendingQuadrature::LocalGauss5,
            .5,RodBendingCoordinates::NeighborDifferences,1e-7,RodAxialLaw::ElasticRod,ratio,
            RodAxialStrain::LinearProjection);
    };
    // Exact linear strain: -.01 + .04*s. The law changes at s=.25, off the Gauss sites.
    for(double ratio:{0.,.1,1.}){
        auto rod=make({0.,1.},ratio);
        rod.initialize({{},{.5,0.,0.},{1.01,0.,0.}},std::vector<Vec3>(3));
        const auto full=rod.integrate(0.,1.);
        check(std::abs(rod.sample(.75).tension-20.)<1e-10 &&
              std::abs(rod.sample(0.).axial_force+10.*ratio)<1e-10,"projection lost linear strain");
        check(std::abs(rod.meanSpanTension(0)-11.25)<1e-10 && std::abs(full.tension-11.25)<1e-10 &&
              std::abs(full.axial_force-(11.25-1.25*ratio))<1e-10,"projected partial tension mismatch");
        check(std::abs(full.axial-(.1125+ratio/240.))<1e-11,"projected axial energy mismatch");
    }

    // A curved, asymmetric quadratic has non-linear geometric strain. Independently
    // integrate each span's two moments and check that both are preserved.
    auto rod=make({0.,.4,1.},.1);
    std::vector<Vec3> y;
    for(double s:rod.sites())y.push_back({.994*s+.01*s*s,.07*s*s,-.035*s*s});
    rod.initialize(y,std::vector<Vec3>(y.size()));
    for(size_t i=0;i<2;++i){
        const double a=rod.cuts()[i],h=rod.cuts()[i+1]-a;
        double avg=0.,slope=0.;
        constexpr int count=4096;
        for(int j=0;j<count;++j){
            const double u=(j+.5)/count,s=a+u*h;
            const double strain=Vec3{.994+.02*s,.14*s,-.07*s}.norm()-1.;
            avg+=strain/count;slope+=3.*(2.*u-1.)*strain/count;
        }
        for(double u:{.1,.5,.9}){
            const double strain=avg+slope*(2.*u-1.);
            check(std::abs(rod.sample(a+h*u).axial_force-(strain<0.?100.:1000.)*strain)<2e-6,
                  "projected strain does not match independent moments");
        }
    }
    const auto all=rod.integrate(0.,1.),left=rod.integrate(0.,.13),right=rod.integrate(.13,1.);
    check(std::abs(all.axial-left.axial-right.axial)<1e-11 &&
          std::abs(all.tension-left.tension-right.tension)<1e-10,"band query refit projected strain");
    const auto f=rod.internalForces(),x=rod.controlPositions(),v=rod.controlVelocities();
    for(size_t j=0;j<f.size();++j)for(Vec3 d:{Vec3{1.,0.,0.},Vec3{0.,1.,0.},Vec3{0.,0.,1.}}){
        auto energy=[&](double step){
            auto q=x;q[j]+=step*d;rod.restoreControls(q,v);
            const auto e=rod.integrate(0.,1.);return e.axial+e.bending;
        };
        const double plus=energy(1e-7),minus=energy(-1e-7);
        check(std::abs((plus-minus)/2e-7+dot(f[j],d))<1e-6,"projected force is not minus energy gradient");
    }
}
void pointwiseRelease(){
    // First span of the archived wet-rod third release: endpoints and material midpoint.
    const double h=.75,cut=.25,u=cut/h;
    const std::vector<Vec3> x{{},{.36692926960147,0.,-.079379147472763},{.735791504322,0.,-.14917467720661}};
    auto make=[&](RodAxialStrain rule){
        QuadraticRod r({0.,h},10000.,.1,.5,0.,100,false,RodBendingQuadrature::LocalGauss5,
            .5,RodBendingCoordinates::NeighborDifferences,1e-7,RodAxialLaw::ElasticRod,.1,rule);
        r.initialize(x,std::vector<Vec3>(3));return r;
    };
    auto old=make(RodAxialStrain::TwoPointLinear);
    const double oldBefore=old.sample(0.).tension;old.split(cut);
    check(std::abs(oldBefore-11.541431)<1e-5 && std::abs(old.sample(0.).tension-13.552900)<1e-5,"wrong legacy release fixture");
    // Reproject on the two new spans. The integral is preserved on this taut
    // arc, but the extrapolated value at the inlet is not an invariant.
    auto projected=make(RodAxialStrain::LinearProjection);
    const auto parent=projected.integrate(0.,h);
    projected.split(cut);
    const auto children=projected.integrate(0.,h);
    check(std::abs(children.axial_force-parent.axial_force)<1e-8 &&
          std::abs(children.length-parent.length)<1e-12 &&
          children.axial>parent.axial,"incorrect strain reprojection on curved split");
    auto a=make(RodAxialStrain::Pointwise), b=a;b.split(cut);
    check(std::abs(a.sample(0.).tension-13.804211)<1e-5,"incorrect pointwise inlet tension");
    double maxT=0.;
    for(int j=0;j<=300;++j){
        const double s=h*j/300.;const auto p=a.sample(s),q=b.sample(s);
        maxT=std::max(maxT,std::abs(p.axial_force-q.axial_force));
        check((p.position-q.position).norm()<1e-12 && std::abs(p.moment-q.moment)<1e-10,"frozen shape or moment changed");
    }
    const auto ea=a.integrate(0,h),eb=b.integrate(0,h);
    check(maxT<1e-8 && std::abs(ea.axial-eb.axial)<1e-10 && std::abs(ea.bending-eb.bending)<1e-11,"frozen strain/energy changed");
    const auto f=a.internalForces(),g=b.internalForces();
    // Restrict the refined forces by the transpose of quadratic knot insertion.
    const std::vector<Vec3> coarse={g[0]+(1-u)*g[1],u*g[1]+(1-u)*g[2],u*g[2]+g[3]};
    double maxF=0.;
    for(size_t j=0;j<f.size();++j)maxF=std::max(maxF,(f[j]-coarse[j]).norm());
    check(maxF<1e-8,"split changed work on coarse displacements");
    const auto pos=a.controlPositions(),vel=a.controlVelocities();
    for(size_t j=0;j<pos.size();++j){
        const Vec3 d{.4,-.2,.7};const double hfd=1e-7;
        auto energy=[&](double step){auto p=pos;p[j]+=step*d;a.restoreControls(p,vel);
            const auto q=a.integrate(0,h);return q.axial+q.bending;};
        const double plus=energy(hfd),minus=energy(-hfd);
        check(std::abs((plus-minus)/(2*hfd)+dot(f[j],d))<1e-6,"pointwise force is not minus energy gradient");
    }
    std::cout<<"frozen max dT="<<maxT<<" N dU="<<eb.axial-ea.axial<<" J max restricted dF="<<maxF<<" N\n";
}
void frozenBendingPanels(){
    // The accepted .184-s first span, represented by its actual midpoint and ends.
    // Its first Bezier control is also the full spline's first control.
    const double h=.0712000000000004;
    const std::vector<Vec3> x{{},{.005741133144310181,.005477358618504924,.002024890072679246},
                                {.02295905057942091,.02190419453974769,.008097619046375503}};
    const std::vector<Vec3> v(3);
    QuadraticRod refined({0,h},1000,1,.5,0.,100,false,RodBendingQuadrature::LocalGauss5);
    QuadraticRod original({0,h},1000,1,.5,0.);
    refined.initialize(x,v);original.initialize(x,v);
    const auto fine=refined.integrate(0,h), coarse=original.integrate(0,h);
    check(std::abs(fine.bending/.026994485818513953-1)<1e-6 &&
          coarse.bending<4e-9,"unresolved frozen boundary layer");
    const Vec3 reference{-7613217.46662,5276860.51068,7227970.48154};
    check((refined.internalForces()[0]-reference).norm()<1e-6*reference.norm(),"wrong frozen force gradient");
    QuadraticRod relative({0,h},1000,1,.5,0.,100,false,RodBendingQuadrature::LocalGauss5,.5,
                          RodBendingCoordinates::NeighborDifferences);
    relative.restoreControls(refined.controlPositions(),refined.controlVelocities());
    check(std::abs(relative.integrate(0,h).bending/.026994485818513953-1)<1e-6 &&
          (relative.internalForces()[0]-reference).norm()<1e-6*reference.norm(),
          "relative bending derivatives failed the resolved energy/force reference");
    check(fine.length==coarse.length && fine.axial==coarse.axial && fine.kinetic==coarse.kinetic &&
          fine.moment==coarse.moment,"local bending rule changed unrelated quadrature");
    refined.split(.5*h);
    check(std::abs(refined.integrate(0,h).bending/fine.bending-1)<1e-6 &&
          std::abs(refined.integrate(0,.5*h).bending+refined.integrate(.5*h,h).bending-fine.bending)<1e-8,
          "split discarded quadrature or changed the frozen bending budget");
}
void observerPassivity(){
    QuadraticRod quiet({0,.1,.2},1000,1,.5,0.);
    std::vector<Vec3> x,v;
    for(double s:quiet.sites()){x.push_back({s,.2*s*s,0});v.push_back({});}
    quiet.initialize(x,v);auto traced=quiet;
    RodIterationStats a,b;
    int seen=0;double last=0;
    RodIterationObserver trace=[&](int i,double e,Vec3 f,const auto& dq,const auto& next){
        check(i==++seen && std::isfinite(f.norm()) && dq.size()==next.size(),"invalid iteration trace");
        last=e;
    };
    quiet.step(1e-5,{},&a);traced.step(1e-5,{},&b,&trace);
    check(a.iterations==seen && a.iterations==b.iterations && a.raw_error==last && a.raw_error==b.raw_error,
          "observer changed convergence");
    for(double s:quiet.sites()){
        auto left=quiet.sample(s),right=traced.sample(s);
        check((left.position-right.position).norm()==0. && (left.material_velocity-right.material_velocity).norm()==0.,
              "observer changed the accepted state");
    }
}
}
int main(){
    try {
        frozenBendingPanels();
        linearProjection();
        pointwiseRelease();
        fixedWetAssembly();
        movingWetRod(RodAxialStrain::TwoPointLinear);
        movingWetRod(RodAxialStrain::LinearProjection);
        axialCompression();
        observerPassivity();
        QuadraticRod line({0,.3,.5,.8},1000.,1.,.5,0.);
        std::vector<Vec3> x,v;
        for(double s:line.sites()){x.push_back({1.002*s,0,0});v.push_back({});}
        line.initialize(x,v);line.split(.1);
        std::vector<Vec3> loads(line.sites().size());loads.back()={2,0,0};
        for(int j=0;j<200;++j)line.step(1e-5,loads);
        for(double s:{0.,.05,.1,.32,.8}){
            const auto p=line.sample(s);
            check(std::abs(p.tension-2.)<1e-9 && p.moment<1e-12 && p.material_velocity.norm()<1e-10,"uniform tension acquired vibration");
        }
        QuadraticRod rod({0,.187,.312,.437,.6},1000,1,.5,.05),turned=rod;
        x.clear();v.clear();std::vector<Vec3> y,w;
        for(double s:rod.sites()){
            x.push_back({1.02*s,.21*s*s,.07*s*s});v.push_back({.051+.08*s,.03*s,-.045*s});
            y.push_back(rotate(x.back())+Vec3{2,3,1});w.push_back(rotate(v.back()));
        }
        rod.initialize(x,v);turned.initialize(y,w);
        const auto before=rod.integrate(0,.6), rb=turned.integrate(0,.6);
        check(std::abs(rb.axial-before.axial)<1e-10 && std::abs(rb.bending-before.bending)<1e-11,"rigid motion changed energy");
        const auto f=rod.internalForces(),fr=turned.internalForces();
        for(size_t i=0;i<f.size();++i)check((rotate(f[i])-fr[i]).norm()<1e-9,"nonobjective internal force");
        // Internal force is the negative gradient with respect to the control coordinates.
        const auto sites=rod.sites();const size_t d=2;const double eps=1e-7;
        auto perturbedEnergy=[&](double amp){
            auto xs=x;const auto& c=rod.cuts();
            for(size_t j=0;j<sites.size();++j){
                const size_t i=std::min(j?j-1:0,c.size()-2);
                const double h=c[i+1]-c[i],z=(sites[j]-c[i])/h;
                const double a=(1-z)*(1-z)*h/(c[i+1]-c[i?i-1:0]);
                const double b=z*z*h/(c[std::min(i+2,c.size()-1)]-c[i]);
                xs[j].y+=amp*(d==i?a:d==i+1?1-a-b:d==i+2?b:0.);
            }
            auto r=rod;r.initialize(xs,v);auto e=r.integrate(0,.6);return e.axial+e.bending;
        };
        check(std::abs((perturbedEnergy(eps)-perturbedEnergy(-eps))/(2*eps)+f[d].y)<1e-6,"energy gradient differs from internal force");
        auto old=rod;rod.split(.062);const auto after=rod.integrate(0,.6);
        QuadraticRod limited(old.cuts(),1000,1,.5,.05,1);
        limited.initialize(x,v);limited.split(.062);
        const auto initial=limited.sample(.09);const auto inlet=limited.cuts().front();
        bool rejected=false;
        try {limited.step(1.25e-5);}
        catch(const std::runtime_error& e){rejected=std::string(e.what()).find("iteration limit=1)")!=std::string::npos;}
        check(rejected && limited.cuts().front()==inlet &&
              (limited.sample(.09).position-initial.position).norm()==0.,"split lost cap or rejected step mutated state");
        for(int j=0;j<=100;++j){
            const double s=.6*j/100.;const auto a=old.sample(s),b=rod.sample(s);
            check((a.position-b.position).norm()<1e-13 && (a.material_velocity-b.material_velocity).norm()<1e-12,"material field jumped at release");
        }
        check(std::abs(after.length-before.length)<1e-12 && (after.momentum-before.momentum).norm()<1e-13 &&
              std::abs(after.kinetic-before.kinetic)<1e-13 && std::abs(after.bending-before.bending)<1e-10,"frozen split budget");
        // Rigid translation of coordinates must not affect the moving-inlet dynamics.
        turned.split(.062);rod.step(1.25e-5);turned.step(1.25e-5);
        check((rotate(rod.sample(.09).material_velocity)-turned.sample(.09).material_velocity).norm()<1e-9,"nonobjective moving step");
        std::cout<<"2 N equilibrium, objectivity, force gradient and frozen moving split passed\n";return 0;
    }catch(const std::exception& e){std::cerr<<e.what()<<'\n';return 1;}
}
