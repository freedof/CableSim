#pragma once
#include "dynamics_solver/model/payout_retrieval_topology.h"
#include <algorithm>
#include <stdexcept>
#include <utility>
#include <vector>

namespace payout_test {
using namespace dynamics_solver;
struct Event {
    TopologyEventKind kind;
    double time;
    SimulationState before, after;
};

// Observe the production map at frozen time, even if the event falls inside a reporting interval.
class Observer : public LineTopology {
    PayoutRetrievalTopology inner;
public:
    std::vector<Event> events;
    double recommendedStepSize(const SolverCase& c,const SimulationState& s,double h) const override {
        return inner.recommendedStepSize(c,s,h);
    }
    bool updateActiveSet(const SolverCase& c,SimulationState& s,double h) override {return inner.updateActiveSet(c,s,h);}
    bool stageStartEvent(const SolverCase& c,const SimulationState& s,double h) override {return inner.stageStartEvent(c,s,h);}
    bool eventRefinementActive() const override {return inner.eventRefinementActive();}
    TopologyEventKind pendingEventKind() const override {return inner.pendingEventKind();}
    bool finalizeStep(const SolverCase& c,SimulationState& s,double t) override {
        const auto kind=pendingEventKind();
        if(kind==TopologyEventKind::None) return inner.finalizeStep(c,s,t);
        auto before=s;
        const bool changed=inner.finalizeStep(c,s,t);
        if(changed) events.push_back({kind,t,std::move(before),s});
        return changed;
    }
};

// Replay the accepted steps when the control does not remesh.
class ReferenceClock final : public Observer {
public:
    double dt=0.;
    double recommendedStepSize(const SolverCase&,const SimulationState&,double h) const override {
        if (!(dt>0. && dt<=h+1e-12)) throw std::runtime_error("invalid reference step");
        return std::min(dt,h);
    }
};
}
