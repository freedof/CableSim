#include "dynamics_solver/dynamics_solver.h"
#include "dynamics_solver/core/static_equilibrium.h"
#include "dynamics_solver/model/line_properties.h"
#include "dynamics_solver/model/straight_axial.h"
#include "dynamics_solver/model/der_axial_bending_model.h"

#include <algorithm>
#include <cmath>
#include <exception>
#include <iomanip>
#include <limits>
#include <sstream>
#include <stdexcept>
#include <utility>

#include "dynamics_solver/model/mass_properties.h"
#include "dynamics_solver/model/release_split_balance.h"
#include "dynamics_solver/model/line_inertia.h"
#include "dynamics_solver/model/tension_controller.h"
#include "dynamics_solver/physics/seabed_contact_model.h"
#include "dynamics_solver/physics/tow_connection_model.h"
#include "dynamics_solver/time/block_tridiagonal_solver.h"

namespace dynamics_solver {

namespace {

// Keep the actual bed and its local normals. Only the equilibrium solve
// samples zero flow; the first dynamic step uses the original environment.
class StillWaterView final : public EnvironmentField {
public:
    explicit StillWaterView(const EnvironmentField& field) : field_(field) {}
    EnvironmentSample sample(const Vec3& x, double t) const override {
        auto s = field_.sample(x, t);
        s.current_velocity = {};
        s.current_acceleration = {};
        return s;
    }
    std::optional<Vec3> uniformSteadyCurrent() const override { return Vec3{}; }
    std::optional<double> constantFlatBedHeight() const override { return field_.constantFlatBedHeight(); }
private:
    const EnvironmentField& field_;
};

// Check the candidate before accepting the step. A finite component can still
// overflow the norm used by the force models and the result writer.
bool finiteValue(double x) { return std::isfinite(x); }
bool finiteValue(const Vec3& v) { return std::isfinite(v.norm2()); }

struct StateCheck {
    double time;
    int step;

    [[noreturn]] void fail(const char* field, const char* object = nullptr, std::size_t index = 0) const {
        std::ostringstream message;
        message << "non-finite state: step=" << step << " time_s=" << std::setprecision(16) << time;
        if (object) message << ' ' << object << '=' << index;
        message << " field=" << field;
        throw std::runtime_error(message.str());
    }

    template<class T>
    void check(const std::vector<T>& values, const char* field, const char* object = "node") const {
        for (std::size_t i = 0; i < values.size(); ++i)
            if (!finiteValue(values[i])) fail(field, object, i);
    }

    void motion(const SimulationState& s) const {
        check(s.position, "position");
        check(s.velocity, "velocity");
        check(s.acceleration, "acceleration");
    }

    void mechanics(const SimulationState& s, const SolverDiagnostics& d, bool contact) const {
        if (!finiteValue(time)) fail("time");
        check(s.force, "force");
        check(s.bending_force, "bending_force");
        check(s.curvature, "curvature");
        check(s.tension, "tension", "edge");
        check(s.strain, "strain", "edge");
        check(s.edge_length, "length", "edge");
        check(s.rest_length, "rest_length", "edge");
        check(s.edge_tangent, "tangent", "edge");
        if (contact) {
            check(s.contact_force, "contact_force");
            check(s.contact_normal_force, "contact_normal_force");
            check(s.contact_friction_force, "contact_friction_force");
            check(s.contact_tangent_drive_force, "contact_tangent_drive_force");
            check(s.contact_penetration, "contact_penetration");
            check(s.contact_tangent_speed, "contact_tangent_speed");
            check(s.contact_friction_utilization, "contact_friction_utilization");
        }
        if (!finiteValue(d.axial.residual_N) || !finiteValue(d.axial.tolerance_N)) fail("axial_solve");
        if (!finiteValue(s.payout_deployed_length) || !finiteValue(s.payout_speed)) fail("payout");
        if (!finiteValue(d.material_energy_balance_error) || !finiteValue(d.material_momentum_balance_error))
            fail("material_balance");
        if (!finiteValue(d.consistent_water_kinetic_energy) || !finiteValue(d.consistent_water_momentum))
            fail("water_inertia");
    }
};

struct EventDynamicsSnapshot {
    double inertial_mass = 0.0;
    Vec3 momentum{};
    double kinetic_energy = 0.0;
    double elastic_energy = 0.0;
    double bending_energy = 0.0;
    double wet_weight_potential = 0.0;
    double tracked_energy = 0.0;
    double residual_max = 0.0;
    double local_residual_max = 0.0;
    double first_strain_rate = 0.0;
    double second_strain_rate = 0.0;
    MaterialMoments material;
    WaterInertiaSample water;
    MaterialMoments field_material;
    WaterInertiaSample field_water;
};

class ScopedStateTime {
public:
    ScopedStateTime(SimulationState& state, double time)
        : state_(state), saved_time_(state.time) {
        state_.time = time;
    }

