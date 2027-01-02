#include "dynamics_solver/io/result_writer.h"
#include "dynamics_solver/model/straight_axial.h"

#include <algorithm>
#include <cmath>
#include <fstream>
#include <limits>
#include <locale>
#include <sstream>
#include <stdexcept>
#include <string>
#include <vector>

#include "dynamics_solver/model/mass_properties.h"
#include "dynamics_solver/model/line_inertia.h"
#include "dynamics_solver/physics/basic_force_models.h"
#include "dynamics_solver/physics/seabed_contact_model.h"
#include "dynamics_solver/physics/tow_connection_model.h"
#include "dynamics_solver/physics/prescribed_tow_point_boundary.h"

namespace dynamics_solver {

void writeMaterialHistoryHeader(std::ostream& out) {
    out << ",material_initial_energy_J,material_energy_J,material_external_work_J";
}

void writeMaterialHistoryValues(std::ostream& out, const SolverDiagnostics& d) {
    // The first initialized sample also supplies the initial energy for t=0.
    const auto precision = out.precision(17);
    out << ',' << d.material_initial_energy << ',' << d.material_energy << ',' << d.material_external_work;
    out.precision(precision);
}

namespace {
void writeAxialLaw(std::ostream& out, const LineProperty& property) {
    if (!property.axial_curve) {
        out << property.EA;
        return;
    }
    const auto previous = out.precision(std::numeric_limits<double>::max_digits10);
    out << "{\"kind\":\"force-strain-table-v1\",\"points\":[";
    for (std::size_t i=0; i<property.axial_curve->size(); ++i) {
        const auto p = property.axial_curve->point(i);
        if (i) out << ',';
        out << "{\"strain\":" << p.strain << ",\"force_N\":" << p.force << "}";
    }
    out << "]}";
    out.precision(previous);
}

double maxSpeed(const SimulationState& state) {
    double value = 0.0;
    for (const auto& velocity : state.velocity) {
        value = std::max(value, velocity.norm());
    }
    return value;
}

double maxAbsValue(const std::vector<double>& values) {
    double value = 0.0;
    for (const double item : values) {
        value = std::max(value, std::abs(item));
    }
    return value;
}

double maxValue(const std::vector<double>& values) {
    return values.empty() ? 0.0 : *std::max_element(values.begin(), values.end());
}

double maxVecNorm(const std::vector<Vec3>& values) {
    double value = 0.0;
    for (const Vec3& item : values) {
        value = std::max(value, item.norm());
    }
    return value;
}

double minValue(const std::vector<double>& values) {
    return values.empty() ? 0.0 : *std::min_element(values.begin(), values.end());
}

Vec3 nodeBendingForce(const SimulationState& state, std::size_t index) {
    return index < state.bending_force.size() ? state.bending_force[index] : Vec3{};
}

Vec3 nodeContactForce(const SimulationState& state, std::size_t index) {
    return index < state.contact_force.size() ? state.contact_force[index] : Vec3{};
}

Vec3 nodeContactNormalForce(const SimulationState& state, std::size_t index) {
    return index < state.contact_normal_force.size() ? state.contact_normal_force[index] : Vec3{};
}

Vec3 nodeContactFrictionForce(const SimulationState& state, std::size_t index) {
    return index < state.contact_friction_force.size() ? state.contact_friction_force[index] : Vec3{};
}

Vec3 nodeContactTangentDriveForce(const SimulationState& state, std::size_t index) {
    return index < state.contact_tangent_drive_force.size() ? state.contact_tangent_drive_force[index] : Vec3{};
}

double nodeContactPenetration(const SimulationState& state, std::size_t index) {
    return index < state.contact_penetration.size() ? state.contact_penetration[index] : 0.0;
}

double nodeContactTangentSpeed(const SimulationState& state, std::size_t index) {
    return index < state.contact_tangent_speed.size() ? state.contact_tangent_speed[index] : 0.0;
}

double nodeContactFrictionUtilization(const SimulationState& state, std::size_t index) {
    return index < state.contact_friction_utilization.size() ? state.contact_friction_utilization[index] : 0.0;
}

int nodeContactSticking(const SimulationState& state, std::size_t index) {
    return index < state.contact_sticking.size() ? static_cast<int>(state.contact_sticking[index]) : 0;
}

int nodeContactSlipping(const SimulationState& state, std::size_t index) {
    return index < state.contact_slipping.size() ? static_cast<int>(state.contact_slipping[index]) : 0;
}

std::string escapeJsonString(const std::string& value) {
    std::string out;
    for (char ch : value) {
        switch (ch) {
        case '\\':
            out += "\\\\";
            break;
        case '"':
            out += "\\\"";
            break;
        case '\n':
            out += "\\n";
            break;
        case '\r':
            out += "\\r";
            break;
        case '\t':
            out += "\\t";
            break;
        default:
            out += ch;
            break;
        }
    }
    return out;
}

std::ofstream openOutput(const std::filesystem::path& path, const char* description) {
    std::ofstream out(path);
    if (!out) {
        throw std::runtime_error(std::string("failed to open ") + description + " for writing: " + path.string());
    }
    return out;
}

// Derived values (energies, reactions, etc.) can overflow even with finite
// coordinates. Never serialize a non-JSON numeric token, or a false success.
class JsonNumbers final : public std::num_put<char> {
public:
    explicit JsonNumbers(bool& invalid) : invalid_(invalid) {}
private:
    bool& invalid_;
    iter_type do_put(iter_type out, std::ios_base& io, char fill, double v) const override {
        if (std::isfinite(v)) return std::num_put<char>::do_put(out, io, fill, v);
        invalid_ = true;
        return std::copy_n("null", 4, out);
    }
};

class JsonOutput : public std::ostringstream {
    bool invalid = false;
public:
    JsonOutput() {
        exceptions(std::ios::failbit | std::ios::badbit);
        imbue(std::locale(std::locale::classic(), new JsonNumbers(invalid)));
    }
    void save(const std::filesystem::path& path, bool summary) const {
        if (invalid && !summary) throw std::runtime_error("non-finite number in case json");
        auto file = openOutput(path, summary ? "summary json" : "case json");
        file.exceptions(std::ios::failbit | std::ios::badbit);
        if (invalid) {
            file << "{\"completed\":false,\"run_status\":\"failed\","
                    "\"run_message\":\"non-finite number in summary json\"}\n";
            throw std::runtime_error("non-finite number in summary json");
        }
        file << str();
    }
};

void writeVec3Json(std::ostream& out, const Vec3& value) {
    out << '[' << value.x << ", " << value.y << ", " << value.z << ']';
}

const char* toString(LoadTimeFunctionKind value) {
    switch (value) {
    case LoadTimeFunctionKind::PiecewiseLinear: return "piecewise-linear";
    case LoadTimeFunctionKind::Constant:
        return "Constant";
    case LoadTimeFunctionKind::Ramp:
        return "Ramp";
    case LoadTimeFunctionKind::Sinusoidal:
        return "Sinusoidal";
    }
    return "Constant";
}

void writeLoadTimeFunctionJson(std::ostream& out, const LoadTimeFunction& time_function) {
    out << "{\"kind\": \"" << toString(time_function.kind) << "\"";
    switch (time_function.kind) {
    case LoadTimeFunctionKind::PiecewiseLinear:
        out << ", \"points\": [";
        for (size_t i=0;i<time_function.points.size();++i) {
            if (i) out << ',';
            out << '[' << time_function.points[i].time << ',' << time_function.points[i].scale << ']';
        }
        out << ']';
        break;
    case LoadTimeFunctionKind::Constant:
        out << ", \"constant_scale\": " << time_function.constant_scale;
        break;
    case LoadTimeFunctionKind::Ramp:
        out << ", \"t0\": " << time_function.ramp_t0
            << ", \"t1\": " << time_function.ramp_t1
            << ", \"start_scale\": " << time_function.ramp_start_scale
            << ", \"end_scale\": " << time_function.ramp_end_scale;
        break;
    case LoadTimeFunctionKind::Sinusoidal:
        out << ", \"offset\": " << time_function.sinusoidal_offset
            << ", \"amplitude\": " << time_function.sinusoidal_amplitude
            << ", \"frequency_hz\": " << time_function.sinusoidal_frequency_hz
            << ", \"phase\": " << time_function.sinusoidal_phase;
        break;
    }
    out << '}';
}

void writeNodalForcesJson(std::ostream& out, const std::vector<NodalForceSpec>& specs) {
    out << "  \"nodal_forces\": [";
    for (std::size_t i = 0; i < specs.size(); ++i) {
        if (i > 0) {
            out << ", ";
        }
        out << "{\"node\": " << specs[i].node << ", \"force\": ";
        writeVec3Json(out, specs[i].force);
        out << ", \"time_function\": ";
        writeLoadTimeFunctionJson(out, specs[i].time_function);
        out << '}';
    }
    out << "],\n";
}

void writeDistributedForcesJson(std::ostream& out, const std::vector<DistributedForceSpec>& specs) {
    out << "  \"distributed_forces\": [";
    for (std::size_t i = 0; i < specs.size(); ++i) {
        if (i > 0) {
            out << ", ";
        }
        out << "{\"s0\": " << specs[i].s0 << ", \"s1\": " << specs[i].s1
            << ", \"force_per_length\": ";
        writeVec3Json(out, specs[i].force_per_length);
        if (specs[i].reference == DistributedForceReference::Material) out << ", \"reference\": \"material\"";
        out << ", \"time_function\": ";
        writeLoadTimeFunctionJson(out, specs[i].time_function);
        out << '}';
    }
    out << "],\n";
}

void writeSpringDampersJson(std::ostream& out, const std::vector<SpringDamperSpec>& specs) {
    out << "  \"spring_dampers\": [";
    for (std::size_t i = 0; i < specs.size(); ++i) {
        if (i > 0) {
            out << ", ";
        }
        out << "{\"node\": " << specs[i].node << ", \"anchor\": ";
        writeVec3Json(out, specs[i].anchor);
        out << ", \"anchor_velocity\": ";
        writeVec3Json(out, specs[i].anchor_velocity);
        if (specs[i].rest_length != 0.0) {
            out << ", \"rest_length\": " << specs[i].rest_length;
        }
        out << ", \"stiffness\": " << specs[i].stiffness
            << ", \"damping\": " << specs[i].damping
            << ", \"time_function\": ";
        writeLoadTimeFunctionJson(out, specs[i].time_function);
        out << '}';
    }
    out << "],\n";
}

const char* toString(CompressionMode kind) {
    switch (kind) {
    case CompressionMode::TensionOnly:
        return "TensionOnly";
    case CompressionMode::LinearCompressionAllowed:
        return "LinearCompressionAllowed";
    case CompressionMode::Bilinear:
        return "Bilinear";
    }
    return "Unknown";
}

const char* toString(ElementModelKind value) {
    switch (value) {
    case ElementModelKind::CenterlineLumped:
        return "CenterlineLumped";
    case ElementModelKind::DerAxial:
        return "DerAxial";
    case ElementModelKind::DerAxialBending:
        return "DerAxialBending";
    case ElementModelKind::DerFull:
        return "DerFull";
    case ElementModelKind::CosseratRod:
        return "CosseratRod";
    }
    return "CenterlineLumped";
}

const char* toString(IntegratorKind value) {
    switch (value) {
    case IntegratorKind::SemiImplicitEuler:
        return "SemiImplicitEuler";
    case IntegratorKind::ImexAxial:
        return "ImexAxial";
    case IntegratorKind::ImexXpbdAxial:
        return "ImexXpbdAxial";
    case IntegratorKind::Mock:
        return "Mock";
    }
    return "SemiImplicitEuler";
}

const char* toString(BoundaryConditionKind value) {
    switch (value) {
    case BoundaryConditionKind::FixedPoint:
        return "FixedPoint";
    case BoundaryConditionKind::PrescribedMotion:
        return "PrescribedMotion";
    case BoundaryConditionKind::Platform6DofTowPoint:
        return "Platform6DofTowPoint";
    case BoundaryConditionKind::SlidingPayInOut:
        return "SlidingPayInOut";
    case BoundaryConditionKind::EndBodyCoupled:
        return "EndBodyCoupled";
    }
    return "FixedPoint";
}

const char* toString(TowPointMotionKind value) {
    switch (value) {
    case TowPointMotionKind::Fixed:
        return "Fixed";
    case TowPointMotionKind::ConstantVelocity:
        return "ConstantVelocity";
    case TowPointMotionKind::Sinusoidal:
        return "Sinusoidal";
    case TowPointMotionKind::Table:
        return "Table";
    case TowPointMotionKind::PlatformPose:
        return "PlatformPose";
    }
    return "Fixed";
}

const char* toStringTowConnection(TowConnectionKind value) {
    return dynamics_solver::toString(value);
}

const char* toString(InitialGeometryKind value) {
    switch (value) {
    case InitialGeometryKind::HorizontalX:
        return "HorizontalX";
    case InitialGeometryKind::VerticalDown:
        return "VerticalDown";
    case InitialGeometryKind::Polyline:
        return "Polyline";
    }
    return "HorizontalX";
}

const char* toString(TopologyMode value) {
    switch (value) {
    case TopologyMode::FixedLength:
        return "FixedLength";
    case TopologyMode::ActiveLength:
        return "ActiveLength";
    case TopologyMode::PayoutRetrieval:
        return "PayoutRetrieval";
    case TopologyMode::DynamicRemesh:
        return "DynamicRemesh";
    }
    return "FixedLength";
}
}  // namespace

void writeEquilibriumJson(std::ostream& out, const EquilibriumDiagnostics& d, const StaticInitialization& settings) {
    const auto previous = out.precision(std::numeric_limits<double>::max_digits10);
    out << "{\"mode\":\"" << settings.mode() << "\",\"iterations\":" << d.iterations
        << ",\"worst_dof\":" << d.worst_dof << ",\"max_residual_N\":" << d.max_residual_N
        << ",\"balance_error_N\":" << d.balance_error_N << ",\"max_update_m\":" << d.max_update_m
        << ",\"support_reaction_N\":";
    writeVec3Json(out, d.support_reaction);
    out << '}';
    out.precision(previous);
}

void writeCaseJson(const std::filesystem::path& path, const SolverCase& cfg) {
    JsonOutput out;
    out << "{\n";
    if (cfg.initialization.enabled) {
        const auto& settings = cfg.initialization;
        const auto previous = out.precision(std::numeric_limits<double>::max_digits10);
        out << "  \"initialization\": {\"mode\":\"" << settings.mode() << "\",\"max_iterations\":" << settings.max_iterations
            << ",\"force_tolerance_N\":" << settings.force_tolerance_N
            << ",\"position_tolerance_m\":" << settings.position_tolerance_m << "},\n";
        out.precision(previous);
    }
    out << "  \"line_length\": " << cfg.line_length << ",\n";
    out << "  \"ds\": " << cfg.ds << ",\n";
    out << "  \"dt\": " << cfg.dt << ",\n";
    out << "  \"t_end\": " << cfg.t_end << ",\n";
    out << "  \"max_steps\": " << cfg.max_steps << ",\n";
    out << "  \"rho_water\": " << cfg.rho_water << ",\n";
    const bool platform=cfg.tow_point_motion==TowPointMotionKind::PlatformPose;
    const auto anchor=initialCableAnchor(cfg);
    const auto previousPrecision=out.precision();
    if (platform) out.precision(std::numeric_limits<double>::max_digits10);
    out << "  \"tow_point_position\": "; writeVec3Json(out,anchor.position); out << ",\n";
    out << "  \"tow_point_velocity\": "; writeVec3Json(out,platform?anchor.velocity:cfg.tow_point_velocity); out << ",\n";
    if (platform) {
        out << "  \"fairlead_offset_body\": "; writeVec3Json(out,cfg.fairlead_offset_body);
        out << ",\n  \"platform_pose_samples\": [";
        for (size_t i=0;i<cfg.platform_pose_samples.size();++i) {
            const auto& s=cfg.platform_pose_samples[i];
            out << (i?",":"") << "{\"time\":" << s.time << ",\"position\":";
            writeVec3Json(out,s.position); out << ",\"rpy_rad\":"; writeVec3Json(out,s.rpy_rad); out << "}";
        }
        out << "],\n";
        out.precision(previousPrecision);
    }
    out << "  \"tow_point_motion_amplitude\": [" << cfg.tow_point_motion_amplitude.x << ", "
        << cfg.tow_point_motion_amplitude.y << ", " << cfg.tow_point_motion_amplitude.z << "],\n";
    out << "  \"tow_point_motion_frequency_hz\": " << cfg.tow_point_motion_frequency_hz << ",\n";
    out << "  \"tow_point_motion_phase\": " << cfg.tow_point_motion_phase << ",\n";
    out << "  \"tow_point_motion_csv\": \"" << escapeJsonString(cfg.tow_point_motion_csv) << "\",\n";
    out << "  \"payout_speed\": " << cfg.payout_speed << ",\n";
    out << "  \"payout_initial_first_edge_length\": " << cfg.payout_initial_first_edge_length << ",\n";
    if (cfg.fairlead_mesh.enabled) {
        out << "  \"fairlead_mesh\": {\"near_ds\": " << cfg.fairlead_mesh.near_ds
            << ", \"radius\": " << cfg.fairlead_mesh.radius << "},\n";
    }
    out << "  \"payout_min_first_edge_length\": " << cfg.payout_min_first_edge_length << ",\n";
    out << "  \"payout_event_substepping_enabled\": "
        << (cfg.payout_event_substepping_enabled ? "true" : "false")
        << ",\n";
    out << "  \"payout_event_step_safety_factor\": "
        << cfg.payout_event_step_safety_factor << ",\n";
    out << "  \"payout_event_refinement_wave_periods\": "
        << cfg.payout_event_refinement_wave_periods << ",\n";
    out << "  \"payout_event_residual_smoothing_enabled\": "
        << (cfg.payout_event_residual_smoothing_enabled ? "true" : "false")
        << ",\n";
    out << "  \"payout_event_residual_smoothing_periods\": "
        << cfg.payout_event_residual_smoothing_periods << ",\n";
    out << "  \"payout_release_strain_rate_mapping_enabled\": "
        << (cfg.payout_release_strain_rate_mapping_enabled ? "true" : "false")
        << ",\n";
    out << "  \"payout_material_transport_enabled\": " << (cfg.payout_material_transport_enabled ? "true" : "false") << ",\n";
    out << "  \"release_split_policy\": \"" << releaseSplitPolicyName(cfg.release_split_policy) << "\",\n";
    out << "  \"retrieval_merge_policy\": \"" << retrievalMergePolicyName(cfg.retrieval_merge_policy) << "\",\n";
    out << "  \"bidirectional_transport_enabled\": " << (cfg.bidirectional_transport_enabled ? "true" : "false") << ",\n";
    out << "  \"water_collinear_events_enabled\": " << (cfg.water_collinear_events_enabled ? "true" : "false") << ",\n";
    out << "  \"water_bent_release_enabled\": "
        << (cfg.water_collinear_events_enabled && cfg.release_split_policy==ReleaseSplitPolicy::EqualTension
            ? "true" : "false") << ",\n";
    if (cfg.water_retrieval_trial.enabled)
        out << "  \"water_retrieval_trial\": {\"max_relative_tension_change\": "
            << cfg.water_retrieval_trial.max_relative_tension_change << ", \"max_kinetic_energy_change_j\": "
            << cfg.water_retrieval_trial.max_kinetic_energy_change_j << "},\n";
    const auto& c = cfg.tension_control;
    out << "  \"tension_control\": {\"enabled\":" << (c.enabled ? "true" : "false")
        << ",\"target\":" << c.target << ",\"kp\":" << c.kp << ",\"ki\":" << c.ki
        << ",\"period\":" << c.period << ",\"filter_time\":" << c.filter_time
        << ",\"deadband\":" << c.deadband << ",\"max_speed\":" << c.max_speed
        << ",\"max_acceleration\":" << c.max_acceleration << ",\"min_length\":" << c.min_length
        << ",\"max_length\":" << c.max_length << "},\n";
    out << "  \"consistent_mass_enabled\": " << (usesConsistentMass(cfg) ? "true" : "false") << ",\n";
    if (cfg.event_bending_energy_limit_j)
        out << "  \"event_bending_energy_limit_j\": " << *cfg.event_bending_energy_limit_j << ",\n";
    out << "  \"imex_axial_nonlinear_enabled\": " << (cfg.imex_axial_nonlinear_enabled || cfg.payout_material_transport_enabled ? "true" : "false") << ",\n";
    out << "  \"payout_speed_time_function\": ";
    writeLoadTimeFunctionJson(out, cfg.payout_speed_time_function);
    out << ",\n";
    out << "  \"tow_connection\": \"" << toStringTowConnection(cfg.tow_connection) << "\",\n";
    out << "  \"tow_applied_moment\": [" << cfg.tow_applied_moment.x << ", "
        << cfg.tow_applied_moment.y << ", " << cfg.tow_applied_moment.z << "],\n";
    out << "  \"current_velocity\": [" << cfg.current_velocity.x << ", "
        << cfg.current_velocity.y << ", " << cfg.current_velocity.z << "],\n";
    out << "  \"initial_tip_offset\": [" << cfg.initial_tip_offset.x << ", "
        << cfg.initial_tip_offset.y << ", " << cfg.initial_tip_offset.z << "],\n";
    out << "  \"seabed_enabled\": " << (cfg.seabed_enabled ? "true" : "false") << ",\n";
    out << "  \"seabed_kind\": \""
        << (!cfg.seabed_grid_path.empty() ? "RegularGrid" : "Flat") << "\",\n";
    out << "  \"seabed_z\": ";
    if (cfg.seabed_enabled && std::isfinite(cfg.seabed_z)) {
        out << cfg.seabed_z;
    } else {
        out << "null";
    }
    out << ",\n";
    out << "  \"seabed_grid_path\": \"" << escapeJsonString(cfg.seabed_grid_path) << "\",\n";
    if (cfg.contact_geometry == ContactGeometry::Surface) {
        out << "  \"contact_geometry\": \"surface\",\n";
        out << "  \"contact_radius_source\": \"max_incident_edge_diameter_over_two\",\n";
    }
    if (cfg.contact_normal_basis == ContactNormalBasis::PerReferenceLength) {
        out << "  \"contact_normal_basis\": \"per-reference-length\",\n";
        out << "  \"contact_stiffness_per_length\": " << cfg.contact_stiffness << ",\n";
        out << "  \"contact_damping_per_length\": " << cfg.contact_damping << ",\n";
    } else {
        out << "  \"contact_stiffness\": " << cfg.contact_stiffness << ",\n";
        out << "  \"contact_damping\": " << cfg.contact_damping << ",\n";
    }
    out << "  \"seabed_friction_enabled\": " << (cfg.seabed_friction_enabled ? "true" : "false") << ",\n";
    out << "  \"seabed_friction_coefficient\": " << cfg.seabed_friction_coefficient << ",\n";
    out << "  \"seabed_static_friction_coefficient\": " << cfg.seabed_static_friction_coefficient << ",\n";
    out << "  \"seabed_dynamic_friction_coefficient\": " << cfg.seabed_dynamic_friction_coefficient << ",\n";
    out << "  \"seabed_tangential_damping\": " << cfg.seabed_tangential_damping << ",\n";
    out << "  \"seabed_friction_regularization_velocity\": "
        << cfg.seabed_friction_regularization_velocity << ",\n";
    writeNodalForcesJson(out, cfg.nodal_forces);
    writeDistributedForcesJson(out, cfg.distributed_forces);
    writeSpringDampersJson(out, cfg.spring_dampers);
    out << "  \"element_model\": \"" << toString(cfg.element_model) << "\",\n";
    out << "  \"integrator\": \"" << toString(cfg.integrator) << "\",\n";
    out << "  \"boundary\": \"" << toString(cfg.boundary) << "\",\n";
    out << "  \"tow_point_motion\": \"" << toString(cfg.tow_point_motion) << "\",\n";
    out << "  \"environment\": \"ConstantCurrent\",\n";
    out << "  \"topology\": \"" << toString(cfg.topology) << "\",\n";
    out << "  \"compression\": \"" << toString(cfg.compression) << "\",\n";
    if(cfg.compression==CompressionMode::Bilinear)
        out << "  \"compression_ratio\": " << cfg.compression_ratio << ",\n";
    out << "  \"initial_geometry\": \"" << toString(cfg.initial_geometry) << "\",\n";
    out << "  \"line\": {\n";
    out << "    \"mass_per_length\": " << cfg.line.mass_per_length << ",\n";
    out << "    \"wet_weight_per_length\": " << cfg.line.wet_weight_per_length << ",\n";
    out << "    \"diameter\": " << cfg.line.diameter << ",\n";
    out << "    \"EA\": ";
    writeAxialLaw(out, cfg.line);
    out << ",\n";
    out << "    \"EI\": " << cfg.line.EI << ",\n";
    out << "    \"Cd_n\": " << cfg.line.Cd_n << ",\n";
    out << "    \"Cd_t\": " << cfg.line.Cd_t << ",\n";
    out << "    \"added_mass_enabled\": " << (cfg.line.added_mass_enabled ? "true" : "false") << ",\n";
    out << "    \"Ca_n\": " << cfg.line.Ca_n << ",\n";
    out << "    \"Ca_t\": " << cfg.line.Ca_t << ",\n";
    out << "    \"damping_per_length\": " << cfg.line.damping_per_length;
    if (!cfg.sections.empty()) {
        out << ",\n    \"materials\": [";
        bool first = true;
        for (const auto& item : cfg.materials) {
            const auto& p = item.second;
            if (!first) out << ',';
            first = false;
            out << "{\"name\":\"" << escapeJsonString(item.first) << "\""
                << ",\"mass_per_length\":" << p.mass_per_length
                << ",\"wet_weight_per_length\":" << p.wet_weight_per_length
                << ",\"diameter\":" << p.diameter
                << ",\"EA\":";
            writeAxialLaw(out,p);
            out << ",\"EI\":" << p.EI
                << ",\"Cd_n\":" << p.Cd_n
                << ",\"Cd_t\":" << p.Cd_t
                << ",\"Ca_n\":" << p.Ca_n
                << ",\"Ca_t\":" << p.Ca_t
                << ",\"damping_per_length\":" << p.damping_per_length
                << "}";
        }
        out << "],\n    \"sections\": [";
        for (std::size_t i=0; i<cfg.sections.size(); ++i) {
            if (i) out << ',';
            out << "{\"end\":" << cfg.sections[i].end << ",\"material\":\""
                << escapeJsonString(cfg.sections[i].material) << "\"}";
        }
        out << "]";
    }
    out << "\n";
    out << "  }\n";
    out << "}\n";
    out.save(path, false);
}

void writeLineCsv(const std::filesystem::path& path, const SimulationState& state, bool include_node_ids) {
    auto out = openOutput(path, "line csv");
    out << "s,x,y,z,vx,vy,vz,curvature,bending_fx,bending_fy,bending_fz,bending_force,"
           "contact_fx,contact_fy,contact_fz,contact_force,contact_penetration,"
           "contact_normal_force,contact_friction_fx,contact_friction_fy,contact_friction_fz,"
           "contact_friction_force,contact_tangent_speed,contact_tangent_drive_force,"
           "contact_friction_utilization,contact_sticking,contact_slipping"
        << (include_node_ids ? ",node_id\n" : "\n");
    for (std::size_t i = 0; i < state.nodeCount(); ++i) {
        const Vec3 bending = nodeBendingForce(state, i);
        const Vec3 contact_force = nodeContactForce(state, i);
        const Vec3 contact_normal = nodeContactNormalForce(state, i);
        const Vec3 contact_friction = nodeContactFrictionForce(state, i);
        const Vec3 contact_drive = nodeContactTangentDriveForce(state, i);
        out << state.s[i] << ',' << state.position[i].x << ',' << state.position[i].y << ','
            << state.position[i].z << ',' << state.velocity[i].x << ',' << state.velocity[i].y
            << ',' << state.velocity[i].z << ','
            << (i < state.curvature.size() ? state.curvature[i] : 0.0) << ','
            << bending.x << ',' << bending.y << ',' << bending.z << ',' << bending.norm() << ','
            << contact_force.x << ',' << contact_force.y << ',' << contact_force.z << ','
            << contact_force.norm() << ',' << nodeContactPenetration(state, i) << ','
            << contact_normal.norm() << ',' << contact_friction.x << ',' << contact_friction.y << ','
            << contact_friction.z << ',' << contact_friction.norm() << ','
            << nodeContactTangentSpeed(state, i) << ',' << contact_drive.norm() << ','
            << nodeContactFrictionUtilization(state, i) << ',' << nodeContactSticking(state, i)
            << ',' << nodeContactSlipping(state, i);
        if (include_node_ids) out << ',' << state.node_id.at(i);
        out << '\n';
    }
}

void writeEdgeCsv(const std::filesystem::path& path, const SimulationState& state, const SolverCase* cfg) {
    auto out = openOutput(path, "edge csv");
    const bool signed_output=cfg && cfg->compression==CompressionMode::Bilinear;
    out << "edge,s_mid,node_i,node_j,x_mid,y_mid,z_mid,length,rest_length,tension,strain"
        << (signed_output?",axial_force_N\n":"\n");
    for (std::size_t e = 0; e < state.edgeCount(); ++e) {
        const std::size_t i = state.edge_i[e];
        const std::size_t j = state.edge_j[e];
        const Vec3 mid = (state.position[i] + state.position[j]) * 0.5;
        const double s_mid = 0.5 * (state.s[i] + state.s[j]);
        out << e << ',' << s_mid << ',' << i << ',' << j << ',' << mid.x << ',' << mid.y
            << ',' << mid.z << ',' << state.edge_length[e] << ',' << state.rest_length[e]
            << ',' << state.tension[e] << ',' << state.strain[e];
        if(signed_output)out<<','<<edgeAxialResponse(*cfg, state, e).force;
        out<<'\n';
    }
}

void writeSummaryJson(
    const std::filesystem::path& path,
    const SolverCase& cfg,
    const SimulationState& state,
    const SolverDiagnostics& diagnostics,
    const StepResult& result,
    bool static_preview) {
    JsonOutput out;
    const double max_speed = maxSpeed(state);
    const TowConnectionDiagnostics tow = computeTowConnectionDiagnostics(cfg, state);
    const SeabedContactSummary contact = computeSeabedContactSummary(state);
    const ExternalLoadSummary external = computeExternalLoadSummary(cfg, state);
    out << "{\n";
    const bool completed = !static_preview && result.status == SolverStatus::Ok && state.time >= cfg.t_end;
    out << "  \"run_status\": \""
        << (result.status != SolverStatus::Ok ? "failed" : static_preview ? "preview_ready" : completed ? "completed" : "incomplete")
        << "\",\n";
    out << "  \"completed\": " << (completed ? "true" : "false") << ",\n";
    out << "  \"run_message\": \"" << escapeJsonString(result.message) << "\",\n";
    if (hasAxialCurve(cfg)) {
        const auto previous = out.precision(std::numeric_limits<double>::max_digits10);
        out << "  \"axial_energy_J\": " << straightAxialEnergy(cfg,state) << ",\n";
        out.precision(previous);
    } else if(cfg.compression==CompressionMode::Bilinear){
        out << "  \"compression\": \"Bilinear\",\n  \"compression_ratio\": " << cfg.compression_ratio
            << ",\n  \"axial_energy_J\": " << straightAxialEnergy(cfg,state) << ",\n";
    }
    out << "  \"element_model\": \"" << toString(cfg.element_model) << "\",\n";
    out << "  \"integrator\": \"" << toString(cfg.integrator) << "\",\n";
    out << "  \"step_count\": " << diagnostics.step_count << ",\n";
    if (cfg.initialization.enabled) {
        out << "  \"initialization\": ";
        writeEquilibriumJson(out, diagnostics.equilibrium, cfg.initialization);
        out << ",\n";
    }
    out << "  \"final_time\": " << state.time << ",\n";
    out << "  \"dt\": " << cfg.dt << ",\n";
    out << "  \"last_dt\": " << diagnostics.last_dt << ",\n";
    out << "  \"min_dt\": " << diagnostics.min_dt << ",\n";
    out << "  \"topology_refined_step_count\": "
        << diagnostics.topology_refined_step_count << ",\n";
    out << "  \"topology_event_refinement_active\": "
        << (diagnostics.topology_event_refinement_active ? "true" : "false")
        << ",\n";
    out << "  \"topology_event_count\": "
        << diagnostics.topology_event_count << ",\n";
    out << "  \"last_topology_event_kind\": \""
        << topologyEventKindName(diagnostics.last_topology_event_kind)
        << "\",\n";
    out << "  \"topology_event_time\": "
        << diagnostics.topology_event_time << ",\n";
    out << "  \"release_split_result\": \"" << diagnostics.release_split_result << "\",\n";
    out << "  \"release_split_shift\": " << diagnostics.release_split_shift << ",\n";
    out << "  \"release_parent_tension\": " << diagnostics.release_parent_tension << ",\n";
    out << "  \"release_near_tension\": " << diagnostics.release_near_tension << ",\n";
    out << "  \"release_far_tension\": " << diagnostics.release_far_tension << ",\n";
    out << "  \"retrieval_near_tension\": " << diagnostics.retrieval_near_tension << ",\n";
    out << "  \"retrieval_far_tension\": " << diagnostics.retrieval_far_tension << ",\n";
    out << "  \"retrieval_merged_tension\": " << diagnostics.retrieval_merged_tension << ",\n";
    out << "  \"fairlead_tension\": " << (state.tension.empty() ? 0.0 : state.tension.front()) << ",\n";
    out << "  \"tension_control_updates\": " << diagnostics.tension_control_updates << ",\n";
    out << "  \"control_sample_time\": " << diagnostics.control_sample_time << ",\n";
    out << "  \"control_sample_tension\": " << diagnostics.control_sample_tension << ",\n";
    out << "  \"control_filtered_tension\": " << diagnostics.control_filtered_tension << ",\n";
    out << "  \"control_speed_command\": " << diagnostics.control_speed_command << ",\n";
    out << "  \"control_integral\": " << diagnostics.control_integral << ",\n";
    out << "  \"control_limited\": " << (diagnostics.control_limited ? "true" : "false") << ",\n";
    out << "  \"topology_event_inertial_mass_before\": "
        << diagnostics.topology_event_inertial_mass_before << ",\n";
    out << "  \"topology_event_inertial_mass_after\": "
        << diagnostics.topology_event_inertial_mass_after << ",\n";
    out << "  \"topology_event_inertial_mass_jump\": "
        << diagnostics.topology_event_inertial_mass_jump << ",\n";
    out << "  \"topology_event_momentum_before_x\": "
        << diagnostics.topology_event_momentum_before.x << ",\n";
    out << "  \"topology_event_momentum_before_y\": "
        << diagnostics.topology_event_momentum_before.y << ",\n";
    out << "  \"topology_event_momentum_before_z\": "
        << diagnostics.topology_event_momentum_before.z << ",\n";
    out << "  \"topology_event_momentum_after_x\": "
        << diagnostics.topology_event_momentum_after.x << ",\n";
    out << "  \"topology_event_momentum_after_y\": "
        << diagnostics.topology_event_momentum_after.y << ",\n";
    out << "  \"topology_event_momentum_after_z\": "
        << diagnostics.topology_event_momentum_after.z << ",\n";
    out << "  \"topology_event_momentum_jump_x\": "
        << diagnostics.topology_event_momentum_jump.x << ",\n";
    out << "  \"topology_event_momentum_jump_y\": "
        << diagnostics.topology_event_momentum_jump.y << ",\n";
    out << "  \"topology_event_momentum_jump_z\": "
        << diagnostics.topology_event_momentum_jump.z << ",\n";
    out << "  \"topology_event_kinetic_energy_before\": "
        << diagnostics.topology_event_kinetic_energy_before << ",\n";
    out << "  \"topology_event_kinetic_energy_after\": "
        << diagnostics.topology_event_kinetic_energy_after << ",\n";
    out << "  \"topology_event_kinetic_energy_jump\": "
        << diagnostics.topology_event_kinetic_energy_jump << ",\n";
    out << "  \"topology_event_elastic_energy_before\": "
        << diagnostics.topology_event_elastic_energy_before << ",\n";
    if (cfg.payout_material_transport_enabled && cfg.element_model==ElementModelKind::DerAxialBending && cfg.line.EI>0.) {
        out << "  \"event_bending_energy_before_J\": " << diagnostics.event_bending_energy_before << ",\n";
        out << "  \"event_bending_energy_after_J\": " << diagnostics.event_bending_energy_after << ",\n";
        out << "  \"event_bending_energy_jump_J\": " << diagnostics.event_bending_energy_after-diagnostics.event_bending_energy_before << ",\n";
    }
    out << "  \"topology_event_elastic_energy_after\": "
        << diagnostics.topology_event_elastic_energy_after << ",\n";
    out << "  \"topology_event_elastic_energy_jump\": "
        << diagnostics.topology_event_elastic_energy_jump << ",\n";
    out << "  \"topology_event_wet_weight_potential_before\": "
        << diagnostics.topology_event_wet_weight_potential_before << ",\n";
    out << "  \"topology_event_wet_weight_potential_after\": "
        << diagnostics.topology_event_wet_weight_potential_after << ",\n";
    out << "  \"topology_event_wet_weight_potential_jump\": "
        << diagnostics.topology_event_wet_weight_potential_jump << ",\n";
    out << "  \"topology_event_tracked_energy_before\": "
        << diagnostics.topology_event_tracked_energy_before << ",\n";
    out << "  \"topology_event_tracked_energy_after\": "
        << diagnostics.topology_event_tracked_energy_after << ",\n";
    out << "  \"topology_event_tracked_energy_jump\": "
        << diagnostics.topology_event_tracked_energy_jump << ",\n";
    out << "  \"topology_event_residual_before_max\": "
        << diagnostics.topology_event_residual_before_max << ",\n";
    out << "  \"topology_event_mapped_residual_after_max\": "
        << diagnostics.topology_event_mapped_residual_after_max << ",\n";
    out << "  \"topology_event_first_strain_rate_before\": "
        << diagnostics.topology_event_first_strain_rate_before << ",\n";
    out << "  \"topology_event_first_strain_rate_after\": "
        << diagnostics.topology_event_first_strain_rate_after << ",\n";
    out << "  \"topology_event_second_strain_rate_after\": "
        << diagnostics.topology_event_second_strain_rate_after << ",\n";
    out << "  \"topology_event_material_momentum_jump\": "
        << diagnostics.topology_event_material_momentum_jump.norm() << ",\n";
    out << "  \"topology_event_material_kinetic_energy_jump\": "
        << diagnostics.topology_event_material_kinetic_energy_jump << ",\n";
    out << "  \"material_momentum_balance_error\": " << diagnostics.material_momentum_balance_error << ",\n";
    out << "  \"topology_event_material_mass_jump\": " << diagnostics.topology_event_material_mass_jump << ",\n";
    out << "  \"topology_event_water_momentum_jump\": " << diagnostics.topology_event_water_momentum_jump.norm() << ",\n";
    out << "  \"topology_event_water_kinetic_energy_jump\": " << diagnostics.topology_event_water_kinetic_energy_jump << ",\n";
    out << "  \"material_energy_balance_error\": " << diagnostics.material_energy_balance_error << ",\n";
    out << "  \"consistent_water_momentum_x\": " << diagnostics.consistent_water_momentum.x << ",\n";
    out << "  \"consistent_water_momentum_y\": " << diagnostics.consistent_water_momentum.y << ",\n";
    out << "  \"consistent_water_momentum_z\": " << diagnostics.consistent_water_momentum.z << ",\n";
    out << "  \"consistent_water_kinetic_energy\": " << diagnostics.consistent_water_kinetic_energy << ",\n";
    out << "  \"material_balance_available\": " << (diagnostics.material_balance_initialized ? "true" : "false") << ",\n";
    out << "  \"topology_event_local_mapped_residual_after_max\": "
        << diagnostics.topology_event_local_mapped_residual_after_max << ",\n";
    out << "  \"topology_event_force_acceleration_jump_max\": "
        << diagnostics.topology_event_force_acceleration_jump_max << ",\n";
    out << "  \"topology_event_correction_active\": "
        << (diagnostics.topology_event_correction_active ? "true" : "false")
        << ",\n";
    out << "  \"topology_event_correction_duration\": "
        << diagnostics.topology_event_correction_duration << ",\n";
    out << "  \"topology_event_correction_remaining_time\": "
        << diagnostics.topology_event_correction_remaining_time << ",\n";
    out << "  \"topology_event_correction_initial_max_force\": "
        << diagnostics.topology_event_correction_initial_max_force << ",\n";
    out << "  \"topology_event_correction_current_max_force\": "
        << diagnostics.topology_event_correction_current_max_force << ",\n";
    out << "  \"topology_event_correction_net_force\": "
        << diagnostics.topology_event_correction_net_force << ",\n";
    out << "  \"topology_event_correction_impulse\": "
        << diagnostics.topology_event_correction_impulse << ",\n";
    out << "  \"topology_event_correction_work\": "
        << diagnostics.topology_event_correction_work << ",\n";
    out << "  \"max_tension\": " << maxValue(state.tension) << ",\n";
    out << "  \"min_tension\": " << minValue(state.tension) << ",\n";
    out << "  \"max_bending_force\": " << maxVecNorm(state.bending_force) << ",\n";
    out << "  \"max_node_added_mass\": " << maxNodeAddedMass(state) << ",\n";
    out << "  \"contact_node_count\": " << contact.contact_node_count << ",\n";
    out << "  \"max_contact_penetration\": " << contact.max_penetration << ",\n";
    out << "  \"max_contact_force\": " << contact.max_contact_force << ",\n";
    out << "  \"max_contact_normal_force\": " << contact.max_contact_normal_force << ",\n";
    out << "  \"max_contact_friction_force\": " << contact.max_contact_friction_force << ",\n";
    out << "  \"max_contact_tangent_speed\": " << contact.max_contact_tangent_speed << ",\n";
    out << "  \"max_contact_tangent_drive_force\": " << contact.max_contact_tangent_drive_force << ",\n";
    out << "  \"max_contact_friction_utilization\": " << contact.max_contact_friction_utilization << ",\n";
    out << "  \"contact_stick_node_count\": " << contact.contact_stick_node_count << ",\n";
    out << "  \"contact_slip_node_count\": " << contact.contact_slip_node_count << ",\n";
    out << "  \"tow_connection_kind\": \"" << toStringTowConnection(cfg.tow_connection) << "\",\n";
    out << "  \"tow_applied_moment_x\": " << tow.applied_moment.x << ",\n";
    out << "  \"tow_applied_moment_y\": " << tow.applied_moment.y << ",\n";
    out << "  \"tow_applied_moment_z\": " << tow.applied_moment.z << ",\n";
    out << "  \"tow_effective_bending_moment_x\": " << tow.effective_bending_moment.x << ",\n";
    out << "  \"tow_effective_bending_moment_y\": " << tow.effective_bending_moment.y << ",\n";
    out << "  \"tow_effective_bending_moment_z\": " << tow.effective_bending_moment.z << ",\n";
    out << "  \"tow_recovered_moment_x\": " << tow.recovered_moment.x << ",\n";
    out << "  \"tow_recovered_moment_y\": " << tow.recovered_moment.y << ",\n";
    out << "  \"tow_recovered_moment_z\": " << tow.recovered_moment.z << ",\n";
    out << "  \"tow_moment_error\": " << tow.moment_error << ",\n";
    out << "  \"tow_equivalent_force_norm\": " << tow.equivalent_force_norm << ",\n";
    out << "  \"external_nodal_force_total_x\": " << external.nodal_total.x << ",\n";
    out << "  \"external_nodal_force_total_y\": " << external.nodal_total.y << ",\n";
    out << "  \"external_nodal_force_total_z\": " << external.nodal_total.z << ",\n";
    out << "  \"external_distributed_force_total_x\": " << external.distributed_total.x << ",\n";
    out << "  \"external_distributed_force_total_y\": " << external.distributed_total.y << ",\n";
    out << "  \"external_distributed_force_total_z\": " << external.distributed_total.z << ",\n";
    out << "  \"external_spring_force_total_x\": " << external.spring_total.x << ",\n";
    out << "  \"external_spring_force_total_y\": " << external.spring_total.y << ",\n";
    out << "  \"external_spring_force_total_z\": " << external.spring_total.z << ",\n";
    out << "  \"external_user_force_total_x\": " << external.user_total.x << ",\n";
    out << "  \"external_user_force_total_y\": " << external.user_total.y << ",\n";
    out << "  \"external_user_force_total_z\": " << external.user_total.z << ",\n";
    out << "  \"max_external_nodal_force\": " << external.max_nodal_force << ",\n";
    out << "  \"max_external_distributed_force\": " << external.max_distributed_force << ",\n";
    out << "  \"max_external_spring_force\": " << external.max_spring_force << ",\n";
    out << "  \"payout_deployed_length\": " << state.payout_deployed_length << ",\n";
    out << "  \"payout_speed\": " << state.payout_speed << ",\n";
    out << "  \"payout_first_edge_rest_length\": " << state.payout_first_edge_rest_length << ",\n";
    out << "  \"payout_min_first_edge_length\": " << state.payout_min_first_edge_length << ",\n";
    out << "  \"payout_first_edge_at_min\": " << static_cast<int>(state.payout_first_edge_at_min) << ",\n";
    out << "  \"payout_first_edge_at_max\": " << static_cast<int>(state.payout_first_edge_at_max) << ",\n";
    out << "  \"payout_node_release_count\": " << state.payout_node_release_count << ",\n";
    out << "  \"payout_node_retrieval_count\": " << state.payout_node_retrieval_count << ",\n";
    if (cfg.fairlead_mesh.enabled) {
        out << "  \"fairlead_window_splits\": " << state.fairlead_window_splits << ",\n";
        out << "  \"fairlead_window_merges\": " << state.fairlead_window_merges << ",\n";
    }
    out << "  \"last_retrieval_merge\": \"" << state.last_retrieval_merge << "\",\n";
    out << "  \"last_retrieval_direct_extension\": " << state.last_retrieval_direct_extension << ",\n";
    out << "  \"payout_last_topology_event_time\": "
        << state.payout_last_topology_event_time << ",\n";
    out << "  \"max_speed\": " << max_speed << ",\n";
    out << "  \"steady_like\": " << (max_speed < 1e-3 ? "true" : "false") << ",\n";
    out << "  \"max_strain\": " << maxValue(state.strain) << ",\n";
    out << "  \"max_abs_strain\": " << maxAbsValue(state.strain) << ",\n";
    out << "  \"kinematics_recompute_count\": " << diagnostics.kinematics_recompute_count << ",\n";
    out << "  \"warning_flags\": []\n";
    out << "}\n";
    out.save(path, true);
}

}  // namespace dynamics_solver
