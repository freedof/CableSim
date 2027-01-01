#include "dynamics_solver/model/quadratic_rod.h"
#include "../apps/quadratic_step_trace.h"
#include <algorithm>
#include <deque>
#include <iomanip>
#include <iostream>
#include <string>

using namespace dynamics_solver;

// The interval must be event-free, like the intervals supplied by run_case.
static int nominalTrial(QuadraticRod& rod,double speed,const std::filesystem::path& dir) {
    double start,dt;int limit;
    if(!(std::cin>>start>>dt>>limit) || !(dt>0.))return 1;
    std::cin>>std::ws;if(!std::cin.eof())return 1;
    QuadraticStepTrace trace(dir);
    const RodAttemptObserver observe=[&](const QuadraticRod& state,double t,double sub,int depth){
        return trace.begin(state,t,sub,depth,speed);
    };
    const auto original=rod;
    std::vector<RodStepAttempt> log;
    bool committed=true;
    try{advanceQuadraticInterval(rod,start,dt,limit,log,&observe);}
    catch(const RodIterationLimit&){committed=false;}
    if(!committed){
        const auto same=[](Vec3 a,Vec3 b){return a.x==b.x && a.y==b.y && a.z==b.z;};
        if(original.cuts()!=rod.cuts() ||
            !std::equal(original.controlPositions().begin(),original.controlPositions().end(),rod.controlPositions().begin(),same) ||
            !std::equal(original.controlVelocities().begin(),original.controlVelocities().end(),rod.controlVelocities().begin(),same))
            throw std::runtime_error("rejected nominal step changed its initial state");
    }
    // This is the actual returned state, not the last attempted iterate.
    std::ofstream end;
    end.exceptions(std::ios::badbit|std::ios::failbit);
    end.open(dir/"returned_state.csv");
    end<<std::setprecision(17)<<"index,knot_m,x,y,z,control_vx,control_vy,control_vz\n";
    for(size_t i=0;i<rod.controlPositions().size();++i){
        const auto p=rod.controlPositions()[i],v=rod.controlVelocities()[i];
        end<<i<<',';if(i<rod.cuts().size())end<<rod.cuts()[i];
        end<<','<<p.x<<','<<p.y<<','<<p.z<<','<<v.x<<','<<v.y<<','<<v.z<<'\n';
    }
    std::cout<<std::setprecision(17)<<"start_s,dt_s,depth,accepted,iterations,relaxed,raw_error_ms2,nominal_committed\n";
    for(const auto& a:log)std::cout<<a.start<<','<<a.dt<<','<<a.depth<<','<<a.accepted<<','<<a.stats.iterations<<','
            <<a.stats.half_updates<<','<<a.stats.raw_error<<','<<committed<<'\n';
    return 0;
}

