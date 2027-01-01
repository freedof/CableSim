#include "dynamics_solver/physics/seabed_height_field.h"

#include <algorithm>
#include <cctype>
#include <cmath>
#include <fstream>
#include <stdexcept>
#include <utility>

namespace dynamics_solver {

namespace {

std::vector<double> readNumericTokens(const std::filesystem::path& path) {
    std::ifstream in(path);
    if (!in) {
        throw std::runtime_error("failed to open seabed grid file: " + path.string());
    }

    std::vector<double> values;
    std::string line;
    bool first_line = true;
    while (std::getline(in, line)) {
        if (first_line && line.size() >= 3 && static_cast<unsigned char>(line[0]) == 0xef &&
            static_cast<unsigned char>(line[1]) == 0xbb && static_cast<unsigned char>(line[2]) == 0xbf) {
            line.erase(0, 3);
        }
        first_line = false;
        const auto comment = line.find('#');
        if (comment != std::string::npos) {
            line.resize(comment);
        }
        std::replace(line.begin(), line.end(), ',', ' ');
        std::size_t pos = 0;
        while (pos < line.size()) {
            while (pos < line.size() && std::isspace(static_cast<unsigned char>(line[pos]))) {
                ++pos;
            }
            if (pos >= line.size()) {
                break;
            }
            std::size_t consumed = 0;
            values.push_back(std::stod(line.substr(pos), &consumed));
            if (consumed == 0) {
                throw std::runtime_error("failed to parse seabed grid numeric token");
            }
            pos += consumed;
        }
    }
    return values;
}

int parseGridCount(double value, const char* name) {
    const double rounded = std::round(value);
    if (std::abs(value - rounded) > 1e-9 || rounded < 2.0) {
        throw std::runtime_error(std::string("seabed grid ") + name + " must be an integer >= 2");
    }
    return static_cast<int>(rounded);
}

}  // namespace

FlatSeabedField::FlatSeabedField(double z) : z_(z) {}

SeabedSurfaceSample FlatSeabedField::sample(double, double) const {
    SeabedSurfaceSample sample;
    sample.valid = true;
    sample.height = z_;
    sample.normal = {0.0, 0.0, 1.0};
    return sample;
}

std::string FlatSeabedField::kind() const {
    return "Flat";
}

RegularGridSeabedField::RegularGridSeabedField(
    double x0,
    double y0,
    double dx,
    double dy,
    int nx,
    int ny,
    std::vector<double> z_values)
    : x0_(x0), y0_(y0), dx_(dx), dy_(dy), nx_(nx), ny_(ny), z_values_(std::move(z_values)) {
    if (dx_ <= 0.0 || dy_ <= 0.0) {
        throw std::runtime_error("seabed grid dx and dy must be positive");
    }
    if (nx_ < 2 || ny_ < 2) {
        throw std::runtime_error("seabed grid nx and ny must be >= 2");
    }
    if (z_values_.size() != static_cast<std::size_t>(nx_ * ny_)) {
        throw std::runtime_error("seabed grid z value count does not match nx * ny");
    }
}

double RegularGridSeabedField::valueAt(int ix, int iy) const {
    return z_values_[static_cast<std::size_t>(iy * nx_ + ix)];
}

SeabedSurfaceSample RegularGridSeabedField::sample(double x, double y) const {
    const double xmax = x0_ + dx_ * static_cast<double>(nx_ - 1);
    const double ymax = y0_ + dy_ * static_cast<double>(ny_ - 1);
    if (x < x0_ || x > xmax || y < y0_ || y > ymax) {
        throw std::out_of_range("position is outside the regular seabed grid");
    }

    const double gx = (x - x0_) / dx_;
    const double gy = (y - y0_) / dy_;
    const int ix = std::min(std::max(static_cast<int>(std::floor(gx)), 0), nx_ - 2);
    const int iy = std::min(std::max(static_cast<int>(std::floor(gy)), 0), ny_ - 2);
    const double tx = std::clamp(gx - static_cast<double>(ix), 0.0, 1.0);
    const double ty = std::clamp(gy - static_cast<double>(iy), 0.0, 1.0);

    const double z00 = valueAt(ix, iy);
    const double z10 = valueAt(ix + 1, iy);
    const double z01 = valueAt(ix, iy + 1);
    const double z11 = valueAt(ix + 1, iy + 1);

    const double height =
        (1.0 - tx) * (1.0 - ty) * z00 +
        tx * (1.0 - ty) * z10 +
        (1.0 - tx) * ty * z01 +
        tx * ty * z11;
    const double dzdx = ((1.0 - ty) * (z10 - z00) + ty * (z11 - z01)) / dx_;
    const double dzdy = ((1.0 - tx) * (z01 - z00) + tx * (z11 - z10)) / dy_;

    SeabedSurfaceSample sample;
    sample.valid = true;
    sample.height = height;
    sample.normal = normalized({-dzdx, -dzdy, 1.0});
    return sample;
}

std::string RegularGridSeabedField::kind() const {
    return "RegularGrid";
}

std::shared_ptr<const RegularGridSeabedField> loadRegularGridSeabedField(
    const std::filesystem::path& path) {
    const std::vector<double> tokens = readNumericTokens(path);
    if (tokens.size() < 6) {
        throw std::runtime_error("seabed grid file requires header: x0 y0 dx dy nx ny");
    }
    const double x0 = tokens[0];
    const double y0 = tokens[1];
    const double dx = tokens[2];
    const double dy = tokens[3];
    const int nx = parseGridCount(tokens[4], "nx");
    const int ny = parseGridCount(tokens[5], "ny");

    const std::size_t expected = static_cast<std::size_t>(nx * ny);
    if (tokens.size() != 6 + expected) {
        throw std::runtime_error("seabed grid file z value count must equal nx * ny");
    }
    std::vector<double> z_values(tokens.begin() + 6, tokens.end());
    return std::make_shared<RegularGridSeabedField>(x0, y0, dx, dy, nx, ny, std::move(z_values));
}

}  // namespace dynamics_solver
