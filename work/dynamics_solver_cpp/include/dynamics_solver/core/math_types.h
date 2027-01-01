#pragma once

#include <cmath>

namespace dynamics_solver {

struct Vec3 {
    double x = 0.0;
    double y = 0.0;
    double z = 0.0;

    Vec3 operator+(const Vec3& rhs) const {
        return {x + rhs.x, y + rhs.y, z + rhs.z};
    }

    Vec3 operator-(const Vec3& rhs) const {
        return {x - rhs.x, y - rhs.y, z - rhs.z};
    }

    Vec3 operator*(double s) const {
        return {x * s, y * s, z * s};
    }

    Vec3& operator+=(const Vec3& rhs) {
        x += rhs.x;
        y += rhs.y;
        z += rhs.z;
        return *this;
    }

    Vec3& operator-=(const Vec3& rhs) {
        x -= rhs.x;
        y -= rhs.y;
        z -= rhs.z;
        return *this;
    }

    double norm2() const {
        return x * x + y * y + z * z;
    }

    double norm() const {
        return std::sqrt(norm2());
    }
};

struct Mat3 {
    double v[3][3] = {};

    static Mat3 identity(double scale = 1.0);
};

inline Vec3 operator*(double s, const Vec3& v) {
    return v * s;
}

inline double dot(const Vec3& a, const Vec3& b) {
    return a.x * b.x + a.y * b.y + a.z * b.z;
}

inline Vec3 cross(const Vec3& a, const Vec3& b) {
    return {
        a.y * b.z - a.z * b.y,
        a.z * b.x - a.x * b.z,
        a.x * b.y - a.y * b.x,
    };
}

inline Vec3 normalized(const Vec3& value, double eps = 1e-12) {
    const double n = value.norm();
    if (n <= eps) {
        return {};
    }
    return value * (1.0 / n);
}

inline bool nearlyEqual(double a, double b, double tol = 1e-12) {
    return std::abs(a - b) <= tol;
}

inline bool nearlyEqual(const Vec3& a, const Vec3& b, double tol = 1e-12) {
    return nearlyEqual(a.x, b.x, tol) && nearlyEqual(a.y, b.y, tol) &&
           nearlyEqual(a.z, b.z, tol);
}

}  // namespace dynamics_solver

