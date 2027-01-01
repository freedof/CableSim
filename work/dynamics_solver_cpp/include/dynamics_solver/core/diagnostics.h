#pragma once

#include <string>
#include <vector>

#include "dynamics_solver/core/math_types.h"

namespace dynamics_solver {

enum class SolverStatus {
    Ok,
    Failed
};

enum class TopologyEventKind {
    None = 0,
    PayoutRelease = 1,
    Retrieval = 2
};

inline const char* topologyEventKindName(TopologyEventKind kind) {
    switch (kind) {
    case TopologyEventKind::PayoutRelease:
        return "payout_release";
    case TopologyEventKind::Retrieval:
        return "retrieval";
    case TopologyEventKind::None:
        break;
    }
    return "none";
}

struct AxialSolveStats {
    double residual_N = 0.;
    double tolerance_N = 0.;
    int corrections = 0;
    int range_rejections = 0;
};

struct StepResult {
    SolverStatus status = SolverStatus::Ok;
    double dt = 0.0;
    std::string message;
    AxialSolveStats axial;

    static StepResult accepted(double step_dt) {
        StepResult result;
        result.status = SolverStatus::Ok;
        result.dt = step_dt;
        return result;
    }
};

struct EquilibriumDiagnostics {
    int iterations = 0;
    int worst_dof = 0;
    double max_residual_N = 0.;
    double balance_error_N = 0.;
    double max_update_m = 0.;
    Vec3 support_reaction;
};

struct SolverDiagnostics {
    int step_count = 0;
    EquilibriumDiagnostics equilibrium;
    int kinematics_recompute_count = 0;
    int boundary_sync_count = 0;
    int integrator_step_count = 0;
    int topology_refined_step_count = 0;
    double last_dt = 0.0;
    double min_dt = 0.0;
    bool topology_event_refinement_active = false;
    int topology_event_count = 0;
    TopologyEventKind last_topology_event_kind = TopologyEventKind::None;
    double topology_event_time = -1.0;
    std::string release_split_result = "none";
    double release_split_shift = 0.0;
    double release_parent_tension = 0.0;
    double release_near_tension = 0.0;
    double release_far_tension = 0.0;
    double retrieval_near_tension = 0.0;
    double retrieval_far_tension = 0.0;
    double retrieval_merged_tension = 0.0;
    int tension_control_updates = 0;
    double control_sample_time = 0, control_sample_tension = 0, control_filtered_tension = 0;
    double control_speed_command = 0, control_integral = 0;
    bool control_limited = false;
    double topology_event_inertial_mass_before = 0.0;
    double topology_event_inertial_mass_after = 0.0;
    double topology_event_inertial_mass_jump = 0.0;
    Vec3 topology_event_momentum_before{};
    Vec3 topology_event_momentum_after{};
    Vec3 topology_event_momentum_jump{};
    double topology_event_kinetic_energy_before = 0.0;
    double topology_event_kinetic_energy_after = 0.0;
    double topology_event_kinetic_energy_jump = 0.0;
    double topology_event_elastic_energy_before = 0.0;
    double topology_event_elastic_energy_after = 0.0;
    double topology_event_elastic_energy_jump = 0.0;
    double event_bending_energy_before = 0.;
    double event_bending_energy_after = 0.;
    double topology_event_wet_weight_potential_before = 0.0;
    double topology_event_wet_weight_potential_after = 0.0;
    double topology_event_wet_weight_potential_jump = 0.0;
    double topology_event_tracked_energy_before = 0.0;
    double topology_event_tracked_energy_after = 0.0;
    double topology_event_tracked_energy_jump = 0.0;
    double topology_event_residual_before_max = 0.0;
    double topology_event_mapped_residual_after_max = 0.0;
    double topology_event_local_mapped_residual_after_max = 0.0;
    double topology_event_force_acceleration_jump_max = 0.0;
    double topology_event_first_strain_rate_before = 0.0;
    double topology_event_first_strain_rate_after = 0.0;
    double topology_event_second_strain_rate_after = 0.0;
    Vec3 topology_event_material_momentum_jump{};
    double topology_event_material_mass_jump = 0.0;
    Vec3 topology_event_water_momentum_jump{};
    double topology_event_water_kinetic_energy_jump = 0.0;
    double topology_event_material_kinetic_energy_jump = 0.0;
    bool material_balance_initialized = false;
    Vec3 material_initial_momentum{}, material_momentum{}, material_external_impulse{};
    double material_initial_energy = 0.0;
    double material_energy = 0.0;
    double material_external_work = 0.0;
    double material_momentum_balance_error = 0.0;
    double material_energy_balance_error = 0.0;
    Vec3 consistent_water_momentum{};
    double consistent_water_kinetic_energy = 0.0;
    bool topology_event_correction_active = false;
    double topology_event_correction_duration = 0.0;
    double topology_event_correction_remaining_time = 0.0;
    double topology_event_correction_initial_max_force = 0.0;
    double topology_event_correction_current_max_force = 0.0;
    double topology_event_correction_net_force = 0.0;
    double topology_event_correction_impulse = 0.0;
    double topology_event_correction_work = 0.0;
    std::vector<std::string> events;
    AxialSolveStats axial;
};

}  // namespace dynamics_solver
