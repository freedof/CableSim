#pragma once

#include "dynamics_solver/core/solver_case.h"
#include "dynamics_solver/physics/environment_field.h"
#include "dynamics_solver/physics/seabed_height_field.h"

#include <memory>

namespace dynamics_solver {

class ConstantEnvironmentField final : public EnvironmentField {
public:
    explicit ConstantEnvironmentField(
        Vec3 current_velocity = {},
        bool has_seabed = false,
        double seabed_z = 0.0);
    explicit ConstantEnvironmentField(
        Vec3 current_velocity,
        std::shared_ptr<const SeabedHeightField> seabed);

    EnvironmentSample sample(const Vec3& position, double time) const override;
    std::optional<Vec3> uniformSteadyCurrent() const override { return current_velocity_; }
    std::optional<double> constantFlatBedHeight() const override {
        return seabed_ ? seabed_->constantFlatBedHeight() : std::nullopt;
    }

private:
    Vec3 current_velocity_{};
    std::shared_ptr<const SeabedHeightField> seabed_;
};

}  // namespace dynamics_solver
