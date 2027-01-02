#pragma once

#include "dynamics_solver/core/math_types.h"

#include <limits>
#include <map>
#include <memory>
#include <optional>
#include <string>
#include <vector>

namespace dynamics_solver {

class AxialForceCurve;

enum class ElementModelKind {
    CenterlineLumped,
    DerAxial,
    DerAxialBending,
    DerFull,
    CosseratRod
};

enum class IntegratorKind {
    SemiImplicitEuler,
    ImexAxial,
    ImexXpbdAxial,
    Mock
};

enum class MassDiscretization { Legacy, Lumped, Consistent };
enum class ContactNormalBasis { PerNode, PerReferenceLength };
enum class ContactGeometry { Centerline, Surface };

enum class BoundaryConditionKind {
    FixedPoint,
    PrescribedMotion,
    Platform6DofTowPoint,
    SlidingPayInOut,
    EndBodyCoupled
};

enum class TowPointMotionKind {
    Fixed,
    ConstantVelocity,
    Sinusoidal,
    Table,
    PlatformPose
};

struct PlatformPoseSample {
    double time = 0.;
    Vec3 position{}; // world coordinates of the platform reference point
    Vec3 rpy_rad{};  // unwrapped roll, pitch, yaw; Rz(yaw) Ry(pitch) Rx(roll)
};

enum class TowConnectionKind {
    Pinned,
    AppliedBendingMoment,
    ClampedTangent,
    FairleadPulley
};

enum class EnvironmentFieldKind {
    StillWater,
    ConstantCurrent,
    DepthProfileCurrent,
    GridCurrent,
    TiledGridCurrent
};

enum class TopologyMode {
    FixedLength,
    ActiveLength,
    PayoutRetrieval,
    DynamicRemesh
};

enum class CompressionMode {
    TensionOnly,
    LinearCompressionAllowed,
    Bilinear
};

enum class ReleaseSplitPolicy { EqualTension, LoadBalanced };
enum class RetrievalMergePolicy { Direct, AdaptiveArc, DirectTwoDegrees };

inline const char* retrievalMergePolicyName(RetrievalMergePolicy policy) {
    if (policy == RetrievalMergePolicy::DirectTwoDegrees) return "direct-2deg";
    return policy == RetrievalMergePolicy::AdaptiveArc ? "adaptive-arc" : "direct";
}

inline const char* releaseSplitPolicyName(ReleaseSplitPolicy policy) {
    return policy == ReleaseSplitPolicy::LoadBalanced ? "load-balanced" : "equal-tension";
}

enum class InitialGeometryKind {
    HorizontalX,
    VerticalDown,
    Polyline
};

enum class LoadTimeFunctionKind {
    Constant,
    Ramp,
    Sinusoidal,
    PiecewiseLinear
};

struct TimeScalePoint { double time, scale; };
struct LoadTimeFunction {
    LoadTimeFunctionKind kind = LoadTimeFunctionKind::Constant;
    double constant_scale = 1.0;
    double ramp_t0 = 0.0;
    double ramp_t1 = 0.0;
    double ramp_start_scale = 0.0;
    double ramp_end_scale = 1.0;
    double sinusoidal_offset = 1.0;
    double sinusoidal_amplitude = 0.0;
    double sinusoidal_frequency_hz = 0.0;
    double sinusoidal_phase = 0.0;
    std::vector<TimeScalePoint> points;
};

struct LineProperty {
    double mass_per_length = 1.0;
    double wet_weight_per_length = 0.0;
    double diameter = 0.01;
    double EA = 1.0;
    double EI = 0.0;
    double Cd_n = 1.2;
    double Cd_t = 0.02;
    bool added_mass_enabled = false;
    double Ca_n = 1.0;
    double Ca_t = 0.0;
    double damping_per_length = 0.0;
    // A table replaces EA as a whole, including when a section inherits this property.
    std::shared_ptr<const AxialForceCurve> axial_curve;
};

struct MaterialSection {
    double end = 0.0;  // Cumulative unstretched length from the tow point.
    std::string material;
};

struct NodalForceSpec {
    // Initial node identity, not the changing solver-array index after remeshing.
    int node = -1;
    Vec3 force{};
    LoadTimeFunction time_function;
};

enum class DistributedForceReference { Fairlead, Material };

struct DistributedForceSpec {
    double s0 = 0.0;
    double s1 = 0.0;
    Vec3 force_per_length{};
    LoadTimeFunction time_function;
    DistributedForceReference reference = DistributedForceReference::Fairlead;
};

struct SpringDamperSpec {
    // Same stable attachment identity as NodalForceSpec::node.
    int node = -1;
    Vec3 anchor{};
    Vec3 anchor_velocity{};
    double stiffness = 0.0;
    double damping = 0.0;
    LoadTimeFunction time_function;
    double rest_length = 0.0;  // m; omitted for legacy zero-length connectors
};

struct TensionControl {
    bool enabled = false;
    double target = 0, kp = 0, ki = 0, period = 0.05;
    double filter_time = 0, deadband = 0, max_speed = 0, max_acceleration = 0;
    double min_length = 0, max_length = 0;
};

struct FairleadMesh {
    bool enabled = false;
    double near_ds = 0.0;
    double radius = 0.0; // distance along the deployed reference cable
};

struct WaterRetrievalTrial {
    bool enabled = false;
    double max_relative_tension_change = 0.;
    double max_kinetic_energy_change_j = 0.; // per component and per event
};

struct StaticInitialization {
    bool enabled = false;
    int max_iterations = 100;
    double force_tolerance_N = 1e-7;
    double position_tolerance_m = 1e-9;
    bool still_water = false;

