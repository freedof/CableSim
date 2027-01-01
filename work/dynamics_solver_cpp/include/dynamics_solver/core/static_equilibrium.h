#pragma once

#include "dynamics_solver/core/diagnostics.h"
#include "dynamics_solver/core/solver_case.h"

#include <functional>

namespace dynamics_solver {

// One constrained point (index zero). Both nodal and spline coordinates
// use this interface. Loads must have a two-neighbour stencil or narrower.
struct StaticForces {
    std::vector<Vec3> external;
    std::vector<Vec3> total;
};

using StaticAssembly = std::function<StaticForces(const std::vector<Vec3>&)>;

EquilibriumDiagnostics solveStaticEquilibrium(
    const StaticInitialization& options, std::vector<Vec3>& positions,
    const std::vector<double>& stations, const StaticAssembly& evaluate,
    bool use_load_predictor);

}  // namespace dynamics_solver
