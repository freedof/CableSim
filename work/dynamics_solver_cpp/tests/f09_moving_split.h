#pragma once

#include "dynamics_solver/core/simulation_state.h"
#include "dynamics_solver/core/solver_case.h"
#include <string>
#include <vector>

std::vector<dynamics_solver::SimulationState> f09Approach(const dynamics_solver::SolverCase& cfg,
    const dynamics_solver::SimulationState& initial,double dt,double duration);

void verifyMovingSplit(const dynamics_solver::SolverCase& cfg, const dynamics_solver::SimulationState& pre,
                       const dynamics_solver::SimulationState& direct, const dynamics_solver::Vec3& arc,
                       const std::string& tracePath);

void verifyMaterialReference(const dynamics_solver::SolverCase& cfg, const dynamics_solver::SimulationState& pre,
                             const dynamics_solver::SimulationState& mapped, const dynamics_solver::Vec3& arc,
                             const dynamics_solver::SimulationState& fine, double dt, const std::string& path,
                             const std::string& replayDir = {},
                             const std::vector<dynamics_solver::SimulationState>& approach = {});
