#include <filesystem>
#include <iostream>
#include <memory>

#include "dynamics_solver/dynamics_solver.h"
#include "dynamics_solver/io/result_writer.h"
#include "dynamics_solver/model/centerline_lumped_model.h"
#include "dynamics_solver/model/fixed_length_topology.h"
#include "dynamics_solver/model/uniform_property_field.h"
#include "dynamics_solver/physics/basic_force_models.h"
#include "dynamics_solver/physics/constant_environment_field.h"
#include "dynamics_solver/physics/fixed_tow_point_boundary.h"
#include "dynamics_solver/time/semi_implicit_euler.h"

using namespace dynamics_solver;

int main() {
    SolverCase cfg;
    cfg.line_length = 5.0;
    cfg.ds = 1.0;
    cfg.dt = 0.01;
    cfg.t_end = 100.0;
    cfg.max_steps = 10000;
    cfg.current_velocity = {0.5, 0.0, 0.0};
    cfg.line.mass_per_length = 1.0;
    cfg.line.wet_weight_per_length = 1.0;
    cfg.line.diameter = 0.05;
    cfg.line.EA = 1000.0;
    cfg.line.Cd_n = 1.2;
    cfg.line.Cd_t = 0.05;
    cfg.line.damping_per_length = 0.1;

    SimulationState state = makeFixedLengthInitialState(cfg);

    ForceAssembler assembler;
    assembler.addModel(std::make_unique<WetWeightForce>());
    assembler.addModel(std::make_unique<MorisonDragForce>());
    assembler.addModel(std::make_unique<LinearDampingForce>());

    DynamicsSolver solver(
        cfg,
        state,
        std::make_unique<FixedLengthTopology>(),
        std::make_unique<UniformPropertyField>(),
        std::make_unique<ConstantEnvironmentField>(cfg.current_velocity),
        std::make_unique<FixedTowPointBoundary>(cfg.tow_point_position),
        std::make_unique<CenterlineLumpedModel>(),
        std::make_unique<SemiImplicitEulerIntegrator>(),
        std::move(assembler));

    solver.run();

    const std::filesystem::path out_dir = std::filesystem::current_path() / "second_stage_demo_output";
    std::filesystem::create_directories(out_dir);
    writeCaseJson(out_dir / "case.json", cfg);
    writeLineCsv(out_dir / "line.csv", solver.state());
    writeEdgeCsv(out_dir / "edges.csv", solver.state());
    writeSummaryJson(out_dir / "summary.json", cfg, solver.state(), solver.diagnostics());

    std::cout << "second_stage_demo_steps=" << solver.diagnostics().step_count << "\n";
    std::cout << "second_stage_demo_output=" << out_dir.string() << "\n";
    return 0;
}
