#include "dynamics_solver/physics/prescribed_tow_point_boundary.h"

#include <algorithm>
#include <cmath>
#include <cstddef>
#include <fstream>
#include <sstream>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

namespace dynamics_solver {

namespace {

constexpr double pi() {
    return 3.14159265358979323846264338327950288;
}

std::string trim(const std::string& value) {
    const auto first = value.find_first_not_of(" \t\r\n");
    if (first == std::string::npos) {
        return {};
    }
    const auto last = value.find_last_not_of(" \t\r\n");
    return value.substr(first, last - first + 1);
}

std::vector<std::string> splitCsvLine(const std::string& line) {
    std::vector<std::string> out;
    std::string cell;
    std::stringstream stream(line);
    while (std::getline(stream, cell, ',')) {
        out.push_back(trim(cell));
    }
    if (!out.empty() && out[0].size() >= 3 &&
        static_cast<unsigned char>(out[0][0]) == 0xEF &&
        static_cast<unsigned char>(out[0][1]) == 0xBB &&
        static_cast<unsigned char>(out[0][2]) == 0xBF) {
        out[0] = out[0].substr(3);
    }
    return out;
}

int findColumn(const std::vector<std::string>& header, const std::string& name) {
    for (std::size_t i = 0; i < header.size(); ++i) {
        if (header[i] == name) {
            return static_cast<int>(i);
        }
    }
    return -1;
}

double readRequiredDouble(
    const std::vector<std::string>& row,
    int column,
    const std::string& column_name,
    int line_number) {
    if (column < 0 || static_cast<std::size_t>(column) >= row.size() || row[static_cast<std::size_t>(column)].empty()) {
        throw std::runtime_error(
            "trajectory csv line " + std::to_string(line_number) + " missing required column " + column_name);
    }
    return std::stod(row[static_cast<std::size_t>(column)]);
}

double readOptionalDouble(const std::vector<std::string>& row, int column, double fallback) {
    if (column < 0 || static_cast<std::size_t>(column) >= row.size() || row[static_cast<std::size_t>(column)].empty()) {
        return fallback;
    }
    return std::stod(row[static_cast<std::size_t>(column)]);
}

void constrainFirstNode(SimulationState& state) {
    if (state.nodeCount() == 0) {
        return;
    }
    state.constrained[0] = 1;
    state.inverse_mass[0] = 0.0;
}

class FixedTowPointTrajectory final : public TowPointTrajectory {
public:
    explicit FixedTowPointTrajectory(Vec3 position) : position_(position) {}

    TowPointKinematics evaluate(double) const override {
        TowPointKinematics out;
        out.position = position_;
        return out;
    }

private:
    Vec3 position_{};
};

class ConstantVelocityTowPointTrajectory final : public TowPointTrajectory {
public:
    ConstantVelocityTowPointTrajectory(Vec3 position, Vec3 velocity)
        : position_(position), velocity_(velocity) {}

    TowPointKinematics evaluate(double time) const override {
        TowPointKinematics out;
        out.position = position_ + velocity_ * time;
        out.velocity = velocity_;
        return out;
    }

private:
    Vec3 position_{};
    Vec3 velocity_{};
};

class SinusoidalTowPointTrajectory final : public TowPointTrajectory {
public:
    SinusoidalTowPointTrajectory(Vec3 position, Vec3 amplitude, double frequency_hz, double phase)
        : position_(position), amplitude_(amplitude), frequency_hz_(frequency_hz), phase_(phase) {}

    TowPointKinematics evaluate(double time) const override {
        const double omega = 2.0 * pi() * frequency_hz_;
        const double phase = omega * time + phase_;
        const double s = std::sin(phase);
        const double c = std::cos(phase);

        TowPointKinematics out;
        out.position = position_ + amplitude_ * s;
        out.velocity = amplitude_ * (omega * c);
        out.acceleration = amplitude_ * (-omega * omega * s);
        return out;
    }

private:
    Vec3 position_{};
    Vec3 amplitude_{};
    double frequency_hz_ = 0.0;
    double phase_ = 0.0;
};

struct TrajectorySample {
    double time = 0.0;
    Vec3 position{};
    Vec3 velocity{};
    Vec3 acceleration{};
    bool has_velocity = false;
    bool has_acceleration = false;
};

class TableTowPointTrajectory final : public TowPointTrajectory {
public:
    explicit TableTowPointTrajectory(std::vector<TrajectorySample> samples)
        : samples_(std::move(samples)) {
        if (samples_.empty()) {
            throw std::runtime_error("trajectory table must contain at least one sample");
        }
        std::sort(samples_.begin(), samples_.end(), [](const auto& a, const auto& b) {
            return a.time < b.time;
        });
        for (std::size_t i = 1; i < samples_.size(); ++i) {
            if (samples_[i].time <= samples_[i - 1].time) {
                throw std::runtime_error("trajectory table time values must be strictly increasing");
            }
        }
    }

