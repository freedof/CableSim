#pragma once

#include <cmath>
#include <stdexcept>
#include "dynamics_solver/core/force_buffer.h"
#include "dynamics_solver/model/line_inertia.h"
#include "dynamics_solver/model/straight_axial.h"

namespace dynamics_solver {

// Start from the equal-strain split. Trial assemblies must not alter the accepted
// state if either child goes slack or the local solve cannot be completed.
template<class Assemble>
const char* balanceReleaseSplit(const SolverCase& cfg, SimulationState& state,
                                double time, ForceBuffer& total, double& shift,
                                const Assemble& assemble) {
    if (state.edgeCount() < 2 || state.constrained[1] || !state.active[1] ||
        !(state.rest_length[0] > 0 && state.rest_length[1] > 0 &&
          state.edge_EA[0] > 0 && state.edge_EA[0] == state.edge_EA[1]) ||
        (state.edge_tangent[0] - state.edge_tangent[1]).norm() > 1e-10)
        return "fallback-geometry-or-stiffness";
    const Vec3 t = normalized(state.position[2] - state.position[0]);
    auto trial = state;
    const ForceBuffer* forces = &total;
    ForceBuffer trial_forces;
    double delta = 0.0;
    for (int it=0; it<6; ++it) {
        if (!(trial.strain[0] > 0 && trial.strain[1] > 0))
            return "fallback-slack";
        const auto inertia = assembleLineInertia(cfg, trial, time);
        const auto ma = inertia.apply(trial.acceleration);
        const double residual = dot(ma[1] + inertia.transport[1] - forces->values[1], t);
        if (!std::isfinite(residual)) throw std::runtime_error("nonfinite release split residual");
        if (std::abs(residual) < 1e-10) {
            if (it == 0) return "already-balanced";
            state.position[1] = trial.position[1];
            state.markKinematicsDirty();
            total = assemble(state);
            shift = delta;
            return "load-balanced";
        }
        const double stiffness = edgeAxialResponse(cfg, trial, 0).tangent / trial.rest_length[0] +
                                 edgeAxialResponse(cfg, trial, 1).tangent / trial.rest_length[1];
        delta -= residual/stiffness;
        trial.position[1] = state.position[1] + t*delta;
        if (dot(trial.position[1]-state.position[0],t) <= 0 ||
            dot(state.position[2]-trial.position[1],t) <= 0)
            return "fallback-outside-parent";
        trial.markKinematicsDirty();
        trial_forces = assemble(trial);
        forces = &trial_forces;
    }
    return "fallback-not-converged";
}

}  // namespace dynamics_solver
