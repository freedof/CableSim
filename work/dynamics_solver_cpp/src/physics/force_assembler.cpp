#include "dynamics_solver/physics/force_assembler.h"

#include "dynamics_solver/physics/tow_connection_model.h"
#include "dynamics_solver/model/quadratic_rod.h"
#include "dynamics_solver/model/mass_properties.h"
#include "dynamics_solver/time/block_tridiagonal_solver.h"
#include "dynamics_solver/physics/basic_force_models.h"

namespace dynamics_solver {

RodWetTerms ForceAssembler::assembleFixedRod(const QuadraticRod& rod,const SolverCase& c,
                                            const EnvironmentField& env,double time) {
    if(rod.inletSpeed()!=0.)throw std::invalid_argument("fixed rod cannot have inlet speed");
    return assembleWetRod(rod,c,env,time,0.,static_cast<int>(rod.cuts().size()-1));
}
RodWetTerms ForceAssembler::assembleWetRod(const QuadraticRod& rod,const SolverCase& c,
                                          const EnvironmentField& env,double time,double rate,int tip_material_id) {
    RodWetTerms out;
    const auto n=rod.controlPositions().size();
    out.forces.resize(n);out.added_mass.resize(n);
    const auto& l=c.line;
    const double displaced=c.rho_water*.25*std::acos(-1.)*l.diameter*l.diameter;
    for(const auto& q:rod.wetLoadPoints(rate)) {
        const auto current=env.sample(q.position,time).current_velocity;
        const Vec3 weight{0.,0.,-l.wet_weight_per_length*q.weight};
        const Vec3 drag=morisonDrag(current-q.velocity,q.tangent,c.rho_water,l.diameter,l.Cd_n,l.Cd_t,q.weight);
        const Vec3 damping=q.velocity*(-l.damping_per_length*q.weight);
        out.weight+=weight;out.drag+=drag;out.damping+=damping;
        const Mat3 water=l.added_mass_enabled?directionalAddedMass(q.tangent,displaced*l.Ca_n,displaced*l.Ca_t):Mat3{};
        const Vec3 relative=q.velocity-current;
        out.water_kinetic+=.5*q.weight*dot(relative,water*relative);
        const Vec3 transport=(water*q.transport_acceleration)*q.weight;
        for(int r=0;r<3;++r) {
            out.forces[q.span+r]+=(weight+drag+damping-transport)*q.basis[r];
            for(int k=0;k<=r;++k)
                out.added_mass[q.span+r][r-k]+=water*(q.weight*q.basis[r]*q.basis[k]);
        }
    }
    for(const auto& load:c.nodal_forces) {
        if(load.node!=tip_material_id)
            throw std::invalid_argument("wet rod supports applied nodal force at the physical tip only");
        out.tip+=load.force*evaluateLoadTimeScale(load.time_function,time);
    }
    out.forces.back()+=out.tip;
    return out;
}

void ForceAssembler::addModel(std::unique_ptr<ForceModel> model) {
    if (model) {
        models_.push_back(std::move(model));
    }
}

void ForceAssembler::addForces(
    const SolverCase& cfg,
    SimulationState& state,
    const EnvironmentField& environment,
    ForceBuffer& forces) const {
    for (const auto& model : models_) {
        model->addForces(cfg, state, environment, forces);
    }
    addTowConnectionForces(cfg, state, forces);
}

}  // namespace dynamics_solver
