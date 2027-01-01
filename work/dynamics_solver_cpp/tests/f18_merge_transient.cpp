#include "dynamics_solver/time/quadratic_axial_step.h"
#include "dynamics_solver/time/block_tridiagonal_solver.h"

#include <array>
#include <filesystem>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <stdexcept>

using namespace dynamics_solver;
namespace {
constexpr double l=.0625,r=.125,L=l+r,EA=1000.,rho=.5,T1=19.8111293897136,T2=19.7760868498855;
constexpr double joint=l*T1/EA,end=joint+r*T2/EA;
struct Sample { double near,far,energy,work; };

// Ordinary linear FE reference, consistent mass and the same midpoint update as F18.
// Coordinate 0 is fixed. With only one edge, coordinate 2 is unused.
struct Linear {
    int count;
    double dt;
    Vec3 u,v{},force;
    Mat3 m{},k{},solve;
    Linear(bool keep,double h):count(keep?2:1),dt(h),u{0,keep?joint:end,keep?end:0.},
                               force{0,keep?0.:T2,keep?T2:0.} {
        for (int i=0;i<count;++i) {
            const double len=keep?(i?r:l):L;
            for(int a=0;a<2;++a) for(int b=0;b<2;++b) {
                m.v[i+a][i+b]+=rho*len*(a==b?2.:1.)/6.;
                k.v[i+a][i+b]+=(a==b?1.:-1.)*EA/len;
            }
        }
        auto a=m+k*(.25*h*h);
        for (int j=0;j<3;++j) a.v[0][j]=a.v[j][0]=0.;
        a.v[0][0]=1.;
        if (!keep) a.v[2][2]=1.;
        solve=inverse(a);
    }
    void step() {
        auto rhs=(force-k*(u+v*(.5*dt)))*dt;
        rhs.x=0.;
        const auto dv=solve*rhs;
        u+=(v+.5*dv)*dt; v+=dv;
    }
    Sample sample() const {
        const double avg=EA*u.y/(count==2?l:L);
        return {avg,count==2?EA*(u.z-u.y)/r:avg,.5*(dot(u,k*u)+dot(v,m*v)),
                T2*((count==2?u.z:u.y)-end)};
    }
};

void run(const std::filesystem::path& file,int steps) {
    const double dt=.1/steps;
    Linear a(true,dt),b(false,dt);
    const QuadraticAxialSegment left(l,EA,rho,{0,joint,0}),right(r,EA,rho,{joint,end,0});
    auto c=QuadraticAxialSegment::merge(left,right);
    std::ofstream out;out.exceptions(std::ios::badbit|std::ios::failbit);out.open(file);
    out<<std::setprecision(17)<<"time_s";
    for (const char* group:{"A","B","C"})
        for(const char* field:{"near_N","far_N","energy_J","work_J"}) out<<','<<group<<'_'<<field;
    out<<'\n';
    for(int i=0;i<=steps;++i) {
        const Sample cs{c.tension(.5*l/L),c.tension(.5*(1+l/L)),c.elasticEnergy()+c.kineticEnergy(),
                        T2*(c.displacement().y-end)};
        out<<i*dt;
        for (auto s:{a.sample(),b.sample(),cs}) out<<','<<s.near<<','<<s.far<<','<<s.energy<<','<<s.work;
        out<<'\n';
        if(i!=steps) {
            a.step();b.step();
            c=stepQuadraticAxial(c,dt,{0,T2,0},true,false);
        }
    }
}
}
int main(int argc,char** argv) {
    try {
        if(argc!=2) throw std::invalid_argument("usage: f18_merge_transient OUTPUT_DIR");
        const std::filesystem::path dir=argv[1];std::filesystem::create_directories(dir);
        run(dir/"trace_25us.csv",4000);run(dir/"trace_12p5us.csv",8000);
        return 0;
    } catch(const std::exception& e) {std::cerr<<e.what()<<'\n';return 1;}
}
