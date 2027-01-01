#include "dynamics_solver/time/topology_event_stabilizer.h"

#include <algorithm>
#include <cmath>
#include <exception>

#include "dynamics_solver/model/mass_properties.h"
#include "dynamics_solver/time/block_tridiagonal_solver.h"

namespace dynamics_solver {

namespace {

double smoothWeightIntegral(double value) {
    const double x = std::clamp(value, 0.0, 1.0);
    return x - x * x * x + 0.5 * x * x * x * x;
}

double averageSmoothWeight(
    double start_time,
    double end_time,
    double event_time,
    double duration) {
    if (duration <= 0.0 || end_time <= start_time) {
        return 0.0;
    }
    const double xi0 = (start_time - event_time) / duration;
    const double xi1 = (end_time - event_time) / duration;
    return duration *
           (smoothWeightIntegral(xi1) - smoothWeightIntegral(xi0)) /
           (end_time - start_time);
}

double correctionDuration(
    const SolverCase& cfg,
    const SimulationState& state) {
    if (cfg.line.EA <= 0.0 || cfg.line.mass_per_length <= 0.0 ||
        cfg.payout_event_residual_smoothing_periods <= 0.0) {
        return 0.0;
    }
    const double nominal_length =
        state.rest_length.size() > 1
            ? state.rest_length[1]
            : std::max(cfg.ds, 0.0);
    if (nominal_length <= 0.0) {
        return 0.0;
    }
    const double wave_speed =
        std::sqrt(cfg.line.EA / cfg.line.mass_per_length);
    return cfg.payout_event_residual_smoothing_periods *
           2.0 * nominal_length / wave_speed;
}

void clearCorrectionDiagnostics(SolverDiagnostics& diagnostics) {
    diagnostics.topology_event_correction_active = false;
    diagnostics.topology_event_correction_duration = 0.0;
    diagnostics.topology_event_correction_remaining_time = 0.0;
    diagnostics.topology_event_correction_initial_max_force = 0.0;
    diagnostics.topology_event_correction_current_max_force = 0.0;
    diagnostics.topology_event_correction_net_force = 0.0;
    diagnostics.topology_event_correction_impulse = 0.0;
    diagnostics.topology_event_correction_work = 0.0;
}

}  // namespace

void TopologyEventStabilizer::begin(
    const SolverCase& cfg,
    const SimulationState& state,
    const ForceBuffer& assembled_forces,
    double event_time,
    SolverDiagnostics& diagnostics) {
    initial_correction_.resize(state.nodeCount());
    initial_correction_.clear();
    start_time_ = event_time;
    duration_ = 0.0;
    cumulative_impulse_ = 0.0;
    cumulative_work_ = 0.0;
    clearCorrectionDiagnostics(diagnostics);

    if (!cfg.payout_event_residual_smoothing_enabled ||
        state.nodeCount() < 2 ||
        assembled_forces.values.size() != state.nodeCount()) {
        return;
    }

    duration_ = correctionDuration(cfg, state);
    if (duration_ <= 0.0) {
        return;
    }

    const std::size_t first = 1;
    const std::size_t last =
        std::min<std::size_t>(3, state.nodeCount() - 1);
    Mat3 local_mass_sum;
    Vec3 mass_weighted_acceleration_difference{};
    for (std::size_t i = first; i <= last; ++i) {
        if (state.active[i] == 0 || state.constrained[i] != 0) {
            continue;
        }
        const Vec3 force_acceleration =
            applyInverseMass(state, i, assembled_forces.values[i]);
        const Vec3 acceleration_difference =
            state.acceleration[i] - force_acceleration;
        local_mass_sum += state.mass_matrix[i];
        mass_weighted_acceleration_difference +=
            state.mass_matrix[i] * acceleration_difference;
    }

    Vec3 mean_acceleration_difference{};
    try {
        mean_acceleration_difference =
            inverse(local_mass_sum) *
            mass_weighted_acceleration_difference;
    } catch (const std::exception&) {
        duration_ = 0.0;
        return;
    }

    Vec3 net_force{};
    double max_force = 0.0;
    for (std::size_t i = first; i <= last; ++i) {
        if (state.active[i] == 0 || state.constrained[i] != 0) {
            continue;
        }
        const Vec3 force_acceleration =
            applyInverseMass(state, i, assembled_forces.values[i]);
        const Vec3 relative_difference =
            state.acceleration[i] -
            force_acceleration -
            mean_acceleration_difference;
        const Vec3 correction =
            state.mass_matrix[i] * relative_difference;
        initial_correction_.values[i] = correction;
        net_force += correction;
        max_force = std::max(max_force, correction.norm());
    }

    if (max_force <= 0.0) {
        duration_ = 0.0;
        return;
    }

    diagnostics.topology_event_correction_active = true;
    diagnostics.topology_event_correction_duration = duration_;
    diagnostics.topology_event_correction_remaining_time = duration_;
    diagnostics.topology_event_correction_initial_max_force = max_force;
    diagnostics.topology_event_correction_current_max_force = max_force;
    diagnostics.topology_event_correction_net_force = net_force.norm();
}

void TopologyEventStabilizer::addForces(
    const SimulationState& state,
    double time,
    double dt,
    ForceBuffer& forces,
    SolverDiagnostics& diagnostics) {
    if (!active(time) || dt <= 0.0 ||
        forces.values.size() != initial_correction_.values.size()) {
        diagnostics.topology_event_correction_active = false;
        diagnostics.topology_event_correction_current_max_force = 0.0;
        diagnostics.topology_event_correction_remaining_time =
            std::max(0.0, start_time_ + duration_ - time);
        return;
    }

    const double end_time = time + dt;
    const double weight =
        averageSmoothWeight(
            time,
            end_time,
            start_time_,
            duration_);
    Vec3 net_force{};
    double max_force = 0.0;
    double impulse = 0.0;
    double work = 0.0;
    for (std::size_t i = 0; i < forces.values.size(); ++i) {
        const Vec3 correction = initial_correction_.values[i] * weight;
        forces.values[i] += correction;
        net_force += correction;
        max_force = std::max(max_force, correction.norm());
        impulse += correction.norm() * dt;
        work += dot(correction, state.velocity[i]) * dt;
    }

    cumulative_impulse_ += impulse;
    cumulative_work_ += work;
    diagnostics.topology_event_correction_active =
        end_time < start_time_ + duration_ - 1e-14;
    diagnostics.topology_event_correction_remaining_time =
        std::max(0.0, start_time_ + duration_ - end_time);
    diagnostics.topology_event_correction_current_max_force = max_force;
    diagnostics.topology_event_correction_net_force = net_force.norm();
    diagnostics.topology_event_correction_impulse = cumulative_impulse_;
    diagnostics.topology_event_correction_work = cumulative_work_;
}

bool TopologyEventStabilizer::active(double time) const {
    return duration_ > 0.0 &&
           time < start_time_ + duration_ - 1e-14;
}

}  // namespace dynamics_solver
