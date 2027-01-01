#include "dynamics_solver/time/quadratic_axial_step.h"
#include <algorithm>
#include <iomanip>
#include <iostream>
#include <stdexcept>

using namespace dynamics_solver;
namespace {
using Segment=QuadraticAxialSegment;
void near(double x,double y,double tol,const char* why) {
    if (!(std::abs(x-y)<=tol)) throw std::runtime_error(why);
}
template<class F> void rejected(F f,const char* why) {
    try { f(); } catch(const std::logic_error&) { return; }
    throw std::runtime_error(why);
}

void uniform() {
    Segment s(.75,1000,.5,{0,.0015,0});
    auto parts=s.split(.25);
    s=Segment::merge(parts.first,parts.second);
    for (int i=0;i<2000;++i) {
        s=stepQuadraticAxial(s,.0001,{0,2,0},true,false);
        near(s.tension(0),2,2e-12,"uniform left tension");
        near(s.tension(1),2,2e-12,"uniform right tension");
        near(s.velocity().norm(),0,1e-12,"uniform equilibrium moved");
    }
}

void restriction() {
    const Segment s(.75,1000,.5,{.21,.23,.001},{.02,.05,-.01});
    for (double f:{.125,.333,.5,.83}) {
        const auto parts=s.split(f*s.length());
        const auto& a=parts.first; const auto& b=parts.second;
        for (double x:{0.,.17,.49,.86,1.}) {
            near(a.tension(x),s.tension(f*x),1e-12,"left restriction");
            near(b.tension(x),s.tension(f+(1-f)*x),1e-12,"right restriction");
        }
        near(a.momentum()+b.momentum(),s.momentum(),2e-16,"split momentum");
        near(a.kineticEnergy()+b.kineticEnergy(),s.kineticEnergy(),2e-16,"split kinetic energy");
        near(a.elasticEnergy()+b.elasticEnergy(),s.elasticEnergy(),1e-14,"split elastic energy");
        const auto back=Segment::merge(a,b);
        near((back.displacement()-s.displacement()).norm(),0,1e-15,"u round trip");
        near((back.velocity()-s.velocity()).norm(),0,1e-15,"v round trip");
    }
}

void frozenPair(const char* name,double l,double r,double ea,double t1,double t2) {
    const double u1=l*t1/ea,u2=u1+r*t2/ea;
    const Segment a(l,ea,.5,{0,u1,0}), b(r,ea,.5,{u1,u2,0});
    const auto m=Segment::merge(a,b);
    const double f=l/(l+r),avg=f*t1+(1-f)*t2,contrast=3*f*(1-f)*(t1-t2);
    // For a linear strain field the interval mean equals its midpoint value.
    const double left=m.tension(.5*f),right=m.tension(.5*(1+f));
    near(m.displacement().y-m.displacement().x,u2,1e-15,"extension");
    near(f*left+(1-f)*right,avg,1e-12,"mean tension");
    near(left-right,contrast,1e-12,"retained material contrast");
    const double oldEnergy=a.elasticEnergy()+b.elasticEnergy();
    const double loss=.5*(l+r)/ea*f*(1-f)*(1-3*f*(1-f))*(t1-t2)*(t1-t2);
    near(oldEnergy-m.elasticEnergy(),loss,1e-16,"merge elastic loss");
    std::cout<<name<<" old_N="<<t1<<","<<t2<<" linear_N="<<avg
             <<" quadratic_interval_N="<<left<<","<<right<<" elastic_loss_J="<<loss<<"\n";
}

void dynamics() {
    const double L=.75,ea=1000,rho=.5,a0=.0001;
    Segment s(L,ea,rho,{0,.003,a0});
    const double omega=std::sqrt(10*ea/rho)/L,period=2*std::acos(-1.)/omega,energy=s.elasticEnergy();
    for (int i=1;i<=400;++i) {
        s=stepQuadraticAxial(s,period/400,{},true,true);
        near(s.displacement().z,a0*std::cos(2*std::acos(-1.)*i/400),2e-8,"internal oscillation");
        near(s.elasticEnergy()+s.kineticEnergy(),energy,1e-13,"unforced energy drift");
    }
    // Do not treat a as a decoupled oscillator: allow endpoint motion and check impulse/work.
    const Segment start(L,ea,rho,{0,.003,a0},{.2,.19,.002});
    const Vec3 load{-.2,.6,.1};
    const double dt=1e-5;
    const auto next=stepQuadraticAxial(start,dt,load,false,false);
    near(next.momentum()-start.momentum(),dt*(load.x+load.y),1e-14,"resultant impulse");
    near(next.kineticEnergy()+next.elasticEnergy()-start.kineticEnergy()-start.elasticEnergy(),
         dot(load,next.displacement()-start.displacement()),1e-14,"work balance");
    const auto flat=stepQuadraticAxial(start.withState({0,.003,0},start.velocity()),dt,load,false,false);
    if(std::abs(next.velocity().x-flat.velocity().x)<1e-8) throw std::runtime_error("internal mode detached");
}
void limits() {
    const Segment a(.25,1000,1,{0,.00025,0},{0,1,0});
    rejected([&]{a.split(0);},"zero split");
    rejected([&]{Segment::merge(a,Segment(.5,1000,1,{.00025,.00075,0},{1,1,0}));},"kinetic injection");
    rejected([&]{Segment::merge(a,Segment(.5,2000,1,{.00025,.00075,0},{1,0,0}));},"material boundary");
    rejected([&]{Segment::merge(a,Segment(.5,1000,1,{0,.00075,0},{1,0,0}));},"broken interface");
    rejected([]{Segment(.5,1000,1,{0,.00025,.001});},"partly compressed field");
    const auto b=Segment::merge(a,Segment(.5,1000,1,{.00025,.00075,0},{1,0,0}));
    near(b.momentum(),.375,1e-15,"nonaffine merge momentum");
}
void chain() {
    // A loaded fixed-length chain: first split a nonuniform moving field; enforce a shared
    // middle velocity and charge the applied nodal work exactly once.
    const Segment initial(.75,1000,.5,{0,.003,.00003},{.2,.19,.002});
    auto pair=initial.split(.25);
    std::vector<Segment> s{pair.first,pair.second};
    const double dt=1e-5;
    const auto energy=[](const Segment& e){return e.elasticEnergy()+e.kineticEnergy();};
    for(int i=0;i<20;++i) {
        auto next=stepQuadraticAxialChain(s,dt,{-4.,.1,4.1},{.05,-.03},false,false);
        const auto l=next[0].displacement()-s[0].displacement(),r=next[1].displacement()-s[1].displacement();
        near(next[0].velocity().y,next[1].velocity().x,0,"split chain disconnected");
        near(l.y,r.x,0,"shared displacement increment");
        near(next[0].momentum()+next[1].momentum()-s[0].momentum()-s[1].momentum(),
             dt*.2,2e-15,"chain impulse");
        near(energy(next[0])+energy(next[1])-energy(s[0])-energy(s[1]),
             -4*l.x+.1*l.y+4.1*r.y+.05*l.z-.03*r.z,1e-14,"chain work");
        s=next;
    }
}
}

int main() {
    try {
        std::cout<<std::setprecision(12);
        uniform(); restriction(); dynamics(); chain(); limits();
        frozenPair("F09 first release",.0625,.125,1000,19.8111293897136,19.7760868498855);
        frozenPair("8C straight merge",.25,.5,10000,2.259238,2.209609);
        return 0;
    } catch(const std::exception& e) {
        std::cerr<<e.what()<<"\n";return 1;
    }
}
