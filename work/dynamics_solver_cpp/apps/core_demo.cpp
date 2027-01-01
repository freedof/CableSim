#include <iostream>
#include <memory>

#include "dynamics_solver/dynamics_solver.h"
#include "dynamics_solver/testing/mock_components.h"

using namespace dynamics_solver;

int main() {
    SolverCase cfg;
    cfg.dt = 0.01;
    cfg.t_end = 0.01;
    cfg.max_steps = 1;

    SimulationState state;
    state.resizeNodes(2);
    state.resizeEdges(1);
    state.position[0] = {0.0, 0.0, 0.0};
    state.position[1] = {1.0, 0.0, 0.0};
    state.edge_i[0] = 0;
    state.edge_j[0] = 1;
    state.rest_length[0] = 1.0;

    testing::Trace trace;
    ForceAssembler assembler;
    assembler.addModel(std::make_unique<testing::MockForceModel>(&trace));

    DynamicsSolver solver(
        cfg,
        state,
        std::make_unique<testing::MockTopology>(&trace),
        std::make_unique<testing::MockPropertyField>(&trace),
        std::make_unique<testing::ConstantEnvironment>(),
        std::make_unique<testing::MockBoundary>(&trace),
        std::make_unique<testing::MockInternalModel>(&trace),
        std::make_unique<testing::MockIntegrator>(&trace),
        std::move(assembler));

    solver.run();

    std::cout << "core_demo_steps=" << solver.diagnostics().step_count << "\n";
    std::cout << "core_demo_events=" << trace.size() << "\n";
    return 0;
}
