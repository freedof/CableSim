#pragma once
#include "dynamics_solver/core/solver_case.h"
#include "dynamics_solver/model/quadratic_rod.h"
#include <filesystem>

void runFixedWetRod(const dynamics_solver::SolverCase&,bool bilinear,dynamics_solver::RodAxialStrain,int stride,
                    const std::filesystem::path& input,const std::filesystem::path& out,bool preview);
