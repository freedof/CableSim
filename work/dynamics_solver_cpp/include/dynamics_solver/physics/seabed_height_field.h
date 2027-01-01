#pragma once

#include "dynamics_solver/core/math_types.h"

#include <filesystem>
#include <memory>
#include <optional>
#include <string>
#include <vector>

namespace dynamics_solver {

struct SeabedSurfaceSample {
    bool valid = false;
    double height = 0.0;
    Vec3 normal{0.0, 0.0, 1.0};
};

class SeabedHeightField {
public:
    virtual ~SeabedHeightField() = default;

    virtual SeabedSurfaceSample sample(double x, double y) const = 0;
    virtual std::string kind() const = 0;
    virtual std::optional<double> constantFlatBedHeight() const { return std::nullopt; }
};

class FlatSeabedField final : public SeabedHeightField {
public:
    explicit FlatSeabedField(double z);
    std::optional<double> constantFlatBedHeight() const override { return z_; }

    SeabedSurfaceSample sample(double x, double y) const override;
    std::string kind() const override;

private:
    double z_ = 0.0;
};

class RegularGridSeabedField final : public SeabedHeightField {
public:
    RegularGridSeabedField(
        double x0,
        double y0,
        double dx,
        double dy,
        int nx,
        int ny,
        std::vector<double> z_values);

    SeabedSurfaceSample sample(double x, double y) const override;
    std::string kind() const override;

    double x0() const { return x0_; }
    double y0() const { return y0_; }
    double dx() const { return dx_; }
    double dy() const { return dy_; }
    int nx() const { return nx_; }
    int ny() const { return ny_; }
    const std::vector<double>& zValues() const { return z_values_; }

private:
    double valueAt(int ix, int iy) const;

    double x0_ = 0.0;
    double y0_ = 0.0;
    double dx_ = 1.0;
    double dy_ = 1.0;
    int nx_ = 0;
    int ny_ = 0;
    std::vector<double> z_values_;
};

std::shared_ptr<const RegularGridSeabedField> loadRegularGridSeabedField(
    const std::filesystem::path& path);

}  // namespace dynamics_solver