    ~ScopedStateTime() {
        state_.time = saved_time_;
    }

private:
    SimulationState& state_;
    double saved_time_ = 0.0;
};

double matrixTrace(const Mat3& value) {
    return value.v[0][0] + value.v[1][1] + value.v[2][2];
}

double nodeEdgeAverage(
    const std::vector<double>& values,
    const SimulationState& state,
    std::size_t node) {
    double sum = 0.0;
    int count = 0;
    if (node > 0 && node - 1 < values.size()) {
        sum += values[node - 1];
        ++count;
    }
    if (node < state.edgeCount() && node < values.size()) {
        sum += values[node];
        ++count;
    }
    return count > 0 ? sum / static_cast<double>(count) : 0.0;
}

ForceBuffer assembleCurrentForces(
    const SolverCase& cfg,
    SimulationState& state,
    double evaluation_time,
    const EnvironmentField* environment,
    const ForceAssembler& force_assembler,
    InternalModel& internal_model) {
    internal_model.ensureKinematics(state);
    refreshNodeMassMatrices(cfg, state);

    ForceBuffer forces;
    forces.resize(state.nodeCount());
    forces.clear();
    ScopedStateTime scoped_time(state, evaluation_time);
    if (environment != nullptr) {
        force_assembler.addForces(cfg, state, *environment, forces);
    }
    internal_model.addExplicitInternalForces(cfg, state, forces);
    return forces;
}

EventDynamicsSnapshot captureEventDynamics(
    const SolverCase& cfg,
    const SimulationState& state,
    const ForceBuffer& total_forces,
    double event_time) {
    EventDynamicsSnapshot snapshot;
    snapshot.material = integrateMaterialMoments(cfg, state, event_time);
    const LineInertia inertia = assembleLineInertia(cfg, state, event_time);
    const auto inertial_force = inertia.apply(state.acceleration);
    if (cfg.water_collinear_events_enabled) {
        snapshot.water = sampleConsistentWaterInertia(cfg, state, event_time);
        snapshot.momentum = snapshot.material.momentum + snapshot.water.momentum;
        snapshot.kinetic_energy = snapshot.material.kinetic_energy + snapshot.water.kinetic_energy;
        if (!usesConsistentMass(cfg)) {
            // Splitting a linear velocity field preserves its exact integral, not
            // the endpoint quadrature of its square. Report the actual nodal jump
            // separately from the unchanged-field remap check.
            snapshot.field_material = integrateMaterialMoments(cfg,state,event_time,true);
            snapshot.field_water = sampleConsistentWaterInertia(cfg,state,event_time,nullptr,true);
        }
    }
    for (std::size_t i = 0; i < state.nodeCount(); ++i) {
        if (cfg.water_collinear_events_enabled) {
            snapshot.inertial_mass += (matrixTrace(inertia.lower[i]) + matrixTrace(inertia.diagonal[i]) +
                                       matrixTrace(inertia.upper[i])) / 3.0;
        } else {
            const Mat3& mass = state.mass_matrix[i];
            snapshot.inertial_mass += matrixTrace(mass) / 3.0;
            const Vec3 nodal_momentum = mass * state.velocity[i];
            snapshot.momentum += nodal_momentum;
            snapshot.kinetic_energy += 0.5 * dot(state.velocity[i], nodal_momentum);
        }

        const double wet_weight = state.edge_mass_per_length.empty() ?
            nodeEdgeAverage(state.edge_wet_weight_per_length,state,i)*state.representative_length[i] :
            nodalIntegral(state,state.edge_wet_weight_per_length,i);
        snapshot.wet_weight_potential += wet_weight * state.position[i].z;

        if (state.active[i] == 0 || state.constrained[i] != 0) {
            continue;
        }
        const Vec3 residual =
            inertial_force[i] + inertia.transport[i] -
            total_forces.values[i];
        snapshot.residual_max =
            std::max(snapshot.residual_max, residual.norm());
        if (i < 4) {
            snapshot.local_residual_max =
                std::max(snapshot.local_residual_max, residual.norm());
        }
    }

    for (std::size_t e = 0; e < state.edgeCount(); ++e) {
        if (e < 2 && state.rest_length[e] > 0.0) {
            const auto i = state.edge_i[e];
            const auto j = state.edge_j[e];
            const Vec3 edge = state.position[j] - state.position[i];
            const double length = edge.norm();
            if (length > 1e-14) {
                const double rest_rate = e == 0 ? state.payout_speed : 0.0;
                const double rate =
                    (dot(state.velocity[j] - state.velocity[i], edge * (1.0 / length)) -
                     length / state.rest_length[e] * rest_rate) / state.rest_length[e];
                if (e == 0) {
                    snapshot.first_strain_rate = rate;
                } else {
                    snapshot.second_strain_rate = rate;
                }
            }
        }
        snapshot.elastic_energy +=
            edgeAxialResponse(cfg, state, e).energy_density *
            state.rest_length[e];
    }
    if (cfg.payout_material_transport_enabled && cfg.element_model==ElementModelKind::DerAxialBending && cfg.line.EI>0.) {
        snapshot.bending_energy=sampleDerBendingStorage(state).energy;
        snapshot.elastic_energy+=snapshot.bending_energy;
    } else for (std::size_t i = 1; i + 1 < state.nodeCount(); ++i) {
        const double dual_length =
            0.5 * (state.rest_length[i - 1] + state.rest_length[i]);
        const double ei = hingeRigidity(state,i);
        snapshot.elastic_energy +=
            0.5 * ei * state.curvature[i] * state.curvature[i] * dual_length;
    }
    snapshot.tracked_energy =
        snapshot.kinetic_energy +
        snapshot.elastic_energy +
        snapshot.wet_weight_potential;
    return snapshot;
}

void checkWaterEventBalance(const EventDynamicsSnapshot& a, const EventDynamicsSnapshot& b,double kinetic_budget,
                           bool mass_only, bool nodal_quadrature) {
    const auto close = [](double error, double x, double y) {
        return std::isfinite(error) && error <= 1e-10 * std::max({1.0, x, y});
    };
    const auto scalar = [&](double x,double y) { return close(std::abs(x-y),std::abs(x),std::abs(y)); };
    const auto kinetic = [&](double x,double y) { return scalar(x,y) || std::abs(x-y)<=kinetic_budget; };
    const auto vector = [&](Vec3 x,Vec3 y) { return close((x-y).norm(),x.norm(),y.norm()); };
    const auto& am=nodal_quadrature?a.field_material:a.material;
    const auto& bm=nodal_quadrature?b.field_material:b.material;
    const auto& aw=nodal_quadrature?a.field_water:a.water;
    const auto& bw=nodal_quadrature?b.field_water:b.water;
    if (!scalar(a.material.mass,b.material.mass) || !scalar(a.inertial_mass,b.inertial_mass) ||
        (!mass_only && (!vector(am.momentum,bm.momentum) || !kinetic(am.kinetic_energy,bm.kinetic_energy) ||
        !vector(aw.momentum,bw.momentum) || !kinetic(aw.kinetic_energy,bw.kinetic_energy))))
        throw std::runtime_error("8C-2a remesh changed structural or added-water event balance");
}

double applyForceConsistentAcceleration(
    const SolverCase& cfg,
    SimulationState& state,
    const ForceBuffer& total_forces,
    double event_time) {
    double max_jump = 0.0;
    const LineInertia inertia = assembleLineInertia(cfg, state, event_time);
    const auto accelerations = inertia.acceleration(state, total_forces.values);
    for (std::size_t i = 0; i < state.nodeCount(); ++i) {
        if (state.active[i] == 0 || state.constrained[i] != 0) {
            continue;
        }
        const Vec3 force_acceleration =
            accelerations[i];
        max_jump =
            std::max(
                max_jump,
                (force_acceleration - state.acceleration[i]).norm());
        state.acceleration[i] = force_acceleration;
        state.force[i] = total_forces.values[i];
    }
    return max_jump;
}

void recordTopologyEventDiagnostics(
    SolverDiagnostics& diagnostics,
    TopologyEventKind event_kind,
    double event_time,
    const EventDynamicsSnapshot& before,
    const EventDynamicsSnapshot& after,
    double acceleration_jump_max) {
    ++diagnostics.topology_event_count;
    diagnostics.last_topology_event_kind = event_kind;
    diagnostics.topology_event_time = event_time;
    diagnostics.topology_event_inertial_mass_before = before.inertial_mass;
    diagnostics.topology_event_inertial_mass_after = after.inertial_mass;
    diagnostics.topology_event_inertial_mass_jump =
        after.inertial_mass - before.inertial_mass;
    diagnostics.topology_event_momentum_before = before.momentum;
    diagnostics.topology_event_momentum_after = after.momentum;
    diagnostics.topology_event_momentum_jump =
        after.momentum - before.momentum;
    diagnostics.topology_event_kinetic_energy_before =
        before.kinetic_energy;
    diagnostics.topology_event_kinetic_energy_after =
        after.kinetic_energy;
    diagnostics.topology_event_kinetic_energy_jump =
        after.kinetic_energy - before.kinetic_energy;
    diagnostics.topology_event_elastic_energy_before =
        before.elastic_energy;
    diagnostics.event_bending_energy_before=before.bending_energy;
    diagnostics.event_bending_energy_after=after.bending_energy;
    diagnostics.topology_event_elastic_energy_after =
        after.elastic_energy;
    diagnostics.topology_event_elastic_energy_jump =
        after.elastic_energy - before.elastic_energy;
    diagnostics.topology_event_wet_weight_potential_before =
        before.wet_weight_potential;
    diagnostics.topology_event_wet_weight_potential_after =
        after.wet_weight_potential;
    diagnostics.topology_event_wet_weight_potential_jump =
        after.wet_weight_potential - before.wet_weight_potential;
    diagnostics.topology_event_tracked_energy_before =
        before.tracked_energy;
    diagnostics.topology_event_tracked_energy_after =
        after.tracked_energy;
    diagnostics.topology_event_tracked_energy_jump =
        after.tracked_energy - before.tracked_energy;
    diagnostics.topology_event_residual_before_max =
        before.residual_max;
    diagnostics.topology_event_mapped_residual_after_max =
        after.residual_max;
    diagnostics.topology_event_local_mapped_residual_after_max =
        after.local_residual_max;
    diagnostics.topology_event_force_acceleration_jump_max =
        acceleration_jump_max;
    diagnostics.topology_event_first_strain_rate_before = before.first_strain_rate;
    diagnostics.topology_event_first_strain_rate_after = after.first_strain_rate;
    diagnostics.topology_event_second_strain_rate_after = after.second_strain_rate;
    diagnostics.topology_event_material_mass_jump = after.material.mass - before.material.mass;
    diagnostics.topology_event_water_momentum_jump = after.water.momentum - before.water.momentum;
    diagnostics.topology_event_water_kinetic_energy_jump = after.water.kinetic_energy - before.water.kinetic_energy;
    diagnostics.topology_event_material_momentum_jump = after.material.momentum - before.material.momentum;
    diagnostics.topology_event_material_kinetic_energy_jump =
        after.material.kinetic_energy - before.material.kinetic_energy;
}

void refreshExternalForceDiagnostics(
    const SolverCase& cfg,
    SimulationState& state,
    const EnvironmentField& environment,
    const ForceAssembler& force_assembler) {
    ForceBuffer diagnostic_forces;
    diagnostic_forces.resize(state.nodeCount());
    diagnostic_forces.clear();
    force_assembler.addForces(cfg, state, environment, diagnostic_forces);
    updateSeabedContactDiagnostics(cfg, state, environment);
}

struct MaterialBalanceSample {
    MaterialMoments moments;
    WaterInertiaSample water;
    double energy = 0.0;
    Vec3 momentum_rate{};
    double power = 0.0;
};

MaterialBalanceSample sampleMaterialBalance(
    const SolverCase& cfg, SimulationState& state, double time,
    const EnvironmentField& environment, const ForceAssembler& assembler,
    InternalModel& model) {
    ScopedStateTime scoped_time(state, time);
    model.ensureKinematics(state);
    if (!usesConsistentMass(cfg)) refreshNodeMassMatrices(cfg,state);
    ForceBuffer external;
    external.resize(state.nodeCount());
    assembler.addForces(cfg, state, environment, external);
    ForceBuffer total = external;
    model.addExplicitInternalForces(cfg, state, total);
    const auto inertia = assembleLineInertia(cfg, state, time);
    const auto a = inertia.acceleration(state, total.values);
    const auto ma = inertia.apply(a);
    MaterialBalanceSample out;
    out.water=sampleConsistentWaterInertia(cfg,state,time,&a);
    out.moments = integrateMaterialMoments(cfg, state, time);
    out.energy = out.moments.kinetic_energy;
    const Vec3 inlet_velocity = inletMaterialVelocity(cfg, state, time);
    for (std::size_t i = 0; i < state.nodeCount(); ++i) {
        Vec3 force = external.values[i];
        if (state.constrained[i]) force += ma[i] + inertia.transport[i] - total.values[i];
        // The budget below is for the cable alone. Water inertia appears as
        // a reaction on it, not as cable mass flowing through the fairlead.
        if (!out.water.inertial_load.empty()) force-=out.water.inertial_load[i];
        const Vec3 v = i == 0 ? inlet_velocity : state.velocity[i];
        out.momentum_rate += force;
        out.power += dot(v, force);
    }
    double inlet_density = 0.0;
    for (std::size_t e = 0; e < state.edgeCount(); ++e) {
        const double density = edgeAxialResponse(cfg, state, e).energy_density;
        out.energy += density * state.rest_length[e];
        if (e == 0) inlet_density = density;
    }
    const double u = payoutInstantaneousSpeed(cfg, time);
    if (cfg.element_model==ElementModelKind::DerAxialBending && cfg.line.EI>0.) {
        const auto bend=sampleDerBendingStorage(state);
        out.energy+=bend.energy;
        // The inlet material velocity is not the velocity of the mesh endpoint.
        out.power+=dot(state.bending_force[0],inlet_velocity-state.velocity[0])+u*bend.inlet_length_derivative;
    }
    out.momentum_rate += inlet_velocity * (cfg.line.mass_per_length * u);
    out.power += u * (0.5 * cfg.line.mass_per_length * inlet_velocity.norm2() + inlet_density);
    return out;
}

void recordMaterialBalance(SolverDiagnostics& d, const MaterialBalanceSample& before,
                           const MaterialBalanceSample& after, double dt) {
    if (!d.material_balance_initialized) {
        d.material_balance_initialized = true;
        d.material_initial_momentum = before.moments.momentum;
        d.material_initial_energy = before.energy;
    }
    d.material_external_impulse += (before.momentum_rate + after.momentum_rate) * (0.5 * dt);
    d.material_external_work += 0.5 * dt * (before.power + after.power);
    d.material_momentum = after.moments.momentum;
    d.consistent_water_momentum = after.water.momentum;
    d.consistent_water_kinetic_energy = after.water.kinetic_energy;
    d.material_energy = after.energy;
    d.material_momentum_balance_error =
        (d.material_momentum - d.material_initial_momentum - d.material_external_impulse).norm();
    d.material_energy_balance_error =
        d.material_energy - d.material_initial_energy - d.material_external_work;
}
}  // namespace

DynamicsSolver::DynamicsSolver(
    SolverCase cfg,
    SimulationState initial_state,
    std::unique_ptr<LineTopology> topology,
    std::unique_ptr<PropertyField> property_field,
    std::unique_ptr<EnvironmentField> environment,
    std::unique_ptr<BoundaryCondition> boundary,
    std::unique_ptr<InternalModel> internal_model,
    std::unique_ptr<TimeIntegrator> integrator,
    ForceAssembler force_assembler)
    : cfg_(cfg),
      state_(std::move(initial_state)),
      topology_(std::move(topology)),
      property_field_(std::move(property_field)),
      environment_(std::move(environment)),
      boundary_(std::move(boundary)),
      internal_model_(std::move(internal_model)),
      integrator_(std::move(integrator)),
      force_assembler_(std::move(force_assembler)) {
    const StateCheck initial{state_.time, 0};
    initial.motion(state_);
    validateTowConnection(cfg_, state_);
    validateLineInertia(cfg_);
    if (cfg_.seabed_enabled && cfg_.contact_geometry == ContactGeometry::Surface &&
        (!(cfg_.contact_stiffness > 0.) || !std::isfinite(cfg_.contact_stiffness) ||
         !(cfg_.contact_damping >= 0.) || !std::isfinite(cfg_.contact_damping)))
        throw std::invalid_argument("surface contact requires finite stiffness > 0 and damping >= 0");
    if (usesConsistentMass(cfg_) && cfg_.seabed_enabled &&
        (!environment_ || environment_->constantFlatBedHeight() != cfg_.seabed_z))
        throw std::invalid_argument("F08-1: environment must declare a constant flat bed matching seabed_z");
    if ((usesConsistentMass(cfg_) || cfg_.payout_material_transport_enabled) && cfg_.line.added_mass_enabled) {
        const auto current = environment_ ? environment_->uniformSteadyCurrent() : std::nullopt;
        if (!current || current->x != cfg_.current_velocity.x || current->y != cfg_.current_velocity.y ||
            current->z != cfg_.current_velocity.z)
            throw std::invalid_argument("consistent added mass requires a uniform steady environment matching current_velocity");
    }
    if (cfg_.contact_normal_basis == ContactNormalBasis::PerReferenceLength &&
        (!(cfg_.contact_stiffness > 0.) || !std::isfinite(cfg_.contact_stiffness) ||
         cfg_.contact_damping < 0. || !std::isfinite(cfg_.contact_damping)))
        throw std::invalid_argument("per-reference-length contact needs finite stiffness > 0 and damping >= 0");
    validateTensionControl(cfg_,state_.payout_deployed_length);
    if (cfg_.tension_control.enabled) {
        if (!internal_model_ || !property_field_ || !topology_ || state_.edgeCount()==0)
            throw std::invalid_argument("tension_control needs an initialized cable");
        drive_=cfg_;
    }
    StaticBedAnchors anchors;
    if (cfg_.initialization.enabled) {
        if (!environment_ || !boundary_ || !internal_model_ || !property_field_ || !topology_ ||
            !environment_->uniformSteadyCurrent() || cfg_.topology != TopologyMode::FixedLength ||
            cfg_.tension_control.enabled || cfg_.payout_material_transport_enabled ||
            state_.time != 0. || state_.edgeCount() == 0)
            throw std::invalid_argument("static equilibrium requires fixed length and steady current at time zero");
        if (cfg_.boundary != BoundaryConditionKind::PrescribedMotion &&
            (cfg_.boundary != BoundaryConditionKind::FixedPoint || cfg_.tow_point_motion != TowPointMotionKind::Fixed))
            throw std::invalid_argument("static equilibrium requires a fixed or prescribed tow point");
        if (cfg_.tow_connection == TowConnectionKind::AppliedBendingMoment && !(cfg_.line.EI > 0.))
            throw std::invalid_argument("static equilibrium with applied bending moment requires positive EI");
        if (cfg_.seabed_enabled && !(cfg_.contact_stiffness > 0.))
            throw std::invalid_argument("static equilibrium with seabed requires positive contact stiffness");
        for (const auto& spring : cfg_.spring_dampers)
            if (spring.anchor_velocity.norm2() != 0.)
                throw std::invalid_argument("static equilibrium requires stationary spring anchors");
        // Check the actual fairlead, including rotation of the platform offset.
        // A prescribed trajectory may start at rest with nonzero acceleration.
        const double initial_tow_speed = state_.velocity.front().norm();
        boundary_->markConstrainedDofs(state_);
        if (boundary_->syncKnownDofs(state_, 0.)) state_.markKinematicsDirty();
        if (!(initial_tow_speed <= 1e-12 && state_.velocity.front().norm() <= 1e-12))
            throw std::invalid_argument("static equilibrium requires zero initial fairlead velocity; steady towing is not supported");
        for (std::size_t i = 1; i < state_.nodeCount(); ++i)
            if (state_.velocity[i].norm2() != 0.)
                throw std::invalid_argument("static equilibrium requires zero initial velocity");
        for (std::size_t i = 0; i < state_.nodeCount(); ++i)
            if (!state_.active[i] || bool(state_.constrained[i]) != (i == 0))
                throw std::invalid_argument("static equilibrium requires one constrained tow point");
        property_field_->updateEdgeProperties(cfg_, state_);
        const StillWaterView still(*environment_);
        const EnvironmentField& initial_env = cfg_.initialization.still_water
            ? static_cast<const EnvironmentField&>(still) : *environment_;
        anchors.capture(cfg_, state_, initial_env);
        SimulationState trial = state_;
        auto evaluate = [&](const std::vector<Vec3>& x) {
            trial.position = x;
            trial.markKinematicsDirty();
            internal_model_->ensureKinematics(trial);
            for (double length : trial.edge_length)
                if (!(length > 1e-12)) throw std::out_of_range("static equilibrium: degenerate edge");
            ForceBuffer forces;
            forces.resize(trial.nodeCount());
            force_assembler_.addForces(cfg_, trial, initial_env, forces);
            StaticForces result;
            result.external = forces.values;
            internal_model_->addExplicitInternalForces(cfg_, trial, forces);
            result.total = std::move(forces.values);
            anchors.constrain(cfg_, trial, result.total, result.external);
            return result;
        };
        diagnostics_.equilibrium = solveStaticEquilibrium(cfg_.initialization, state_.position, state_.s, evaluate,
            !cfg_.seabed_enabled && cfg_.spring_dampers.empty() && cfg_.tow_connection == TowConnectionKind::Pinned);
        state_.markKinematicsDirty();
        state_.force = evaluate(state_.position).total;
    }
    // Evaluate pre-strain with the selected constitutive law before writing frame zero.
    const bool initial_diagnostics = cfg_.initialization.enabled || hasAxialCurve(cfg_) || cfg_.axial_diagnostics_enabled ||
                                     cfg_.bidirectional_transport_enabled ||
                                     cfg_.initial_geometry == InitialGeometryKind::Polyline;
    const bool water_inertia = (usesConsistentMass(cfg_) || cfg_.payout_material_transport_enabled) && cfg_.line.added_mass_enabled;
    const bool surface_contact = cfg_.seabed_enabled && cfg_.contact_geometry == ContactGeometry::Surface;
    if (property_field_ && ((initial_diagnostics && internal_model_) || water_inertia || surface_contact))
        property_field_->updateEdgeProperties(cfg_,state_);
    if (initial_diagnostics && property_field_ && internal_model_) {
        try {
            internal_model_->updateDiagnostics(cfg_,state_,diagnostics_);
        } catch (const EdgeStrainOutOfRange& ex) {
            throw std::invalid_argument("initial state time_s=" + std::to_string(state_.time) + ": " + ex.what());
        }
    }
    refreshNodeMassMatrices(cfg_, state_);
    if (water_inertia) {
        const auto water=sampleConsistentWaterInertia(cfg_,state_,state_.time);
        diagnostics_.consistent_water_momentum=water.momentum;
        diagnostics_.consistent_water_kinetic_energy=water.kinetic_energy;
    }
    if (environment_ && cfg_.seabed_enabled) {
        refreshExternalForceDiagnostics(cfg_, state_, *environment_, force_assembler_);
        anchors.commit(cfg_, state_);
    }
    initial.mechanics(state_, diagnostics_, cfg_.seabed_enabled);
}

StepResult DynamicsSolver::step() {
    if (terminal_result_.status != SolverStatus::Ok) return terminal_result_;
    if (state_.time >= cfg_.t_end) return StepResult::accepted(0.0);
    if (diagnostics_.step_count >= cfg_.max_steps) {
        terminal_result_.status = SolverStatus::Failed;
        terminal_result_.message = "max_steps reached before t_end";
        return terminal_result_;
    }

    step_snapshot_ = state_;
    const SolverDiagnostics accepted_diagnostics = diagnostics_;
    StepResult result;
    try {
        result = advanceStep();
    } catch (const std::exception& ex) {
        result.status = SolverStatus::Failed;
        result.message = ex.what();
    }
    if (result.status != SolverStatus::Ok) {
        state_ = step_snapshot_;
        diagnostics_ = accepted_diagnostics;
        // Modules can own caches/history. Stop permanently rather than retrying
        // against partially advanced private module state.
        terminal_result_ = result;
    }
    return result;
}

StepResult DynamicsSolver::advanceStep() {
    if (!drive_) return advanceMechanics(cfg_,cfg_.dt);
    auto& drive=*drive_;
    const double now=state_.time;
    if (!diagnostics_.tension_control_updates ||
        now >= drive.payout_speed_time_function.ramp_t1 - 8*std::numeric_limits<double>::epsilon()*std::max(1.,now)) {
        sampleTensionControl(drive,diagnostics_,now,state_.tension.at(0),state_.payout_deployed_length);
    }
    return advanceMechanics(drive,drive.payout_speed_time_function.ramp_t1-now);
}

StepResult DynamicsSolver::advanceMechanics(const SolverCase& cfg, double step_limit) {
    const double remaining_time = cfg.t_end - state_.time;
    double dt = std::min({cfg.dt, remaining_time, step_limit});
    if (cfg.bidirectional_transport_enabled && topology_ && topology_->stageStartEvent(cfg,state_,dt)) {
        if (property_field_) property_field_->updateEdgeProperties(cfg,state_);
        if (boundary_) {
            boundary_->markConstrainedDofs(state_);
            if (boundary_->syncKnownDofs(state_,state_.time)) state_.markKinematicsDirty();
        }
        if (!diagnostics_.material_balance_initialized && environment_ && internal_model_) {
            const auto initial=sampleMaterialBalance(cfg,state_,state_.time,*environment_,force_assembler_,*internal_model_);
            recordMaterialBalance(diagnostics_,initial,initial,0.);
        }
        finalizeTopology(cfg,state_.time);
    }
    if (topology_) {
        dt = topology_->recommendedStepSize(cfg, state_, dt);
    }
    if (!std::isfinite(dt) || dt <= 0.0) {
        StepResult failed;
        failed.status = SolverStatus::Failed;
        failed.message =
            "topology recommended a non-positive or non-finite step size";
        return failed;
    }
    dt = std::min(dt, remaining_time);
    const double compensated_dt = dt - time_roundoff_;
    const double end_time = state_.time + compensated_dt;

    MaterialBalanceSample material_before;
    if (cfg.payout_material_transport_enabled && environment_ && internal_model_) {
        if (boundary_) {
            boundary_->markConstrainedDofs(state_);
            boundary_->syncKnownDofs(state_, state_.time);
        }
        if (property_field_) property_field_->updateEdgeProperties(cfg, state_);
        material_before = sampleMaterialBalance(cfg, state_, state_.time, *environment_,
                                               force_assembler_, *internal_model_);
    }

    if (topology_ && topology_->updateActiveSet(cfg, state_, dt)) {
        state_.markKinematicsDirty();
    }

    if (boundary_) {
        boundary_->markConstrainedDofs(state_);
        if (boundary_->syncKnownDofs(state_, state_.time)) {
            state_.markKinematicsDirty();
        }
        boundary_->prepareStepKnownDofs(state_, state_.time, dt);
    } else {
        state_.constrained_displacement.assign(state_.nodeCount(), {});
        state_.constrained_step_acceleration.assign(state_.nodeCount(), {});
    }

    if (property_field_ && property_field_->updateEdgeProperties(cfg, state_)) {
        state_.markKinematicsDirty();
    }

    if (internal_model_) {
        internal_model_->ensureKinematics(state_);
    }

    ForceBuffer explicit_forces;
    explicit_forces.resize(state_.nodeCount());
    explicit_forces.clear();

    if (environment_) {
        force_assembler_.addForces(cfg, state_, *environment_, explicit_forces);
    }
    topology_event_stabilizer_.addForces(
        state_,
        state_.time,
        dt,
        explicit_forces,
        diagnostics_);

    const StateCheck trial{end_time, diagnostics_.step_count + 1};
    trial.check(explicit_forces.values, "external_force");
    StepResult result = StepResult::accepted(dt);
    if (integrator_ && internal_model_) {
        result = integrator_->step(cfg, state_, explicit_forces, *internal_model_, dt);
    }
    if (result.status != SolverStatus::Ok) return result;
    diagnostics_.axial = result.axial;

    if (boundary_) {
        if (boundary_->syncKnownDofs(state_, end_time)) {
            state_.markKinematicsDirty();
        }
    }

    if (environment_ && cfg.seabed_enabled) {
        const auto transfer=solveSeabedContactConstraints(cfg, state_, *environment_, dt);
        diagnostics_.material_external_impulse+=transfer.impulse;
        diagnostics_.material_external_work+=transfer.work;
    }

    trial.motion(state_);
    finalizeTopology(cfg,end_time);

    if (internal_model_) {
        internal_model_->ensureKinematics(state_);
        internal_model_->updateDiagnostics(cfg, state_, diagnostics_);
    }
    if (cfg.payout_material_transport_enabled && environment_ && internal_model_) {
        const auto after = sampleMaterialBalance(cfg, state_, end_time, *environment_,
                                                force_assembler_, *internal_model_);
        recordMaterialBalance(diagnostics_, material_before, after, dt);
    } else if (usesConsistentMass(cfg) && cfg.line.added_mass_enabled) {
        const auto water=sampleConsistentWaterInertia(cfg,state_,end_time);
        diagnostics_.consistent_water_momentum=water.momentum;
        diagnostics_.consistent_water_kinetic_energy=water.kinetic_energy;
    }
    if (environment_ && cfg.seabed_enabled && !cfg.seabed_friction_enabled) {
        refreshExternalForceDiagnostics(cfg, state_, *environment_, force_assembler_);
    }

    if (boundary_) {
        boundary_->collectReaction(state_, diagnostics_);
    }

    if (cfg.topology == TopologyMode::PayoutRetrieval) trial.motion(state_);
    trial.mechanics(state_, diagnostics_, cfg.seabed_enabled);

    // Compensated accumulation prevents many small steps exhausting max_steps
    // just short of t_end due solely to clock roundoff.
    time_roundoff_ = (end_time - state_.time) - compensated_dt;
    state_.time = end_time;
    const double time_roundoff = 32.0 * std::numeric_limits<double>::epsilon() *
                                 std::max(1.0, std::abs(cfg.t_end));
    if (cfg.t_end - state_.time <= time_roundoff) state_.time = cfg.t_end;
    diagnostics_.step_count += 1;
    diagnostics_.last_dt = dt;
    diagnostics_.min_dt =
        diagnostics_.step_count == 1
            ? dt
            : std::min(diagnostics_.min_dt, dt);
    if (cfg.payout_event_substepping_enabled &&
        dt < cfg.dt * (1.0 - 1e-10)) {
        diagnostics_.topology_refined_step_count += 1;
    }
    diagnostics_.topology_event_refinement_active =
        topology_ && topology_->eventRefinementActive();
    return result;
}

void DynamicsSolver::finalizeTopology(const SolverCase& cfg,double end_time) {
    const TopologyEventKind pending_event =
        topology_ ? topology_->pendingEventKind() : TopologyEventKind::None;
    EventDynamicsSnapshot event_before;
    const auto nodes_before_event = state_.nodeCount();
    if (pending_event != TopologyEventKind::None && internal_model_) {
        const ForceBuffer forces_before =
            assembleCurrentForces(
                cfg,
                state_,
                end_time,
                environment_.get(),
                force_assembler_,
                *internal_model_);
        event_before = captureEventDynamics(cfg, state_, forces_before, end_time);
        if (pending_event == TopologyEventKind::PayoutRelease && !state_.tension.empty())
            diagnostics_.release_parent_tension = state_.tension[0];
        if (pending_event == TopologyEventKind::Retrieval && state_.edgeCount() >= 2) {
            diagnostics_.retrieval_near_tension = state_.tension[0];
            diagnostics_.retrieval_far_tension = state_.tension[1];
        }
    }

    if (topology_ &&
        topology_->finalizeStep(cfg, state_, end_time)) {
        if (property_field_ &&
            property_field_->updateEdgeProperties(cfg, state_)) {
            state_.markKinematicsDirty();
        }
        if (boundary_) {
            boundary_->markConstrainedDofs(state_);
            if (boundary_->syncKnownDofs(state_, end_time)) {
                state_.markKinematicsDirty();
            }
        }
        if (internal_model_) {
            auto assemble = [&](SimulationState& s) {
                return assembleCurrentForces(cfg, s, end_time, environment_.get(), force_assembler_, *internal_model_);
            };
            auto forces_after = assemble(state_);
            if (pending_event == TopologyEventKind::Retrieval)
                diagnostics_.retrieval_merged_tension = state_.tension.front();
            if (pending_event == TopologyEventKind::PayoutRelease && state_.edgeCount() >= 2) {
                diagnostics_.release_split_shift = 0.0;
                diagnostics_.release_split_result = "equal-tension";
                if (cfg.release_split_policy == ReleaseSplitPolicy::LoadBalanced) {
                    diagnostics_.release_split_result = state_.nodeCount() != nodes_before_event + 1
                        ? "fallback-not-single-split"
                        : balanceReleaseSplit(cfg, state_, end_time, forces_after, diagnostics_.release_split_shift, assemble);
                }
                diagnostics_.release_near_tension = state_.tension[0];
                diagnostics_.release_far_tension = state_.tension[1];
            }
            const EventDynamicsSnapshot event_after =
                captureEventDynamics(cfg, state_, forces_after, end_time);
            if (cfg.event_bending_energy_limit_j &&
                std::abs(event_after.bending_energy-event_before.bending_energy)>*cfg.event_bending_energy_limit_j)
                throw std::runtime_error("wet DER remesh exceeds event_bending_energy_limit_j");
            if (cfg.water_collinear_events_enabled) {
                const bool projected=pending_event==TopologyEventKind::Retrieval && state_.last_retrieval_merge=="water-projected";
                const bool angle_direct=pending_event==TopologyEventKind::Retrieval &&
                    cfg.retrieval_merge_policy==RetrievalMergePolicy::DirectTwoDegrees;
                checkWaterEventBalance(event_before,event_after,projected ? cfg.water_retrieval_trial.max_kinetic_energy_change_j : 0.,angle_direct,!usesConsistentMass(cfg));
            }
            topology_event_stabilizer_.begin(
                cfg,
                state_,
                forces_after,
                end_time,
                diagnostics_);
            const double acceleration_jump =
                applyForceConsistentAcceleration(cfg, state_, forces_after, end_time);
            recordTopologyEventDiagnostics(
                diagnostics_,
                pending_event,
                end_time,
                event_before,
                event_after,
                acceleration_jump);
        }
    }
}

StepResult DynamicsSolver::run() {
    if (terminal_result_.status != SolverStatus::Ok) return terminal_result_;
    StepResult last = StepResult::accepted(0.0);
    while (state_.time < cfg_.t_end) {
        last = step();
        if (last.status != SolverStatus::Ok) {
            return last;
        }
    }
    return last;
}

}  // namespace dynamics_solver
