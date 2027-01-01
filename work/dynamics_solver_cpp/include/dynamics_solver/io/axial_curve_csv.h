#pragma once

#include "dynamics_solver/model/axial_force_curve.h"
#include <iosfwd>

namespace dynamics_solver {

// Strict two-column numeric input: strain_percent,force_N.
AxialForceCurve readAxialCurveCsv(std::istream& input);

}  // namespace dynamics_solver
