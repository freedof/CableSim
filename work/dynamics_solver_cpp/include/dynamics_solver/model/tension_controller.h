#pragma once

#include "dynamics_solver/core/solver_case.h"
#include "dynamics_solver/core/diagnostics.h"

namespace dynamics_solver {
void validateTensionControl(const SolverCase&, double initial_length);
// Called at control ticks only. Writes the next continuous speed ramp, never a force.
void sampleTensionControl(SolverCase& drive, SolverDiagnostics& d, double time,
                          double fairlead_tension, double deployed_length);
}
