#include "dynamics_solver/model/payout_retrieval_topology.h"
#include "dynamics_solver/model/axial_material.h"
#include "dynamics_solver/physics/prescribed_tow_point_boundary.h"
#include "dynamics_solver/physics/seabed_contact_model.h"
#include "dynamics_solver/model/line_inertia.h"
#include "dynamics_solver/model/der_axial_model.h"
#include "local_arc_candidate.h"
#include "fairlead_mesh.h"
#include "dynamics_solver/core/piecewise_linear.h"

#include <algorithm>
#include <array>
#include <cmath>
#include <cstddef>
#include <limits>
#include <stdexcept>
#include <vector>

namespace dynamics_solver {

namespace {

template <typename T>
void insertValue(std::vector<T>& values, std::size_t index, const T& value) {
    values.insert(values.begin() + static_cast<std::ptrdiff_t>(std::min(index, values.size())), value);
}

template <typename T>
void eraseValue(std::vector<T>& values, std::size_t index) {
    if (index < values.size()) {
        values.erase(values.begin() + static_cast<std::ptrdiff_t>(index));
    }
}

Vec3 initialDirection(const SolverCase& cfg) {
    switch (cfg.initial_geometry) {
    case InitialGeometryKind::Polyline:
        throw std::invalid_argument("polyline requires fixed length");
    case InitialGeometryKind::HorizontalX:
        return {1.0, 0.0, 0.0};
    case InitialGeometryKind::VerticalDown:
        return {0.0, 0.0, -1.0};
    }
    return {1.0, 0.0, 0.0};
}

double timeScale(const LoadTimeFunction& time_function, double time) {
    constexpr double kPi = 3.141592653589793238462643383279502884;
    switch (time_function.kind) {
    case LoadTimeFunctionKind::PiecewiseLinear: return tableScale(time_function.points,time);
    case LoadTimeFunctionKind::Constant:
        return time_function.constant_scale;
    case LoadTimeFunctionKind::Ramp:
        if (time_function.ramp_t1 <= time_function.ramp_t0) {
            return time >= time_function.ramp_t1 ? time_function.ramp_end_scale : time_function.ramp_start_scale;
        }
        if (time <= time_function.ramp_t0) {
            return time_function.ramp_start_scale;
        }
        if (time >= time_function.ramp_t1) {
            return time_function.ramp_end_scale;
        }
        {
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

double integratedTimeScale(
    const LoadTimeFunction& time_function,
    double start_time,
    double end_time) {
    constexpr double kPi = 3.141592653589793238462643383279502884;
    if (end_time <= start_time) {
        return 0.0;
    }

    switch (time_function.kind) {
    case LoadTimeFunctionKind::PiecewiseLinear: return tableIntegral(time_function.points,start_time,end_time);
    case LoadTimeFunctionKind::Constant:
        return time_function.constant_scale * (end_time - start_time);
    case LoadTimeFunctionKind::Ramp: {
        if (time_function.ramp_t1 <= time_function.ramp_t0) {
            const double split = std::clamp(time_function.ramp_t1, start_time, end_time);
            return time_function.ramp_start_scale * (split - start_time) +
                   time_function.ramp_end_scale * (end_time - split);
        }

        double integral = 0.0;
        double cursor = start_time;
        const double before_end = std::min(end_time, time_function.ramp_t0);
        if (before_end > cursor) {
            integral += time_function.ramp_start_scale * (before_end - cursor);
            cursor = before_end;
        }
        const double ramp_end = std::min(end_time, time_function.ramp_t1);
        if (ramp_end > cursor) {
            const double scale0 = timeScale(time_function, cursor);
            const double scale1 = timeScale(time_function, ramp_end);
            integral += 0.5 * (scale0 + scale1) * (ramp_end - cursor);
            cursor = ramp_end;
        }
        if (end_time > cursor) {
            integral += time_function.ramp_end_scale * (end_time - cursor);
        }
        return integral;
    }
    case LoadTimeFunctionKind::Sinusoidal: {
        const double omega = 2.0 * kPi * time_function.sinusoidal_frequency_hz;
        const double offset = time_function.sinusoidal_offset * (end_time - start_time);
        if (std::abs(omega) <= 1e-14) {
            return offset +
                   time_function.sinusoidal_amplitude *
                       std::sin(time_function.sinusoidal_phase) *
                       (end_time - start_time);
        }
        const double oscillatory =
            time_function.sinusoidal_amplitude *
            (std::cos(omega * start_time + time_function.sinusoidal_phase) -
             std::cos(omega * end_time + time_function.sinusoidal_phase)) /
            omega;
        return offset + oscillatory;
    }
    }
    return end_time - start_time;
}

double payoutLengthIncrement(
    const SolverCase& cfg,
    double start_time,
    double dt) {
    return cfg.payout_speed *
           integratedTimeScale(
               cfg.payout_speed_time_function,
               start_time,
               start_time + dt);
}

double clampFirstEdge(double value, double min_length, double max_length) {
    if (max_length <= 0.0) {
        return 0.0;
    }
    const double safe_min = std::clamp(min_length, 0.0, max_length);
    return std::clamp(value, safe_min, max_length);
}

void insertNodeAt(
    SimulationState& state,
    std::size_t index,
    const Vec3& position,
    const Vec3& velocity,
    const Vec3& acceleration) {
    insertValue(state.s, index, 0.0);
    insertValue(state.node_id, index, state.next_node_id++);
    insertValue(state.position, index, position);
    insertValue(state.velocity, index, velocity);
    insertValue(state.acceleration, index, acceleration);
    insertValue(state.force, index, Vec3{});
    insertValue(state.bending_force, index, Vec3{});
    insertValue(state.contact_force, index, Vec3{});
    insertValue(state.contact_normal_force, index, Vec3{});
    insertValue(state.contact_friction_force, index, Vec3{});
    insertValue(state.contact_tangent_drive_force, index, Vec3{});
    insertValue(state.contact_penetration, index, 0.0);
    insertValue(state.contact_tangent_speed, index, 0.0);
    insertValue(state.contact_friction_utilization, index, 0.0);
    insertValue(state.contact_sticking, index, static_cast<std::uint8_t>(0));
    insertValue(state.contact_slipping, index, static_cast<std::uint8_t>(0));
    insertValue(state.contact_mode, index, static_cast<std::uint8_t>(0));
    insertValue(state.contact_stick_anchor, index, Vec3{});
    insertValue(state.mass_inertia, index, 0.0);
    insertValue(state.mass_gravity, index, 0.0);
    insertValue(state.inverse_mass, index, 0.0);
    insertValue(state.mass_matrix, index, Mat3{});
    insertValue(state.inverse_mass_matrix, index, Mat3{});
    insertValue(state.added_mass_normal, index, 0.0);
    insertValue(state.added_mass_tangential, index, 0.0);
    insertValue(state.representative_length, index, 0.0);
    insertValue(state.constrained, index, static_cast<std::uint8_t>(0));
    insertValue(state.constrained_displacement, index, Vec3{});
    insertValue(state.constrained_step_acceleration, index, Vec3{});
    insertValue(state.active, index, static_cast<std::uint8_t>(1));
    state.markKinematicsDirty();
}

void eraseNodeAt(SimulationState& state, std::size_t index) {
    eraseValue(state.s, index);
    eraseValue(state.node_id, index);
    eraseValue(state.position, index);
    eraseValue(state.velocity, index);
    eraseValue(state.acceleration, index);
    eraseValue(state.force, index);
    eraseValue(state.bending_force, index);
    eraseValue(state.contact_force, index);
    eraseValue(state.contact_normal_force, index);
    eraseValue(state.contact_friction_force, index);
    eraseValue(state.contact_tangent_drive_force, index);
    eraseValue(state.contact_penetration, index);
    eraseValue(state.contact_tangent_speed, index);
    eraseValue(state.contact_friction_utilization, index);
    eraseValue(state.contact_sticking, index);
    eraseValue(state.contact_slipping, index);
    eraseValue(state.contact_mode, index);
    eraseValue(state.contact_stick_anchor, index);
    eraseValue(state.mass_inertia, index);
    eraseValue(state.mass_gravity, index);
    eraseValue(state.inverse_mass, index);
    eraseValue(state.mass_matrix, index);
    eraseValue(state.inverse_mass_matrix, index);
    eraseValue(state.added_mass_normal, index);
    eraseValue(state.added_mass_tangential, index);
    eraseValue(state.representative_length, index);
    eraseValue(state.constrained, index);
    eraseValue(state.constrained_displacement, index);
    eraseValue(state.constrained_step_acceleration, index);
    eraseValue(state.active, index);
    state.markKinematicsDirty();
}

void rebuildSequentialEdges(const SolverCase& cfg, SimulationState& state, const std::vector<double>& rest_lengths) {
    state.resizeEdges(rest_lengths.size());
    for (std::size_t e = 0; e < rest_lengths.size(); ++e) {
        state.edge_i[e] = static_cast<int>(e);
        state.edge_j[e] = static_cast<int>(e + 1);
        state.rest_length[e] = rest_lengths[e];
        state.edge_diameter[e] = cfg.line.diameter;
        state.edge_Ca_n[e] = cfg.line.added_mass_enabled ? cfg.line.Ca_n : 0.0;
        state.edge_Ca_t[e] = cfg.line.added_mass_enabled ? cfg.line.Ca_t : 0.0;
    }
}

// Edit only the affected edge records. In a sequential chain the numerical
// connectivity at every existing array slot is unchanged (i -> i+1).
void spliceGradedEdge(SimulationState& s, size_t e, size_t node, bool split) {
    auto splice=[&](auto& values) {
        if (split) {
            const auto value=values.at(e);
            insertValue(values,e+1,value);
        } else eraseValue(values,e+1);
    };
    splice(s.rest_length); splice(s.edge_EA); splice(s.edge_EI); splice(s.edge_diameter);
    splice(s.edge_Cd_n); splice(s.edge_Cd_t); splice(s.edge_Ca_n); splice(s.edge_Ca_t);
    splice(s.edge_damping_per_length); splice(s.edge_wet_weight_per_length);
    splice(s.edge_length); splice(s.edge_tangent); splice(s.tension); splice(s.strain);
    splice(s.edge_twist); splice(s.edge_twist_rate); splice(s.edge_lambda_length);
    if (split) {
        const int n=static_cast<int>(s.edgeCount());
        s.edge_i.push_back(n); s.edge_j.push_back(n+1);
        insertValue(s.curvature,node,0.);
    } else {
        s.edge_i.pop_back(); s.edge_j.pop_back(); eraseValue(s.curvature,node);
    }
    s.markKinematicsDirty();
}

double eventSpacing(const SolverCase& c,const SimulationState& s) {
    return c.fairlead_mesh.enabled || s.edgeCount()<2 ?
        payoutNominalFirstEdgeLength(c) : s.rest_length[1];
}

void refreshPayoutDiagnostics(const SolverCase& cfg,SimulationState& state, double speed, double min_first_edge_length) {
    double deployed_length = 0.0;
    for (double rest : state.rest_length) {
        deployed_length += rest;
    }
    state.payout_deployed_length = deployed_length;
    state.payout_speed = speed;
    state.payout_first_edge_rest_length = state.rest_length.empty() ? 0.0 : state.rest_length[0];
    state.payout_min_first_edge_length = min_first_edge_length;
    state.payout_first_edge_at_min =
        (!state.rest_length.empty() &&
         std::abs(state.rest_length[0] - min_first_edge_length) <= 1e-12)
            ? 1
            : 0;
    const double nominal = cfg.fairlead_mesh.enabled ? cfg.fairlead_mesh.near_ds :
        state.rest_length.size() > 1 ? state.rest_length[1] : state.payout_first_edge_rest_length;
    state.payout_first_edge_at_max =
        (!state.rest_length.empty() && std::abs(state.rest_length[0] - nominal) <= 1e-12) ? 1 : 0;
}

void refreshArcLengthAndMass(const SolverCase& cfg, SimulationState& state) {
    if (state.nodeCount() == 0) {
        return;
    }

    state.s[0] = 0.0;
    for (std::size_t e = 0; e < state.edgeCount(); ++e) {
        const auto j = static_cast<std::size_t>(state.edge_j[e]);
        if (j < state.s.size()) {
            state.s[j] = state.s[static_cast<std::size_t>(state.edge_i[e])] + state.rest_length[e];
        }
    }

    for (std::size_t i = 0; i < state.nodeCount(); ++i) {
        double representative = 0.0;
        if (i > 0 && i - 1 < state.rest_length.size()) {
            representative += 0.5 * state.rest_length[i - 1];
        }
        if (i < state.rest_length.size()) {
            representative += 0.5 * state.rest_length[i];
        }
        state.representative_length[i] = representative;
        state.mass_inertia[i] = cfg.line.mass_per_length * representative;
        state.mass_gravity[i] = cfg.line.mass_per_length * representative;
        state.inverse_mass[i] = state.mass_inertia[i] > 0.0 ? 1.0 / state.mass_inertia[i] : 0.0;
        state.mass_matrix[i] = Mat3::identity(state.mass_inertia[i]);
        state.inverse_mass_matrix[i] = Mat3::identity(state.inverse_mass[i]);
    }
}

bool applyReleaseEvent(
    const SolverCase& cfg,
    SimulationState& state,
    double nominal,
    double min_first_edge,
    double event_time) {
    if (state.nodeCount() < 2 || state.rest_length.empty()) {
        return false;
    }

    const double old_first_rest = state.rest_length[0];
    const double exposed = old_first_rest - nominal;
    if (exposed < min_first_edge - 1e-10) {
        return false;
    }

    const double split_fraction =
        std::clamp(exposed / old_first_rest, 0.0, 1.0);
    const Vec3 new_position =
        state.position[0] +
        (state.position[1] - state.position[0]) * split_fraction;
    Vec3 new_velocity =
        state.velocity[0] +
        (state.velocity[1] - state.velocity[0]) * split_fraction;
    if (cfg.payout_release_strain_rate_mapping_enabled || cfg.payout_material_transport_enabled) {
        // Differentiate the moving split coordinate: the nominal child has
        // fixed material length while only the first child continues to grow.
        const double rest_rate = cfg.payout_speed *
            timeScale(cfg.payout_speed_time_function, event_time);
        const double fraction_rate =
            (1.0 - split_fraction) * rest_rate / old_first_rest;
        new_velocity +=
            (state.position[1] - state.position[0]) * fraction_rate;
    }
    Vec3 new_acceleration =
        state.acceleration[0] +
        (state.acceleration[1] - state.acceleration[0]) * split_fraction;
    if (cfg.payout_material_transport_enabled) {
        const double u = payoutInstantaneousSpeed(cfg,event_time);
        const double udot = payoutSpeedDerivative(cfg,event_time);
        new_acceleration += (state.velocity[1]-state.velocity[0]) *
            (2.0*(1.0-split_fraction)*u/old_first_rest) +
            (state.position[1]-state.position[0]) * ((1.0-split_fraction)*
                (udot/old_first_rest-2.0*u*u/(old_first_rest*old_first_rest)));
    }
    insertNodeAt(
        state,
        1,
        new_position,
        new_velocity,
        new_acceleration);
    if (cfg.fairlead_mesh.enabled) {
        spliceGradedEdge(state,0,1,true);
        state.rest_length[0]=exposed; state.rest_length[1]=nominal;
    } else {
        auto rest=state.rest_length;
        rest.front()=nominal;
        rest.insert(rest.begin(),exposed);
        rebuildSequentialEdges(cfg,state,rest);
    }
    ++state.payout_node_release_count;
    return true;
}

void validateRetrievableNode(const SolverCase& cfg, const SimulationState& state, std::size_t node) {
    for (const auto& force : cfg.nodal_forces) {
        if (state.nodeIndexForInitialId(force.node) == node)
            throw std::runtime_error("cannot retrieve a node with an attached nodal force");
    }
    for (const auto& spring : cfg.spring_dampers) {
        if (state.nodeIndexForInitialId(spring.node) == node)
            throw std::runtime_error("cannot retrieve a node with an attached spring-damper");
    }
}

bool attached(const SolverCase& c,const SimulationState& s,size_t i) {
    const int id=s.node_id[i];
    if (id<0 || static_cast<size_t>(id)>=s.initial_node_count) return false;
    for (const auto& f:c.nodal_forces) if (f.node==id) return true;
    for (const auto& f:c.spring_dampers) if (f.node==id) return true;
    return false;
}

void splitMaterialEdge(SimulationState& s,size_t e) {
    const double half=.5*s.rest_length[e];
    const auto midpoint=[e](const auto& v){ return (v[e]+v[e+1])*.5; };
    insertNodeAt(s,e+1,midpoint(s.position),midpoint(s.velocity),midpoint(s.acceleration));
    spliceGradedEdge(s,e,e+1,true);
    s.rest_length[e]=s.rest_length[e+1]=half;
}

bool sameSection(const SimulationState& s,size_t e) {
    return s.edge_EA[e]==s.edge_EA[e+1] && s.edge_EI[e]==s.edge_EI[e+1] &&
           s.edge_diameter[e]==s.edge_diameter[e+1] && s.edge_Ca_n[e]==s.edge_Ca_n[e+1] &&
           s.edge_Ca_t[e]==s.edge_Ca_t[e+1] && s.edge_Cd_n[e]==s.edge_Cd_n[e+1] &&
           s.edge_Cd_t[e]==s.edge_Cd_t[e+1] && s.edge_damping_per_length[e]==s.edge_damping_per_length[e+1] &&
           s.edge_wet_weight_per_length[e]==s.edge_wet_weight_per_length[e+1];
}

// Optional coarsening may be deferred. Never erase an attachment, a material
// interface, or a bend to meet the target spacing.
bool redundantKnot(const SolverCase& c,const SimulationState& s,size_t e,Vec3& correction) {
    if (!s.active[e+1] || s.constrained[e+1] || attached(c,s,e+1) || !sameSection(s,e)) return false;
    const double L=s.rest_length[e]+s.rest_length[e+1], f=s.rest_length[e]/L;
    const auto dp=s.position[e+2]-s.position[e], dv=s.velocity[e+2]-s.velocity[e];
    const auto mismatch=s.velocity[e+1]-s.velocity[e]-dv*f;
    if ((s.position[e+1]-s.position[e]-dp*f).norm()<=1e-12*L &&
        mismatch.norm()<=1e-12*(1.+dv.norm())) return true;
    // A slightly non-affine velocity on a straight patch can also be
    // coarsened: use its one remaining interior DOF for momentum, not damping.
    if (e+2>=s.edgeCount() || !s.active[e+2] || s.constrained[e+2] || attached(c,s,e+2) ||
        !sameSection(s,e+1)) return false;
    const auto ab=s.position[e+1]-s.position[e], bc=s.position[e+2]-s.position[e+1],
               cd=s.position[e+3]-s.position[e+2];
    if (ab.norm()==0 || bc.norm()==0 || cd.norm()==0 ||
        (normalized(ab)-normalized(bc)).norm()>1e-13 ||
        (normalized(bc)-normalized(cd)).norm()>1e-13) return false;
    const double ea=c.line.EA, l=s.rest_length[e], h=s.rest_length[e+1], k=s.rest_length[e+2];
    // This coarsening guard compares signed extensions even on slack edges.
    const double t1=evaluateAxialMaterial(ea,ab.norm()/l-1,1.).force;
    const double t2=evaluateAxialMaterial(ea,bc.norm()/h-1,1.).force;
    if (std::abs(t1-t2)>1e-6+.01*std::max(std::abs(t1),std::abs(t2))) return false;
    const auto delta=mismatch*(L/(L+k));
    // Bound either kinetic-energy error in a translating frame. The three
    // collinear uniform edges have the same water tensor, so conserving the
    // velocity integral conserves body and added-water momentum separately.
    const double mu=std::max(c.line.mass_per_length,c.line.added_mass_enabled ?
        .25*std::acos(-1.)*c.rho_water*c.line.diameter*c.line.diameter*
            std::max(c.line.Ca_n,c.line.Ca_t) : 0.);
    const double vmax=std::max({dv.norm(),(s.velocity[e+1]-s.velocity[e]).norm(),
        (s.velocity[e+3]-s.velocity[e]).norm()})+delta.norm();
    if (mu*(L+k)*vmax*(delta.norm()+mismatch.norm())>1e-12) return false;
    correction=delta;
    return true;
}

void maintainGradedWindow(const SolverCase& c,SimulationState& s,bool releasing) {
    double start=s.rest_length[0];
    for (size_t e=1;e<s.edgeCount() && start<c.fairlead_mesh.radius;) {
        const double l=s.rest_length[e];
        if (!releasing && l>1.5*detail::targetSpacing(c,start+.5*l) &&
            start+.5*l<=c.fairlead_mesh.radius) {
            splitMaterialEdge(s,e);
            ++s.fairlead_window_splits;
            continue;
        }
        // Keep the two inlet children intact for event diagnostics.
        if (releasing && e>=2 && e+1<s.edgeCount()) {
            const double next=s.rest_length[e+1], L=l+next;
            const double target=detail::targetSpacing(c,start+.5*L);
            Vec3 correction{};
            if (start+L<c.fairlead_mesh.radius && L<=1.2*target &&
                L<=detail::farSpacing(c)*(1.+1e-12) && std::min(l,next)<.7*target &&
                redundantKnot(c,s,e,correction)) {
                eraseNodeAt(s,e+1); spliceGradedEdge(s,e,e+1,false);
                s.rest_length[e]=L;
                s.velocity[e+1]+=correction;
                ++s.fairlead_window_merges;
                continue;
            }
        }
        start+=s.rest_length[e++];
    }
}

}  // namespace

// A-B-C-D -> A-Q-D. Never move the outside endpoints.
const char* detail::proposeLocalArc(const SolverCase& cfg, const SimulationState& s, double time,
                                   ArcMerge& out, std::optional<double> fixed_cut) {
    if (s.edgeCount()<3) return "direct-unsupported-patch";
    const auto& r = s.position;
    const auto& l = s.rest_length;
    const double L = l[0]+l[1];
    const double eps = 128*std::numeric_limits<double>::epsilon()*L;
    if (s.tension[0]<=0 || s.tension[1]<=0)
        return "direct-no-risk";
    if (!s.active[1] || !s.active[3] || s.tension[2]<=0 ||
        !cfg.distributed_forces.empty())
        return "direct-unsupported-patch";
    for (const auto& force : cfg.nodal_forces)
        if (s.nodeIndexForInitialId(force.node)==2) return "direct-attached";
    for (const auto& spring : cfg.spring_dampers)
        if (s.nodeIndexForInitialId(spring.node)==2) return "direct-attached";
    if (s.edge_EA[0]!=s.edge_EA[1] || s.edge_EA[1]!=s.edge_EA[2])
        return "direct-unsupported-patch";

    const double S = L+l[2];
    const std::array<double,4> m{0.,l[0],L,S};
    const std::array<Vec3,4> p{Vec3{},r[1]-r[0],r[2]-r[0],r[3]-r[0]};
    const double d = p[3].norm();
    if (d<=eps) return "direct-degenerate";
    const Vec3 axis = p[3]*(1./d);
    const Vec3 b = p[1]-axis*dot(p[1],axis), c = p[2]-axis*dot(p[2],axis);
    const Vec3 radial = b.norm()>c.norm() ? b : c;
    if (radial.norm()<=eps) return "direct-degenerate";
    const Vec3 perp = radial*(1./radial.norm());
    if (std::abs(dot(cross(axis,perp),p[1]))>1e-10*S ||
        std::abs(dot(cross(axis,perp),p[2]))>1e-10*S)
        return "direct-nonplanar";

    const double minimum = payoutResolvedMinFirstEdgeLength(cfg,l[1]);
    const double lo = minimum+.5*l[1], hi = S-minimum;
    if (fixed_cut && !(*fixed_cut>=minimum && *fixed_cut<=hi)) return "direct-infeasible";
    std::array<double,4> arc{};
    for (int i=0;i<3;++i) arc[i+1]=arc[i]+(p[i+1]-p[i]).norm();
    double best = std::numeric_limits<double>::infinity();
    Vec3 qpos;
    const int trials = fixed_cut ? 1 : (hi>=lo ? 513 : 0);
    for (int k=0;k<trials;++k) {
        const double q = fixed_cut ? *fixed_cut : lo+(hi-lo)*k/512.;
        if (q>=S || q>=S-q+minimum-eps) continue; // keep clearance to the next release threshold
        const int e = q<m[1] ? 0 : q<m[2] ? 1 : 2;
        const double f = (q-m[e])/l[e];
        const double a = arc[e]+f*(arc[e+1]-arc[e]), h2 = arc[3]-a;
        if (std::abs(a-h2)>d+eps || arc[3]<d-eps) continue;
        const double x = (d*d+(a-h2)*arc[3])/(2*d);
        const double y = std::sqrt(std::max(0.,(a-x)*(a+x)));
        for (double sign : {-1.,1.}) {
            const Vec3 Q = axis*x+perp*(sign*y);
            auto newAt = [&](double u) {
                return u<=q ? Q*(u/q) : Q+(p[3]-Q)*((u-q)/(S-q));
            };
            // Between knots both material curves are linear: the maximum
            // positional error is attained at B, C or the trial cut.
            const double err = std::max({(newAt(m[1])-p[1]).norm(),(newAt(m[2])-p[2]).norm(),
                                         (Q-(p[e]+(p[e+1]-p[e])*f)).norm()});
            if (err<best) {
                best=err; out.cut=q; qpos=Q;
                out.acceleration=s.acceleration[e]+(s.acceleration[e+1]-s.acceleration[e])*f;
            }
        }
    }
    if (!std::isfinite(best)) return "direct-infeasible";
    out.position=r[0]+qpos;
    // Integrated linear material momentum on the patch (common rho/2
    // omitted). Q is the sole unknown; its coefficient is q+(S-q)=S.
    const Vec3 oldP=(inletMaterialVelocity(cfg,s,time)+s.velocity[1])*l[0]+
        (s.velocity[1]+s.velocity[2])*l[1]+(s.velocity[2]+s.velocity[3])*l[2];
    const Vec3 inlet=s.velocity[0]+qpos*(payoutInstantaneousSpeed(cfg,time)/out.cut);
    out.velocity=(oldP-inlet*out.cut-s.velocity[3]*(S-out.cut))*(1./S);
    return "local-arc";
}

namespace {
const char* selectArcMerge(const SolverCase& cfg, const SimulationState& s, double time, detail::ArcMerge& out) {
    const double eps=128*std::numeric_limits<double>::epsilon()*(s.rest_length[0]+s.rest_length[1]);
    if (s.tension[0]<=0 || s.tension[1]<=0 || s.last_retrieval_direct_extension>eps)
        return "direct-no-risk";
    return detail::proposeLocalArc(cfg,s,time,out);
}

// Splitting the parent preserves the original corner; merging across it does not.
bool needsWetRetrievalTrial(const SolverCase& cfg,const SimulationState& s,bool release,double time) {
    if (!cfg.water_collinear_events_enabled)
        throw std::runtime_error("8C-1: consistent added mass does not support crossing a release or retrieval event");
    if (cfg.seabed_enabled) {
        // Split touches AB; direct merge also changes the surviving C's velocity.
        // With linear edges on a flat bed, clear endpoints imply a clear patch.
        const size_t patchNodes=release ? 2u : 3u;
        for (size_t i=0;i<std::min(patchNodes,s.nodeCount());++i)
            if (!(seabedContactGap(cfg,s,i,cfg.seabed_z)>0.))
                throw std::runtime_error("F08-2: fairlead remesh patch touches the seabed");
        // The remap only transfers history outside the patch. A sliding pair at
        // an event has not been validated, even though it may slide between events.
        if (cfg.seabed_friction_enabled && (cfg.seabed_friction_coefficient>0. ||
            cfg.seabed_static_friction_coefficient>0. || cfg.seabed_dynamic_friction_coefficient>0.)) {
            size_t count=0, first=0;
            bool bothStuck=true;
            for (size_t i=0;i<s.nodeCount();++i) {
                if (!s.active[i] || s.constrained[i] || seabedContactGap(cfg,s,i,cfg.seabed_z)>0.) continue;
                if (count==0) first=i;
                ++count;
                if (count>2 || (count==2 && i!=first+1))
                    throw std::runtime_error("F08-5: unsupported contact set at wet event");
                bothStuck=bothStuck && s.contact_sticking[i] && !s.contact_slipping[i];
            }
            if (count==2 && !bothStuck)
                throw std::runtime_error("F08-5: wet event requires both adjacent contacts to be sticking");
        }
    }
    if ((release && cfg.release_split_policy!=ReleaseSplitPolicy::EqualTension) ||
        (!release && cfg.retrieval_merge_policy==RetrievalMergePolicy::AdaptiveArc))
        throw std::runtime_error("8C-2a requires equal-tension release or direct retrieval");
    // rebuildSequentialEdges currently rebuilds uniform properties on ALL edges.
    for (size_t i=0;i<s.edgeCount();++i)
        if (s.edge_diameter[i]!=cfg.line.diameter || s.edge_Ca_n[i]!=cfg.line.Ca_n || s.edge_Ca_t[i]!=cfg.line.Ca_t)
            throw std::runtime_error("8C-2a requires uniform added-water properties");
    constexpr double tol=1e-11;
    const Vec3 a=s.position[1]-s.position[0];
    if (!(a.norm()>1e-12 && s.rest_length[0]>0))
        throw std::runtime_error("8C-2a degenerate first edge");
    if (s.edgeCount()==1) {
        if (release) return false;
        throw std::runtime_error("8C-2a retrieval requires two edges");
    }
    const Vec3 b=s.position[2]-s.position[1];
    if (!(b.norm()>1e-12 && s.rest_length[1]>0))
        throw std::runtime_error("degenerate adjacent edge in added-water remesh");
    // Splitting AB inserts a point on AB; it neither moves B nor replaces BC.
    // Only retrieval takes a chord across the old corner.
    if (release) return false;
    if (cfg.retrieval_merge_policy==RetrievalMergePolicy::DirectTwoDegrees) {
        if (!sameSection(s,0)) throw std::runtime_error("water retrieval cannot merge a material interface");
        const auto u=normalized(a), v=normalized(b);
        const double turn=std::atan2(cross(u,v).norm(),dot(u,v));
        const double limit=std::acos(-1.)/90.;
        if (!(turn<=limit+8*std::numeric_limits<double>::epsilon()))
            throw std::runtime_error("wet direct retrieval: inlet turn exceeds 2 degrees");
        return false; // Direct merge, no tension or energy trial.
    }
    if (!((normalized(a)-normalized(b)).norm()<=tol))
        throw std::runtime_error("8C-2a retrieval requires codirectional collinear inlet edges");
    const double f=s.rest_length[0]/(s.rest_length[0]+s.rest_length[1]);
    const bool equalStretch=(a-(a+b)*f).norm()<=tol*std::min(a.norm(),b.norm());
    const Vec3 inlet=inletMaterialVelocity(cfg,s,time), dv=s.velocity[2]-inlet;
    const bool affine=(s.velocity[1]-inlet-dv*f).norm()<=tol*(1.+dv.norm());
    if (cfg.water_retrieval_trial.enabled) {
        if (!sameSection(s,0)) throw std::runtime_error("water retrieval cannot merge a material interface");
        return !equalStretch || !affine;
    }
    if (!equalStretch)
        throw std::runtime_error("8C-2a retrieval cannot merge unequal material stretches");
    if (!affine)
        throw std::runtime_error("8C-2a retrieval cannot merge non-affine material velocity");
    return false;
}

bool applyRetrievalEvent(
    const SolverCase& cfg,
    SimulationState& state, double time) {
    if (state.nodeCount() <= 2 || state.edgeCount() <= 1) {
        return false;
    }
    validateRetrievableNode(cfg, state, 1);
    state.last_retrieval_direct_extension = (state.position[2]-state.position[0]).norm() -
        (state.rest_length[0]+state.rest_length[1]);
    detail::ArcMerge arc{};
    state.last_retrieval_merge = cfg.retrieval_merge_policy == RetrievalMergePolicy::AdaptiveArc ?
        selectArcMerge(cfg,state,time,arc) : retrievalMergePolicyName(cfg.retrieval_merge_policy);
    // The boundary keeps its prescribed mesh velocity. Project the lost
    // piecewise-linear material momentum onto the first surviving material node.
    Vec3 dv{};
    if (cfg.bidirectional_transport_enabled) {
        if (state.constrained[1] || state.constrained[2] || !state.active[2])
            throw std::runtime_error("material retrieval requires free active material nodes");
        const double l=state.rest_length[0], h=state.rest_length[1], L=l+h;
        const Vec3 old_inlet=inletMaterialVelocity(cfg,state,time);
        const Vec3 new_inlet=state.velocity[0]+(state.position[2]-state.position[0])*
            (payoutInstantaneousSpeed(cfg,time)/L);
        const double next=state.edgeCount()>2 ? state.rest_length[2] : 0.;
        dv=((old_inlet+state.velocity[1])*l+(state.velocity[1]+state.velocity[2])*h
            -(new_inlet+state.velocity[2])*L)*(1./(L+next));
    }

    const double next_first =
        state.rest_length[1] + state.rest_length[0];
    if (cfg.fairlead_mesh.enabled) {
        const double path=(state.position[1]-state.position[0]).norm()+
                          (state.position[2]-state.position[1]).norm();
        const double chord=(state.position[2]-state.position[0]).norm();
        if (cfg.retrieval_merge_policy!=RetrievalMergePolicy::DirectTwoDegrees &&
            path-chord > 1e-12*next_first+.05*std::max(0.,path-next_first))
            throw std::runtime_error("fairlead_mesh: direct retrieval would discard a significant bend");
        eraseNodeAt(state,1);
        spliceGradedEdge(state,0,1,false);
        state.rest_length[0]=next_first;
        if (cfg.bidirectional_transport_enabled) state.velocity[1]+=dv;
        ++state.payout_node_retrieval_count;
        return true;
    }
    std::vector<double> rest_lengths;
    rest_lengths.reserve(state.edgeCount() - 1);
    rest_lengths.push_back(next_first);
    for (std::size_t e = 2; e < state.rest_length.size(); ++e) {
        rest_lengths.push_back(state.rest_length[e]);
    }

    eraseNodeAt(state, 1);
    if (arc.cut>0) {
        rest_lengths[1] += next_first-arc.cut;
        rest_lengths[0] = arc.cut;
        state.position[1]=arc.position;
        state.velocity[1]=arc.velocity;
        state.acceleration[1]=arc.acceleration;
        state.node_id[1]=state.next_node_id++;
    } else if (cfg.bidirectional_transport_enabled) state.velocity[1]+=dv;
    rebuildSequentialEdges(cfg, state, rest_lengths);
    ++state.payout_node_retrieval_count;
    return true;
}

void prepareGradedRetrieval(const SolverCase& c,SimulationState& s,double nominal) {
    if (!c.fairlead_mesh.enabled) return;
    if (!sameSection(s,0)) throw std::runtime_error("fairlead_mesh: cannot retrieve across a material interface");
    while (s.rest_length[1]>nominal*(1.+1e-12)) {
        splitMaterialEdge(s,1);
        ++s.fairlead_window_splits;
    }
}

// The material-velocity projection can change the surviving node C. Include
// its outgoing edge CD in the budget; checking only AB + BC misses its inertia.
SimulationState inletTrialPatch(const SimulationState& source) {
    const auto edges=std::min<size_t>(source.edgeCount(),3);
    SimulationState p;
    p.resizeNodes(edges+1); p.resizeEdges(edges);
    p.time=source.time; p.initial_node_count=source.initial_node_count; p.next_node_id=source.next_node_id;
    auto take=[&](auto& dst,const auto& src){std::copy_n(src.begin(),dst.size(),dst.begin());};
    take(p.node_id,source.node_id); take(p.position,source.position); take(p.velocity,source.velocity);
    take(p.acceleration,source.acceleration); take(p.active,source.active); take(p.constrained,source.constrained);
    take(p.edge_i,source.edge_i); take(p.edge_j,source.edge_j); take(p.rest_length,source.rest_length);
    take(p.edge_EA,source.edge_EA); take(p.edge_EI,source.edge_EI); take(p.edge_diameter,source.edge_diameter);
    take(p.edge_Ca_n,source.edge_Ca_n); take(p.edge_Ca_t,source.edge_Ca_t);
    take(p.edge_Cd_n,source.edge_Cd_n); take(p.edge_Cd_t,source.edge_Cd_t);
    take(p.edge_wet_weight_per_length,source.edge_wet_weight_per_length);
    take(p.edge_damping_per_length,source.edge_damping_per_length);
    return p;
}

bool tryProjectedWetRetrieval(const SolverCase& c,SimulationState& state,double time,double nominal) {
    auto trial=inletTrialPatch(state);
    prepareGradedRetrieval(c,trial,nominal);
    const double ea=trial.edge_EA[0];
    auto tension=[&](size_t e) {
        const double strain=(trial.position[e+1]-trial.position[e]).norm()/trial.rest_length[e]-1.;
        return evaluateAxialMaterial(ea,strain,compressionRatio(c)).force;
    };
    const double ta=tension(0), tb=tension(1);
    if (!(ta>0 && tb>0)) throw std::runtime_error("water retrieval trial requires two taut edges");
    const auto m0=integrateMaterialMoments(c,trial,time);
    const auto w0=sampleConsistentWaterInertia(c,trial,time);
    if (!applyRetrievalEvent(c,trial,time)) return false;
    const double t=tension(0);
    const auto& limits=c.water_retrieval_trial;
    if (!(t>0 && std::max(std::abs(t-ta)/ta,std::abs(t-tb)/tb)<=limits.max_relative_tension_change))
        throw std::runtime_error("water retrieval trial exceeds endpoint tension budget");
    const auto m1=integrateMaterialMoments(c,trial,time);
    const auto w1=sampleConsistentWaterInertia(c,trial,time);
    auto conserve=[](Vec3 a,Vec3 b) {
        return (a-b).norm()<=1e-10*std::max({1.,a.norm(),b.norm()});
    };
    if (!conserve(m0.momentum,m1.momentum) || !conserve(w0.momentum,w1.momentum))
        throw std::runtime_error("water retrieval trial failed local momentum conservation");
    if (!(std::abs(m1.kinetic_energy-m0.kinetic_energy)<=limits.max_kinetic_energy_change_j &&
          std::abs(w1.kinetic_energy-w0.kinetic_energy)<=limits.max_kinetic_energy_change_j))
        throw std::runtime_error("water retrieval trial exceeds local kinetic energy budget");
    // Commit only after the same mapping passed on the local scratch patch.
    prepareGradedRetrieval(c,state,nominal);
    if (!applyRetrievalEvent(c,state,time)) return false;
    state.last_retrieval_merge="water-projected";
    return true;
}

// Bisection assumes monotone deployed length. Do not look through a speed
// reversal (or a ramp corner) when locating the first event.
double monotoneHorizon(const SolverCase& cfg,double t,double h) {
    const auto& f=cfg.payout_speed_time_function;
    auto cap=[&](double boundary) { if (boundary>t+1e-13) h=std::min(h,boundary-t); };
    if (f.kind==LoadTimeFunctionKind::PiecewiseLinear) {
        const auto b=nextTimePoint(f.points,t+1e-13);
        if (b!=f.points.end()) {
            cap(b->time);
            if (b!=f.points.begin()) {
                const auto& a=*(b-1);
                if ((a.scale<0 && b->scale>0) || (a.scale>0 && b->scale<0))
                    cap(a.time-a.scale*(b->time-a.time)/(b->scale-a.scale));
            }
        }
        return h;
    }
    if (!cfg.bidirectional_transport_enabled || f.kind!=LoadTimeFunctionKind::Ramp) return h;
    cap(f.ramp_t0); cap(f.ramp_t1);
    if (f.ramp_start_scale*f.ramp_end_scale<0)
        cap(f.ramp_t0+(f.ramp_t1-f.ramp_t0)*(-f.ramp_start_scale)/(f.ramp_end_scale-f.ramp_start_scale));
    return h;
}

double findCrossingTime(
    const SolverCase& cfg,
    const SimulationState& state,
    double horizon,
    double nominal,
    double min_first_edge) {
    if (horizon <= 0.0 || state.rest_length.empty()) {
        return std::numeric_limits<double>::infinity();
    }

    const double first = state.rest_length[0];
    const double end_first =
        first + payoutLengthIncrement(cfg, state.time, horizon);
    const double release_threshold = nominal + min_first_edge;
    if (first >= release_threshold - 1e-12 &&
        end_first > first + 1e-12) {
        return 0.0;
    }
    if (state.nodeCount() > 2 &&
        first <= min_first_edge + 1e-12 &&
        end_first < first - 1e-12) {
        return 0.0;
    }

    double threshold = 0.0;
    bool release = false;
    if (first < release_threshold - 1e-12 &&
        end_first >= release_threshold - 1e-12) {
        threshold = release_threshold;
        release = true;
    } else if (
        state.nodeCount() > 2 &&
        first > min_first_edge + 1e-12 &&
        end_first <= min_first_edge + 1e-12) {
        threshold = min_first_edge;
    } else {
        return std::numeric_limits<double>::infinity();
    }

    double lower = 0.0;
    double upper = horizon;
    for (int iteration = 0; iteration < 60; ++iteration) {
        const double middle = 0.5 * (lower + upper);
        const double middle_first =
            first + payoutLengthIncrement(cfg, state.time, middle);
        const bool crossed =
            release ? middle_first >= threshold : middle_first <= threshold;
        if (crossed) {
            upper = middle;
        } else {
            lower = middle;
        }
    }
    return upper;
}

double payoutRefinementWindow(
    const SolverCase& cfg,
    const SimulationState& state) {
    if (cfg.line.EA <= 0.0 || cfg.line.mass_per_length <= 0.0) {
        return 0.0;
    }
    double deployed_length = 0.0;
    for (double rest : state.rest_length) {
        deployed_length += rest;
    }
    const double wave_speed =
        std::sqrt(cfg.line.EA / cfg.line.mass_per_length);
    return std::max(
               0.0,
               cfg.payout_event_refinement_wave_periods) *
           deployed_length / wave_speed;
}

}  // namespace

double payoutNominalFirstEdgeLength(const SolverCase& cfg) {
    if (cfg.fairlead_mesh.enabled) return cfg.fairlead_mesh.near_ds;
    const int edge_count = std::max(1, static_cast<int>(std::ceil(cfg.line_length / cfg.ds)));
    return cfg.line_length / static_cast<double>(edge_count);
}

double payoutResolvedMinFirstEdgeLength(const SolverCase& cfg, double nominal_first_edge_length) {
    if (nominal_first_edge_length <= 0.0) {
        return 0.0;
    }
    if (cfg.payout_min_first_edge_length > 0.0) {
        return std::min(cfg.payout_min_first_edge_length, nominal_first_edge_length);
    }

    const double speed_guard = 5.0 * (cfg.tension_control.enabled ? cfg.tension_control.max_speed :
        std::abs(cfg.payout_speed)) * cfg.dt;
    const double automatic = std::max({0.2 * nominal_first_edge_length, speed_guard, 0.05});
    return std::min(automatic, nominal_first_edge_length);
}

double payoutEventWaveTime(const SolverCase& cfg) {
    const double nominal = payoutNominalFirstEdgeLength(cfg);
    const double min_first_edge = payoutResolvedMinFirstEdgeLength(cfg, nominal);
    if (cfg.line.EA <= 0.0 || cfg.line.mass_per_length <= 0.0 ||
        min_first_edge <= 0.0) {
        return 0.0;
    }
    return min_first_edge /
           std::sqrt(cfg.line.EA / cfg.line.mass_per_length);
}

double payoutEventStepSize(const SolverCase& cfg) {
    const double wave_time = payoutEventWaveTime(cfg);
    if (wave_time <= 0.0 || cfg.payout_event_step_safety_factor <= 0.0) {
        return cfg.dt;
    }
    return cfg.payout_event_step_safety_factor * wave_time;
}

double PayoutRetrievalTopology::recommendedStepSize(
    const SolverCase& cfg,
    const SimulationState& state,
    double proposed_dt) const {
    if (!cfg.payout_event_substepping_enabled || proposed_dt <= 0.0 ||
        state.rest_length.empty()) {
        return proposed_dt;
    }

    proposed_dt=monotoneHorizon(cfg,state.time,proposed_dt);
    const double event_dt = std::min(proposed_dt, payoutEventStepSize(cfg));
    const double event_window = payoutRefinementWindow(cfg, state);
    if (event_dt <= 0.0) {
        return proposed_dt;
    }

    const double nominal = eventSpacing(cfg,state);
    const double min_first_edge =
        payoutResolvedMinFirstEdgeLength(cfg, nominal);
    const double crossing_time =
        findCrossingTime(
            cfg,
            state,
            monotoneHorizon(cfg,state.time,proposed_dt + event_window),
            nominal,
            min_first_edge);
    // A previous event's refinement window must not hide the next crossing.
    if (pending_event_ != PendingEvent::None || refinement_remaining_ > 1e-14) {
        return std::isfinite(crossing_time) && crossing_time > 1e-14
            ? std::min(event_dt, crossing_time) : event_dt;
    }
    if (!std::isfinite(crossing_time)) {
        return proposed_dt;
    }
    if (crossing_time > event_window + 1e-14) {
        return std::min(proposed_dt, crossing_time - event_window);
    }
    if (crossing_time > 1e-14) {
        return std::min(event_dt, crossing_time);
    }
    return event_dt;
}

bool PayoutRetrievalTopology::stageStartEvent(const SolverCase& cfg,const SimulationState& s,double h) {
    if (!cfg.bidirectional_transport_enabled || s.edgeCount()==0) return false;
    const double nominal=eventSpacing(cfg,s);
    const double min=payoutResolvedMinFirstEdgeLength(cfg,nominal);
    const double increment=payoutLengthIncrement(cfg,s.time,monotoneHorizon(cfg,s.time,h));
    if (s.rest_length[0]<=min+1e-12 && increment<0 && s.edgeCount()>1)
        pending_event_=PendingEvent::Retrieval;
    else if (s.rest_length[0]>=nominal+min-1e-12 && increment>0)
        pending_event_=PendingEvent::Release;
    else return false;
    return true;
}

bool PayoutRetrievalTopology::updateActiveSet(
    const SolverCase& cfg,
    SimulationState& state,
    double dt) {
    if (state.edgeCount() == 0) {
        return false;
    }

    const double nominal = eventSpacing(cfg,state);
    const double min_first_edge = payoutResolvedMinFirstEdgeLength(cfg, nominal);
    const double step_speed =
        cfg.payout_speed *
        timeScale(cfg.payout_speed_time_function, state.time + 0.5 * dt);
    const double trial =
        state.rest_length[0] +
        (cfg.payout_event_substepping_enabled
             ? payoutLengthIncrement(cfg, state.time, dt)
             : step_speed * dt);
    bool changed = false;

    if (cfg.payout_event_substepping_enabled) {
        refinement_remaining_ =
            std::max(0.0, refinement_remaining_ - dt);

        if (trial >= nominal + min_first_edge - 1e-12 && (!cfg.bidirectional_transport_enabled || step_speed>0)) {
            state.rest_length[0] = trial;
            pending_event_ = PendingEvent::Release;
            changed = true;
        } else if (trial <= min_first_edge + 1e-12 && step_speed < 0.0) {
            if (cfg.bidirectional_transport_enabled && trial < min_first_edge-1e-10)
                throw std::runtime_error("retrieval exceeds minimum resolved wet length or missed a crossing");
            state.rest_length[0] = min_first_edge;
            if (state.nodeCount() > 2 && state.edgeCount() > 1) {
                pending_event_ = PendingEvent::Retrieval;
            }
            changed = true;
        } else {
            changed = cfg.bidirectional_transport_enabled ? trial!=state.rest_length[0] :
                std::abs(trial - state.rest_length[0]) > 1e-12;
            if (changed) {
                state.rest_length[0] = trial;
            }
        }
    } else if (trial > nominal) {
        const double exposed = trial - nominal;
        if (exposed >= min_first_edge && state.nodeCount() >= 2) {
            state.rest_length[0] = trial;
            while (applyReleaseEvent(
                cfg,
                state,
                nominal,
                min_first_edge,
                state.time + dt)) {}
        } else {
            // Keep the unresolved released length in the first edge until it is
            // large enough to form a numerically resolvable new edge.
            state.rest_length[0] = trial;
        }
        changed = true;
    } else if (trial < min_first_edge) {
        if (state.nodeCount() > 2 && state.edgeCount() > 1) {
            validateRetrievableNode(cfg, state, 1);
            const double next_first = state.rest_length[1] + trial;
            std::vector<double> rest_lengths;
            rest_lengths.reserve(state.edgeCount() - 1);
            rest_lengths.push_back(next_first);
            for (std::size_t e = 2; e < state.rest_length.size(); ++e) {
                rest_lengths.push_back(state.rest_length[e]);
            }

            eraseNodeAt(state, 1);
            rebuildSequentialEdges(cfg, state, rest_lengths);
            ++state.payout_node_retrieval_count;
        } else {
            state.rest_length[0] = min_first_edge;
        }
        changed = true;
    } else {
        const double target = std::max(trial, min_first_edge);
        changed = std::abs(target - state.rest_length[0]) > 1e-12;
        if (changed) {
            state.rest_length[0] = target;
        }
    }

    if (changed) {
        refreshArcLengthAndMass(cfg, state);
        state.markKinematicsDirty();
    }
    refreshPayoutDiagnostics(
        cfg,state,
        cfg.payout_speed *
            timeScale(cfg.payout_speed_time_function, state.time + dt),
        min_first_edge);
    return changed;
}

bool PayoutRetrievalTopology::finalizeStep(
    const SolverCase& cfg,
    SimulationState& state,
    double end_time) {
    if (!cfg.payout_event_substepping_enabled ||
        pending_event_ == PendingEvent::None) {
        return false;
    }
    const double nominal = eventSpacing(cfg,state);
    const double min_first_edge =
        payoutResolvedMinFirstEdgeLength(cfg, nominal);
    bool trial=false;
    if (cfg.payout_material_transport_enabled && cfg.line.added_mass_enabled) {
        const bool release=pending_event_==PendingEvent::Release;
        trial=needsWetRetrievalTrial(cfg,state,release,end_time);
        if (release && state.rest_length[0]>=2.*nominal+min_first_edge-1e-10)
            throw std::runtime_error("8C-2a supports one material event at a time");
    }
    bool changed = false;
    if (pending_event_ == PendingEvent::Release) {
        while (applyReleaseEvent(
                cfg,
                state,
                nominal,
                min_first_edge,
                end_time)) { changed = true; }
    } else if (pending_event_ == PendingEvent::Retrieval) {
        if (trial) changed=tryProjectedWetRetrieval(cfg,state,end_time,nominal);
        else {
            prepareGradedRetrieval(cfg,state,nominal);
            changed=applyRetrievalEvent(cfg,state,end_time);
        }
    }

    if (changed && cfg.fairlead_mesh.enabled)
        maintainGradedWindow(cfg,state,pending_event_==PendingEvent::Release);
    pending_event_ = PendingEvent::None;
    if (!changed) {
        return false;
    }

    refreshArcLengthAndMass(cfg, state);
    state.markKinematicsDirty();
    state.payout_last_topology_event_time = end_time;
    refinement_remaining_ = payoutRefinementWindow(cfg, state);
    refreshPayoutDiagnostics(
        cfg,state,
        cfg.payout_speed *
            timeScale(cfg.payout_speed_time_function, end_time),
        min_first_edge);
    return true;
}

bool PayoutRetrievalTopology::eventRefinementActive() const {
    return pending_event_ != PendingEvent::None ||
           refinement_remaining_ > 1e-14;
}

TopologyEventKind PayoutRetrievalTopology::pendingEventKind() const {
    if (pending_event_ == PendingEvent::Release) {
        return TopologyEventKind::PayoutRelease;
    }
    if (pending_event_ == PendingEvent::Retrieval) {
        return TopologyEventKind::Retrieval;
    }
    return TopologyEventKind::None;
}

SimulationState makePayoutRetrievalInitialState(const SolverCase& cfg) {
    if (cfg.initial_geometry == InitialGeometryKind::Polyline || !cfg.initial_positions.empty())
        throw std::invalid_argument("polyline requires fixed length");
    const auto graded=cfg.fairlead_mesh.enabled ? detail::gradedRestLengths(cfg) : std::vector<double>{};
    const int edge_count = graded.empty() ? std::max(1, static_cast<int>(std::ceil(cfg.line_length / cfg.ds))) :
        static_cast<int>(graded.size());
    const int node_count = edge_count + 1;
    const double nominal = graded.empty() ? cfg.line_length / static_cast<double>(edge_count) : graded.front();
    const double min_first_edge = payoutResolvedMinFirstEdgeLength(cfg, nominal);
    const double requested_first = cfg.payout_initial_first_edge_length > 0.0
                                       ? cfg.payout_initial_first_edge_length
                                       : nominal;
    const double first_rest = clampFirstEdge(requested_first, min_first_edge, nominal);

    SimulationState state;
    state.resizeNodes(static_cast<std::size_t>(node_count));
    state.resizeEdges(static_cast<std::size_t>(edge_count));

    const Vec3 direction = initialDirection(cfg);
    const auto anchor=initialCableAnchor(cfg);
    state.velocity.front()=anchor.velocity;
    state.acceleration.front()=anchor.acceleration;
    double s = 0.0;
    for (int i = 0; i < node_count; ++i) {
        const auto idx = static_cast<std::size_t>(i);
        state.s[idx] = s;
        const double deployed_length = graded.empty() ? first_rest + nominal * static_cast<double>(edge_count - 1) :
            cfg.line_length - nominal + first_rest;
        const double tip_fraction = deployed_length > 1e-12 ? std::clamp(s / deployed_length, 0.0, 1.0) : 0.0;
        state.position[idx] = anchor.position + direction * s + cfg.initial_tip_offset * tip_fraction;
        state.active[idx] = 1;
        if (i == 0) {
            s += first_rest;
        } else if (i<edge_count) {
            s += graded.empty() ? nominal : graded[idx];
        }
    }

    for (int e = 0; e < edge_count; ++e) {
        const auto idx = static_cast<std::size_t>(e);
        state.edge_i[idx] = e;
        state.edge_j[idx] = e + 1;
        state.rest_length[idx] = e == 0 ? first_rest : graded.empty() ? nominal : graded[idx];
        state.edge_diameter[idx] = cfg.line.diameter;
        state.edge_Ca_n[idx] = cfg.line.added_mass_enabled ? cfg.line.Ca_n : 0.0;
        state.edge_Ca_t[idx] = cfg.line.added_mass_enabled ? cfg.line.Ca_t : 0.0;
        const Vec3 edge = state.position[static_cast<std::size_t>(e + 1)] -
                          state.position[static_cast<std::size_t>(e)];
        state.edge_length[idx] = edge.norm();
        state.edge_tangent[idx] = normalized(edge);
        state.strain[idx] = 0.0;
    }

    refreshArcLengthAndMass(cfg, state);
    refreshPayoutDiagnostics(cfg,state, cfg.payout_speed * timeScale(cfg.payout_speed_time_function, 0.0), min_first_edge);
    state.payout_initial_deployed_length = state.s.back();
    state.payout_last_topology_event_time = -1.0;
    state.markKinematicsDirty();
    return state;
}

}  // namespace dynamics_solver
