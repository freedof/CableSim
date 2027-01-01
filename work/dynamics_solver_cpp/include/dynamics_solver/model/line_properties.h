#pragma once

#include "dynamics_solver/core/simulation_state.h"

namespace dynamics_solver {

// Integrate each incident half-edge separately at a material interface.
inline double nodalIntegral(const SimulationState& s, const std::vector<double>& values, std::size_t i) {
    if (i == 0 || i == s.edgeCount() || values[i-1] == values[i])
        return values[i ? i-1 : 0] * s.representative_length[i];
    return 0.5 * (s.rest_length[i-1]*values[i-1] + s.rest_length[i]*values[i]);
}

inline double hingeRigidity(const SimulationState& s, std::size_t i) {
    const double a=s.edge_EI[i-1], b=s.edge_EI[i];
    if (a==b || s.edge_mass_per_length.empty()) return 0.5*(a+b);
    // Two half-edges carry the same moment; their rotational compliances add.
    if (a==0 || b==0) return 0;
    const double l=s.rest_length[i-1], r=s.rest_length[i];
    return (l+r)/(l/a+r/b);
}

}  // namespace dynamics_solver
