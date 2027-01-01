#include "dynamics_solver/model/fixed_length_topology.h"
#include "dynamics_solver/model/uniform_property_field.h"
#include "dynamics_solver/physics/prescribed_tow_point_boundary.h"

#include <algorithm>
#include <cmath>
#include <stdexcept>

namespace dynamics_solver {

namespace {
Vec3 initialDirection(const SolverCase& cfg) {
    switch (cfg.initial_geometry) {
    case InitialGeometryKind::HorizontalX:
        return {1.0, 0.0, 0.0};
    case InitialGeometryKind::VerticalDown:
        return {0.0, 0.0, -1.0};
    case InitialGeometryKind::Polyline:
        return {};
    }
    return {1.0, 0.0, 0.0};
}
}  // namespace

bool FixedLengthTopology::updateActiveSet(
    const SolverCase&,
    SimulationState&,
    double) {
    return false;
}

SimulationState makeFixedLengthInitialState(const SolverCase& cfg) {
    const bool imported = cfg.initial_geometry == InitialGeometryKind::Polyline;
    const auto& points = cfg.initial_positions;
    const auto& intervals = cfg.initial_rest_lengths;
    if (!intervals.empty() && (!imported || cfg.initial_unstrained || intervals.size() + 1 != points.size()))
        throw std::invalid_argument("invalid polyline rest_lengths");
    if (!imported && !points.empty())
        throw std::invalid_argument("initial positions require polyline geometry");
    if (imported) {
        if (points.size() < 2 || points.size() > 100001)
            throw std::invalid_argument("polyline requires 2 to 100001 positions");
        if (cfg.boundary != BoundaryConditionKind::FixedPoint ||
            cfg.tow_point_motion != TowPointMotionKind::Fixed || cfg.initial_tip_offset.norm() != 0.0)
            throw std::invalid_argument("polyline requires a fixed tow point and no tip offset");
        if ((points.front() - cfg.tow_point_position).norm() != 0.0)
            throw std::invalid_argument("first polyline position must match the tow point");
        if (!std::isfinite(cfg.line_length) || !std::isfinite(cfg.ds) || cfg.ds <= 0.0 || cfg.line_length <= 0.0)
            throw std::invalid_argument("polyline requires positive finite line_length and ds");
    }
    // Imported points already define the discretization. ds is not a second meshing instruction.
    const int edge_count = imported ? static_cast<int>(points.size()) - 1 :
        std::max(1, static_cast<int>(std::ceil(cfg.line_length / cfg.ds)));
    const int node_count = edge_count + 1;
    const double rest = cfg.line_length / static_cast<double>(edge_count);

    SimulationState state;
    state.resizeNodes(static_cast<std::size_t>(node_count));
    state.resizeEdges(static_cast<std::size_t>(edge_count));
    std::fill(state.rest_length.begin(), state.rest_length.end(), rest);
    if (imported) {
        double total = 0.0;
        for (std::size_t i = 0; i + 1 < points.size(); ++i) {
            const double chord = (points[i + 1] - points[i]).norm();
            if (!std::isfinite(chord) || chord <= 1e-12 || chord > cfg.ds * (1.0 + 1e-10))
                throw std::invalid_argument("invalid polyline chord or chord exceeds ds");
            if (cfg.initial_unstrained) state.rest_length[i] = chord;
            else if (!intervals.empty()) state.rest_length[i] = intervals[i];
            if (state.rest_length[i] <= 1e-12 || !(total + state.rest_length[i] > total))
                throw std::invalid_argument("invalid polyline material interval");
            total += state.rest_length[i];
        }
        if (!std::isfinite(total) || std::abs(total - cfg.line_length) > cfg.line_length * 1e-10)
            throw std::invalid_argument("polyline rest lengths do not match line_length");
    }

    const Vec3 direction = initialDirection(cfg);
    const auto anchor=initialCableAnchor(cfg);
    state.velocity.front()=anchor.velocity;
    state.acceleration.front()=anchor.acceleration;

    double station = 0.0;
    for (int i = 0; i < node_count; ++i) {
        const double s = imported ? station : static_cast<double>(i) * rest;
        const double tip_fraction =
            cfg.line_length > 1e-12 ? std::clamp(s / cfg.line_length, 0.0, 1.0) : 0.0;
        state.s[static_cast<std::size_t>(i)] = s;
        state.position[static_cast<std::size_t>(i)] = imported ? points[i] :
            anchor.position + direction * s + cfg.initial_tip_offset * tip_fraction;
        state.active[static_cast<std::size_t>(i)] = 1;

        double representative = rest;
        if (imported) {
            const double left = i > 0 ? state.rest_length[i-1] : 0.0;
            const double right = i < edge_count ? state.rest_length[i] : 0.0;
            representative = 0.5 * (left + right);
            station += right;
        } else if (i == 0 || i == node_count - 1) {
            representative *= 0.5;
        }
        state.representative_length[static_cast<std::size_t>(i)] = representative;
        state.mass_inertia[static_cast<std::size_t>(i)] = cfg.line.mass_per_length * representative;
        state.mass_gravity[static_cast<std::size_t>(i)] = cfg.line.mass_per_length * representative;
        state.inverse_mass[static_cast<std::size_t>(i)] =
            state.mass_inertia[static_cast<std::size_t>(i)] > 0.0
                ? 1.0 / state.mass_inertia[static_cast<std::size_t>(i)]
                : 0.0;
        state.mass_matrix[static_cast<std::size_t>(i)] =
            Mat3::identity(state.mass_inertia[static_cast<std::size_t>(i)]);
        state.inverse_mass_matrix[static_cast<std::size_t>(i)] =
            Mat3::identity(state.inverse_mass[static_cast<std::size_t>(i)]);
    }

    for (int e = 0; e < edge_count; ++e) {
        const auto idx = static_cast<std::size_t>(e);
        state.edge_i[idx] = e;
        state.edge_j[idx] = e + 1;
        state.edge_diameter[idx] = cfg.line.diameter;
        state.edge_Ca_n[idx] = cfg.line.added_mass_enabled ? cfg.line.Ca_n : 0.0;
        state.edge_Ca_t[idx] = cfg.line.added_mass_enabled ? cfg.line.Ca_t : 0.0;
        const Vec3 edge = state.position[static_cast<std::size_t>(e + 1)] -
                          state.position[static_cast<std::size_t>(e)];
        state.edge_length[idx] = edge.norm();
        state.edge_tangent[idx] = normalized(edge);
        state.strain[idx] = imported ? (state.edge_length[idx] - state.rest_length[idx]) / state.rest_length[idx] : 0.0;
    }

    state.payout_deployed_length = cfg.line_length;
    state.payout_speed = 0.0;
    state.payout_first_edge_rest_length = state.rest_length.empty() ? 0.0 : state.rest_length[0];
    state.payout_min_first_edge_length = 0.0;
    state.payout_first_edge_at_min = 0;
    state.payout_first_edge_at_max = state.rest_length.empty() ? 0 : 1;
    state.payout_node_release_count = 0;
    state.payout_node_retrieval_count = 0;
    state.payout_last_topology_event_time = -1.0;

    if (!cfg.sections.empty() || !cfg.materials.empty()) initializeMaterialSections(cfg, state);
    state.markKinematicsDirty();
    return state;
}

}  // namespace dynamics_solver

