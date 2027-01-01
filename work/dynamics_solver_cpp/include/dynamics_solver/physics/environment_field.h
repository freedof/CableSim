#pragma once

#include <limits>
#include <optional>

#include "dynamics_solver/core/math_types.h"

namespace dynamics_solver {

struct EnvironmentSample {
    Vec3 current_velocity{};
    Vec3 current_acceleration{};
    double seabed_height = -std::numeric_limits<double>::infinity();
    Vec3 seabed_normal{0.0, 0.0, 1.0};
    bool has_seabed = false;
};

class EnvironmentField {
public:
    virtual ~EnvironmentField() = default;

    virtual EnvironmentSample sample(const Vec3& position, double time) const = 0;
    // Present only for a spatially uniform, time-independent water velocity.
    virtual std::optional<Vec3> uniformSteadyCurrent() const { return std::nullopt; }
    virtual std::optional<double> constantFlatBedHeight() const { return std::nullopt; }
};

}  // namespace dynamics_solver
