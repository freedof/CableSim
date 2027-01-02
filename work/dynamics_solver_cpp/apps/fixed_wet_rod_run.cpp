#include "fixed_wet_rod_run.h"
#include "run_progress.h"
#include "dynamics_solver/core/static_equilibrium.h"
#include "dynamics_solver/io/result_writer.h"
#include "dynamics_solver/model/fixed_length_topology.h"
#include "dynamics_solver/model/quadratic_rod.h"
#include "dynamics_solver/physics/constant_environment_field.h"
#include "dynamics_solver/physics/force_assembler.h"
#include <algorithm>
#include <fstream>
#include <iomanip>
#include <sstream>
#include <stdexcept>

using namespace dynamics_solver;

void runFixedWetRod(const SolverCase& c,bool bilinear,RodAxialStrain strain_rule,int stride,
                    const std::filesystem::path& input,const std::filesystem::path& out,bool preview){
    const auto& l=c.line;
    if(!(c.dt>0. && c.t_end>0. && c.ds>0. && c.line_length>0. && c.line_length/c.ds<1e6 &&
         c.max_steps>0 && stride>0 && c.current_velocity.norm2()==0. && c.rho_water>0. &&
         l.diameter>0. && l.Ca_n>=0. && l.Ca_t>=0. && l.Cd_n>=0. && l.Cd_t>=0. && l.damping_per_length>=0.))
        throw std::invalid_argument("invalid fixed wet rod grid, mass, drag or time settings (still water only)");
    const auto line=makeFixedLengthInitialState(c);
    for(const auto& f:c.nodal_forces)if(f.node!=static_cast<int>(line.edgeCount()))
        throw std::invalid_argument("fixed wet rod requires nodal loads at the tip material knot");
    QuadraticRod rod(line.s,l.EA,l.EI,l.mass_per_length,0.,QuadraticRod::default_max_iterations,false,
        RodBendingQuadrature::LocalGauss5,.5,RodBendingCoordinates::NeighborDifferences,QuadraticRod::default_raw_tolerance,
        bilinear?RodAxialLaw::ElasticRod:RodAxialLaw::TensionOnly,c.compression_ratio,strain_rule,l.axial_curve);
    const Vec3 dir=normalized(line.position.back()-line.position.front());
    auto sites=rod.sites();std::vector<Vec3> pos,vel(sites.size());
    for(double s:sites)pos.push_back(line.position.front()+dir*s);
    rod.initialize(pos,vel);
    ConstantEnvironmentField env(c.current_velocity);
    EquilibriumDiagnostics equilibrium;
    if (c.initialization.enabled) {
        const ConstantEnvironmentField initial_env(c.initialization.still_water ? Vec3{} : c.current_velocity);
        auto trial = rod;
        auto controls = rod.controlPositions();
        auto evaluate = [&](const std::vector<Vec3>& x) {
            trial.restoreControls(x, vel);
            StaticForces f;
            f.external = ForceAssembler::assembleFixedRod(trial, c, initial_env, 0.).forces;
            f.total = trial.internalForces();
            for (std::size_t i = 0; i < x.size(); ++i) f.total[i] += f.external[i];
            return f;
        };
        equilibrium = solveStaticEquilibrium(c.initialization, controls, sites, evaluate, true);
        rod.restoreControls(controls, vel);
    }
    std::filesystem::create_directories(out);
    auto stream=[&](const char* name){std::ofstream f;f.exceptions(std::ios::failbit|std::ios::badbit);
        f.open(out/name);f<<std::setprecision(16);return f;};
    if(!std::filesystem::exists(out/"case.json") || !std::filesystem::equivalent(input,out/"case.json"))
        std::filesystem::copy_file(input,out/"case.json",std::filesystem::copy_options::overwrite_existing);
    auto hist=stream("rod_history.csv"),shape=stream("shape.csv");
    hist<<"time_s,spans,tip_x,tip_y,tip_z,fairlead_tension_N,first_span_mean_tension_N,tip_load_x_N,tip_load_y_N,tip_load_z_N,wet_weight_z_N,drag_x_N,drag_y_N,drag_z_N";
    if(l.axial_curve)hist<<",axial_energy_J";
    hist<<'\n';
    shape<<"time_s,material,x,y,z,tension_N,moment_Nm,axial_force_N\n";
    double time=0.;int step=0,last=-1;
    auto frame=[&]{
        const auto load=ForceAssembler::assembleFixedRod(rod,c,env,time);
        const auto& k=rod.cuts();const auto tip=rod.sample(k.back());
        hist<<time<<','<<k.size()-1<<','<<tip.position.x<<','<<tip.position.y<<','<<tip.position.z<<','
            <<rod.sample(k.front()).tension<<','<<rod.meanSpanTension(0)<<','
            <<load.tip.x<<','<<load.tip.y<<','<<load.tip.z<<','<<load.weight.z<<','
            <<load.drag.x<<','<<load.drag.y<<','<<load.drag.z;
        if(l.axial_curve)hist<<','<<rod.integrate(k.front(),k.back()).axial;
        hist<<'\n';
        auto point=[&](double s){const auto p=rod.sample(s);shape<<time<<','<<s<<','<<p.position.x<<','<<p.position.y
            <<','<<p.position.z<<','<<p.tension<<','<<p.moment<<','<<p.axial_force<<'\n';};
        for(size_t i=0;i+1<k.size();++i)for(int j=0;j<8;++j)point(k[i]+(k[i+1]-k[i])*j/8.);
        point(k.back());last=step;
    };
    auto status=[&](bool ok,const char* message=""){auto f=stream("summary.json");f<<"{\"completed\":"<<(ok&&!preview?"true":"false")
        <<",\"run_status\":\""<<(!ok?"failed":preview?"preview_ready":"completed")<<"\",\"final_time\":"<<time<<",\"step_count\":"<<step
        <<",\"spans\":"<<line.edgeCount()<<",\"payout_node_release_count\":0,\"payout_node_retrieval_count\":0";
        if (c.initialization.enabled) {
            f << ",\"initialization\":";
            writeEquilibriumJson(f, equilibrium, c.initialization);
        }
        if(l.axial_curve)f<<",\"axial_energy_J\":"<<rod.integrate(rod.cuts().front(),rod.cuts().back()).axial
                          <<",\"run_message\":"<<std::quoted(message);
        f<<"}\n";};
    RunProgress progress(c.t_end);
    frame();
    if (preview) { status(true); return; }
    try{
        while(time<c.t_end){
            if(step>=c.max_steps)throw std::runtime_error("fixed wet rod reached max_steps");
            const double end=std::min(c.t_end,(double(step)+1)*c.dt);
            try {
                rod.stepFixedWet(end-time,ForceAssembler::assembleFixedRod(rod,c,env,time));
            } catch(const std::out_of_range& error) {
                std::ostringstream message;
                message<<std::setprecision(17)<<"trial time_s="<<end<<": "<<error.what();
                throw std::out_of_range(message.str());
            }
            ++step;time=end;if(step%stride==0 || time==c.t_end)frame();
            progress.accepted(step, time);
        }
    }catch(const std::exception& e){if(step!=last)frame();status(false,e.what());throw;}
    catch(...){if(step!=last)frame();status(false);throw;}
    status(true);
}
