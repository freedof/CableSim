#pragma once
#include <algorithm>
#include <cmath>
#include <stdexcept>
#include "dynamics_solver/core/solver_case.h"

namespace dynamics_solver {
inline void validateTimeTable(const std::vector<TimeScalePoint>& p) {
    if (p.size()<2) throw std::invalid_argument("piecewise-linear needs at least two points");
    for (size_t i=0;i<p.size();++i)
        if (!std::isfinite(p[i].time) || !std::isfinite(p[i].scale) ||
            (i && !(p[i-1].time<p[i].time)))
            throw std::invalid_argument("piecewise-linear needs finite scales and strictly increasing finite times");
}
inline auto nextTimePoint(const std::vector<TimeScalePoint>& p,double t) {
    return std::upper_bound(p.begin(),p.end(),t,[](double v,const TimeScalePoint& q){return v<q.time;});
}
inline double tableScale(const std::vector<TimeScalePoint>& p,double t) {
    if (p.empty()) throw std::invalid_argument("empty piecewise-linear table");
    const auto b=nextTimePoint(p,t);
    if (b==p.begin()) return p.front().scale;
    if (b==p.end()) return p.back().scale;
    const auto& a=*(b-1);
    return a.scale+(b->scale-a.scale)*((t-a.time)/(b->time-a.time));
}
inline double tableSlope(const std::vector<TimeScalePoint>& p,double t) {
    const auto b=nextTimePoint(p,t);
    return b==p.begin() || b==p.end() ? 0. : (b->scale-(b-1)->scale)/(b->time-(b-1)->time);
}
inline double tableIntegral(const std::vector<TimeScalePoint>& p,double start,double end) {
    double sum=0.,t=start,y=tableScale(p,t);
    for (auto it=nextTimePoint(p,t);it!=p.end() && it->time<end;++it) {
        sum+=(it->time-t)*.5*(y+it->scale); t=it->time; y=it->scale;
    }
    return sum+(end-t)*.5*(y+tableScale(p,end));
}
}
