#include "dynamics_solver/physics/seabed_contact_model.h"

#include <algorithm>
#include <array>
#include <cmath>

#include "dynamics_solver/model/mass_properties.h"
#include "dynamics_solver/model/line_inertia.h"
#include <limits>
#include <sstream>
#include <stdexcept>

namespace dynamics_solver {

double seabedContactGap(const SolverCase& cfg, const SimulationState& s, std::size_t node,
                        double height, double unitNormalZ) {
    const double z = s.position.at(node).z;
    if (cfg.contact_geometry == ContactGeometry::Centerline) return z - height;
    if (!(unitNormalZ > 0.) || !std::isfinite(unitNormalZ))
        throw std::invalid_argument("surface contact requires an upward bed normal");
    // A material interface uses the envelope of the two incident cable sections.
    double diameter = 0.;
    const std::size_t first = node == 0 ? 0 : node - 1;
    for (std::size_t e = first; e <= node && e < s.edgeCount(); ++e) {
        const double d = s.edge_diameter.at(e);
        if (!(d > 0.) || !std::isfinite(d))
            throw std::invalid_argument("surface contact requires a positive finite diameter at edge=" + std::to_string(e));
        diameter = std::max(diameter, d);
    }
    if (diameter == 0.) throw std::invalid_argument("surface contact requires an incident cable edge");
    // The bed sample lies directly below the node. Project onto the local tangent plane.
    const double gap = (z - height) * unitNormalZ - .5 * diameter;
    const double roundoff = 4. * std::numeric_limits<double>::epsilon() *
        std::max({std::abs(z), std::abs(height), diameter});
    return std::abs(gap) <= roundoff ? 0. : gap;
}

namespace {
constexpr std::uint8_t ContactFree = 0;
constexpr std::uint8_t ContactSticking = 1;
constexpr std::uint8_t ContactSliding = 2;

bool contactEnabled(const SolverCase& cfg) {
    return cfg.seabed_enabled && cfg.contact_stiffness > 0.0;
}

double contactWeight(const SolverCase& cfg, const SimulationState& s, std::size_t node) {
    if (cfg.contact_normal_basis == ContactNormalBasis::PerNode) return 1.;
    // Topology owns the tributary reference lengths, including partial payout edges.
    const double length = s.representative_length.at(node);
    if (!(length > 0.) || !std::isfinite(length))
        throw std::invalid_argument("invalid contact representative length at node=" + std::to_string(node));
    return length;
}

double normalPenalty(const SolverCase& cfg, const SimulationState& s, std::size_t node,
                     double depth, double normalVelocity) {
    if (depth <= 0.) return 0.;
    const double w = contactWeight(cfg, s, node);
    return std::max(0., (cfg.contact_stiffness * w) * depth - (cfg.contact_damping * w) * normalVelocity);
}

struct NormalContact {
    Vec3 normal{}, tangent{};
    double depth = 0., magnitude = 0.;
    Vec3 force() const { return normal * magnitude; }
};

NormalContact sampleNormal(const SolverCase& cfg, const SimulationState& s, std::size_t i,
                           const EnvironmentSample& sample) {
    if (!contactEnabled(cfg) || !sample.has_seabed || i >= s.nodeCount() || !s.active[i]) return {};
    const Vec3 normal = normalized(sample.seabed_normal);
    const double depth = -seabedContactGap(cfg, s, i, sample.seabed_height, normal.z);
    if (depth <= 0.) return {};
    const double vn = dot(s.velocity[i], normal);
    return {normal, s.velocity[i] - normal * vn, depth, normalPenalty(cfg, s, i, depth, vn)};
}

bool frictionEnabled(const SolverCase& cfg) {
    return cfg.seabed_friction_enabled &&
           (cfg.seabed_friction_coefficient > 0.0 ||
            cfg.seabed_static_friction_coefficient > 0.0 ||
            cfg.seabed_dynamic_friction_coefficient > 0.0);
}

double staticFrictionCoefficient(const SolverCase& cfg) {
    if (cfg.seabed_static_friction_coefficient > 0.0) {
        return cfg.seabed_static_friction_coefficient;
    }
    if (cfg.seabed_friction_coefficient > 0.0) {
        return cfg.seabed_friction_coefficient;
    }
    return cfg.seabed_dynamic_friction_coefficient;
}

double dynamicFrictionCoefficient(const SolverCase& cfg) {
    if (cfg.seabed_dynamic_friction_coefficient > 0.0) {
        return cfg.seabed_dynamic_friction_coefficient;
    }
    if (cfg.seabed_friction_coefficient > 0.0) {
        return cfg.seabed_friction_coefficient;
    }
    return cfg.seabed_static_friction_coefficient;
}

Vec3 clampMagnitude(const Vec3& value, double limit) {
    if (limit <= 0.0) {
        return {};
    }
    const double magnitude = value.norm();
    if (magnitude <= limit || magnitude <= 1e-12) {
        return value;
    }
    return value * (limit / magnitude);
}

Vec3 tangentComponent(const Vec3& value, const Vec3& normal) {
    return value - normal * dot(value, normal);
}

bool withinStaticLimit(double required, double limit) {
    // Converting a stopping impulse back to force can round an exact
    // threshold up by one representable value. No absolute force floor.
    return required <= limit ||
        (limit > 0. && std::isfinite(required) && required <= std::nextafter(limit, required));
}

// W = B^T M^-1 B maps a bed-tangent impulse to tangent velocity change.
// The normal force is a penalty, not a hard normal-velocity constraint.
struct TangentMobility {
    Vec3 u, v;
    double a, b, c;

