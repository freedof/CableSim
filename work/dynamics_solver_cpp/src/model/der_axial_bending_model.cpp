#include "dynamics_solver/model/der_axial_bending_model.h"
#include "dynamics_solver/model/straight_axial.h"
#include "dynamics_solver/model/line_properties.h"

#include <algorithm>
#include <cmath>

namespace dynamics_solver {

namespace {

Vec3 curvatureBinormal(const Vec3& e0, const Vec3& e1, double chi) {
    return cross(e0, e1) * (2.0 / chi);
}

void addBendingForces(SimulationState& state, ForceBuffer& forces) {
    state.bending_force.assign(state.nodeCount(), {});

    for (std::size_t i = 1; i + 1 < state.nodeCount(); ++i) {
        const std::size_t left_edge = i - 1;
        const std::size_t right_edge = i;
        const double ei = hingeRigidity(state,i);
        if (ei <= 0.0) {
            continue;
        }

        const Vec3 e0 = state.position[i] - state.position[i - 1];
        const Vec3 e1 = state.position[i + 1] - state.position[i];
        const double l0 = e0.norm();
        const double l1 = e1.norm();
        const double chi = l0 * l1 + dot(e0, e1);
        if (l0 <= 1e-12 || l1 <= 1e-12 || chi <= 1e-12) {
            continue;
        }

        const Vec3 kb = curvatureBinormal(e0, e1, chi);
        const double kb2 = kb.norm2();
        const double dual_length = 0.5 * (state.rest_length[left_edge] + state.rest_length[right_edge]);
        const double factor = ei / std::max(dual_length, 1e-12);

        const Vec3 grad_left = ((l1 / l0) * e0 + e1) * -1.0;
        const Vec3 grad_right = (l0 / l1) * e1 + e0;

        const Vec3 jt_left = (-2.0 * cross(e1, kb) - grad_left * kb2) * (1.0 / chi);
        const Vec3 jt_right = (-2.0 * cross(e0, kb) - grad_right * kb2) * (1.0 / chi);
        const Vec3 jt_mid = (jt_left + jt_right) * -1.0;

        const Vec3 f_left = jt_left * -factor;
        const Vec3 f_mid = jt_mid * -factor;
        const Vec3 f_right = jt_right * -factor;

        forces.values[i - 1] += f_left;
        forces.values[i] += f_mid;
        forces.values[i + 1] += f_right;
        state.bending_force[i - 1] += f_left;
        state.bending_force[i] += f_mid;
        state.bending_force[i + 1] += f_right;
    }
}

}  // namespace

DerBendingStorage sampleDerBendingStorage(const SimulationState& s) {
    DerBendingStorage out;
    for (std::size_t i=1;i+1<s.nodeCount();++i) {
        const double ei=hingeRigidity(s,i);
        if (ei==0.) continue;
        const Vec3 a=s.position[i]-s.position[i-1], b=s.position[i+1]-s.position[i];
        const double dual=.5*(s.rest_length[i-1]+s.rest_length[i]);
        if (!(a.norm()>1e-12 && b.norm()>1e-12 && a.norm()*b.norm()+dot(a,b)>1e-12 && dual>0.))
            throw std::runtime_error("bending transport: degenerate edge or undefined hinge curvature");
        const double energy=.5*ei*s.curvature[i]*s.curvature[i]*dual;
        if (!std::isfinite(energy)) throw std::runtime_error("non-finite DER hinge energy");
        out.energy+=energy;
        // At fixed polygon kb is constant; E = EI |kb|^2 / (2 dual).
        if (i==1) out.inlet_length_derivative=-.5*energy/dual*(s.edge_mass_per_length.empty()?1.:ei/s.edge_EI[0]);
    }
    return out;
}

void DerAxialBendingModel::ensureKinematics(SimulationState& state) {
    if (!state.kinematics_dirty && state.kinematics_version == state.state_version) {
        return;
    }

    for (std::size_t e = 0; e < state.edgeCount(); ++e) {
        const auto i = static_cast<std::size_t>(state.edge_i[e]);
        const auto j = static_cast<std::size_t>(state.edge_j[e]);
        const Vec3 d = state.position[j] - state.position[i];
        const double length = d.norm();
        state.edge_length[e] = length;
        state.edge_tangent[e] = normalized(d);
        const double rest = std::max(state.rest_length[e], 1e-12);
        state.strain[e] = (length - rest) / rest;
    }

    state.curvature.assign(state.nodeCount(), 0.0);
    for (std::size_t i = 1; i + 1 < state.nodeCount(); ++i) {
        const Vec3 e0 = state.position[i] - state.position[i - 1];
        const Vec3 e1 = state.position[i + 1] - state.position[i];
        const double l0 = e0.norm();
        const double l1 = e1.norm();
        const double chi = l0 * l1 + dot(e0, e1);
        if (l0 <= 1e-12 || l1 <= 1e-12 || chi <= 1e-12) {
            continue;
        }
        const Vec3 kb = curvatureBinormal(e0, e1, chi);
        const double dual_length = 0.5 * (state.rest_length[i - 1] + state.rest_length[i]);
        state.curvature[i] = kb.norm() / std::max(dual_length, 1e-12);
    }

    state.kinematics_dirty = false;
    state.kinematics_version = state.state_version;
    recompute_count_ += 1;
}

void DerAxialBendingModel::addExplicitInternalForces(
    const SolverCase& cfg,
    SimulationState& state,
    ForceBuffer& forces) {
    ensureKinematics(state);
    updateStraightAxial(cfg, state, &forces);
    addBendingForces(state, forces);
}

void DerAxialBendingModel::solveImplicitPart(SimulationState&, double) {}

void DerAxialBendingModel::updateDiagnostics(
    const SolverCase& cfg,
    SimulationState& state,
    SolverDiagnostics& diagnostics) {
    ensureKinematics(state);
    ForceBuffer diagnostic_forces;
    diagnostic_forces.resize(state.nodeCount());
    updateStraightAxial(cfg, state, &diagnostic_forces);
    addBendingForces(state, diagnostic_forces);
    diagnostics.kinematics_recompute_count = recompute_count_;
}

void DerAxialBendingModel::assembleAxialImplicitBlocks(
    const SolverCase& cfg,
    SimulationState& state,
    std::vector<AxialImplicitBlock>& blocks) {
    ensureKinematics(state);
    assembleStraightAxialBlocks(cfg,state,blocks);
}

}  // namespace dynamics_solver
