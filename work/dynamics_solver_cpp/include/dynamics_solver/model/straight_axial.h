#pragma once

#include "dynamics_solver/core/force_buffer.h"
#include "dynamics_solver/core/simulation_state.h"
#include "dynamics_solver/model/axial_force_curve.h"

namespace dynamics_solver {

struct EdgeStrainOutOfRange : std::out_of_range {
    using std::out_of_range::out_of_range;
};

inline const AxialForceCurve* edgeAxialCurve(const SolverCase& cfg, const SimulationState& state, std::size_t e) {
    const auto& laws = state.section_axial_laws;
    if (!laws) return cfg.line.axial_curve.get();
    // A null entry is an explicit constant EA, not a fallback to the base table.
    return laws->curves[laws->edge_section[e]].get();
}

inline AxialResponse edgeAxialResponse(const SolverCase& cfg, const SimulationState& state, std::size_t e) {
    if (const auto* curve = edgeAxialCurve(cfg,state,e)) {
        try {
            return evaluateAxialMaterial(*curve, state.strain[e]);
        } catch (const std::out_of_range& ex) {
            std::string label = "line.EA";
            if (state.section_axial_laws) {
                const auto index = state.section_axial_laws->edge_section[e];
                label += " section=" + std::to_string(index) + " material=" + cfg.sections.at(index).material;
            }
            throw EdgeStrainOutOfRange(label + " edge=" + std::to_string(e) + ": " + ex.what());
        }
    }
    return evaluateAxialMaterial(state.edge_EA[e], state.strain[e], compressionRatio(cfg));
}

inline double straightAxialEnergy(const SolverCase& cfg, const SimulationState& state) {
    double energy = 0.;
    for (std::size_t e = 0; e < state.edgeCount(); ++e)
        energy += state.rest_length[e] * edgeAxialResponse(cfg, state, e).energy_density;
    return energy;
}

// Kinematics must be current. Diagnostics alone must not add forces a second time.
inline void updateStraightAxial(const SolverCase& cfg, SimulationState& state, ForceBuffer* forces = nullptr) {
    for (std::size_t e = 0; e < state.edgeCount(); ++e) {
        const auto response = edgeAxialResponse(cfg, state, e);
        state.tension[e] = tensionDiagnostic(cfg, response.force);
        if (forces) {
            const Vec3 f = state.edge_tangent[e] * response.force;
            forces->values[static_cast<std::size_t>(state.edge_i[e])] += f;
            forces->values[static_cast<std::size_t>(state.edge_j[e])] -= f;
        }
    }
}

}  // namespace dynamics_solver
