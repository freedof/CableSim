#include "dynamics_solver/model/line_inertia.h"
#include "dynamics_solver/model/axial_material.h"
#include "fairlead_mesh.h"
#include "dynamics_solver/core/piecewise_linear.h"

#include <cmath>
#include <algorithm>
#include <stdexcept>
#include "dynamics_solver/model/mass_properties.h"
#include "dynamics_solver/physics/basic_force_models.h"
#include "dynamics_solver/time/block_tridiagonal_solver.h"

namespace dynamics_solver {

bool usesConsistentMass(const SolverCase& cfg) {
    if (cfg.mass_discretization != MassDiscretization::Legacy)
        return cfg.mass_discretization == MassDiscretization::Consistent;
    return cfg.consistent_mass_enabled || cfg.payout_material_transport_enabled;
}

void validateLineInertia(const SolverCase& cfg) {
    if ((!cfg.sections.empty() || !cfg.materials.empty()) && cfg.topology != TopologyMode::FixedLength)
        throw std::invalid_argument("material sections require fixed length");
    validateAxialMaterial(cfg);
    detail::validateFairleadMesh(cfg);
    const bool centerline = cfg.element_model == ElementModelKind::CenterlineLumped;
    const bool selectedCenterline = centerline && cfg.mass_discretization != MassDiscretization::Legacy;
    const bool bending = cfg.element_model == ElementModelKind::DerAxialBending;
    const bool der = bending || cfg.element_model == ElementModelKind::DerAxial;
    const bool axial = selectedCenterline || der;
    const bool supportedRigidity = cfg.line.EI == 0. || (bending && cfg.line.EI > 0. && std::isfinite(cfg.line.EI));
    if (cfg.mass_discretization != MassDiscretization::Legacy &&
        !(selectedCenterline && cfg.line.EI == 0.) && !(der && cfg.mass_discretization == MassDiscretization::Consistent && supportedRigidity))
        throw std::invalid_argument("unsupported mass discretization for this element and bending rigidity");
    if (bending && cfg.line.EI > 0. && cfg.payout_material_transport_enabled &&
        (!cfg.line.added_mass_enabled || cfg.seabed_enabled || cfg.fairlead_mesh.enabled || cfg.tension_control.enabled ||
         cfg.water_retrieval_trial.enabled || cfg.release_split_policy != ReleaseSplitPolicy::EqualTension ||
         (cfg.water_collinear_events_enabled && cfg.retrieval_merge_policy != RetrievalMergePolicy::DirectTwoDegrees)))
        throw std::invalid_argument("bending material transport requires prescribed open-water wet transport; events require equal-tension release and direct-2deg retrieval");
    if (cfg.event_bending_energy_limit_j &&
        (!(bending && cfg.line.EI > 0. && cfg.payout_material_transport_enabled) ||
         !std::isfinite(*cfg.event_bending_energy_limit_j) || *cfg.event_bending_energy_limit_j < 0.))
        throw std::invalid_argument("event_bending_energy_limit_j needs bending material transport and a nonnegative finite limit");
    if (cfg.mass_discretization == MassDiscretization::Lumped && cfg.consistent_mass_enabled)
        throw std::invalid_argument("conflicting lumped and consistent mass options");
    if (selectedCenterline && cfg.payout_material_transport_enabled &&
        (cfg.seabed_enabled || cfg.fairlead_mesh.enabled || cfg.tension_control.enabled ||
         cfg.water_retrieval_trial.enabled || cfg.release_split_policy != ReleaseSplitPolicy::EqualTension ||
         cfg.boundary != BoundaryConditionKind::FixedPoint ||
         (cfg.water_collinear_events_enabled && cfg.retrieval_merge_policy != RetrievalMergePolicy::DirectTwoDegrees)))
        throw std::invalid_argument("centerline transport supports prescribed fixed-fairlead open-water operation with equal splitting and direct-2deg wet retrieval");
    const auto& trial=cfg.water_retrieval_trial;
    if (cfg.retrieval_merge_policy==RetrievalMergePolicy::DirectTwoDegrees &&
        (!cfg.water_collinear_events_enabled || !cfg.bidirectional_transport_enabled || trial.enabled))
        throw std::invalid_argument("direct-2deg requires wet bidirectional events without water_retrieval_trial budgets");
    if (trial.enabled && !(cfg.water_collinear_events_enabled && cfg.bidirectional_transport_enabled &&
        cfg.retrieval_merge_policy==RetrievalMergePolicy::Direct && trial.max_relative_tension_change>0 &&
        trial.max_relative_tension_change<1 && trial.max_kinetic_energy_change_j>0 &&
        std::isfinite(trial.max_kinetic_energy_change_j)))
        throw std::invalid_argument("water_retrieval_trial needs wet bidirectional direct retrieval, 0 < relative tension limit < 1 and a finite positive kinetic energy limit (J)");
    const auto& profile=cfg.payout_speed_time_function;
    if (profile.kind==LoadTimeFunctionKind::PiecewiseLinear) {
        validateTimeTable(profile.points);
        if (!cfg.payout_material_transport_enabled)
            throw std::invalid_argument("piecewise-linear payout requires material transport");
        for (const auto& k:profile.points)
            if (cfg.payout_speed*k.scale<0 && !cfg.bidirectional_transport_enabled)
                throw std::invalid_argument("signed speed requires bidirectional_transport_enabled");
    }
    if (cfg.water_bent_release_enabled && !cfg.water_collinear_events_enabled)
        throw std::invalid_argument("water_bent_release_enabled requires water_collinear_events_enabled");
    if (cfg.water_collinear_events_enabled && !(cfg.line.added_mass_enabled && cfg.payout_material_transport_enabled))
        throw std::invalid_argument("water_collinear_events_enabled requires added mass and material transport");
    if (cfg.retrieval_merge_policy == RetrievalMergePolicy::AdaptiveArc && !cfg.bidirectional_transport_enabled)
        throw std::invalid_argument("adaptive-arc retrieval_merge_policy requires bidirectional transport");
    if (cfg.retrieval_merge_policy == RetrievalMergePolicy::AdaptiveArc && cfg.compression!=CompressionMode::TensionOnly)
        throw std::invalid_argument("adaptive-arc retrieval_merge_policy requires a tension-only cable");
    if (cfg.bidirectional_transport_enabled && !cfg.payout_material_transport_enabled)
        throw std::invalid_argument("bidirectional transport requires material_transport_enabled");
    if (cfg.release_split_policy == ReleaseSplitPolicy::LoadBalanced &&
        !cfg.payout_material_transport_enabled) {
        throw std::invalid_argument("load-balanced release_split_policy requires material_transport_enabled");
    }
    const bool fixed_centerline = centerline && cfg.topology == TopologyMode::FixedLength;
    if (cfg.imex_axial_nonlinear_enabled &&
        (cfg.integrator != IntegratorKind::ImexAxial || !(der || fixed_centerline) || !supportedRigidity)) {
        throw std::invalid_argument("nonlinear axial IMEX requires DER or a fixed-length centerline with supported rigidity");
    }
    if (!usesConsistentMass(cfg) && !cfg.payout_material_transport_enabled) return;
    const bool nodalEuler = !usesConsistentMass(cfg) && cfg.integrator == IntegratorKind::SemiImplicitEuler;
    if ((!nodalEuler && cfg.integrator != IntegratorKind::ImexAxial) || cfg.payout_event_residual_smoothing_enabled) {
        throw std::invalid_argument("consistent inertia requires IMEX without event smoothing");
    }
    if (cfg.seabed_enabled) {
        if (!(cfg.payout_material_transport_enabled && cfg.line.added_mass_enabled) ||
            cfg.fairlead_mesh.enabled ||
            !cfg.seabed_grid_path.empty() || cfg.boundary!=BoundaryConditionKind::FixedPoint ||
            cfg.tension_control.enabled || cfg.current_velocity.norm2()!=0.)
            throw std::invalid_argument("F08: consistent seabed contact requires still water, flat bed, fixed tow point and prescribed wet material transport");
        if (cfg.seabed_friction_enabled && cfg.seabed_tangential_damping!=0.)
            throw std::invalid_argument("F08-3: consistent seabed friction does not support an additional tangent dashpot");
        if (cfg.water_collinear_events_enabled &&
            (cfg.release_split_policy!=ReleaseSplitPolicy::EqualTension ||
             cfg.retrieval_merge_policy!=RetrievalMergePolicy::DirectTwoDegrees))
            throw std::invalid_argument("F08-2: wet seabed events require equal-tension release and direct-2deg retrieval");
        const double radius = cfg.contact_geometry == ContactGeometry::Surface ? .5 * cfg.line.diameter : 0.;
        if (!std::isfinite(cfg.seabed_z) || !(cfg.tow_point_position.z>cfg.seabed_z+radius) ||
            !std::isfinite(cfg.contact_stiffness) || !(cfg.contact_stiffness>0.) ||
            !std::isfinite(cfg.contact_damping) || !(cfg.contact_damping>=0.))
            throw std::invalid_argument("F08-1: require finite flat bed below tow point, positive normal stiffness and nonnegative damping");
    }
    if (cfg.line.added_mass_enabled) {
        if (!supportedRigidity || !axial ||
            (cfg.topology!=TopologyMode::FixedLength && !cfg.payout_material_transport_enabled))
            throw std::invalid_argument("consistent added mass needs a supported straight-edge element and fixed length or material transport");
        const auto U = cfg.current_velocity;
        if (!std::isfinite(U.x) || !std::isfinite(U.y) || !std::isfinite(U.z))
            throw std::invalid_argument("consistent added mass requires a finite uniform current");
        if (U.x!=0. || U.y!=0. || U.z!=0.) {
            if (cfg.topology!=TopologyMode::PayoutRetrieval || !cfg.payout_material_transport_enabled ||
                cfg.tension_control.enabled)
                throw std::invalid_argument("uniform current with consistent added mass requires prescribed material transport");
            if (cfg.water_collinear_events_enabled &&
                (cfg.release_split_policy!=ReleaseSplitPolicy::EqualTension ||
                 cfg.retrieval_merge_policy!=RetrievalMergePolicy::DirectTwoDegrees || cfg.fairlead_mesh.enabled))
                throw std::invalid_argument("wet events in uniform current require equal-tension release, direct-2deg retrieval and no mesh grading");
        }
        if (!(cfg.line.Ca_n>=0 && cfg.line.Ca_t>=0 && cfg.rho_water>0 && cfg.line.diameter>0) ||
            !std::isfinite(cfg.line.Ca_n+cfg.line.Ca_t+cfg.rho_water+cfg.line.diameter))
            throw std::invalid_argument("invalid consistent added mass parameters");
    }
    if (cfg.payout_material_transport_enabled &&
        (cfg.topology != TopologyMode::PayoutRetrieval || !axial ||
         !supportedRigidity || !cfg.payout_event_substepping_enabled)) {
        throw std::invalid_argument("material transport requires payout-retrieval, a supported element and event substepping");
    }
    if (cfg.payout_material_transport_enabled) {
        const auto& f = cfg.payout_speed_time_function;
        const double minimum_scale = f.kind == LoadTimeFunctionKind::Constant ? f.constant_scale :
            (f.kind == LoadTimeFunctionKind::Ramp ? std::min(f.ramp_start_scale, f.ramp_end_scale) :
             f.sinusoidal_offset - std::abs(f.sinusoidal_amplitude));
        if (f.kind!=LoadTimeFunctionKind::PiecewiseLinear && !cfg.bidirectional_transport_enabled &&
            (cfg.payout_speed < 0.0 || minimum_scale < 0.0))
            throw std::invalid_argument("signed speed requires bidirectional_transport_enabled");
        if (cfg.bidirectional_transport_enabled && f.kind == LoadTimeFunctionKind::Sinusoidal)
            throw std::invalid_argument("bidirectional transport supports constant and continuous ramp speeds");
        if (f.kind == LoadTimeFunctionKind::Ramp && f.ramp_t1 <= f.ramp_t0 &&
            f.ramp_start_scale != f.ramp_end_scale)
            throw std::invalid_argument("material transport requires continuous speed");
    }
}

double payoutInstantaneousSpeed(const SolverCase& cfg, double time) {
    return cfg.topology == TopologyMode::PayoutRetrieval ?
        cfg.payout_speed * evaluateLoadTimeScale(cfg.payout_speed_time_function, time) : 0.0;
}

double payoutSpeedDerivative(const SolverCase& cfg, double time) {
    if (cfg.topology != TopologyMode::PayoutRetrieval) return 0.0;
    const auto& f = cfg.payout_speed_time_function;
    if (f.kind==LoadTimeFunctionKind::PiecewiseLinear) return cfg.payout_speed*tableSlope(f.points,time);
    if (f.kind == LoadTimeFunctionKind::Ramp && f.ramp_t1 > f.ramp_t0 &&
        (time > f.ramp_t0 || (cfg.bidirectional_transport_enabled && time == f.ramp_t0)) &&
        time < f.ramp_t1) {
        return cfg.payout_speed * (f.ramp_end_scale - f.ramp_start_scale) / (f.ramp_t1 - f.ramp_t0);
    }
    if (f.kind == LoadTimeFunctionKind::Sinusoidal) {
        const double omega = 6.2831853071795864769 * f.sinusoidal_frequency_hz;
        return cfg.payout_speed * f.sinusoidal_amplitude * omega *
            std::cos(omega * time + f.sinusoidal_phase);
    }
    return 0.0;
}

Vec3 inletMaterialVelocity(const SolverCase& cfg, const SimulationState& state, double time) {
    if (state.nodeCount() == 0) return {};
    Vec3 velocity = state.velocity[0];
    if (state.edgeCount() > 0 && state.rest_length[0] > 0.0) {
        velocity += (state.position[1] - state.position[0]) *
            (payoutInstantaneousSpeed(cfg, time) / state.rest_length[0]);
    }
    return velocity;
}

Vec3 forceSamplingVelocity(const SolverCase& cfg, const SimulationState& state, std::size_t node) {
    return cfg.payout_material_transport_enabled && node == 0 ?
        inletMaterialVelocity(cfg, state, state.time) : state.velocity[node];
}

namespace {
Mat3 edgeWaterDensity(const SolverCase& cfg,const SimulationState& s,std::size_t e) {
    constexpr double pi=3.14159265358979323846;
    const double area=.25*pi*s.edge_diameter[e]*s.edge_diameter[e];
    const Vec3 t=normalized(s.position[s.edge_j[e]]-s.position[s.edge_i[e]]);
    if (t.norm2()==0.) throw std::invalid_argument("consistent added mass requires a nondegenerate edge tangent");
    return directionalAddedMass(t,cfg.rho_water*area*s.edge_Ca_n[e],cfg.rho_water*area*s.edge_Ca_t[e]);
}

Vec3 inletTransportCorrection(const SolverCase& cfg,const SimulationState& s,double time) {
    const double L=s.rest_length[0], u=payoutInstantaneousSpeed(cfg,time), udot=payoutSpeedDerivative(cfg,time);
    return (s.velocity[1]-s.velocity[0])*(2.*u/L)+(s.position[1]-s.position[0])*(udot/L-2.*u*u/(L*L));
}
} // namespace

LineInertia assembleLineInertia(const SolverCase& cfg, const SimulationState& state, double time) {
    LineInertia out;
    const std::size_t n = state.nodeCount();
    out.lower.resize(n);
    out.diagonal.resize(n);
    out.upper.resize(n);
    out.transport.resize(n);
    if (!usesConsistentMass(cfg)) {
        out.diagonal = state.mass_matrix;
        // Endpoint quadrature for the same moving-inlet acceleration term.
        if (cfg.payout_material_transport_enabled && state.edgeCount())
            out.transport[0] = out.diagonal[0]*inletTransportCorrection(cfg,state,time);
        return out;
    }
    for (std::size_t e = 0; e < state.edgeCount(); ++e) {
        const auto i = static_cast<std::size_t>(state.edge_i[e]);
        const auto j = static_cast<std::size_t>(state.edge_j[e]);
        if (j != i + 1) throw std::invalid_argument("consistent inertia requires sequential edges");
        const double m = (state.edge_mass_per_length.empty() ? cfg.line.mass_per_length :
                          state.edge_mass_per_length[e]) * state.rest_length[e];
        Mat3 diag=Mat3::identity(m/3.), off=Mat3::identity(m/6.);
        if (cfg.line.added_mass_enabled) {
            const Mat3 water=edgeWaterDensity(cfg,state,e)*state.rest_length[e];
            diag+=water*(1./3.); off+=water*(1./6.);
        }
        out.diagonal[i]+=diag; out.diagonal[j]+=diag; out.upper[i]+=off; out.lower[j]+=off;
        if (e==0 && cfg.payout_material_transport_enabled) {
            // Material acceleration = N*a_mesh + N0*g on the moving first edge.
            const Vec3 g=inletTransportCorrection(cfg,state,time);
            out.transport[i]=diag*g; out.transport[j]=off*g;
        }
    }
    return out;
}

std::vector<Vec3> LineInertia::apply(const std::vector<Vec3>& values) const {
    std::vector<Vec3> out(values.size());
    for (std::size_t i = 0; i < values.size(); ++i) {
        out[i] = diagonal[i] * values[i];
        if (i > 0) out[i] += lower[i] * values[i - 1];
        if (i + 1 < values.size()) out[i] += upper[i] * values[i + 1];
    }
    return out;
}

namespace {
std::vector<Vec3> solveInertiaRows(const LineInertia& m, const SimulationState& s,
                                  std::vector<Vec3> rhs, bool impulse) {
    auto lo=m.lower, diag=m.diagonal, up=m.upper;
    for (std::size_t i=0; i<rhs.size(); ++i) {
        if (!impulse) rhs[i]-=m.transport[i];
        if (!s.active[i] || s.constrained[i]) {
            lo[i]={}; up[i]={}; diag[i]=Mat3::identity();
            rhs[i]=!impulse && s.constrained[i] ? s.acceleration[i] : Vec3{};
        }
    }
    return solveBlockTridiagonal(lo,diag,up,rhs);
}
}

std::vector<Vec3> LineInertia::acceleration(const SimulationState& state,
                                           const std::vector<Vec3>& forces) const {
    return solveInertiaRows(*this,state,forces,false);
}

std::vector<Vec3> LineInertia::impulseResponse(const SimulationState& state,
                                              const std::vector<Vec3>& impulse) const {
    return solveInertiaRows(*this,state,impulse,true);
}

MaterialMoments integrateMaterialMoments(const SolverCase& cfg, const SimulationState& state, double time,
                                        bool linear_field) {
    MaterialMoments out;
    for (std::size_t e = 0; e < state.edgeCount(); ++e) {
        const auto i = static_cast<std::size_t>(state.edge_i[e]);
        const auto j = static_cast<std::size_t>(state.edge_j[e]);
        const Vec3 vi = e == 0 ? inletMaterialVelocity(cfg, state, time) : state.velocity[i];
        const Vec3 vj = state.velocity[j];
        const double m = (state.edge_mass_per_length.empty() ? cfg.line.mass_per_length :
                          state.edge_mass_per_length[e]) * state.rest_length[e];
        out.mass += m;
        out.momentum += (vi + vj) * (m / 2.0);
        out.kinetic_energy += !linear_field && cfg.mass_discretization==MassDiscretization::Lumped ?
            m / 4.0 * (vi.norm2()+vj.norm2()) : m / 6.0 * (dot(vi, vi) + dot(vi, vj) + dot(vj, vj));
    }
    return out;
}

WaterInertiaSample sampleConsistentWaterInertia(const SolverCase& cfg,const SimulationState& s,
        double time,const std::vector<Vec3>* acceleration,bool linear_field) {
    WaterInertiaSample out;
    if (!cfg.line.added_mass_enabled || (!usesConsistentMass(cfg) && !cfg.payout_material_transport_enabled)) return out;
    if (acceleration) out.inertial_load.resize(s.nodeCount());
    if (!linear_field && !usesConsistentMass(cfg)) {
        for (size_t i=0;i<s.nodeCount();++i) {
            const Mat3 water=s.mass_matrix[i]-Mat3::identity(s.mass_inertia[i]);
            const Vec3 v=(i==0 ? inletMaterialVelocity(cfg,s,time) : s.velocity[i])-cfg.current_velocity;
            const Vec3 p=water*v;
            out.momentum+=p;
            out.kinetic_energy+=.5*dot(v,p);
            if (acceleration) out.inertial_load[i]=water*((*acceleration)[i]+
                (i==0 ? inletTransportCorrection(cfg,s,time) : Vec3{}));
        }
        return out;
    }
    for (size_t e=0;e<s.edgeCount();++e) {
        const auto i=s.edge_i[e], j=s.edge_j[e];
        const Mat3 sixth=edgeWaterDensity(cfg,s,e)*(s.rest_length[e]/6.);
        const bool moving_inlet=e==0 && cfg.payout_material_transport_enabled;
        // Effective water momentum/energy are relative to the undisturbed water.
        // A uniform steady velocity shift does not change material acceleration below.
        const Vec3 v=(moving_inlet ? inletMaterialVelocity(cfg,s,time) : s.velocity[i])-cfg.current_velocity;
        const Vec3 w=s.velocity[j]-cfg.current_velocity;
        const Vec3 pi=sixth*(v*2.+w), pj=sixth*(v+w*2.);
        out.momentum+=pi+pj;
        out.kinetic_energy+=.5*(dot(v,pi)+dot(w,pj));
        if (acceleration) {
            const Vec3 a=(*acceleration)[i]+(moving_inlet ? inletTransportCorrection(cfg,s,time) : Vec3{});
            const Vec3 b=(*acceleration)[j];
            out.inertial_load[i]+=sixth*(a*2.+b);
            out.inertial_load[j]+=sixth*(a+b*2.);
        }
    }
    return out;
}

}  // namespace dynamics_solver
