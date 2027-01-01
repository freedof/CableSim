#include "dynamics_solver/time/block_tridiagonal_solver.h"

#include <cmath>
#include <stdexcept>

namespace dynamics_solver {

namespace {

double component(const Vec3& x, int i) {
    if (i == 0) {
        return x.x;
    }
    if (i == 1) {
        return x.y;
    }
    return x.z;
}

Vec3 makeVec(double x, double y, double z) {
    return {x, y, z};
}

}  // namespace

Mat3 Mat3::identity(double scale) {
    Mat3 out;
    out.v[0][0] = scale;
    out.v[1][1] = scale;
    out.v[2][2] = scale;
    return out;
}

Mat3 operator+(const Mat3& a, const Mat3& b) {
    Mat3 out;
    for (int r = 0; r < 3; ++r) {
        for (int c = 0; c < 3; ++c) {
            out.v[r][c] = a.v[r][c] + b.v[r][c];
        }
    }
    return out;
}

Mat3 operator-(const Mat3& a, const Mat3& b) {
    Mat3 out;
    for (int r = 0; r < 3; ++r) {
        for (int c = 0; c < 3; ++c) {
            out.v[r][c] = a.v[r][c] - b.v[r][c];
        }
    }
    return out;
}

Mat3 operator*(const Mat3& a, const Mat3& b) {
    Mat3 out;
    for (int r = 0; r < 3; ++r) {
        for (int c = 0; c < 3; ++c) {
            for (int k = 0; k < 3; ++k) {
                out.v[r][c] += a.v[r][k] * b.v[k][c];
            }
        }
    }
    return out;
}

Mat3 operator*(const Mat3& a, double scale) {
    Mat3 out;
    for (int r = 0; r < 3; ++r) {
        for (int c = 0; c < 3; ++c) {
            out.v[r][c] = a.v[r][c] * scale;
        }
    }
    return out;
}

Mat3 operator*(double scale, const Mat3& a) {
    return a * scale;
}

Vec3 operator*(const Mat3& a, const Vec3& x) {
    return makeVec(
        a.v[0][0] * x.x + a.v[0][1] * x.y + a.v[0][2] * x.z,
        a.v[1][0] * x.x + a.v[1][1] * x.y + a.v[1][2] * x.z,
        a.v[2][0] * x.x + a.v[2][1] * x.y + a.v[2][2] * x.z);
}

Mat3& operator+=(Mat3& a, const Mat3& b) {
    a = a + b;
    return a;
}

Mat3& operator-=(Mat3& a, const Mat3& b) {
    a = a - b;
    return a;
}

Mat3 outerProduct(const Vec3& a, const Vec3& b, double scale) {
    Mat3 out;
    for (int r = 0; r < 3; ++r) {
        for (int c = 0; c < 3; ++c) {
            out.v[r][c] = scale * component(a, r) * component(b, c);
        }
    }
    return out;
}

Mat3 inverse(const Mat3& a) {
    const double det =
        a.v[0][0] * (a.v[1][1] * a.v[2][2] - a.v[1][2] * a.v[2][1]) -
        a.v[0][1] * (a.v[1][0] * a.v[2][2] - a.v[1][2] * a.v[2][0]) +
        a.v[0][2] * (a.v[1][0] * a.v[2][1] - a.v[1][1] * a.v[2][0]);

    if (std::abs(det) < 1e-14) {
        throw std::runtime_error("singular 3x3 block in block tridiagonal solver");
    }

    const double inv_det = 1.0 / det;
    Mat3 out;
    out.v[0][0] = (a.v[1][1] * a.v[2][2] - a.v[1][2] * a.v[2][1]) * inv_det;
    out.v[0][1] = (a.v[0][2] * a.v[2][1] - a.v[0][1] * a.v[2][2]) * inv_det;
    out.v[0][2] = (a.v[0][1] * a.v[1][2] - a.v[0][2] * a.v[1][1]) * inv_det;
    out.v[1][0] = (a.v[1][2] * a.v[2][0] - a.v[1][0] * a.v[2][2]) * inv_det;
    out.v[1][1] = (a.v[0][0] * a.v[2][2] - a.v[0][2] * a.v[2][0]) * inv_det;
    out.v[1][2] = (a.v[0][2] * a.v[1][0] - a.v[0][0] * a.v[1][2]) * inv_det;
    out.v[2][0] = (a.v[1][0] * a.v[2][1] - a.v[1][1] * a.v[2][0]) * inv_det;
    out.v[2][1] = (a.v[0][1] * a.v[2][0] - a.v[0][0] * a.v[2][1]) * inv_det;
    out.v[2][2] = (a.v[0][0] * a.v[1][1] - a.v[0][1] * a.v[1][0]) * inv_det;
    return out;
}

std::vector<Vec3> solveBlockTridiagonal(
    const std::vector<Mat3>& lower,
    const std::vector<Mat3>& diagonal,
    const std::vector<Mat3>& upper,
    const std::vector<Vec3>& rhs) {
    const std::size_t n = diagonal.size();
    if (lower.size() != n || upper.size() != n || rhs.size() != n) {
        throw std::runtime_error("block tridiagonal arrays must have the same size");
    }
    if (n == 0) {
        return {};
    }

    std::vector<Mat3> c_prime(n);
    std::vector<Vec3> d_prime(n);

    Mat3 inv_diag = inverse(diagonal[0]);
    c_prime[0] = inv_diag * upper[0];
    d_prime[0] = inv_diag * rhs[0];

    for (std::size_t i = 1; i < n; ++i) {
        const Mat3 pivot = diagonal[i] - lower[i] * c_prime[i - 1];
        const Vec3 adjusted_rhs = rhs[i] - lower[i] * d_prime[i - 1];
        const Mat3 inv_pivot = inverse(pivot);
        c_prime[i] = inv_pivot * upper[i];
        d_prime[i] = inv_pivot * adjusted_rhs;
    }

    std::vector<Vec3> x(n);
    x[n - 1] = d_prime[n - 1];
    for (std::size_t offset = 1; offset < n; ++offset) {
        const std::size_t i = n - 1 - offset;
        x[i] = d_prime[i] - c_prime[i] * x[i + 1];
    }
    return x;
}

}  // namespace dynamics_solver
