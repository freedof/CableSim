#pragma once

#include "dynamics_solver/model/quadratic_rod.h"

namespace dynamics_solver {
struct RodStepAttempt {
    double start,dt;
    int depth;
    bool accepted;
    RodIterationStats stats;
};

// Always try the original interval first. On failure neither partial progress
// nor a topology change is committed. The caller provides event-free intervals.
using RodAttemptObserver = std::function<RodIterationObserver(const QuadraticRod&,double,double,int)>;
void advanceQuadraticInterval(QuadraticRod& rod,double start,double dt,int max_halvings,
                              std::vector<RodStepAttempt>& attempts,const RodAttemptObserver* observer=nullptr);
}
