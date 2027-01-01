#include "dynamics_solver/physics/constant_environment_field.h"

#include <memory>
#include <utility>

namespace dynamics_solver {

ConstantEnvironmentField::ConstantEnvironmentField(
    Vec3 current_velocity,
    bool has_seabed,
    double seabed_z)
    : current_velocity_(current_velocity),
      seabed_(has_seabed ? std::make_shared<FlatSeabedField>(seabed_z) : nullptr) {}

ConstantEnvironmentField::ConstantEnvironmentField(
    Vec3 current_velocity,
    std::shared_ptr<const SeabedHeightField> seabed)
    : current_velocity_(current_velocity), seabed_(std::move(seabed)) {}

EnvironmentSample ConstantEnvironmentField::sample(const Vec3& position, double) const {
    EnvironmentSample sample;
    sample.current_velocity = current_velocity_;
    if (seabed_) {
        const SeabedSurfaceSample seabed_sample = seabed_->sample(position.x, position.y);
        sample.has_seabed = seabed_sample.valid;
        sample.seabed_height = seabed_sample.height;
        sample.seabed_normal = seabed_sample.normal;
    }
    return sample;
}

}  // namespace dynamics_solver