    TowPointKinematics evaluate(double time) const override {
        if (samples_.size() == 1 || time <= samples_.front().time) {
            const std::size_t neighbor = samples_.size() > 1 ? 1 : 0;
            return endpointKinematics(0, neighbor);
        }
        if (time >= samples_.back().time) {
            return endpointKinematics(samples_.size() - 1, samples_.size() - 2);
        }

        auto upper = std::upper_bound(
            samples_.begin(),
            samples_.end(),
            time,
            [](double value, const TrajectorySample& sample) {
                return value < sample.time;
            });
        const std::size_t j = static_cast<std::size_t>(upper - samples_.begin());
        const std::size_t i = j - 1;
        const TrajectorySample& a = samples_[i];
        const TrajectorySample& b = samples_[j];
        const double span = b.time - a.time;
        const double alpha = (time - a.time) / span;
        const Vec3 slope = (b.position - a.position) * (1.0 / span);

        TowPointKinematics out;
        out.position = a.position * (1.0 - alpha) + b.position * alpha;
        out.velocity = interpolateOptional(a.velocity, a.has_velocity, b.velocity, b.has_velocity, alpha, slope);
        out.acceleration = interpolateOptional(a.acceleration, a.has_acceleration, b.acceleration, b.has_acceleration, alpha, {});
        return out;
    }

private:
    TowPointKinematics endpointKinematics(std::size_t index, std::size_t neighbor) const {
        const TrajectorySample& sample = samples_[index];
        TowPointKinematics out;
        out.position = sample.position;
        out.velocity = sample.has_velocity ? sample.velocity : endpointSlope(index, neighbor);
        out.acceleration = sample.has_acceleration ? sample.acceleration : Vec3{};
        return out;
    }

    Vec3 endpointSlope(std::size_t index, std::size_t neighbor) const {
        if (samples_.size() < 2 || index == neighbor) {
            return {};
        }
        const TrajectorySample& a = samples_[index];
        const TrajectorySample& b = samples_[neighbor];
        return (a.position - b.position) * (1.0 / (a.time - b.time));
    }

    static Vec3 interpolateOptional(
        const Vec3& a,
        bool has_a,
        const Vec3& b,
        bool has_b,
        double alpha,
        const Vec3& fallback) {
        if (has_a && has_b) {
            return a * (1.0 - alpha) + b * alpha;
        }
        if (has_a) {
            return a;
        }
        if (has_b) {
            return b;
        }
        return fallback;
    }