    explicit TangentMobility(const Vec3& normal) {
        const Vec3 ref = std::abs(normal.z) < 0.8 ? Vec3{0,0,1} : Vec3{0,1,0};
        u = normalized(cross(ref, normal));
        v = cross(normal, u);
    }

    void setResponses(Vec3 mu, Vec3 mv) {
        a = dot(u, mu); b = dot(v, mu); c = dot(v, mv);
    }

    bool valid() const { return a > 0 && c > 0 && a*c > b*b; }

    Vec3 impulseFor(const Vec3& delta, double shift = 0.0) const {
        const double x = dot(u, delta), y = dot(v, delta);
        const double A = a + shift, C = c + shift, det = A*C - b*b;
        return u * ((C*x-b*y)/det) + v * ((A*y-b*x)/det);
    }

    Vec3 slidingImpulse(const Vec3& velocity, const Vec3& stop, double limit) const {
        if (stop.norm() <= limit) return stop;
        const double speed = velocity.norm();
        // If velocity is a principal direction, no local iteration is needed.
        const Vec3 radial = velocity * (-limit/speed);
        if ((stop * (1.0/stop.norm()) + velocity * (1.0/speed)).norm2() < 1e-28)
            return radial;
        // Maximum dissipation in the Coulomb disk: J opposes the final slip.
        // |(W + shift I)^-1 v| decreases from |stop| to zero.
        double lo = 0.0, hi = speed/limit;
        for (int k = 0; k < 48; ++k) {
            const double mid = (lo + hi)*0.5;
            if (impulseFor(velocity * -1.0, mid).norm() > limit) lo = mid;
            else hi = mid;
        }
        return impulseFor(velocity * -1.0, hi);
    }
};

void ensureContactDiagnostics(SimulationState& state) {
    const std::size_t n = state.nodeCount();
    if (state.contact_force.size() != n) {
        state.contact_force.assign(n, {});
    }
    if (state.contact_normal_force.size() != n) {
        state.contact_normal_force.assign(n, {});
    }
    if (state.contact_friction_force.size() != n) {
        state.contact_friction_force.assign(n, {});
    }
    if (state.contact_tangent_drive_force.size() != n) {
        state.contact_tangent_drive_force.assign(n, {});
    }
    if (state.contact_penetration.size() != n) {
        state.contact_penetration.assign(n, 0.0);
    }
    if (state.contact_tangent_speed.size() != n) {
        state.contact_tangent_speed.assign(n, 0.0);
    }
    if (state.contact_friction_utilization.size() != n) {
        state.contact_friction_utilization.assign(n, 0.0);
    }
    if (state.contact_sticking.size() != n) {
        state.contact_sticking.assign(n, 0);
    }
    if (state.contact_slipping.size() != n) {
        state.contact_slipping.assign(n, 0);
    }
}

void ensureContactArrays(SimulationState& state) {
    ensureContactDiagnostics(state);
    const std::size_t n = state.nodeCount();
    if (state.contact_mode.size() != n) {
        state.contact_mode.assign(n, ContactFree);
    }
    if (state.contact_stick_anchor.size() != n) {
        state.contact_stick_anchor.assign(n, {});
    }
}

void clearContactDiagnostics(SimulationState& state, std::size_t i) {
    state.contact_force[i] = {};
    state.contact_normal_force[i] = {};
    state.contact_friction_force[i] = {};
    state.contact_tangent_drive_force[i] = {};
    state.contact_penetration[i] = 0.0;
    state.contact_tangent_speed[i] = 0.0;
    state.contact_friction_utilization[i] = 0.0;
    state.contact_sticking[i] = 0;
    state.contact_slipping[i] = 0;
}

Vec3 anchorTargetDelta(const SimulationState& s,size_t i,Vec3 normal,Vec3 velocity,double dt) {
    const Vec3 offset=tangentComponent(s.position[i]-s.contact_stick_anchor[i],normal);
    const double scale=std::max({1.,s.position[i].norm(),s.contact_stick_anchor[i].norm()});
    // For a satisfied anchor, avoid subtracting nearly identical world coordinates.
    if ((offset-velocity*dt).norm()<=8.*std::numeric_limits<double>::epsilon()*scale)
        return velocity*(-1.);
    return offset*(-1./dt);
}

struct FlatBedContact {
    size_t node=0;
    double depth=0., normalForce=0.;
    bool stick=false;
    Vec3 velocity{}, targetDelta{}, impulse{};
    TangentMobility mobility{Vec3{0,0,1}};
    std::vector<Vec3> xResponse,yResponse;

