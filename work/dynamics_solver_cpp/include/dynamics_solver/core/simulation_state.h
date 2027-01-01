#pragma once

#include <cstdint>
#include <memory>
#include <string>
#include <vector>

#include "dynamics_solver/core/math_types.h"

namespace dynamics_solver {

class AxialForceCurve;

// Fixed material interfaces do not move during Newton trials or rollback.
struct SectionAxialLaws {
    std::vector<std::size_t> edge_section;
    std::vector<std::shared_ptr<const AxialForceCurve>> curves;
};

struct SimulationState {
    double time = 0.0;

    std::vector<double> s;
    // Stable attachment identity, initially equal to the input node index.
    // ID 0 denotes the geometric inlet; released nodes get fresh IDs.
    std::vector<int> node_id;
    int next_node_id = 0;
    std::size_t initial_node_count = 0;
    std::vector<Vec3> position;
    std::vector<Vec3> velocity;
    std::vector<Vec3> acceleration;
    std::vector<Vec3> force;
    std::vector<Vec3> bending_force;
    std::vector<Vec3> contact_force;
    std::vector<Vec3> contact_normal_force;
    std::vector<Vec3> contact_friction_force;
    std::vector<Vec3> contact_tangent_drive_force;
    std::vector<double> contact_penetration;
    std::vector<double> contact_tangent_speed;
    std::vector<double> contact_friction_utilization;
    std::vector<std::uint8_t> contact_sticking;
    std::vector<std::uint8_t> contact_slipping;
    std::vector<std::uint8_t> contact_mode;
    std::vector<Vec3> contact_stick_anchor;

    std::vector<double> mass_inertia;
    std::vector<double> mass_gravity;
    std::vector<double> inverse_mass;
    std::vector<Mat3> mass_matrix;
    std::vector<Mat3> inverse_mass_matrix;
    std::vector<double> added_mass_normal;
    std::vector<double> added_mass_tangential;
    std::vector<double> representative_length;
    std::vector<std::uint8_t> constrained;
    std::vector<Vec3> constrained_displacement;
    std::vector<Vec3> constrained_step_acceleration;
    std::vector<std::uint8_t> active;

    std::vector<int> edge_i;
    std::vector<int> edge_j;
    std::vector<double> rest_length;
    std::vector<double> edge_EA;
    std::shared_ptr<const SectionAxialLaws> section_axial_laws;
    std::vector<double> edge_mass_per_length;  // Empty for the legacy uniform line.
    std::vector<double> edge_EI;
    std::vector<double> edge_diameter;
    std::vector<double> edge_Cd_n;
    std::vector<double> edge_Cd_t;
    std::vector<double> edge_Ca_n;
    std::vector<double> edge_Ca_t;
    std::vector<double> edge_damping_per_length;
    std::vector<double> edge_wet_weight_per_length;
    std::vector<double> edge_length;
    std::vector<Vec3> edge_tangent;

    std::vector<double> tension;
    std::vector<double> strain;
    std::vector<double> curvature;

    std::vector<double> edge_twist;
    std::vector<double> edge_twist_rate;
    std::vector<double> edge_lambda_length;

    double payout_deployed_length = 0.0;
    double payout_initial_deployed_length = 0.0;  // Invariant across topology events and snapshot restarts.
    double payout_speed = 0.0;
    double payout_first_edge_rest_length = 0.0;
    double payout_min_first_edge_length = 0.0;
    std::uint8_t payout_first_edge_at_min = 0;
    std::uint8_t payout_first_edge_at_max = 0;
    int payout_node_release_count = 0;
    int payout_node_retrieval_count = 0;
    int fairlead_window_splits = 0;
    int fairlead_window_merges = 0;
    std::string last_retrieval_merge = "none";
    double last_retrieval_direct_extension = 0.0;
    double payout_last_topology_event_time = -1.0;

    bool kinematics_dirty = true;
    std::uint64_t state_version = 0;
    std::uint64_t kinematics_version = 0;

    std::size_t nodeCount() const {
        return position.size();
    }

    std::size_t edgeCount() const {
        return edge_i.size();
    }

    std::size_t nodeIndexForInitialId(int id) const {
        if (id < 0 || static_cast<std::size_t>(id) >= initial_node_count) return nodeCount();
        for (std::size_t i = 0; i < node_id.size(); ++i) {
            if (node_id[i] == id) return i;
        }
        return nodeCount();
    }

    void resizeNodes(std::size_t count) {
        s.assign(count, 0.0);
        node_id.resize(count);
        for (std::size_t i = 0; i < count; ++i) node_id[i] = static_cast<int>(i);
        next_node_id = static_cast<int>(count);
        initial_node_count = count;
        position.assign(count, {});
        velocity.assign(count, {});
        acceleration.assign(count, {});
        force.assign(count, {});
        bending_force.assign(count, {});
        contact_force.assign(count, {});
        contact_normal_force.assign(count, {});
        contact_friction_force.assign(count, {});
        contact_tangent_drive_force.assign(count, {});
        contact_penetration.assign(count, 0.0);
        contact_tangent_speed.assign(count, 0.0);
        contact_friction_utilization.assign(count, 0.0);
        contact_sticking.assign(count, 0);
        contact_slipping.assign(count, 0);
        contact_mode.assign(count, 0);
        contact_stick_anchor.assign(count, {});
        mass_inertia.assign(count, 0.0);
        mass_gravity.assign(count, 0.0);
        inverse_mass.assign(count, 0.0);
        mass_matrix.assign(count, {});
        inverse_mass_matrix.assign(count, {});
        added_mass_normal.assign(count, 0.0);
        added_mass_tangential.assign(count, 0.0);
        representative_length.assign(count, 0.0);
        constrained.assign(count, 0);
        constrained_displacement.assign(count, {});
        constrained_step_acceleration.assign(count, {});
        active.assign(count, 1);
        markKinematicsDirty();
    }

    void resizeEdges(std::size_t count) {
        edge_i.assign(count, 0);
        edge_j.assign(count, 0);
        rest_length.assign(count, 0.0);
        edge_EA.assign(count, 0.0);
        section_axial_laws.reset();
        edge_mass_per_length.clear();
        edge_EI.assign(count, 0.0);
        edge_diameter.assign(count, 0.0);
        edge_Cd_n.assign(count, 0.0);
        edge_Cd_t.assign(count, 0.0);
        edge_Ca_n.assign(count, 0.0);
        edge_Ca_t.assign(count, 0.0);
        edge_damping_per_length.assign(count, 0.0);
        edge_wet_weight_per_length.assign(count, 0.0);
        edge_length.assign(count, 0.0);
        edge_tangent.assign(count, {});
        tension.assign(count, 0.0);
        strain.assign(count, 0.0);
        curvature.assign(nodeCount(), 0.0);
        edge_twist.assign(count, 0.0);
        edge_twist_rate.assign(count, 0.0);
        edge_lambda_length.assign(count, 0.0);
        markKinematicsDirty();
    }

    void markKinematicsDirty() {
        kinematics_dirty = true;
        ++state_version;
    }
};

}  // namespace dynamics_solver
