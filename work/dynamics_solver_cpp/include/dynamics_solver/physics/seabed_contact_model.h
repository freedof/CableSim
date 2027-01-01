#pragma once

#include "dynamics_solver/core/force_buffer.h"
#include "dynamics_solver/core/simulation_state.h"
#include "dynamics_solver/core/solver_case.h"
#include "dynamics_solver/physics/environment_field.h"
#include "dynamics_solver/physics/force_model.h"

#include <optional>
#include <vector>

namespace dynamics_solver {

// Positive above the bed; zero also counts as touching for remesh protection.
double seabedContactGap(const SolverCase& cfg, const SimulationState& state, std::size_t node,
                        double height, double unitNormalZ = 1.);

struct SeabedContactNode {
    Vec3 force{};
    Vec3 normal_force{};
    Vec3 friction_force{};
    Vec3 tangent_drive_force{};
    double penetration = 0.0;
    double tangent_speed = 0.0;
    double friction_utilization = 0.0;
    bool sticking = false;
    bool slipping = false;
};

struct SeabedContactSummary {
    int contact_node_count = 0;
    double max_penetration = 0.0;
    double max_contact_force = 0.0;
    double max_contact_normal_force = 0.0;
    double max_contact_friction_force = 0.0;
    double max_contact_tangent_speed = 0.0;
    double max_contact_tangent_drive_force = 0.0;
    double max_contact_friction_utilization = 0.0;
    int contact_stick_node_count = 0;
    int contact_slip_node_count = 0;
};

class SeabedContactForce final : public ForceModel {
public:
    void addForces(
        const SolverCase& cfg,
        const SimulationState& state,
        const EnvironmentField& environment,
        ForceBuffer& forces) override;
};

SeabedContactNode computeSeabedContactNode(
    const SolverCase& cfg,
    const SimulationState& state,
    std::size_t node,
    const EnvironmentSample& sample);

SeabedContactNode computeSeabedContactNode(
    const SolverCase& cfg,
    const SimulationState& state,
    std::size_t node,
    const EnvironmentSample& sample,
    const Vec3& base_force);

struct ContactMaterialTransfer {
    Vec3 impulse{};
    double work=0.;
};

// Static friction is history dependent. Only a known, initially seated
// footprint can furnish sticking anchors; Newton trials are not a load path.
class StaticBedAnchors {
public:
    void capture(const SolverCase&, const SimulationState&, const EnvironmentField&);
    void constrain(const SolverCase&, const SimulationState&,
                   std::vector<Vec3>& total, std::vector<Vec3>& external);
    void commit(const SolverCase&, SimulationState&) const;

private:
    std::vector<std::optional<Vec3>> anchors_;
    std::vector<Vec3> reactions_;
};

ContactMaterialTransfer solveSeabedContactConstraints(
    const SolverCase& cfg,
    SimulationState& state,
    const EnvironmentField& environment,
    double dt);

SeabedContactSummary computeSeabedContactSummary(const SimulationState& state);

void updateSeabedContactDiagnostics(
    const SolverCase& cfg,
    SimulationState& state,
    const EnvironmentField& environment);

}  // namespace dynamics_solver
