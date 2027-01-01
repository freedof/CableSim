#include "dynamics_solver/model/axial_force_curve.h"

#include <algorithm>
#include <cmath>
#include <iomanip>
#include <limits>
#include <sstream>
#include <stdexcept>
#include <string>

namespace dynamics_solver {

AxialForceCurve::AxialForceCurve(const std::vector<ForceStrainPoint>& points) {
    if (points.size() < 2 || points.size() > max_points)
        throw std::invalid_argument("axial curve requires 2 to 256 points");

    knots_.reserve(points.size());
    for (std::size_t i = 0; i < points.size(); ++i) {
        const auto& p = points[i];
        const auto invalid = [i](const char* why) {
            return std::invalid_argument("axial curve point " + std::to_string(i + 1) + ": " + why);
        };
        if (!std::isfinite(p.strain) || !std::isfinite(p.force))
            throw invalid("strain and force_N must be finite");
        if (i == 0) {
            if (p.strain != 0. || p.force != 0.) throw invalid("expected origin (0, 0)");
            knots_.push_back({0., 0., 0., 0.});
            continue;
        }

        auto& left = knots_.back();
        if (p.strain <= left.strain) throw invalid("strain must strictly increase");
        if (p.force <= left.force) throw invalid("force_N must strictly increase");
        const double width = p.strain - left.strain;
        const double slope = (p.force - left.force) / width;
        const double energy = left.energy + width * (.5 * left.force + .5 * p.force);
        if (!std::isfinite(slope) || slope <= 0.) throw invalid("invalid tangent");
        if (!std::isfinite(energy) || energy <= left.energy) throw invalid("invalid cumulative energy");

        left.tangent = slope;
        max_tangent_ = std::max(max_tangent_, slope);
        knots_.push_back({p.strain, p.force, slope, energy});
    }
}

AxialCurveSample AxialForceCurve::sample(double strain) const {
    if (!std::isfinite(strain)) throw std::invalid_argument("axial curve strain must be finite");
    if (strain < 0.) return {{0., 0., 0.}, std::nullopt};
    if (strain > maxStrain()) {
        std::ostringstream message;
        message << std::setprecision(std::numeric_limits<double>::max_digits10)
                << "axial curve strain " << strain << " exceeds maximum " << maxStrain();
        throw std::out_of_range(message.str());
    }

    // upper_bound selects the right interval at a knot, irrespective of loading direction.
    const auto next = std::upper_bound(knots_.begin(), knots_.end(), strain,
        [](double value, const Knot& k) { return value < k.strain; });
    const auto& left = *(next - 1);
    if (next == knots_.end())
        return {{left.force, left.tangent, left.energy}, knots_.size() - 2};

    const double dx = strain - left.strain;
    const double force = left.force + dx * left.tangent;
    const double energy = left.energy + dx * (.5 * left.force + .5 * force);
    return {{force, left.tangent, energy}, static_cast<std::size_t>(next - knots_.begin() - 1)};
}

}  // namespace dynamics_solver
