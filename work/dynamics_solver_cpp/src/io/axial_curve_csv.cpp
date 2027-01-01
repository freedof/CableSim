#include "dynamics_solver/io/axial_curve_csv.h"

#include <charconv>
#include <cmath>
#include <istream>
#include <stdexcept>
#include <string>
#include <string_view>

namespace dynamics_solver {
namespace {

double number(std::string_view token, std::size_t row, const char* field) {
    while (!token.empty() && (token.front() == ' ' || token.front() == '\t')) token.remove_prefix(1);
    while (!token.empty() && (token.back() == ' ' || token.back() == '\t')) token.remove_suffix(1);
    if (token.size() > 1 && token.front() == '+' && token[1] != '-') token.remove_prefix(1);
    double value = 0.;
    const char* end = token.data() + token.size();
    const auto result = std::from_chars(token.data(), end, value);
    if (result.ec != std::errc{} || result.ptr != end || !std::isfinite(value))
        throw std::invalid_argument("axial CSV row " + std::to_string(row) +
                                    ": expected finite number in " + field);
    return value;
}

}  // namespace

AxialForceCurve readAxialCurveCsv(std::istream& input) {
    std::string line;
    std::getline(input, line);
    if (line.compare(0, 3, "\xEF\xBB\xBF") == 0) line.erase(0, 3);
    if (!line.empty() && line.back() == '\r') line.pop_back();
    if (line != "strain_percent,force_N")
        throw std::invalid_argument("axial CSV row 1: expected strain_percent,force_N");

    std::vector<ForceStrainPoint> points;
    while (std::getline(input, line)) {
        const auto row = points.size() + 2;
        if (points.size() == AxialForceCurve::max_points)
            throw std::invalid_argument("axial CSV row " + std::to_string(row) + ": exceeds 256 points");
        if (!line.empty() && line.back() == '\r') line.pop_back();
        const std::string_view fields(line);
        const auto comma = fields.find(',');
        if (comma == fields.npos || fields.find(',', comma + 1) != fields.npos)
            throw std::invalid_argument("axial CSV row " + std::to_string(row) + ": expected two columns");
        const double percent = number(fields.substr(0, comma), row, "strain_percent");
        const double strain = percent / 100.;
        if (percent != 0. && strain == 0.)
            throw std::invalid_argument("axial CSV row " + std::to_string(row) + ": strain_percent underflow");
        points.push_back({strain, number(fields.substr(comma + 1), row, "force_N")});
    }
    if (input.bad() || !input.eof()) throw std::runtime_error("cannot read axial CSV");
    return AxialForceCurve(points);
}

}  // namespace dynamics_solver
