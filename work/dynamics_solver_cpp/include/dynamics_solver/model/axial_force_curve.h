#pragma once

#include "dynamics_solver/model/axial_material.h"
#include <cstddef>
#include <optional>
#include <vector>

namespace dynamics_solver {

struct ForceStrainPoint {
    double strain;  // Engineering strain, not percent.
    double force;   // N
};

struct AxialCurveSample {
    AxialResponse response;
    std::optional<std::size_t> segment;  // Zero-based; absent for slack material.
};

// Single-valued tensile elasticity. No extrapolation or mutable segment cursor.
class AxialForceCurve {
public:
    static constexpr std::size_t max_points = 256;
    explicit AxialForceCurve(const std::vector<ForceStrainPoint>& points);

    double maxStrain() const { return knots_.back().strain; }
    double maxTangent() const { return max_tangent_; }
    std::size_t size() const { return knots_.size(); }
    ForceStrainPoint point(std::size_t i) const {
        const auto& k = knots_.at(i);
        return {k.strain, k.force};
    }
    AxialCurveSample sample(double strain) const;

private:
    struct Knot {
        double strain;
        double force;
        double tangent;  // Right derivative except at the last knot.
        double energy;   // Integral from zero up to this knot [J/m].
    };
    std::vector<Knot> knots_;
    double max_tangent_ = 0.;
};

inline AxialResponse evaluateAxialMaterial(const AxialForceCurve& curve, double strain) {
    return curve.sample(strain).response;
}

}  // namespace dynamics_solver
