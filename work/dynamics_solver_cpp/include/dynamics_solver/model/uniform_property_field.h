#pragma once

#include "dynamics_solver/model/property_field.h"

namespace dynamics_solver {

void initializeMaterialSections(const SolverCase& cfg, SimulationState& state);

class LinePropertyField final : public PropertyField {
public:
    bool updateEdgeProperties(const SolverCase& cfg, SimulationState& state) override;
};

using UniformPropertyField = LinePropertyField;

}  // namespace dynamics_solver
