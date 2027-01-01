#pragma once
#include "observed_payout_topology.h"
#include <array>

void checkRetrievalLocalDt(const dynamics_solver::SolverCase& cfg,const payout_test::Event& event,
                           const dynamics_solver::SimulationState& accepted,
                           const std::array<int,2>& ids,const std::vector<double>& endTimes,
                           const std::array<double,2>& uninterruptedPeaks);
