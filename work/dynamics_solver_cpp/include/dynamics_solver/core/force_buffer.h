#pragma once

#include <vector>

#include "dynamics_solver/core/math_types.h"

namespace dynamics_solver {

struct ForceBuffer {
    std::vector<Vec3> values;

    void resize(std::size_t count) {
        values.assign(count, {});
    }

    void clear() {
        for (auto& value : values) {
            value = {};
        }
    }

    std::size_t size() const {
        return values.size();
    }
};

}  // namespace dynamics_solver
