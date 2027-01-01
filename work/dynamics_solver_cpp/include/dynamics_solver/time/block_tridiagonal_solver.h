#pragma once

#include <vector>

#include "dynamics_solver/core/math_types.h"

namespace dynamics_solver {

Mat3 operator+(const Mat3& a, const Mat3& b);
Mat3 operator-(const Mat3& a, const Mat3& b);
Mat3 operator*(const Mat3& a, const Mat3& b);
Mat3 operator*(const Mat3& a, double scale);
Mat3 operator*(double scale, const Mat3& a);
Vec3 operator*(const Mat3& a, const Vec3& x);

Mat3& operator+=(Mat3& a, const Mat3& b);
Mat3& operator-=(Mat3& a, const Mat3& b);

Mat3 outerProduct(const Vec3& a, const Vec3& b, double scale = 1.0);
Mat3 inverse(const Mat3& a);

std::vector<Vec3> solveBlockTridiagonal(
    const std::vector<Mat3>& lower,
    const std::vector<Mat3>& diagonal,
    const std::vector<Mat3>& upper,
    const std::vector<Vec3>& rhs);

}  // namespace dynamics_solver
