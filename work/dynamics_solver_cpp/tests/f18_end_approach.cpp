#include "dynamics_solver/model/quadratic_rod.h"
#include <algorithm>
#include <cmath>
#include <filesystem>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <string>

using namespace dynamics_solver;
namespace {
QuadraticRod advance(const QuadraticRod& state,double dt,Vec3 force){
    auto trial=state;
    std::vector<Vec3> loads(state.controlPositions().size());
    loads.back()=force;
    trial.step(dt,loads);
    return trial;
}
// Endpoint row of the consistent momentum: integrate rho * N_end * v.
Vec3 endMomentum(const QuadraticRod& rod,bool left,double density){
    const auto& c=rod.cuts();
    const size_t i=left?0:c.size()-2;
    const double h=c[i+1]-c[i],u=.5*std::sqrt(.6);
    Vec3 p{};
    const double points[]={.5-u,.5,.5+u},weights[]={5./18.,4./9.,5./18.};
    for(int k=0;k<3;++k){
        const double b=left?1.-points[k]:points[k];
        p+=rod.sample(c[i]+h*points[k]).material_velocity*(density*h*weights[k]*b*b);
    }
    return p;
}
void run(const std::filesystem::path& dir,int count,double dt,double stroke,RodAxialLaw law=RodAxialLaw::TensionOnly,double ratio=1.,bool paired=false){
    std::vector<double> knots;
    for(int j=0;j<=count;++j)knots.push_back(double(j)/count);
    QuadraticRod rod(knots,1000.,1.,.5,0.,200,true,RodBendingQuadrature::LocalGauss5,.25,
                     RodBendingCoordinates::NeighborDifferences,5e-7,law,ratio);
    // A shallow circular arc parametrized by its unstretched arc length, zero prestress to interpolation accuracy.
    const double angle=.06,radius=.5/angle;
    std::vector<Vec3> pos;
    for(double s:rod.sites()){
        const double a=(2*s-1)*angle;
        pos.push_back({radius*(std::sin(a)+std::sin(angle)),0.,radius*(std::cos(a)-std::cos(angle))});
    }
    rod.initialize(pos,std::vector<Vec3>(pos.size()));
    const auto tip=[](const QuadraticRod& r){return r.controlPositions().back();};
    const Vec3 initial=tip(rod),base=tip(advance(rod,dt,{}));
    // Calibrate the two end-force influence columns. Only the applied end force is varied.
    // Each trial starts from the same accepted state; no overwrite of endpoint position or velocity.
    const Vec3 cx=tip(advance(rod,dt,{1.,0.,0.}))-base,cz=tip(advance(rod,dt,{0.,0.,1.}))-base;
    const double det=cx.x*cz.z-cx.z*cz.x;
    if(!(det>0.))throw std::runtime_error("singular endpoint compliance");
    Vec3 force{};double maxError=0.;
    std::ofstream out;out.exceptions(std::ios::failbit|std::ios::badbit);
    out.open(dir);out<<std::setprecision(17)<<"time_s,arc_m,chord_m,peak_abs_z_m,mean_tension_N,tip_fx_N,tip_fz_N,max_target_error_m";
    if(paired)out<<",left_fx_N,left_fz_N,end_balance_defect_N";
    out<<'\n';
    Vec3 previousMomentum{},previousLeft{},previousRight{};
    std::ofstream extra;
    if(law==RodAxialLaw::ElasticRod){
        extra.exceptions(std::ios::failbit|std::ios::badbit);
        extra.open(dir.parent_path()/(dir.stem().string()+"_forces.csv"));
        extra<<std::setprecision(17)<<"time_s,mean_signed_axial_N,axial_energy_J,bending_energy_J,kinetic_energy_J\n";
    }
    auto record=[&](double t){
        const auto v=rod.integrate(0.,1.);
        double height=0.;for(int i=0;i<=128;++i)height=std::max(height,std::abs(rod.sample(i/128.).position.z));
        const double chord=(tip(rod)-rod.controlPositions().front()).norm();
        if(v.length+1e-11<chord)throw std::runtime_error("arc shorter than chord");
        if(extra.is_open())extra<<t<<','<<v.axial_force<<','<<v.axial<<','<<v.bending<<','<<v.kinetic<<'\n';
        out<<t<<','<<v.length<<','<<chord<<','<<height<<','<<v.tension<<','<<force.x<<','<<force.z<<','<<maxError;
        if(paired){
            // Fixed material, no distributed loads: dP/dt equals the two support forces.
            if(t==0.)out<<",,,";
            else{
                const auto f=rod.internalForces();
                const auto left=(endMomentum(rod,true,.5)-previousLeft)*(1./dt)-f.front();
                const auto right=(endMomentum(rod,false,.5)-previousRight)*(1./dt)-f.back();
                const double defect=std::max((right-force).norm(),
                    ((v.momentum-previousMomentum)*(1./dt)-left-force).norm());
                if(!(defect<1e-6))throw std::runtime_error("endpoint momentum check failed");
                out<<','<<left.x<<','<<left.z<<','<<defect;
            }
        }
        out<<'\n';
    };
    record(0.);
    const int end=std::lround(2.4/dt),stride=std::lround((paired?.005:.01)/dt);
    for(int j=1;j<=end;++j){
        const double t=j*dt,tau=std::min(1.,t/2.);
        const Vec3 goal=initial-Vec3{stroke*tau*tau*tau*(10.+tau*(-15.+6.*tau)),0.,0.};
        const Vec3 acceptedForce=force;
        if(paired && (j%stride==0 || j==end)){
            previousMomentum=rod.integrate(0.,1.).momentum;
            previousLeft=endMomentum(rod,true,.5);previousRight=endMomentum(rod,false,.5);
        }
        try{for(int it=0;;++it){
            auto trial=advance(rod,dt,force);
            const Vec3 residual=goal-tip(trial);
            if(residual.norm()<=1.e-11){maxError=std::max(maxError,residual.norm());rod=std::move(trial);break;}
            if(it>=12)throw std::runtime_error("end reaction did not reach target");
            force.x+=(cz.z*residual.x-cz.x*residual.z)/det;
            force.z+=(cx.x*residual.z-cx.z*residual.x)/det;
        }}catch(const RodIterationLimit& e){
            force=acceptedForce;
            if(!paired)record((j-1)*dt); // paired reactions require the preceding accepted step
            throw RodIterationLimit("step "+std::to_string(j)+", last accepted t="+
                                    std::to_string((j-1)*dt)+": "+e.what());
        }
        if(j%stride==0 || j==end)record(t);
    }
}
}
int main(int argc,char** argv){
    const bool compare=argc==3 && std::string(argv[2])=="--elastic-rod";
    const bool paired=argc==3 && std::string(argv[2])=="--tension-only-pair";
    const bool sweep=argc==4 && std::string(argv[2])=="--compression-ratio";
    const bool bilinear_pair=argc==4 && std::string(argv[2])=="--bilinear-pair";
    if(argc!=2 && !compare && !sweep && !paired && !bilinear_pair)return 1;
    try{
        const std::filesystem::path dir=argv[1];
        if(std::filesystem::exists(dir))throw std::runtime_error("use a new output directory");
        std::filesystem::create_directories(dir);
        if(bilinear_pair){
            run(dir/"approach.csv",8,.0001,.1,RodAxialLaw::ElasticRod,std::stod(argv[3]),true);
            return 0;
        }
        if(paired){
            run(dir/"quadratic_us100.csv",8,.0001,.1,RodAxialLaw::TensionOnly,0.,true);
            run(dir/"quadratic_us50.csv",8,.00005,.1,RodAxialLaw::TensionOnly,0.,true);
            return 0;
        }
        if(sweep){
            run(dir/"approach.csv",8,.00025,.1,RodAxialLaw::ElasticRod,std::stod(argv[3]));
            return 0;
        }
        if(compare){
            run(dir/"baseline.csv",8,.00025,.1);
            int status=0;
            const auto test=[&](const char* name,int spans,double dt,double stroke){
                try{run(dir/name,spans,dt,stroke,RodAxialLaw::ElasticRod);}
                catch(const RodIterationLimit& e){std::cerr<<name<<": "<<e.what()<<'\n';status=2;}
            };
            test("hold.csv",8,.00025,0.);
            test("rod8.csv",8,.00025,.1);
            test("rod8_half.csv",8,.000125,.1);
            test("rod12.csv",12,.000125,.1);
            test("rod16.csv",16,.000125,.1);
            return status;
        }
        run(dir/"hold.csv",8,.00025,0.);
        run(dir/"approach.csv",8,.00025,.1);
        run(dir/"approach_half_dt.csv",8,.000125,.1);
        int result=0;
        for(int n:{12,16}){
            try{run(dir/(n==12?"approach_12.csv":"approach_fine.csv"),n,.000125,.1);}
            catch(const RodIterationLimit& err){std::cerr<<n<<" spans: "<<err.what()<<'\n';result=2;}
        }
        return result;
    }catch(const std::exception& err){std::cerr<<err.what()<<'\n';return 1;}
}
