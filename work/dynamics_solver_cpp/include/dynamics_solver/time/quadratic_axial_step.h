#pragma once

#include <vector>
#include "dynamics_solver/model/quadratic_axial_segment.h"

namespace dynamics_solver {

// One fixed-material segment, constant generalized loads over the step.
// A fixed endpoint is stationary. The internal mode is always free.
QuadraticAxialSegment stepQuadraticAxial(const QuadraticAxialSegment& segment, double dt,
                                         Vec3 loads, bool fixed_left, bool fixed_right);

// Neighbouring segments share endpoint DOFs. Loads are generalized forces,
// one per physical endpoint and one per internal mode, in material order.
std::vector<QuadraticAxialSegment> stepQuadraticAxialChain(
    const std::vector<QuadraticAxialSegment>& segments,double dt,const std::vector<double>& node_loads,
    const std::vector<double>& internal_loads,bool fixed_left,bool fixed_right);

}  // namespace dynamics_solver
