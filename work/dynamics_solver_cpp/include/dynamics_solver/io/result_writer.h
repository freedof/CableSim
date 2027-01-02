#pragma once

#include <filesystem>
#include <iosfwd>

#include "dynamics_solver/core/diagnostics.h"
#include "dynamics_solver/core/simulation_state.h"
#include "dynamics_solver/core/solver_case.h"

namespace dynamics_solver {

void writeMaterialHistoryHeader(std::ostream& out);
void writeMaterialHistoryValues(std::ostream& out, const SolverDiagnostics& diagnostics);

void writeCaseJson(const std::filesystem::path& path, const SolverCase& cfg);
void writeEquilibriumJson(std::ostream& out, const EquilibriumDiagnostics& d, const StaticInitialization& settings);

void writeLineCsv(const std::filesystem::path& path, const SimulationState& state, bool include_node_ids = false);

void writeEdgeCsv(const std::filesystem::path& path, const SimulationState& state, const SolverCase* cfg=nullptr);

void writeSummaryJson(
    const std::filesystem::path& path,
    const SolverCase& cfg,
    const SimulationState& state,
    const SolverDiagnostics& diagnostics,
    const StepResult& result = {},
    bool static_preview = false);

}  // namespace dynamics_solver
