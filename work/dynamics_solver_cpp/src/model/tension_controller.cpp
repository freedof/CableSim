#include "dynamics_solver/model/tension_controller.h"
#include "dynamics_solver/model/payout_retrieval_topology.h"

#include <algorithm>
#include <cmath>
#include <stdexcept>

namespace dynamics_solver {
namespace {
// Reserve this ramp's area plus all subsequent braking ramps. With q=a*h,
// an end speed n*q+r consumes h*q*n*(n+1)/2 + h*(n+1)*r after subtracting
// the current-speed half-step. Invert this piecewise-linear distance directly.
double safeEndSpeed(double v, double distance, const TensionControl& c) {
    const double h = c.period;
    const double q = c.max_acceleration * h;
    const double remaining = std::max(0.0, distance - 0.5 * h * std::max(0.0, v));
    const double n = std::floor((std::sqrt(1.0 + 8.0 * remaining / (h*q)) - 1.0) / 2.0);
    const double residual = remaining - 0.5 * h * q * n * (n + 1.0);
    return std::min(c.max_speed, n*q + residual / (h*(n + 1.0)));
}
}

void validateTensionControl(const SolverCase& cfg,double length) {
    const auto& c=cfg.tension_control;
    if (!c.enabled) return;
    if (!cfg.bidirectional_transport_enabled || !cfg.payout_material_transport_enabled ||
        cfg.payout_speed!=0 || cfg.payout_speed_time_function.kind!=LoadTimeFunctionKind::Constant)
        throw std::invalid_argument("tension_control requires bidirectional material transport and no prescribed speed");
    for (double x:{c.target,c.kp,c.ki,c.period,c.filter_time,c.deadband,c.max_speed,c.max_acceleration,
                   c.min_length,c.max_length,length})
        if (!std::isfinite(x)) throw std::invalid_argument("nonfinite tension_control parameter");
    const double min=payoutResolvedMinFirstEdgeLength(cfg,payoutNominalFirstEdgeLength(cfg));
    if (!(c.target>0 && c.kp>=0 && c.ki>=0 && c.kp+c.ki>0 && c.period>1e-12 &&
          c.filter_time>=0 && c.deadband>=0 && c.max_speed>0 && c.max_acceleration>0 &&
          c.max_acceleration*c.period*c.period>0 &&
          c.min_length>=min && c.max_length>c.min_length && length>=c.min_length-1e-12 &&
          length<=c.max_length+1e-12))
        throw std::invalid_argument("invalid tension_control gains, period, actuator limits or initial wet length");
}

void sampleTensionControl(SolverCase& drive,SolverDiagnostics& d,double now,double measured,double length) {
    if (!std::isfinite(measured) || !std::isfinite(length))
        throw std::runtime_error("nonfinite fairlead tension or wet length");
    const auto& c=drive.tension_control;
    const bool first=d.tension_control_updates==0;
    const double elapsed=first ? 0. : now-d.control_sample_time;
    const double alpha=c.filter_time>0 ? -std::expm1(-elapsed/c.filter_time) : 1.;
    const double filtered=first ? measured : d.control_filtered_tension+alpha*(measured-d.control_filtered_tension);
    const double error=filtered-c.target;
    const double e=std::copysign(std::max(0.,std::abs(error)-c.deadband),error);
    const double v=d.control_speed_command;
    const double lower=std::max(v-c.max_acceleration*c.period,-safeEndSpeed(-v,length-c.min_length,c));
    const double upper=std::min(v+c.max_acceleration*c.period,safeEndSpeed(v,c.max_length-length,c));
    if (lower>upper+1e-9) throw std::runtime_error("infeasible tension_control stopping distance");
    const double delta=c.ki*e*elapsed;
    const double raw=c.kp*e+d.control_integral+delta;
    const double command=std::clamp(raw,std::min(lower,upper),upper);
    // Store the integral contribution in m/s. Freeze only integration into a limit.
    if (!((raw>upper && delta>0) || (raw<lower && delta<0))) d.control_integral+=delta;
    d.control_limited=raw<lower || raw>upper;
    d.control_sample_time=now; d.control_sample_tension=measured; d.control_filtered_tension=filtered;
    d.control_speed_command=command; ++d.tension_control_updates;
    drive.payout_speed=c.max_speed;
    auto& f=drive.payout_speed_time_function;
    f.kind=LoadTimeFunctionKind::Ramp; f.ramp_t0=now; f.ramp_t1=now+c.period;
    f.ramp_start_scale=v/c.max_speed; f.ramp_end_scale=command/c.max_speed;
}
}