    const char* mode() const {
        return !enabled ? "given" : (still_water ? "static-still-water" : "static");
    }
};

struct SolverCase {
    double line_length = 1.0;
    double ds = 1.0;
    double dt = 0.01;
    double t_end = 0.01;
    int max_steps = 1;
    bool consistent_mass_enabled = false;
    MassDiscretization mass_discretization = MassDiscretization::Legacy;
    bool imex_axial_nonlinear_enabled = false;

    double rho_water = 1025.0;
    Vec3 tow_point_position{};
    Vec3 tow_point_velocity{};
    Vec3 tow_point_motion_amplitude{};
    double tow_point_motion_frequency_hz = 0.0;
    double tow_point_motion_phase = 0.0;
    std::string tow_point_motion_csv;
    Vec3 fairlead_offset_body{};
    std::vector<PlatformPoseSample> platform_pose_samples;
    double payout_speed = 0.0;
    double payout_initial_first_edge_length = 0.0;
    double payout_min_first_edge_length = 0.0;
    bool payout_event_substepping_enabled = false;
    double payout_event_step_safety_factor = 0.35;
    double payout_event_refinement_wave_periods = 50.0;
    bool payout_event_residual_smoothing_enabled = false;
    double payout_event_residual_smoothing_periods = 2.0;
    bool payout_release_strain_rate_mapping_enabled = false;
    bool payout_material_transport_enabled = false;
    bool bidirectional_transport_enabled = false;
    bool water_collinear_events_enabled = false;
    std::optional<double> event_bending_energy_limit_j;
    bool water_bent_release_enabled = false; // Legacy input; wet equal-tension release preserves corners by construction.
    FairleadMesh fairlead_mesh;
    WaterRetrievalTrial water_retrieval_trial;
    TensionControl tension_control;
    ReleaseSplitPolicy release_split_policy = ReleaseSplitPolicy::EqualTension;
    RetrievalMergePolicy retrieval_merge_policy = RetrievalMergePolicy::Direct;
    LoadTimeFunction payout_speed_time_function;
    Vec3 tow_applied_moment{};
    Vec3 current_velocity{};
    Vec3 initial_tip_offset{};
    bool seabed_enabled = false;
    double seabed_z = -std::numeric_limits<double>::infinity();
    std::string seabed_grid_path;
    ContactGeometry contact_geometry = ContactGeometry::Centerline;
    // Per-node coefficients by default; per-reference-length coefficients are densities.
    ContactNormalBasis contact_normal_basis = ContactNormalBasis::PerNode;
    double contact_stiffness = 0.0;
    double contact_damping = 0.0;
    bool seabed_friction_enabled = false;
    double seabed_friction_coefficient = 0.0;
    double seabed_static_friction_coefficient = 0.0;
    double seabed_dynamic_friction_coefficient = 0.0;
    double seabed_tangential_damping = 0.0;
    double seabed_friction_regularization_velocity = 0.01;
    std::vector<NodalForceSpec> nodal_forces;
    std::vector<DistributedForceSpec> distributed_forces;
    std::vector<SpringDamperSpec> spring_dampers;

    ElementModelKind element_model = ElementModelKind::CenterlineLumped;
    IntegratorKind integrator = IntegratorKind::Mock;
    BoundaryConditionKind boundary = BoundaryConditionKind::FixedPoint;
    TowPointMotionKind tow_point_motion = TowPointMotionKind::Fixed;
    TowConnectionKind tow_connection = TowConnectionKind::Pinned;
    EnvironmentFieldKind environment = EnvironmentFieldKind::StillWater;
    TopologyMode topology = TopologyMode::FixedLength;
    CompressionMode compression = CompressionMode::TensionOnly;
    double compression_ratio = std::numeric_limits<double>::quiet_NaN();
    InitialGeometryKind initial_geometry = InitialGeometryKind::HorizontalX;
    std::vector<Vec3> initial_positions;
    std::vector<double> initial_rest_lengths;
    bool initial_unstrained = true;

    LineProperty line;
    std::map<std::string, LineProperty> materials;
    std::vector<MaterialSection> sections;
    bool axial_diagnostics_enabled = false;
    StaticInitialization initialization;
};

}  // namespace dynamics_solver

