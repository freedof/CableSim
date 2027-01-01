#pragma once
#include "../../apps/run_case_driver.h"
#include "dynamics_solver/dynamics_solver.h"
#include "dynamics_solver/model/der_axial_bending_model.h"
#include "dynamics_solver/model/der_axial_model.h"
#include "dynamics_solver/model/fixed_length_topology.h"
#include "dynamics_solver/model/payout_retrieval_topology.h"
#include "dynamics_solver/model/uniform_property_field.h"
#include "dynamics_solver/physics/basic_force_models.h"
#include "dynamics_solver/physics/constant_environment_field.h"
#include "dynamics_solver/physics/fixed_tow_point_boundary.h"
#include "dynamics_solver/physics/prescribed_tow_point_boundary.h"
#include "dynamics_solver/physics/seabed_contact_model.h"
#include "dynamics_solver/physics/tow_connection_model.h"
#include "dynamics_solver/time/imex_axial.h"
#include <algorithm>
#include <cmath>
#include <filesystem>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <stdexcept>
namespace round2 {
using namespace dynamics_solver;
namespace fs=std::filesystem;
inline void require(bool x,const char* msg){if(!x) throw std::runtime_error(msg);}
inline auto csv(const fs::path& out,const char* header){
    std::ofstream f(out); f.exceptions(std::ios::failbit|std::ios::badbit);
    f<<std::setprecision(14)<<header<<'\n'; return f;
}
inline SolverCase load(const fs::path& p){
    std::string app="probe",opt="--case-config",path=p.string();
    char* av[]={app.data(),opt.data(),path.data()};return readRunCaseConfig(3,av);
}
inline DynamicsSolver make(const SolverCase& c,SimulationState s,std::shared_ptr<const SeabedHeightField> bed={},
                           std::unique_ptr<ForceModel> extra={},std::unique_ptr<LineTopology> top={}){
    ForceAssembler f;f.addModel(std::make_unique<WetWeightForce>());f.addModel(std::make_unique<MorisonDragForce>());
    f.addModel(std::make_unique<LinearDampingForce>());f.addModel(std::make_unique<NodalExternalForce>());
    f.addModel(std::make_unique<ArcLengthDistributedForce>());f.addModel(std::make_unique<SpringDamperForce>());
    f.addModel(std::make_unique<SeabedContactForce>());
    if(extra)f.addModel(std::move(extra));
    if(!top){
        if(c.topology==TopologyMode::PayoutRetrieval)top=std::make_unique<PayoutRetrievalTopology>();
        else top=std::make_unique<FixedLengthTopology>();
    }
    std::unique_ptr<InternalModel> model=std::make_unique<DerAxialModel>();
    if(c.element_model==ElementModelKind::DerAxialBending)model=std::make_unique<DerAxialBendingModel>();
    std::unique_ptr<BoundaryCondition> bc=std::make_unique<FixedTowPointBoundary>(c.tow_point_position);
    if(c.boundary==BoundaryConditionKind::PrescribedMotion)bc=std::make_unique<PrescribedTowPointBoundary>(c);
    if(!bed && c.seabed_enabled)bed=std::make_shared<FlatSeabedField>(c.seabed_z);
    require(c.integrator==IntegratorKind::ImexAxial,"probe requires IMEX");
    return DynamicsSolver(c,std::move(s),std::move(top),std::make_unique<UniformPropertyField>(),
        std::make_unique<ConstantEnvironmentField>(c.current_velocity,bed),std::move(bc),std::move(model),
        std::make_unique<ImexAxialIntegrator>(),std::move(f));
}
inline void step(DynamicsSolver& d){auto t=d.state().time;auto r=d.step();if(r.status!=SolverStatus::Ok)throw std::runtime_error(r.message);require(d.state().time>t,"no progress");}
inline double maxT(const SimulationState& s){return *std::max_element(s.tension.begin(),s.tension.end());}
void fixed(const std::string&,const fs::path&,const fs::path&);
void transport(const std::string&,const fs::path&,const fs::path&);
}