    std::vector<TrajectorySample> samples_;
};

std::vector<TrajectorySample> loadTrajectoryCsv(const std::string& path) {
    std::ifstream input(path);
    if (!input) {
        throw std::runtime_error("failed to open trajectory csv: " + path);
    }

    std::string line;
    int line_number = 0;
    while (std::getline(input, line)) {
        ++line_number;
        if (!trim(line).empty()) {
            break;
        }
    }
    if (trim(line).empty()) {
        throw std::runtime_error("trajectory csv is empty: " + path);
    }

    const std::vector<std::string> header = splitCsvLine(line);
    const int time_col = findColumn(header, "time");
    const int x_col = findColumn(header, "x");
    const int y_col = findColumn(header, "y");
    const int z_col = findColumn(header, "z");
    const int vx_col = findColumn(header, "vx");
    const int vy_col = findColumn(header, "vy");
    const int vz_col = findColumn(header, "vz");
    const int ax_col = findColumn(header, "ax");
    const int ay_col = findColumn(header, "ay");
    const int az_col = findColumn(header, "az");
    if (time_col < 0 || x_col < 0 || y_col < 0 || z_col < 0) {
        throw std::runtime_error("trajectory csv header must include time,x,y,z");
    }

    std::vector<TrajectorySample> samples;
    while (std::getline(input, line)) {
        ++line_number;
        if (trim(line).empty()) {
            continue;
        }
        const std::vector<std::string> row = splitCsvLine(line);
        TrajectorySample sample;
        sample.time = readRequiredDouble(row, time_col, "time", line_number);
        sample.position.x = readRequiredDouble(row, x_col, "x", line_number);
        sample.position.y = readRequiredDouble(row, y_col, "y", line_number);
        sample.position.z = readRequiredDouble(row, z_col, "z", line_number);
        sample.has_velocity = vx_col >= 0 && vy_col >= 0 && vz_col >= 0;
        if (sample.has_velocity) {
            sample.velocity.x = readOptionalDouble(row, vx_col, 0.0);
            sample.velocity.y = readOptionalDouble(row, vy_col, 0.0);
            sample.velocity.z = readOptionalDouble(row, vz_col, 0.0);
        }
        sample.has_acceleration = ax_col >= 0 && ay_col >= 0 && az_col >= 0;
        if (sample.has_acceleration) {
            sample.acceleration.x = readOptionalDouble(row, ax_col, 0.0);
            sample.acceleration.y = readOptionalDouble(row, ay_col, 0.0);
            sample.acceleration.z = readOptionalDouble(row, az_col, 0.0);
        }
        samples.push_back(sample);
    }
    return samples;
}

}  // namespace

std::unique_ptr<TowPointTrajectory> makeTowPointTrajectory(const SolverCase& cfg) {
    switch (cfg.tow_point_motion) {
    case TowPointMotionKind::PlatformPose:
        return makePlatformPoseTrajectory(cfg);
    case TowPointMotionKind::Fixed:
        return std::make_unique<FixedTowPointTrajectory>(cfg.tow_point_position);
    case TowPointMotionKind::ConstantVelocity:
        return std::make_unique<ConstantVelocityTowPointTrajectory>(
            cfg.tow_point_position,
            cfg.tow_point_velocity);
    case TowPointMotionKind::Sinusoidal:
        return std::make_unique<SinusoidalTowPointTrajectory>(
            cfg.tow_point_position,
            cfg.tow_point_motion_amplitude,
            cfg.tow_point_motion_frequency_hz,
            cfg.tow_point_motion_phase);
    case TowPointMotionKind::Table:
        if (cfg.tow_point_motion_csv.empty()) {
            throw std::runtime_error("table tow point motion requires a csv path");
        }
        return std::make_unique<TableTowPointTrajectory>(loadTrajectoryCsv(cfg.tow_point_motion_csv));
    }
    return std::make_unique<FixedTowPointTrajectory>(cfg.tow_point_position);
}

PrescribedTowPointBoundary::PrescribedTowPointBoundary(const SolverCase& cfg)
    : PrescribedTowPointBoundary(makeTowPointTrajectory(cfg)) {}

PrescribedTowPointBoundary::PrescribedTowPointBoundary(std::unique_ptr<TowPointTrajectory> trajectory)
    : trajectory_(std::move(trajectory)) {
    if (!trajectory_) {
        throw std::runtime_error("PrescribedTowPointBoundary requires a trajectory");
    }
}

TowPointKinematics PrescribedTowPointBoundary::evaluate(double time) const {
    return trajectory_->evaluate(time);
}

void PrescribedTowPointBoundary::markConstrainedDofs(SimulationState& state) {
    constrainFirstNode(state);
}

bool PrescribedTowPointBoundary::syncKnownDofs(SimulationState& state, double time) {
    if (state.nodeCount() == 0) {
        return false;
    }

    const TowPointKinematics target = evaluate(time);
    const bool changed = !nearlyEqual(state.position[0], target.position) ||
                         !nearlyEqual(state.velocity[0], target.velocity) ||
                         !nearlyEqual(state.acceleration[0], target.acceleration);
    state.position[0] = target.position;
    state.velocity[0] = target.velocity;
    state.acceleration[0] = target.acceleration;
    return changed;
}

void PrescribedTowPointBoundary::prepareStepKnownDofs(
    SimulationState& state,
    double time,
    double dt) {
    state.constrained_displacement.assign(state.nodeCount(), {});
    state.constrained_step_acceleration.assign(state.nodeCount(), {});
    if (state.nodeCount() == 0) {
        return;
    }

    const TowPointKinematics current = evaluate(time);
    const TowPointKinematics next = evaluate(time + dt);
    state.constrained_displacement[0] = next.position - current.position;
    // Geometric displacement and velocity impulse are different known data.
    // (dx-v*dt)/dt^2 would give only half the acceleration of a quadratic path.
    state.constrained_step_acceleration[0] = dt > 0.0
        ? (next.velocity - current.velocity) * (1.0 / dt) : current.acceleration;
}

void PrescribedTowPointBoundary::collectReaction(const SimulationState&, SolverDiagnostics&) {}

}  // namespace dynamics_solver
