#include "dynamics_solver/core/piecewise_linear.h"
#include "dynamics_solver/physics/basic_force_models.h"
#include "dynamics_solver/model/line_inertia.h"
#include "dynamics_solver/model/line_properties.h"

#include <algorithm>
#include <cmath>
#include <stdexcept>
#include <utility>

namespace dynamics_solver {

namespace {
constexpr double kPi = 3.141592653589793238462643383279502884;

Vec3 tangentAtNode(const SimulationState& state, std::size_t i) {
    if (state.nodeCount() < 2) {
        return {};
    }
    if (i == 0) {
        return normalized(state.position[1] - state.position[0]);
    }
    if (i + 1 == state.nodeCount()) {
        return normalized(state.position[i] - state.position[i - 1]);
    }
    return normalized(state.position[i + 1] - state.position[i - 1]);
}

double edgeAverage(const std::vector<double>& values, std::size_t node) {
    double sum = 0.0;
    int count = 0;
    if (node > 0 && node - 1 < values.size()) {
        sum += values[node - 1];
        count += 1;
    }
    if (node < values.size()) {
        sum += values[node];
        count += 1;
    }
    return count > 0 ? sum / static_cast<double>(count) : 0.0;
}

bool nodeCanReceiveForce(const SimulationState& state, std::size_t node) {
    return node < state.nodeCount() && node < state.active.size() && state.active[node] != 0;
}

double overlapLength(double a0, double a1, double b0, double b1) {
    const double lo = std::max(a0, b0);
    const double hi = std::min(a1, b1);
    return std::max(0.0, hi - lo);
}

std::pair<double, double> representativeInterval(const SolverCase& cfg, const SimulationState& state, std::size_t node) {
    if (state.nodeCount() == 0) {
        return {0.0, 0.0};
    }
    if (state.nodeCount() == 1) {
        return {0.0, cfg.line_length};
    }
    const double left = node == 0 ? state.s.front() : 0.5 * (state.s[node - 1] + state.s[node]);
    const double right = node + 1 == state.nodeCount()
        ? state.s.back()
        : 0.5 * (state.s[node] + state.s[node + 1]);
    return {std::min(left, right), std::max(left, right)};
}

void addNodalExternalForces(
    const SolverCase& cfg,
    const SimulationState& state,
    ForceBuffer& forces,
    ExternalLoadSummary* summary) {
    for (const NodalForceSpec& spec : cfg.nodal_forces) {
        if (spec.node < 0) {
            continue;
        }
        const std::size_t node = state.nodeIndexForInitialId(spec.node);
        if (nodeCanReceiveForce(state, node) && node < forces.values.size()) {
            const Vec3 force = spec.force * evaluateLoadTimeScale(spec.time_function, state.time);
            forces.values[node] += force;
            if (summary != nullptr) {
                summary->nodal_total += force;
                summary->max_nodal_force = std::max(summary->max_nodal_force, force.norm());
            }
        }
    }
}

void addArcLengthDistributedForces(
    const SolverCase& cfg,
    const SimulationState& state,
    ForceBuffer& forces,
    ExternalLoadSummary* summary) {
    for (const DistributedForceSpec& spec : cfg.distributed_forces) {
        double offset = 0.0;
        if (spec.reference == DistributedForceReference::Material &&
            cfg.topology == TopologyMode::PayoutRetrieval && !state.s.empty()) {
            if (!(state.payout_initial_deployed_length > 0.0))
                throw std::logic_error("material load requires the initial deployed reference length");
            // The free tip is the same material end, even after insertion or removal at the inlet.
            offset = state.s.back() - state.payout_initial_deployed_length;
        }
        const double s0 = std::min(spec.s0, spec.s1) + offset;
        const double s1 = std::max(spec.s0, spec.s1) + offset;
        if (s1 <= s0) {
            continue;
        }
        for (std::size_t i = 0; i < state.nodeCount() && i < forces.values.size(); ++i) {
            if (!nodeCanReceiveForce(state, i)) {
                continue;
            }
            const auto interval = representativeInterval(cfg, state, i);
            const double overlap = overlapLength(interval.first, interval.second, s0, s1);
            if (overlap > 0.0) {
                const Vec3 force =
                    spec.force_per_length * (overlap * evaluateLoadTimeScale(spec.time_function, state.time));
                forces.values[i] += force;
                if (summary != nullptr) {
                    summary->distributed_total += force;
                    summary->max_distributed_force = std::max(summary->max_distributed_force, force.norm());
                }
            }
        }
    }
}

void addSpringDamperForces(
    const SolverCase& cfg,
    const SimulationState& state,
    ForceBuffer& forces,
    ExternalLoadSummary* summary) {
    for (const SpringDamperSpec& spec : cfg.spring_dampers) {
        if (!std::isfinite(spec.rest_length) || spec.rest_length < 0.0) {
            throw std::invalid_argument("spring-damper rest_length must be finite and non-negative");
        }
        if (spec.node < 0) {
            continue;
        }
        const std::size_t node = state.nodeIndexForInitialId(spec.node);
        if (!nodeCanReceiveForce(state, node) || node >= forces.values.size()) {
            continue;
        }
        const Vec3 displacement = state.position[node] - spec.anchor;
        const Vec3 relative_velocity = state.velocity[node] - spec.anchor_velocity;
        const double scale = evaluateLoadTimeScale(spec.time_function, state.time);
        Vec3 elastic = displacement * (-spec.stiffness);
        if (spec.rest_length > 0.0 && spec.stiffness > 0.0 && scale != 0.0) {
            const double distance = displacement.norm();
            if (!(distance > 0.0)) {
                throw std::domain_error("spring-damper with nonzero rest_length: node coincides with anchor");
            }
            const Vec3 direction = displacement * (1.0 / distance);
            elastic = direction * (-spec.stiffness * (distance - spec.rest_length));
        }
        // The existing damper acts on the full relative velocity, including transverse motion.
        const Vec3 force = (elastic + relative_velocity * (-spec.damping)) * scale;
        forces.values[node] += force;
        if (summary != nullptr) {
            summary->spring_total += force;
            summary->max_spring_force = std::max(summary->max_spring_force, force.norm());
        }
    }
}
}  // namespace

double evaluateLoadTimeScale(const LoadTimeFunction& time_function, double time) {
    switch (time_function.kind) {
    case LoadTimeFunctionKind::PiecewiseLinear: return tableScale(time_function.points,time);
    case LoadTimeFunctionKind::Constant:
        return time_function.constant_scale;
    case LoadTimeFunctionKind::Ramp: {
        if (time_function.ramp_t1 <= time_function.ramp_t0) {
            return time >= time_function.ramp_t1 ? time_function.ramp_end_scale : time_function.ramp_start_scale;
        }
        if (time <= time_function.ramp_t0) {
            return time_function.ramp_start_scale;
        }
        if (time >= time_function.ramp_t1) {
            return time_function.ramp_end_scale;
        }
        const double alpha = (time - time_function.ramp_t0) / (time_function.ramp_t1 - time_function.ramp_t0);
        return time_function.ramp_start_scale * (1.0 - alpha) + time_function.ramp_end_scale * alpha;
    }
    case LoadTimeFunctionKind::Sinusoidal:
        return time_function.sinusoidal_offset +
               time_function.sinusoidal_amplitude *
                   std::sin(2.0 * kPi * time_function.sinusoidal_frequency_hz * time +
                            time_function.sinusoidal_phase);
    }
    return 1.0;
}

void WetWeightForce::addForces(
    const SolverCase&,
    const SimulationState& state,
    const EnvironmentField&,
    ForceBuffer& forces) {
    for (std::size_t i = 0; i < state.nodeCount(); ++i) {
        forces.values[i].z -= state.edge_mass_per_length.empty() ?
            edgeAverage(state.edge_wet_weight_per_length, i)*state.representative_length[i] :
            nodalIntegral(state,state.edge_wet_weight_per_length,i);
    }
}

void LinearDampingForce::addForces(
    const SolverCase& cfg,
    const SimulationState& state,
    const EnvironmentField&,
    ForceBuffer& forces) {
    for (std::size_t i = 0; i < state.nodeCount(); ++i) {
        const double damping = state.edge_mass_per_length.empty() ?
            edgeAverage(state.edge_damping_per_length, i)*state.representative_length[i] :
            nodalIntegral(state,state.edge_damping_per_length,i);
        forces.values[i] -= forceSamplingVelocity(cfg, state, i) * damping;
    }
}

Vec3 morisonDrag(const Vec3& u_rel,const Vec3& t_hat,double rho,double diameter,double cd_n,double cd_t,double length) {
    const Vec3 u_t=t_hat*dot(u_rel,t_hat),u_n=u_rel-u_t;
    return u_n*(0.5*rho*cd_n*diameter*length*u_n.norm())+
           u_t*(0.5*rho*cd_t*kPi*diameter*length*u_t.norm());
}

void MorisonDragForce::addForces(
    const SolverCase& cfg,
    const SimulationState& state,
    const EnvironmentField& environment,
    ForceBuffer& forces) {
    for (std::size_t i = 0; i < state.nodeCount(); ++i) {
        const EnvironmentSample sample = environment.sample(state.position[i], state.time);
        const Vec3 u_rel = sample.current_velocity - forceSamplingVelocity(cfg, state, i);
        const Vec3 t_hat = tangentAtNode(state, i);

        if (!state.edge_mass_per_length.empty() && i>0 && i<state.edgeCount() &&
            (state.edge_diameter[i-1]!=state.edge_diameter[i] || state.edge_Cd_n[i-1]!=state.edge_Cd_n[i] ||
             state.edge_Cd_t[i-1]!=state.edge_Cd_t[i])) {
            for (std::size_t e=i-1; e<=i; ++e)
                forces.values[i] += morisonDrag(u_rel,t_hat,cfg.rho_water,state.edge_diameter[e],
                    state.edge_Cd_n[e],state.edge_Cd_t[e],0.5*state.rest_length[e]);
            continue;
        }
        const double diameter = edgeAverage(state.edge_diameter, i);
        const double cd_n = edgeAverage(state.edge_Cd_n, i);
        const double cd_t = edgeAverage(state.edge_Cd_t, i);
        const double length = state.representative_length[i];

        forces.values[i] += morisonDrag(u_rel,t_hat,cfg.rho_water,diameter,cd_n,cd_t,length);
    }
}

void NodalExternalForce::addForces(
    const SolverCase& cfg,
    const SimulationState& state,
    const EnvironmentField&,
    ForceBuffer& forces) {
    addNodalExternalForces(cfg, state, forces, nullptr);
}

void ArcLengthDistributedForce::addForces(
    const SolverCase& cfg,
    const SimulationState& state,
    const EnvironmentField&,
    ForceBuffer& forces) {
    addArcLengthDistributedForces(cfg, state, forces, nullptr);
}

void SpringDamperForce::addForces(
    const SolverCase& cfg,
    const SimulationState& state,
    const EnvironmentField&,
    ForceBuffer& forces) {
    addSpringDamperForces(cfg, state, forces, nullptr);
}

ExternalLoadSummary computeExternalLoadSummary(
    const SolverCase& cfg,
    const SimulationState& state) {
    ForceBuffer forces;
    forces.resize(state.nodeCount());
    ExternalLoadSummary summary;
    addNodalExternalForces(cfg, state, forces, &summary);
    addArcLengthDistributedForces(cfg, state, forces, &summary);
    addSpringDamperForces(cfg, state, forces, &summary);
    summary.user_total = summary.nodal_total + summary.distributed_total + summary.spring_total;
    return summary;
}

}  // namespace dynamics_solver
