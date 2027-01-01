#include "dynamics_solver/model/uniform_property_field.h"
#include "dynamics_solver/model/line_properties.h"
#include "dynamics_solver/model/axial_material.h"

#include <algorithm>
#include <cmath>
#include <stdexcept>

namespace dynamics_solver {

namespace {
void setEdge(SimulationState& s, std::size_t e, const LineProperty& p) {
    s.edge_EA[e] = p.EA;
    s.edge_EI[e] = p.EI;
    s.edge_diameter[e] = p.diameter;
    s.edge_Cd_n[e] = p.Cd_n;
    s.edge_Cd_t[e] = p.Cd_t;
    s.edge_Ca_n[e] = p.added_mass_enabled ? p.Ca_n : 0.0;
    s.edge_Ca_t[e] = p.added_mass_enabled ? p.Ca_t : 0.0;
    s.edge_damping_per_length[e] = p.damping_per_length;
    s.edge_wet_weight_per_length[e] = p.wet_weight_per_length;
}
}  // namespace

void initializeMaterialSections(const SolverCase& cfg, SimulationState& s) {
    if (cfg.sections.empty() || cfg.materials.empty() || cfg.sections.size() > s.edgeCount() ||
        cfg.topology != TopologyMode::FixedLength || cfg.boundary != BoundaryConditionKind::FixedPoint ||
        cfg.tow_point_motion != TowPointMotionKind::Fixed || cfg.fairlead_mesh.enabled)
        throw std::invalid_argument("material sections require a fixed length, fixed tow and at least one edge per section");
    for (const auto& entry : cfg.materials) {
        const auto& p = entry.second;
        if (entry.first.empty() || !((p.axial_curve || p.EA > 0) && p.mass_per_length > 0 && p.diameter > 0 && p.EI >= 0 &&
            p.Cd_n >= 0 && p.Cd_t >= 0 && p.Ca_n >= 0 && p.Ca_t >= 0 && p.damping_per_length >= 0) ||
            !std::isfinite(p.EA + p.mass_per_length + p.diameter + p.EI + p.Cd_n + p.Cd_t +
                           p.Ca_n + p.Ca_t + p.damping_per_length + std::abs(p.wet_weight_per_length)) ||
            (p.EI > 0 && cfg.element_model != ElementModelKind::DerAxialBending) ||
            p.added_mass_enabled != cfg.line.added_mass_enabled ||
            (cfg.compression == CompressionMode::Bilinear && !std::isfinite(p.EA * cfg.compression_ratio)))
            throw std::invalid_argument("invalid material properties or incompatible element: " + entry.first);
    }
    // Never assign a crossing edge by its midpoint. Each interface must be a node.
    const double tol = std::max(1e-12, cfg.line_length * 1e-10);
    s.edge_mass_per_length.resize(s.edgeCount());
    std::shared_ptr<SectionAxialLaws> laws;
    if (hasAxialCurve(cfg)) {
        laws = std::make_shared<SectionAxialLaws>();
        laws->edge_section.resize(s.edgeCount());
        laws->curves.reserve(cfg.sections.size());
    }
    std::size_t first = 0;
    for (const auto& section : cfg.sections) {
        const auto it = cfg.materials.find(section.material);
        if (it == cfg.materials.end()) throw std::invalid_argument("unknown section material: " + section.material);
        if (!std::isfinite(section.end) || first >= s.edgeCount() || section.end <= s.s[first])
            throw std::invalid_argument("material section ends must increase");
        std::size_t last = first + 1;
        while (last < s.edgeCount() && s.s[last] < section.end &&
               section.end - s.s[last] > std::abs(s.s[last+1] - section.end)) ++last;
        if (std::abs(s.s[last] - section.end) > tol)
            throw std::invalid_argument("material section end must coincide with a mesh node");
        if (laws) {
            std::fill(laws->edge_section.begin()+first, laws->edge_section.begin()+last, laws->curves.size());
            laws->curves.push_back(it->second.axial_curve);
        }
        for (; first < last; ++first) {
            const auto& p = it->second;
            setEdge(s,first,p);
            s.edge_mass_per_length[first] = p.mass_per_length;
        }
    }
    if (first != s.edgeCount()) throw std::invalid_argument("material sections must cover the full line");
    s.section_axial_laws = std::move(laws);
    for (std::size_t i=0; i<s.nodeCount(); ++i) {
        const double m = nodalIntegral(s, s.edge_mass_per_length, i);
        if (!(m > 0) || !std::isfinite(m)) throw std::invalid_argument("invalid section mass");
        s.mass_inertia[i] = s.mass_gravity[i] = m;
        s.inverse_mass[i] = 1.0 / m;
        s.mass_matrix[i] = Mat3::identity(m);
        s.inverse_mass_matrix[i] = Mat3::identity(1.0 / m);
    }
}

bool LinePropertyField::updateEdgeProperties(const SolverCase& cfg, SimulationState& state) {
    // Fixed material stations and their frozen properties never move between edges.
    if (!cfg.sections.empty()) {
        if (state.edge_mass_per_length.size() != state.edgeCount())
            throw std::logic_error("material sections were not initialized");
        return false;
    }
    bool changed = false;
    for (std::size_t e = 0; e < state.edgeCount(); ++e) {
        const double old_EA = state.edge_EA[e];
        const double old_EI = state.edge_EI[e];
        const double old_diameter = state.edge_diameter[e];
        setEdge(state,e,cfg.line);
        changed = changed || old_EA != state.edge_EA[e] || old_EI != state.edge_EI[e] ||
                  old_diameter != state.edge_diameter[e];
    }
    return changed;
}

}  // namespace dynamics_solver
