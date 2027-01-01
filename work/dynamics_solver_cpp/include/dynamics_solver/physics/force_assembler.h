#pragma once

#include <memory>
#include <vector>

#include "dynamics_solver/core/force_buffer.h"
#include "dynamics_solver/physics/force_model.h"

namespace dynamics_solver {

class QuadraticRod;
struct RodWetTerms;

class ForceAssembler {
public:
    static RodWetTerms assembleFixedRod(const QuadraticRod&,const SolverCase&,const EnvironmentField&,double time);
    static RodWetTerms assembleWetRod(const QuadraticRod&,const SolverCase&,const EnvironmentField&,double time,
                                      double inlet_speed_rate,int tip_material_id);
    void addModel(std::unique_ptr<ForceModel> model);

    void addForces(
        const SolverCase& cfg,
        SimulationState& state,
        const EnvironmentField& environment,
        ForceBuffer& forces) const;

private:
    std::vector<std::unique_ptr<ForceModel>> models_;
};

}  // namespace dynamics_solver
