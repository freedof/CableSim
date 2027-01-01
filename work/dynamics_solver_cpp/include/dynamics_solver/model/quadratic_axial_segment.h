#pragma once

#include <utility>
#include "dynamics_solver/core/math_types.h"

namespace dynamics_solver {

// Straight, homogeneous, taut material segment. Vec3 here contains three
// scalar coefficients (left, right, midpoint offset), not Cartesian components.
class QuadraticAxialSegment {
public:
    QuadraticAxialSegment(double length, double ea, double mass_per_length,
                          Vec3 displacement, Vec3 velocity = {});

    double length() const { return length_; }
    Vec3 displacement() const { return u_; }
    Vec3 velocity() const { return v_; }
    double tension(double xi) const;
    double momentum() const;
    double kineticEnergy() const;
    double elasticEnergy() const;
    Mat3 mass() const;
    Mat3 stiffness() const;
    QuadraticAxialSegment withState(Vec3 u, Vec3 v) const {
        return {length_,ea_,density_,u,v};
    }

    // left_length is an unstretched material length, not a spatial distance.
    std::pair<QuadraticAxialSegment, QuadraticAxialSegment> split(double left_length) const;
    // Same datum and shared interface; rejects slack or energy-injecting projections.
    static QuadraticAxialSegment merge(const QuadraticAxialSegment& left,
                                       const QuadraticAxialSegment& right);
private:
    double length_, ea_, density_;
    Vec3 u_, v_;
};

}  // namespace dynamics_solver