    Vec3 response(size_t row) const {
        return xResponse[row]*impulse.x+yResponse[row]*impulse.y;
    }
};

ContactMaterialTransfer solveFlatBedPair(const SolverCase& cfg,SimulationState& s,double dt,
                                         size_t first,size_t second,double muS,double muK) {
    const Vec3 normal{0,0,1};
    std::array<FlatBedContact,2> pair{};
    pair[0].node=first; pair[1].node=second;
    const auto mass=assembleLineInertia(cfg,s,s.time+dt);
    for (auto& p:pair) {
        const size_t i=p.node;
        p.depth=std::max(0., -seabedContactGap(cfg,s,i,cfg.seabed_z));
        p.normalForce=normalPenalty(cfg,s,i,p.depth,s.velocity[i].z);
        p.velocity=tangentComponent(s.velocity[i],normal);
        const bool anchored=s.contact_mode[i]==ContactSticking;
        p.stick=p.normalForce>0. && (anchored || p.velocity.norm()<=cfg.seabed_friction_regularization_velocity);
        p.targetDelta=anchored ? anchorTargetDelta(s,i,normal,p.velocity,dt) : p.velocity*(-1.);
        std::vector<Vec3> rhs(s.nodeCount());
        rhs[i]={1,0,0}; p.xResponse=mass.impulseResponse(s,rhs);
        rhs[i]={0,1,0}; p.yResponse=mass.impulseResponse(s,rhs);
        p.mobility.setResponses(p.xResponse[i],p.yResponse[i]);
        if (!p.mobility.valid()) throw std::runtime_error("F08-4: singular tangent mobility");
    }

    // For each stick/slip active set solve both impulses on frozen geometry.
    // Release the most overloaded anchor, then recompute the other reaction.
    for (;;) {
        bool converged=false;
        for(int it=0;it<128 && !converged;++it) {
            double change=0.;
            for(size_t k=0;k<pair.size();++k) {
                auto& p=pair[k];
                const Vec3 other=tangentComponent(pair[1-k].response(p.node),normal);
                Vec3 next{};
                if(p.stick) next=p.mobility.impulseFor(p.targetDelta-other);
                else if(p.normalForce>0. && muK>0.) {
                    const auto v=p.velocity+other;
                    next=p.mobility.slidingImpulse(v,p.mobility.impulseFor(v*(-1.)),muK*p.normalForce*dt);
                }
                change=std::max(change,(p.impulse-next).norm()/dt);
                p.impulse=next;
            }
            const double scale=std::max({1.,pair[0].impulse.norm()/dt,pair[1].impulse.norm()/dt});
            converged=change<=1e-11*scale;
        }
        if(!converged) throw std::runtime_error("F08-4: coupled friction impulses did not converge");
        FlatBedContact* release=nullptr;
        double worst=1.+1e-12;
        for(auto& p:pair) if(p.stick && p.impulse.norm()>muS*p.normalForce*dt) {
            const double ratio=p.impulse.norm()/std::max(1e-300,muS*p.normalForce*dt);
            if(ratio>worst) {worst=ratio; release=&p;}
        }
        if(!release) break;
        release->stick=false;
    }

    const auto before=integrateMaterialMoments(cfg,s,s.time+dt);
    for (size_t j=0;j<s.nodeCount();++j) {
        const Vec3 dv=pair[0].response(j)+pair[1].response(j);
        s.velocity[j]+=dv;
        s.acceleration[j]+=dv*(1./dt);
    }
    const auto after=integrateMaterialMoments(cfg,s,s.time+dt);
    for(size_t j=0;j<s.nodeCount();++j) {
        s.position[j]+=(pair[0].response(j)+pair[1].response(j))*dt;
        clearContactDiagnostics(s,j);
        if(j==first || j==second) continue;
        if(s.active[j] && !s.constrained[j] && seabedContactGap(cfg,s,j,cfg.seabed_z)<=0.)
            throw std::runtime_error("F08-4: correction reached a third contact");
        s.contact_mode[j]=ContactFree;
        s.contact_stick_anchor[j]={};
    }
    for(const auto& p:pair) {
        const size_t i=p.node;
        const bool slip=!p.stick && p.normalForce>0.;
        if(p.stick && s.contact_mode[i]!=ContactSticking) s.contact_stick_anchor[i]=s.position[i];
        if(!p.stick) s.contact_stick_anchor[i]={};
        s.contact_mode[i]=p.stick ? ContactSticking : (slip ? ContactSliding : ContactFree);
        s.contact_sticking[i]=p.stick; s.contact_slipping[i]=slip;
        s.contact_normal_force[i]=normal*p.normalForce;
        s.contact_friction_force[i]=p.impulse*(1./dt);
        s.contact_force[i]=s.contact_normal_force[i]+s.contact_friction_force[i];
        s.contact_tangent_drive_force[i]=s.contact_friction_force[i];
        s.contact_penetration[i]=p.depth;
        s.contact_tangent_speed[i]=tangentComponent(s.velocity[i],normal).norm();
        const double limit=(p.stick ? muS : muK)*p.normalForce;
        s.contact_friction_utilization[i]=limit>0. ? s.contact_friction_force[i].norm()/limit : 0.;
    }
    s.markKinematicsDirty();
    return {after.momentum-before.momentum,after.kinetic_energy-before.kinetic_energy};
}
}  // namespace

SeabedContactNode computeSeabedContactNode(
    const SolverCase& cfg,
    const SimulationState& state,
    std::size_t node,
    const EnvironmentSample& sample,
    const Vec3& base_force) {
    SeabedContactNode result;
    const auto bed = sampleNormal(cfg, state, node, sample);
    if (bed.depth <= 0.) return result;
    const Vec3 normal = bed.normal;
    const double penetration = bed.depth;
    const double normal_force = bed.magnitude;
    const Vec3 normal_force_vector = bed.force();
    const Vec3 tangent_velocity = bed.tangent;
    const double tangent_speed = tangent_velocity.norm();
    Vec3 friction_force;
    Vec3 tangent_drive_force;
    double friction_utilization = 0.0;
    bool sticking = false;
    bool slipping = false;
    if (frictionEnabled(cfg) && normal_force > 0.0) {
        const double mu_s = staticFrictionCoefficient(cfg);
        const double mu_k = dynamicFrictionCoefficient(cfg);
        const double velocity_tolerance =
            std::max(cfg.seabed_friction_regularization_velocity, 1e-12);
        const double static_limit = std::max(0.0, mu_s * normal_force);
        const double dynamic_limit = std::max(0.0, mu_k * normal_force);
        tangent_drive_force = base_force - normal * dot(base_force, normal);

        const Vec3 damping_force = tangent_velocity * (-cfg.seabed_tangential_damping);
        const Vec3 static_trial = tangent_drive_force * -1.0 + damping_force;
        if (tangent_speed <= velocity_tolerance && withinStaticLimit(static_trial.norm(), static_limit)) {
            friction_force = static_trial;
            sticking = true;
            friction_utilization =
                static_limit > 0.0 ? std::min(1., friction_force.norm() / static_limit) : 0.0;
        } else {
            Vec3 slip_direction;
            if (tangent_speed > velocity_tolerance) {
                slip_direction = tangent_velocity * (1.0 / tangent_speed);
            } else {
                const double drive_norm = tangent_drive_force.norm();
                if (drive_norm > 1e-12) {
                    slip_direction = tangent_drive_force * (1.0 / drive_norm);
                }
            }
            if (slip_direction.norm2() > 0.0 && dynamic_limit > 0.0) {
                friction_force = slip_direction * (-dynamic_limit) + damping_force;
                friction_force = clampMagnitude(friction_force, dynamic_limit);
                slipping = true;
                friction_utilization =
                    dynamic_limit > 0.0 ? friction_force.norm() / dynamic_limit : 0.0;
            }
        }
    }

    result.penetration = penetration;
    result.normal_force = normal_force_vector;
    result.friction_force = friction_force;
    result.tangent_drive_force = tangent_drive_force;
    result.force = normal_force_vector + friction_force;
    result.tangent_speed = tangent_speed;
    result.friction_utilization = friction_utilization;
    result.sticking = sticking;
    result.slipping = slipping;
    return result;
}

SeabedContactNode computeSeabedContactNode(
    const SolverCase& cfg,
    const SimulationState& state,
    std::size_t node,
    const EnvironmentSample& sample) {
    return computeSeabedContactNode(cfg, state, node, sample, {});
}

void SeabedContactForce::addForces(
    const SolverCase& cfg,
    const SimulationState& state,
    const EnvironmentField& environment,
    ForceBuffer& forces) {
    if (!contactEnabled(cfg)) {
        return;
    }
    for (std::size_t i = 0; i < state.nodeCount(); ++i) {
        const EnvironmentSample sample = environment.sample(state.position[i], state.time);
        forces.values[i] += sampleNormal(cfg, state, i, sample).force();
    }
}

void StaticBedAnchors::capture(const SolverCase& cfg, const SimulationState& s,
                               const EnvironmentField& environment) {
    if (!cfg.seabed_friction_enabled) return;
    if (!contactEnabled(cfg) || !cfg.seabed_grid_path.empty() ||
        environment.constantFlatBedHeight() != cfg.seabed_z)
        throw std::invalid_argument("static friction requires a flat seabed with positive stiffness");
    if (!frictionEnabled(cfg)) return;
    anchors_.resize(s.nodeCount());
    reactions_.resize(s.nodeCount());
    for (std::size_t i = 1; i < s.nodeCount(); ++i)
        if (seabedContactGap(cfg, s, i, cfg.seabed_z) <= 0.) anchors_[i] = s.position[i];
}

void StaticBedAnchors::constrain(const SolverCase& cfg, const SimulationState& trial,
                                 std::vector<Vec3>& total, std::vector<Vec3>& external) {
    for (std::size_t i = 1; i < anchors_.size(); ++i) {
        if (!anchors_[i]) continue;
        // Replace the two tangential equations by fixed XY coordinates.
        // Scaling is only for the Newton rows, not a tangential spring.
        const Vec3 delta = *anchors_[i] - trial.position[i];
        reactions_[i] = {-total[i].x, -total[i].y, 0.};
        external[i] += reactions_[i];
        const double scale = cfg.contact_stiffness * contactWeight(cfg, trial, i);
        total[i].x = scale * delta.x;
        total[i].y = scale * delta.y;
    }
}

void StaticBedAnchors::commit(const SolverCase& cfg, SimulationState& s) const {
    if (anchors_.empty()) return;
    ensureContactArrays(s);
    for (std::size_t i = 1; i < anchors_.size(); ++i) {
        const double normal = s.contact_normal_force[i].norm();
        if (!anchors_[i] && normal > 0.)
            throw std::invalid_argument("static friction: new contact without an initial anchor at node=" + std::to_string(i));
        if (!anchors_[i]) continue;
        const double limit = staticFrictionCoefficient(cfg) * normal;
        const Vec3 reaction = reactions_[i];
        if (!(limit > 0.) || !withinStaticLimit(reaction.norm(), limit)) {
            std::ostringstream message;
            message.precision(16);
            message << "static friction: no sticking equilibrium at node=" << i
                    << " required_N=" << reaction.norm() << " limit_N=" << limit;
            throw std::invalid_argument(message.str());
        }
        s.contact_stick_anchor[i] = s.position[i];
        s.contact_mode[i] = ContactSticking;
        s.contact_sticking[i] = 1;
        s.contact_friction_force[i] = reaction;
        s.contact_tangent_drive_force[i] = reaction * -1.;
        s.contact_friction_utilization[i] = std::min(1., reaction.norm()/limit);
        s.contact_force[i] = s.contact_normal_force[i] + reaction;
    }
}

ContactMaterialTransfer solveSeabedContactConstraints(
    const SolverCase& cfg,
    SimulationState& state,
    const EnvironmentField& environment,
    double dt) {
    ensureContactArrays(state);
    ContactMaterialTransfer transfer;
    if (!contactEnabled(cfg) || dt <= 0.0) {
        for (std::size_t i = 0; i < state.nodeCount(); ++i) {
            clearContactDiagnostics(state, i);
            state.contact_mode[i] = ContactFree;
            state.contact_stick_anchor[i] = {};
        }
        return transfer;
    }

    const bool enable_friction = frictionEnabled(cfg);
    const double mu_s = staticFrictionCoefficient(cfg);
    const double mu_k = dynamicFrictionCoefficient(cfg);
    const double velocity_tolerance =
        std::max(cfg.seabed_friction_regularization_velocity, 1e-12);

    bool corrected_kinematics = false;
    const bool coupled=enable_friction && usesConsistentMass(cfg);
    size_t wetNode=state.nodeCount();
    size_t second=state.nodeCount();
    if (coupled) for (size_t j=0;j<state.nodeCount();++j) {
        if (!state.active[j] || state.constrained[j] || seabedContactGap(cfg,state,j,cfg.seabed_z)>0.) continue;
        if (wetNode==state.nodeCount()) wetNode=j;
        else if(second==state.nodeCount()) second=j;
        else throw std::runtime_error("F08-4: more than two simultaneous friction contacts");
    }
    if(second!=state.nodeCount()) {
        if(second!=wetNode+1)
            throw std::runtime_error("F08-4: multi-contact requires adjacent nodes");
        return solveFlatBedPair(cfg,state,dt,wetNode,second,mu_s,mu_k);
    }
    for (std::size_t i = 0; i < state.nodeCount(); ++i) {
        clearContactDiagnostics(state, i);
        if (state.active[i] == 0 || state.constrained[i] != 0) {
            state.contact_mode[i] = ContactFree;
            state.contact_stick_anchor[i] = {};
            continue;
        }

        const EnvironmentSample sample = environment.sample(state.position[i], state.time);
        const auto bed = sampleNormal(cfg, state, i, sample);
        if (bed.depth <= 0.) {
            state.contact_mode[i] = ContactFree;
            state.contact_stick_anchor[i] = {};
            continue;
        }

        const Vec3 normal = bed.normal;
        const double penetration = bed.depth;
        const double normal_force = bed.magnitude;
        const Vec3 normal_force_vector = bed.force();
        const Vec3 tangent_velocity = bed.tangent;
        const double tangent_speed = tangent_velocity.norm();
        const double static_limit = std::max(0.0, mu_s * normal_force);
        const double dynamic_limit = std::max(0.0, mu_k * normal_force);

        Vec3 friction_force;
        Vec3 tangent_drive_force;
        double utilization = 0.0;
        bool sticking = false;
        bool slipping = false;

        if (enable_friction && normal_force > 0.0) {
            TangentMobility mobility(normal);
            std::vector<Vec3> responseU,responseV;
            const double endTime=state.time+dt;
            if(coupled) {
                const auto mass=assembleLineInertia(cfg,state,endTime);
                std::vector<Vec3> rhs(state.nodeCount());
                rhs[i]=mobility.u; responseU=mass.impulseResponse(state,rhs);
                rhs[i]=mobility.v; responseV=mass.impulseResponse(state,rhs);
                mobility.setResponses(responseU[i],responseV[i]);
            } else mobility.setResponses(applyInverseMass(state,i,mobility.u),applyInverseMass(state,i,mobility.v));
            if (!mobility.valid()) {
                if(coupled) throw std::runtime_error("F08-3: singular contact mobility");
                state.contact_mode[i] = ContactFree;
                state.contact_stick_anchor[i] = {};
                state.contact_normal_force[i] = state.contact_force[i] = normal_force_vector;
                state.contact_tangent_speed[i] = tangent_speed;
                state.contact_penetration[i] = penetration;
                continue;
            }
            auto applyImpulse = [&](const Vec3& impulse, bool correct_position) {
                if(coupled) {
                    // Freeze geometry while accounting for the cable's share of the impulse.
                    const auto before=integrateMaterialMoments(cfg,state,endTime);
                    const double ju=dot(impulse,mobility.u), jv=dot(impulse,mobility.v);
                    for(size_t j=0;j<state.nodeCount();++j) {
                        const Vec3 dv=responseU[j]*ju+responseV[j]*jv;
                        state.velocity[j]+=dv;
                        state.acceleration[j]+=dv*(1./dt);
                    }
                    const auto after=integrateMaterialMoments(cfg,state,endTime);
                    transfer.impulse+=after.momentum-before.momentum;
                    transfer.work+=after.kinetic_energy-before.kinetic_energy;
                    if(correct_position) for(size_t j=0;j<state.nodeCount();++j)
                        state.position[j]+=(responseU[j]*ju+responseV[j]*jv)*dt;
                } else {
                    const Vec3 dv=applyInverseMass(state,i,impulse);
                    state.velocity[i]+=dv;
                    if(correct_position) state.position[i]+=dv*dt;
                }
                friction_force = impulse * (1.0/dt);
                corrected_kinematics = corrected_kinematics || impulse.norm2() > 0.0;
            };
            if (state.contact_mode[i] == ContactSticking) {
                const Vec3 offset = tangentComponent(state.position[i] - state.contact_stick_anchor[i], normal);
                Vec3 targetDelta=offset*(-1./dt);
                if(coupled) {
                    targetDelta=anchorTargetDelta(state,i,normal,tangent_velocity,dt);
                }
                const Vec3 impulse = mobility.impulseFor(targetDelta);
                tangent_drive_force = impulse * (1.0/dt);
                if (withinStaticLimit(tangent_drive_force.norm(), static_limit)) {
                    applyImpulse(impulse, true);
                    sticking = true;
                    state.contact_mode[i] = ContactSticking;
                    utilization = static_limit > 0.0 ? std::min(1., friction_force.norm() / static_limit) : 0.0;
                } else {
                    state.contact_mode[i] = ContactSliding;
                }
            }

            if (!sticking) {
                const Vec3 stop = mobility.impulseFor(tangent_velocity * -1.0);
                const Vec3 stop_force = stop * (1.0/dt);
                if (tangent_speed <= velocity_tolerance && withinStaticLimit(stop_force.norm(), static_limit)) {
                    applyImpulse(stop, false); // Capture a new anchor at the accepted location.
                    tangent_drive_force = stop_force;
                    sticking = true;
                    state.contact_mode[i] = ContactSticking;
                    state.contact_stick_anchor[i] = state.position[i];
                    utilization = static_limit > 0.0 ? std::min(1., friction_force.norm() / static_limit) : 0.0;
                } else {
                    state.contact_mode[i] = ContactSliding;
                    state.contact_stick_anchor[i] = {};
                    if (dynamic_limit > 0.0 && tangent_speed > 1e-12) {
                        applyImpulse(mobility.slidingImpulse(tangent_velocity, stop, dynamic_limit*dt), true);
                        tangent_drive_force = friction_force;
                        utilization =
                            dynamic_limit > 0.0 ? friction_force.norm() / dynamic_limit : 0.0;
                    }
                    slipping = true;
                }
            }
        } else {
            state.contact_mode[i] = ContactFree;
            state.contact_stick_anchor[i] = {};
        }

        state.contact_normal_force[i] = normal_force_vector;
        state.contact_friction_force[i] = friction_force;
        state.contact_force[i] = normal_force_vector + friction_force;
        state.contact_tangent_drive_force[i] = tangent_drive_force;
        state.contact_penetration[i] = penetration;
        state.contact_tangent_speed[i] = sticking ? 0.0 : tangent_speed;
        state.contact_friction_utilization[i] = utilization;
        state.contact_sticking[i] = sticking ? 1 : 0;
        state.contact_slipping[i] = slipping ? 1 : 0;
    }

    if (corrected_kinematics) {
        if (coupled) for (size_t j=0;j<state.nodeCount();++j)
            if(j!=wetNode && state.active[j] && !state.constrained[j] && seabedContactGap(cfg,state,j,cfg.seabed_z)<=0.)
                throw std::runtime_error("F08-3: projection reached a second friction contact");
        state.markKinematicsDirty();
    }
    return transfer;
}

SeabedContactSummary computeSeabedContactSummary(const SimulationState& state) {
    SeabedContactSummary summary;
    for (std::size_t i = 0; i < state.nodeCount(); ++i) {
        const Vec3 force = i < state.contact_force.size() ? state.contact_force[i] : Vec3{};
        const Vec3 normal_force =
            i < state.contact_normal_force.size() ? state.contact_normal_force[i] : Vec3{};
        const Vec3 friction_force =
            i < state.contact_friction_force.size() ? state.contact_friction_force[i] : Vec3{};
        const Vec3 tangent_drive_force =
            i < state.contact_tangent_drive_force.size() ? state.contact_tangent_drive_force[i] : Vec3{};
        const double penetration =
            i < state.contact_penetration.size() ? state.contact_penetration[i] : 0.0;
        const double tangent_speed =
            i < state.contact_tangent_speed.size() ? state.contact_tangent_speed[i] : 0.0;
        const double utilization =
            i < state.contact_friction_utilization.size() ? state.contact_friction_utilization[i] : 0.0;
        const bool sticking = i < state.contact_sticking.size() && state.contact_sticking[i] != 0;
        const bool slipping = i < state.contact_slipping.size() && state.contact_slipping[i] != 0;
        if (penetration > 0.0) {
            summary.contact_node_count += 1;
        }
        if (sticking) {
            summary.contact_stick_node_count += 1;
        }
        if (slipping) {
            summary.contact_slip_node_count += 1;
        }
        summary.max_penetration = std::max(summary.max_penetration, penetration);
        summary.max_contact_force = std::max(summary.max_contact_force, force.norm());
        summary.max_contact_normal_force =
            std::max(summary.max_contact_normal_force, normal_force.norm());
        summary.max_contact_friction_force =
            std::max(summary.max_contact_friction_force, friction_force.norm());
        summary.max_contact_tangent_speed = std::max(summary.max_contact_tangent_speed, tangent_speed);
        summary.max_contact_tangent_drive_force =
            std::max(summary.max_contact_tangent_drive_force, tangent_drive_force.norm());
        summary.max_contact_friction_utilization =
            std::max(summary.max_contact_friction_utilization, utilization);
    }
    return summary;
}

void updateSeabedContactDiagnostics(
    const SolverCase& cfg,
    SimulationState& state,
    const EnvironmentField& environment) {
    ensureContactDiagnostics(state);
    for (std::size_t i = 0; i < state.nodeCount(); ++i) {
        clearContactDiagnostics(state, i);
        if (!contactEnabled(cfg)) continue;
        const auto bed = sampleNormal(cfg, state, i, environment.sample(state.position[i], state.time));
        state.contact_normal_force[i] = bed.force();
        // Keep the legacy vector sum, including its signed-zero convention in CSV.
        state.contact_force[i] = state.contact_normal_force[i] + state.contact_friction_force[i];
        state.contact_penetration[i] = bed.depth;
        state.contact_tangent_speed[i] = bed.tangent.norm();
    }
}

}  // namespace dynamics_solver
