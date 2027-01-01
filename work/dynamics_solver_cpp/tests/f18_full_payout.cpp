#include "dynamics_solver/time/quadratic_retry.h"
#include <algorithm>
#include <filesystem>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <limits>
#include <optional>
#include <sstream>
#include <string>

using namespace dynamics_solver;
namespace {
std::ofstream stream(const std::filesystem::path& p){
    std::ofstream s;s.exceptions(std::ios::failbit|std::ios::badbit);s.open(p);s<<std::setprecision(17);return s;
}
int run(const std::filesystem::path& out,bool quarter,double ratio,bool abBands){
    size_t nk;double ea,ei,rho,u,minimum,dt,end,weight,tol;int cap,depth,relax;
    if(!(std::cin>>nk>>ea>>ei>>rho>>u>>minimum>>dt>>end>>weight>>tol>>cap>>depth>>relax) || nk<3 || u<=0.)return 1;
    std::vector<double> cuts(nk);for(auto& k:cuts)std::cin>>k;
    std::vector<Vec3> x(nk+1),v(nk+1);
    for(size_t i=0;i<x.size();++i)std::cin>>x[i].x>>x[i].y>>x[i].z>>v[i].x>>v[i].y>>v[i].z;
    if(!std::cin)return 1;
    QuadraticRod rod(cuts,ea,ei,rho,u,cap,relax!=0,RodBendingQuadrature::LocalGauss5,weight,
                     RodBendingCoordinates::NeighborDifferences,tol,RodAxialLaw::ElasticRod,ratio);
    rod.initialize(x,v);
    auto h=stream(out/"history.csv"),ev=stream(out/"events.csv"),shape=stream(out/"shape.csv"),status=stream(out/"status.csv");
    h<<"step,time_s,releases,spans,active_ref_m,fixed_arc_m,fixed_mean_N,inlet_N\n";
    ev<<"event,time_s,side,spans,parent_ref_m,near_ref_m,far_ref_m,parent_arc_m,near_mean_N,far_mean_N,inlet_N,fixed_arc_m,fixed_mean_N,kinetic_J,axial_J,bending_J,px,py,pz\n";
    shape<<"time_s,material_m,x_m,y_m,z_m\n";
    status<<"last_s,releases,spans,retries,failed_step,last_trial_s,last_trial_dt_s,raw_defect_ms2\n";
    int count=0,retries=0,last=0;double lo=0.,hi=0.;bool tagged=false;
    std::ofstream bands;
    if(abBands){
        bands=stream(out/"ab_bands.csv");
        bands<<"time_s,release_count,near_T,far_T,near_M,far_M,near_signed_N,far_signed_N\n";
    }
    auto bandFrame=[&](std::ostream& os,double time){
        const auto near=rod.integrate(0.,.25),far=rod.integrate(.25,.75);
        os<<time<<','<<count<<','<<near.tension/.25<<','<<far.tension/.5<<','
          <<near.moment/.25<<','<<far.moment/.5<<','<<near.axial_force/.25<<','<<far.axial_force/.5<<'\n';
    };
    auto frame=[&](int n){
        const auto& c=rod.cuts();
        h<<n<<','<<n*dt<<','<<count<<','<<c.size()-1<<','<<c.back()-c.front()<<',';
        if(tagged){const auto f=rod.integrate(lo,hi);h<<f.length<<','<<f.axial_force/(hi-lo);}
        else h<<',';
        h<<','<<rod.sample(c.front()).axial_force<<'\n';
    };
    auto draw=[&](int n){
        const auto& c=rod.cuts();
        auto point=[&](double s){auto p=rod.sample(s).position;shape<<n*dt<<','<<s<<','<<p.x<<','<<p.y<<','<<p.z<<'\n';};
        for(size_t i=0;i+1<c.size();++i)for(int j=0;j<4;++j)point(c[i]+(c[i+1]-c[i])*(j/4.));point(c.back());
    };
    auto snapshot=[&](std::ostream& os,int id,double t,const char* side,double a,double b,double z){
        const auto& c=rod.cuts();const auto p=rod.integrate(a,z),q=rod.integrate(a,b),r=rod.integrate(b,z),g=rod.integrate(c.front(),c.back());
        os<<id<<','<<t<<','<<side<<','<<c.size()-1<<','<<z-a<<','<<b-a<<','<<z-b<<','<<p.length<<','
          <<q.axial_force/(b-a)<<','<<r.axial_force/(z-b)<<','<<rod.sample(c.front()).axial_force<<',';
        if(tagged){auto f=rod.integrate(lo,hi);os<<f.length<<','<<f.axial_force/(hi-lo);}else os<<',';
        os<<','<<g.kinetic<<','<<g.axial<<','<<g.bending<<','<<g.momentum.x<<','<<g.momentum.y<<','<<g.momentum.z<<'\n';
    };
    auto restart=[&](){
        auto f=stream(out/"last_state.txt");f<<last<<' '<<last*dt<<' '<<count<<' '<<rod.cuts().size()<<'\n';
        for(double s:rod.cuts())f<<s<<' ';f<<'\n';
        for(size_t j=0;j<rod.controlPositions().size();++j){
            auto p=rod.controlPositions()[j],w=rod.controlVelocities()[j];f<<p.x<<' '<<p.y<<' '<<p.z<<' '<<w.x<<' '<<w.y<<' '<<w.z<<'\n';
        }
    };
    const int steps=std::lround(end/dt),tagStep=std::lround(.020/dt);
    frame(0);draw(0);
    const int bandStride=std::max(1,int(std::lround(.0005/dt)));
    if(abBands)bandFrame(bands,0.);
    for(int n=1;n<=steps;++n){
        const double t=(n-1)*dt;double used=0.;int oldCount=count;
        std::optional<QuadraticRod> backup;std::string eventRows;std::vector<RodStepAttempt> attempts;
        std::ostringstream bandEvents;double lastEventTime=-1.;
        try{
            while(used<dt){
                const auto& c=rod.cuts();const double wait=(c[2]-c[1]+minimum-(c[1]-c[0]))/u,left=dt-used;
                if(wait < -1e-10)throw std::runtime_error("past release threshold");
                if(wait>left+1e-10){advanceQuadraticInterval(rod,t+used,left,depth,attempts);break;}
                if(!backup)backup=rod;
                double step=std::clamp(wait,0.,left);if(left-step<1e-10)step=left;
                if(step>0.)advanceQuadraticInterval(rod,t+used,step,depth,attempts);
                used+=step;
                const auto& k=rod.cuts();const double a=k[0],z=k[1],b=z-(k[2]-z);
                std::ostringstream s;s<<std::setprecision(17);
                if(abBands){bandEvents<<std::setprecision(17);bandFrame(bandEvents,t+used);}
                snapshot(s,count+1,t+used,"before",a,b,z);rod.split(b);++count;
                if(abBands){bandFrame(bandEvents,t+used);lastEventTime=t+used;}
                snapshot(s,count,t+used,"after",a,b,z);eventRows+=s.str();
            }
        }catch(const std::exception& e){
            if(backup)rod=std::move(*backup);count=oldCount;
            retries+=int(std::count_if(attempts.begin(),attempts.end(),[](auto& a){return !a.accepted;}));
            const auto bad=attempts.empty()?RodStepAttempt{}:attempts.back();
            status<<last*dt<<','<<count<<','<<rod.cuts().size()-1<<','<<retries<<','<<n<<','<<bad.start<<','<<bad.dt<<','<<bad.stats.raw_error<<'\n';
            if(last%8)frame(last);if(last%2000)draw(last);restart();std::cerr<<"step "<<n<<": "<<e.what()<<'\n';return 2;
        }
        retries+=int(std::count_if(attempts.begin(),attempts.end(),[](auto& a){return !a.accepted;}));
        if(!eventRows.empty()){ev<<eventRows;ev.flush();}
        if(n==tagStep){
            if(count!=1)throw std::runtime_error("material tagging requires first release");
            lo=rod.cuts()[0];hi=rod.cuts()[1];tagged=true;
            if(quarter){for(double f:{.5,.25,.75})rod.split(lo+f*(hi-lo));}
        }
        last=n;
        if(abBands){
            bands<<bandEvents.str();
            if((n%bandStride==0 || n==steps) && std::abs(n*dt-lastEventTime)>1e-10)bandFrame(bands,n*dt);
        }
        if(n%8==0 || n==steps)frame(n);
        if(n%2000==0 || n==steps)draw(n);
    }
    status<<last*dt<<','<<count<<','<<rod.cuts().size()-1<<','<<retries<<",0,0,0,0\n";restart();return 0;
}
}
int main(int argc,char** argv){
    try{if((argc!=4 && !(argc==5 && std::string(argv[4])=="--ab-bands")) ||
           (std::string(argv[2])!="original" && std::string(argv[2])!="quarter"))return 1;
        return run(argv[1],std::string(argv[2])=="quarter",std::stod(argv[3]),argc==5);
    }catch(const std::exception& e){std::cerr<<e.what()<<'\n';return 1;}
}
