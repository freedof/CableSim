#include "dynamics_solver/time/quadratic_retry.h"
#include <utility>

namespace dynamics_solver {
namespace {
bool attempt(QuadraticRod& rod,double t,double dt,int depth,int limit,std::vector<RodStepAttempt>& log,const RodAttemptObserver* observer){
    RodIterationStats stats;
    const auto trace=observer?(*observer)(rod,t,dt,depth):RodIterationObserver{};
    try{rod.step(dt,{},&stats,trace?&trace:nullptr);}
    catch(const RodIterationLimit&){
        log.push_back({t,dt,depth,false,stats});
        if(depth==limit)throw;
        return false;
    }
    log.push_back({t,dt,depth,true,stats});
    return true;
}
void visit(QuadraticRod& trial,double t,double dt,int depth,int limit,std::vector<RodStepAttempt>& log,const RodAttemptObserver* observer){
    if(attempt(trial,t,dt,depth,limit,log,observer))return;
    visit(trial,t,dt*.5,depth+1,limit,log,observer);
    visit(trial,t+dt*.5,dt*.5,depth+1,limit,log,observer);
}
}
void advanceQuadraticInterval(QuadraticRod& rod,double t,double dt,int limit,std::vector<RodStepAttempt>& log,const RodAttemptObserver* observer){
    if(limit<0 || limit>8)throw std::invalid_argument("quadratic retry depth must be in [0,8]");
    if(attempt(rod,t,dt,0,limit,log,observer))return;
    auto trial=rod;
    visit(trial,t,dt*.5,1,limit,log,observer);
    visit(trial,t+dt*.5,dt*.5,1,limit,log,observer);
    rod=std::move(trial);
}
}
