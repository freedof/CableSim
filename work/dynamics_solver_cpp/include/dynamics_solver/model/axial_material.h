#pragma once

#include "dynamics_solver/core/solver_case.h"
#include <algorithm>
#include <cmath>
#include <stdexcept>

namespace dynamics_solver {

inline double compressionRatio(const SolverCase& c) {
    if (c.compression == CompressionMode::Bilinear) return c.compression_ratio;
    return c.compression == CompressionMode::TensionOnly ? 0. : 1.;
}

inline bool hasAxialCurve(const SolverCase& c) {
    return c.line.axial_curve || std::any_of(c.materials.begin(), c.materials.end(),
        [](const auto& item) { return item.second.axial_curve != nullptr; });
}

inline void validateAxialMaterial(const SolverCase& c) {
    if (hasAxialCurve(c)) {
        const bool bending = c.element_model == ElementModelKind::DerAxialBending;
        if (!bending && c.element_model != ElementModelKind::DerAxial &&
            c.element_model != ElementModelKind::CenterlineLumped)
            throw std::invalid_argument("line.EA curve requires a supported straight-edge model");
        if (!std::isfinite(c.line.EI) || c.line.EI < 0. || (!bending && c.line.EI != 0.))
            throw std::invalid_argument("line.EA curve requires EI=0 except for der-axial-bending with finite nonnegative EI");
        if (c.compression != CompressionMode::TensionOnly)
            throw std::invalid_argument("line.EA curve requires tension-only");
        if (c.integrator != IntegratorKind::ImexAxial || !c.imex_axial_nonlinear_enabled)
            throw std::invalid_argument("line.EA curve requires imex-axial with imex_axial_nonlinear_enabled=true");
        if (c.topology != TopologyMode::FixedLength || c.payout_speed != 0. ||
            c.payout_material_transport_enabled || c.tension_control.enabled ||
            c.boundary != BoundaryConditionKind::FixedPoint || c.tow_point_motion != TowPointMotionKind::Fixed ||
            c.tow_connection != TowConnectionKind::Pinned || c.seabed_enabled || c.seabed_friction_enabled)
            throw std::invalid_argument("line.EA curve requires fixed length and a fixed pinned tow point without contact");
    }
    if (c.compression == CompressionMode::Bilinear) {
        if (!(c.compression_ratio >= 0.) || !std::isfinite(c.compression_ratio) ||
            !std::isfinite(c.line.EA * c.compression_ratio))
            throw std::invalid_argument("bilinear element requires finite nonnegative compression_ratio and finite compressive EA");
    } else if (!std::isnan(c.compression_ratio)) {
        throw std::invalid_argument("compression_ratio requires a bilinear element");
    }
}

struct AxialResponse {
    double force;           // Signed axial force [N].
    double tangent;         // d(force)/d(strain) [N], not the edge stiffness [N/m].
    double energy_density;  // Elastic energy per unit reference length [J/m].
};

enum class AxialEnergyForm { Strain, LegacyForce };

inline AxialResponse evaluateAxialMaterial(double ea, double strain, double ratio,
                                          AxialEnergyForm form = AxialEnergyForm::Strain) {
    // At zero strain the original implicit blocks use the tensile tangent.
    const double tangent = strain < 0. ? ea * ratio : ea;
    const double force = strain < 0. && ratio == 0. ? 0. : tangent * strain;
    // Keep the original arithmetic of non-projected rod quadrature for replay.
    const double density = form == AxialEnergyForm::LegacyForce && tangent > 0.
        ? .5 * force * force / tangent
        : .5 * tangent * strain * strain;
    return {force, tangent, density};
}

// Compatibility accessors for callers that need only a single quantity.
inline double axialRigidity(double ea, double strain, double ratio) {
    return evaluateAxialMaterial(ea, strain, ratio).tangent;
}

inline double signedAxialForce(double ea, double strain, double ratio) {
    return evaluateAxialMaterial(ea, strain, ratio).force;
}

inline double axialEnergyDensity(double ea, double strain, double ratio) {
    return evaluateAxialMaterial(ea, strain, ratio).energy_density;
}

inline double tensionDiagnostic(const SolverCase& c, double force) {
    // Legacy linear-compression outputs historically named signed force "tension".
    return c.compression == CompressionMode::Bilinear ? std::max(0., force) : force;
}
}  // namespace dynamics_solver
