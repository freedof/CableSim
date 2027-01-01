#pragma once

#include "dynamics_solver/core/solver_case.h"
#include "dynamics_solver/model/payout_retrieval_topology.h"

#include <algorithm>
#include <cmath>
#include <limits>
#include <stdexcept>
#include <vector>

namespace dynamics_solver::detail {

inline double farSpacing(const SolverCase& c) {
    return c.line_length / std::max(1., std::ceil(c.line_length / c.ds));
}

inline void validateFairleadMesh(const SolverCase& c) {
    if (!c.fairlead_mesh.enabled) return;
    const double h=c.fairlead_mesh.near_ds, R=c.fairlead_mesh.radius, H=farSpacing(c);
    if (!(c.ds>0 && std::isfinite(c.ds) && std::isfinite(c.line_length) &&
          std::isfinite(h) && std::isfinite(R) && h>0 && h<H && R>=2*H &&
          R<=c.line_length && c.payout_min_first_edge_length>=0 &&
          payoutResolvedMinFirstEdgeLength(c,h)<h && c.payout_initial_first_edge_length>=0 &&
          c.payout_initial_first_edge_length<=h && (c.payout_initial_first_edge_length==0 ||
          c.payout_initial_first_edge_length>=payoutResolvedMinFirstEdgeLength(c,h))))
        throw std::invalid_argument("fairlead_mesh requires 0 < near_ds < far spacing, 2 far spacings <= radius <= line_length, min_first_edge_length < near_ds and initial_first_edge_length <= near_ds");
    if (!c.payout_material_transport_enabled || !c.payout_event_substepping_enabled ||
        c.topology!=TopologyMode::PayoutRetrieval || c.release_split_policy!=ReleaseSplitPolicy::EqualTension ||
        c.retrieval_merge_policy==RetrievalMergePolicy::AdaptiveArc)
        throw std::invalid_argument("fairlead_mesh requires material transport, event substeps, equal-tension release and direct retrieval");
}

inline double targetSpacing(const SolverCase& c,double s) {
    const auto& m=c.fairlead_mesh;
    return m.near_ds + (farSpacing(c)-m.near_ds)*
        std::clamp((s-m.near_ds)/(m.radius-m.near_ds),0.,1.);
}

// Equal intervals of integral(ds/h(s)) up to an existing outer coarse node.
// The original coarse material stations beyond that node are untouched.
inline std::vector<double> gradedRestLengths(const SolverCase& c) {
    validateFairleadMesh(c);
    const double h=c.fairlead_mesh.near_ds, R=c.fairlead_mesh.radius, H=farSpacing(c);
    const double coarseCount=std::ceil(c.line_length/c.ds);
    const double patchCount=std::min(coarseCount,std::ceil(R/H));
    const double end=patchCount*H, slope=(H-h)/(R-h);
    const double rampUnits=std::log1p((H-h)/h)/slope;
    const double units=rampUnits+(end-R)/H;
    const double least=std::ceil((end-h)/H-1e-12), most=std::floor((end-h)/h+1e-12);
    if (least>most)
        throw std::invalid_argument("fairlead_mesh: radius too short for this spacing contrast");
    const double bins=std::clamp(std::round(units),least,most);
    if (!(bins+coarseCount-patchCount+2 < std::numeric_limits<int>::max()))
        throw std::invalid_argument("fairlead_mesh exceeds supported node count");
    std::vector<double> rest{h};
    double previous=h;
    for (int i=1;i<=static_cast<int>(bins);++i) {
        const double u=units*i/bins;
        const double s=i==static_cast<int>(bins) ? end : u<=rampUnits ?
            h+h*std::expm1(slope*u)/slope : R+(u-rampUnits)*H;
        rest.push_back(std::clamp(s-previous,h,H));
        previous=s;
    }
    // Rounding to an integer edge count can clip the end bins. Restore the
    // exact patch length without introducing a short sliver or reversing the grade.
    double residual=end;
    for (double l:rest) residual-=l;
    for (size_t i=rest.size()-1;i>0 && residual>0;--i) {
        const double d=std::min(residual,H-rest[i]); rest[i]+=d; residual-=d;
    }
    for (size_t i=1;i<rest.size() && residual<0;++i) {
        const double d=std::min(-residual,rest[i]-h); rest[i]-=d; residual+=d;
    }
    rest.insert(rest.end(),static_cast<size_t>(coarseCount-patchCount),H);
    return rest;
}
} // namespace dynamics_solver::detail
