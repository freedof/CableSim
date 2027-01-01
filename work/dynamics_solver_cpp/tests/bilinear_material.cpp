#include "dynamics_solver/model/axial_material.h"
#include "dynamics_solver/model/centerline_lumped_model.h"
#include "dynamics_solver/model/der_axial_model.h"
#include "dynamics_solver/model/der_axial_bending_model.h"
#include "dynamics_solver/model/line_inertia.h"
#include "dynamics_solver/model/quadratic_rod.h"
#include <iostream>
#include <stdexcept>
#include <type_traits>

using namespace dynamics_solver;

static void near(double value,double expected){
    if(!(std::abs(value-expected)<1e-9))throw std::runtime_error("expected "+std::to_string(expected)+", got "+std::to_string(value));
}

template<class Model> static void check(Model& model,double ratio,double strain){
    SolverCase c; c.compression=CompressionMode::Bilinear;c.compression_ratio=ratio;
    SimulationState s;s.resizeNodes(2);s.resizeEdges(1);
    s.edge_i[0]=0;s.edge_j[0]=1;s.rest_length[0]=2.;s.edge_EA[0]=1000.;s.position[1].x=2.*(1.+strain);
    ForceBuffer forces;forces.resize(2);forces.clear();model.addExplicitInternalForces(c,s,forces);
    const double k=strain<0.?1000.*ratio:1000.;
    near(forces.values[0].x,k*strain);near(forces.values[1].x,-k*strain);
    near(s.tension[0],std::max(0.,k*strain));near(axialEnergyDensity(1000.,strain,ratio),.5*k*strain*strain);
    {
        std::vector<AxialImplicitBlock> blocks;model.assembleAxialImplicitBlocks(c,s,blocks);
        near(double(blocks.size()),k>0.?1.:0.);
        if(!blocks.empty()){
            near(blocks[0].stiffness,k/2.);
            near(blocks[0].geometric_stiffness,k*strain/s.position[1].x);
        }
    }
}

static void checkMaterialAndRod(double ratio,double strain){
    const double k=strain<0.?1000.*ratio:1000.;
    for(auto form : {AxialEnergyForm::Strain,AxialEnergyForm::LegacyForce}){
        const auto response=evaluateAxialMaterial(1000.,strain,ratio,form);
        near(response.force,k*strain);
        near(response.tangent,k);
        near(response.energy_density,.5*k*strain*strain);
    }
    for(auto rule : {RodAxialStrain::TwoPointLinear,RodAxialStrain::Pointwise,RodAxialStrain::LinearProjection}){
        QuadraticRod rod({0.,2.},1000.,0.,1.,0.,100,false,RodBendingQuadrature::Gauss5,.5,
                         RodBendingCoordinates::Absolute,1e-7,RodAxialLaw::ElasticRod,ratio,rule);
        rod.initialize({{0.,0.,0.},{1.+strain,0.,0.},{2.*(1.+strain),0.,0.}},std::vector<Vec3>(3));
        const auto forces=rod.internalForces();
        near(forces.front().x,k*strain);
        near(forces[1].x,0.);
        near(forces.back().x,-k*strain);
        near(rod.sample(1.).axial_force,k*strain);
        near(rod.meanSpanTension(0),std::max(0.,k*strain));
        near(rod.integrate(0.,2.).axial,k*strain*strain);
    }
}

int main(){
    try{
        SolverCase cfg;
        SimulationState s;s.resizeNodes(2);s.resizeEdges(1);
        s.edge_i[0]=0;s.edge_j[0]=1;s.rest_length[0]=1;
        s.position[1].x=1.;s.velocity[1].x=1.;
        cfg.line.mass_per_length=1.;cfg.line.added_mass_enabled=false;
        s.mass_matrix.assign(2,Mat3::identity(.5));
        for(auto rule:{MassDiscretization::Lumped,MassDiscretization::Consistent}){
            cfg.mass_discretization=rule;
            const auto p=assembleLineInertia(cfg,s,0.).apply(s.velocity);
            const bool nodal=rule==MassDiscretization::Lumped;
            near(p[0].x,nodal?0.:1./6.);near(p[1].x,nodal?.5:1./3.);
            near(integrateMaterialMoments(cfg,s,0.).kinetic_energy,nodal?.25:1./6.);
        }
        CenterlineLumpedModel lumped;DerAxialModel axial;DerAxialBendingModel bending;
        for(double r:{0.,.1,.5,1.})for(double strain:{-.01,0.,.01}){
            check(lumped,r,strain);check(axial,r,strain);check(bending,r,strain);
            checkMaterialAndRod(r,strain);
        }
    }catch(const std::exception& e){std::cerr<<e.what()<<'\n';return 1;}
}
