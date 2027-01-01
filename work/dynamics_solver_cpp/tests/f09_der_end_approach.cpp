// Fixed material, hinged ends. A component-level control for the D2 slack branch.
#include "dynamics_solver/model/der_axial_bending_model.h"
#include "dynamics_solver/model/axial_material.h"
#include "dynamics_solver/model/line_inertia.h"
#include "dynamics_solver/model/uniform_property_field.h"
#include "dynamics_solver/time/imex_axial.h"
#include <algorithm>
#include <cmath>
#include <filesystem>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <numeric>
#include <stdexcept>
#include <string>

using namespace dynamics_solver;
namespace {
struct Reading { double arc=0.,chord=0.,height=0.,ratio=1e20,compression=0.,reaction=0.; };
struct Result { Reading last; double holdReaction=0.,peakCompression=0.; };

double strokeFraction(double time){
    const double a=std::min(time/2.,1.);
    return a*a*a*(10.+a*(-15.+6.*a));
}

Result experiment(int n,double dt,double stroke,bool rod,const std::filesystem::path& dir,double end=2.4,bool paired=false,double ratio=std::numeric_limits<double>::quiet_NaN()){
    SolverCase c;
    c.line_length=1.; c.ds=1./n; c.dt=dt;
    c.topology=TopologyMode::FixedLength; c.element_model=ElementModelKind::DerAxialBending;
    c.integrator=IntegratorKind::ImexAxial;
    // Call the same nonlinear component as D2, now with fixed material and zero transport.
    c.imex_axial_nonlinear_enabled=true; c.consistent_mass_enabled=true;
    c.line.EA=1000.; c.line.EI=1.; c.line.mass_per_length=.5; c.line.added_mass_enabled=false;
    c.compression=rod?CompressionMode::LinearCompressionAllowed:CompressionMode::TensionOnly;
    if(!std::isnan(ratio)){c.compression=CompressionMode::Bilinear;c.compression_ratio=ratio;}
    validateAxialMaterial(c);
    SimulationState s; s.resizeNodes(n+1); s.resizeEdges(n);
    for(int i=0;i<=n;++i){
        s.s[i]=double(i)/n;
        s.representative_length[i]=(i==0 || i==n?.5:1.)/n;
        s.mass_inertia[i]=s.mass_gravity[i]=c.line.mass_per_length*s.representative_length[i];
        if(i==n)break;
        const double theta=.06*(1.-2.*(i+.5)/n);
        s.edge_i[i]=i; s.edge_j[i]=i+1; s.rest_length[i]=1./n;
        s.position[i+1]=s.position[i]+Vec3{std::cos(theta)/n,0.,std::sin(theta)/n};
    }
    s.constrained.front()=s.constrained.back()=1;
    UniformPropertyField{}.updateEdgeProperties(c,s);
    const Vec3 origin=s.position.back();
    ImexAxialIntegrator integ; DerAxialBendingModel model;
    ForceBuffer ext; ext.resize(n+1); ext.clear();
    const int steps=std::lround(end/dt),stride=std::lround(.005/dt);
    Result res; int samples=0;
    const std::string name=(std::isnan(ratio)?std::string(rod?"rod":"cable"):"bilinear_"+std::to_string(ratio))+(stroke?"_close":"_hold")+
        "_n"+std::to_string(n)+"_us"+std::to_string(std::lround(dt*1e6));
    std::ofstream out;
    if(!dir.empty()){
        out.exceptions(std::ios::failbit|std::ios::badbit); out.open(dir/(name+".csv"));
        out<<std::setprecision(17)<<"time_s,arc_m,chord_m,max_abs_z_m,min_length_ratio,max_edge_compression_N,inward_tip_reaction_N";
        if(paired)out<<",left_fx_N,left_fz_N,right_fx_N,right_fz_N";
        out<<'\n';
    }
    for(int step=0;step<=steps;++step){
        const double t=step*dt;
        if(step){
            const Vec3 target=origin-Vec3{stroke*strokeFraction(t),0.,0.};
            const auto dx=target-s.position.back(),v=dx*(1./dt);
            s.constrained_displacement.back()=dx;
            s.constrained_step_acceleration.back()=(v-s.velocity.back())*(1./dt);
            const auto result=integ.step(c,s,ext,model,dt);
            if(result.status!=SolverStatus::Ok)
                throw std::runtime_error(name+" rejected step "+std::to_string(step)+": "+result.message);
            s.position.back()=target; s.velocity.back()=v; s.time=t; s.markKinematicsDirty();
        }
        if(step%stride!=0 && step!=steps)continue;
        ForceBuffer f=ext; model.addExplicitInternalForces(c,s,f);
        Reading v; v.chord=(s.position.back()-s.position.front()).norm();
        v.arc=std::accumulate(s.edge_length.begin(),s.edge_length.end(),0.);
        for(int i=0;i<n;++i){
            v.ratio=std::min(v.ratio,s.edge_length[i]/s.rest_length[i]);
            v.height=std::max(v.height,std::abs(s.position[i].z));
            v.compression=std::max(v.compression,-signedAxialForce(s.edge_EA[i],s.strain[i],compressionRatio(c)));
        }
        const auto ma=assembleLineInertia(c,s,t).apply(s.acceleration);
        v.reaction=f.values.back().x-ma.back().x; // full support reaction, positive towards the left
        if(!std::isfinite(v.arc+v.height+v.reaction+v.ratio) || v.arc+1e-13<v.chord)
            throw std::runtime_error(name+": invalid geometry or reaction");
        if(step==0 && (std::abs(v.arc-1.)>1e-12 || std::abs(v.height-.015)>.0001))
            throw std::runtime_error(name+": invalid initial arc");
        if(out.is_open()){
            out<<t<<','<<v.arc<<','<<v.chord<<','<<v.height<<','<<v.ratio<<','<<v.compression<<','<<v.reaction;
            if(paired){
                const auto left=ma.front()-f.values.front(),right=ma.back()-f.values.back();
                out<<','<<left.x<<','<<left.z<<','<<right.x<<','<<right.z;
            }
            out<<'\n';
        }
        if(step>=std::lround(2./dt)){res.holdReaction+=v.reaction;++samples;}
        res.peakCompression=std::max(res.peakCompression,v.compression);
        res.last=v;
    }
    if(samples)res.holdReaction/=samples;
    if(std::abs(res.last.chord-(origin.x-stroke*strokeFraction(end)))>1e-12)throw std::runtime_error("wrong endpoint stroke");
    std::cout<<name<<" arc_mm="<<1000*res.last.arc<<" rise_mm="<<1000*res.last.height
             <<" sampled_peak_pressure_N="<<res.peakCompression<<" hold_mean_reaction_N="<<res.holdReaction<<"\n";
    return res;
}
void checkContrast(const Reading& a,const Reading& b){
    if(!(a.arc-a.chord<.005 && a.compression==0. && b.arc-b.chord>.015 && b.height>.05 && b.compression>0.))
        throw std::runtime_error("lost shortening vs bending contrast after 50 mm stroke");
}
}
int main(int argc,char** argv){
    try{
        if(argc==2 && std::string(argv[1])=="--bilinear-check"){
            const auto soft=experiment(8,.0001,.1,false,{},2.4,false,.1);
            const auto firm=experiment(8,.0001,.1,false,{},2.4,false,.5);
            if(!(soft.last.arc<.91 && firm.last.arc>.98 && firm.last.height>soft.last.height+.1 &&
                 soft.holdReaction>8. && firm.holdReaction>8. && firm.peakCompression>soft.peakCompression))
                throw std::runtime_error("lost material shortening / geometric bending contrast");
            return 0;
        }
        const bool paired=argc==3 && std::string(argv[2])=="--tension-only-pair";
        const bool bilinear=argc==4 && std::string(argv[2])=="--compression-ratio";
        if(argc>2 && !paired && !bilinear)throw std::runtime_error("usage: der_end_approach [new-output-dir [--tension-only-pair | --compression-ratio r]]");
        std::filesystem::path dir;
        if(argc>=2){
            dir=argv[1];
            if(!std::filesystem::create_directories(dir))throw std::runtime_error("use a new output directory");
        }
        if(bilinear){
            double ratio=std::stod(argv[3]);
            if(!std::isfinite(ratio))throw std::invalid_argument("expected finite ratio");
            experiment(8,.0001,.1,false,dir,2.4,true,ratio);return 0;
        }
        if(paired){
            for(double dt:{.0001,.00005})experiment(8,dt,.1,false,dir,2.4,true);
            return 0;
        }
        if(dir.empty()){
            const auto a=experiment(16,.0001,.1,false,dir,1.);
            const auto b=experiment(16,.0001,.1,true,dir,1.);
            checkContrast(a.last,b.last); return 0;
        }
        auto outcomes=std::ofstream(dir/"outcomes.csv");
        outcomes.exceptions(std::ios::failbit|std::ios::badbit);
        outcomes<<"edges,dt_s,stroke_m,law,status,message\n";
        int status=0;
        auto test=[&](int n,double dt,double stroke,bool rod){
            outcomes<<n<<','<<dt<<','<<stroke<<','<<(rod?"rod":"cable")<<',';
            try{
                experiment(n,dt,stroke,rod,dir);
                outcomes<<"completed,\"\"\n";
            }catch(const std::exception& e){
                outcomes<<"failed,"<<std::quoted(e.what())<<'\n';std::cerr<<e.what()<<'\n';status=2;
            }
        };
        for(bool rod:{false,true}){
            test(8,.0001,.1,rod); test(16,.0001,.1,rod); test(16,.00005,.1,rod);
            test(32,.00005,.1,rod); test(16,.0001,0.,rod);
        }
        return status;
    }catch(const std::exception& e){std::cerr<<e.what()<<"\n";return 1;}
}