// The archived retry log supplies the sequence; only actually accepted trials
// advance the scratch state. No failed iterate is used to start a smaller step.
int main(int argc,char** argv) {
    double base_weight=.5;
    double tolerance=QuadraticRod::default_raw_tolerance;
    bool controls=false,relative=false,measure=false;
    std::filesystem::path nominal_dir;
    for(int i=1;i<argc;++i){
        const std::string opt=argv[i];
        if(opt=="--base-weight" && i+1<argc)base_weight=std::stod(argv[++i]);
        else if(opt=="--raw-tolerance" && i+1<argc)tolerance=std::stod(argv[++i]);
        else if(opt=="--exact-controls")controls=true;
        else if(opt=="--relative-bending")relative=true;
        else if(opt=="--measure-state")measure=true;
        else if(opt=="--nominal-dir" && i+1<argc)nominal_dir=argv[++i];
        else return 1;
    }
    if((relative || measure || !nominal_dir.empty()) && !controls)return 1;
    if(!(base_weight>0 && base_weight<=1))return 1;
    size_t nk;
    double ea,ei,rho,u;
    int cap,relax;
    if(!(std::cin>>nk>>ea>>ei>>rho>>u>>cap>>relax) || nk<2) return 1;
    std::vector<double> cuts(nk);
    for(auto& s:cuts)std::cin>>s;
    QuadraticRod rod(cuts,ea,ei,rho,u,cap,relax!=0,RodBendingQuadrature::LocalGauss5,base_weight,
                     relative?RodBendingCoordinates::NeighborDifferences:RodBendingCoordinates::Absolute,tolerance);
    std::vector<Vec3> x(nk+1),v(nk+1);
    for(size_t i=0;i<x.size();++i)std::cin>>x[i].x>>x[i].y>>x[i].z>>v[i].x>>v[i].y>>v[i].z;
    if(!std::cin)return 1;
    if(controls)rod.restoreControls(x,v);else rod.initialize(x,v);
    if(measure){
        if(!nominal_dir.empty())return 1;
        QuadraticRod axial(cuts,ea,0.,rho,u,cap,relax!=0,RodBendingQuadrature::LocalGauss5,base_weight,
                     relative?RodBendingCoordinates::NeighborDifferences:RodBendingCoordinates::Absolute,tolerance);
        axial.restoreControls(x,v);
        // At the clamped inlet only the first span contributes to this control.
        const auto bend=rod.internalForces().front()-axial.internalForces().front();
        const auto integral=rod.integrate(cuts[0],cuts[1]);
        std::cout<<std::setprecision(17)<<bend.x<<' '<<bend.y<<' '<<bend.z<<' '<<integral.bending<<'\n';
        return 0;
    }
    if(!nominal_dir.empty())return nominalTrial(rod,u,nominal_dir);
    std::cout<<std::setprecision(17)<<"attempt,start_s,dt_s,iter,inlet_Fx_N,inlet_Fy_N,inlet_Fz_N,raw_error_ms2,defect_cos,lag1_m,lag2_m,worst_control";
    std::cout<<(controls?",lag18_m\n":"\n");
    int expected;
    double start,dt;
    size_t index=0;
    auto replay=[&](QuadraticRod& state,double weight){
        ++index;
        std::vector<Vec3> last,older,prevDefect;
        std::deque<std::vector<Vec3>> recent;
        const RodIterationObserver observe=[&](int it,double err,Vec3 f,const auto& current,const auto& next){
            double xy=0,xx=0,yy=0,d1=0,d2=0,worst=-1;
            size_t idx=0;
            std::vector<Vec3> defect(current.size());
            for(size_t i=0;i<current.size();++i){
                defect[i]=next[i]-current[i];
                if(defect[i].norm2()>worst){worst=defect[i].norm2();idx=i;}
                if(!last.empty()){
                    xy+=dot(defect[i],prevDefect[i]);xx+=defect[i].norm2();yy+=prevDefect[i].norm2();
                    d1=std::max(d1,(current[i]-last[i]).norm());
                }
                if(!older.empty())d2=std::max(d2,(current[i]-older[i]).norm());
            }
            std::cout<<index<<','<<start<<','<<dt<<','<<it<<','<<f.x<<','<<f.y<<','<<f.z<<','<<err<<',';
            if(xx>0 && yy>0)std::cout<<xy/(std::sqrt(xx)*std::sqrt(yy));
            std::cout<<',';if(!last.empty())std::cout<<d1;
            std::cout<<',';if(!older.empty())std::cout<<d2;
            std::cout<<','<<idx;
            if(controls){
                std::cout<<',';
                if(recent.size()==18){
                    double d18=0.;for(size_t i=0;i<current.size();++i)d18=std::max(d18,(current[i]-recent.front()[i]).norm());
                    std::cout<<d18;recent.pop_front();
                }
                recent.push_back(current);
            }
            std::cout<<'\n';
            older=std::move(last);last=current;prevDefect=std::move(defect);
        };
        RodIterationStats stats;
        bool accepted=true;
        try{state.step(dt,{},&stats,&observe,weight);}catch(const RodIterationLimit&){accepted=false;}
        std::cerr<<std::setprecision(17)<<index<<' '<<accepted<<' '<<stats.iterations<<' '<<stats.half_updates<<' '<<stats.raw_error<<'\n';
        return accepted;
    };
    while(std::cin>>start>>dt>>expected){
        // A paired record ends the diagnostic; neither branch advances the shared state.
        if(expected==-1){
            double weight;
            if(!(std::cin>>weight))return 1;
            auto original=rod, variant=rod;
            replay(original,base_weight);
            replay(variant,weight);
            return 0;
        }
        if(replay(rod,base_weight)!=(expected!=0))return 2;
    }
    return std::cin.eof() && index>0 ? 0 : 1;
}
