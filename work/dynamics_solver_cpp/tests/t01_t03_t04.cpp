// T01/T03 manual comparisons and T04 contact regression on production models.
#include "../apps/run_case_driver.h"
#include "dynamics_solver/dynamics_solver.h"
#include "dynamics_solver/model/centerline_lumped_model.h"
#include "dynamics_solver/model/der_axial_model.h"
#include "dynamics_solver/model/fixed_length_topology.h"
#include "dynamics_solver/model/payout_retrieval_topology.h"
#include "dynamics_solver/model/uniform_property_field.h"
#include "dynamics_solver/physics/basic_force_models.h"
#include "dynamics_solver/physics/constant_environment_field.h"
#include "dynamics_solver/physics/fixed_tow_point_boundary.h"
#include "dynamics_solver/physics/seabed_contact_model.h"
#include "dynamics_solver/time/imex_axial.h"
#include "dynamics_solver/time/semi_implicit_euler.h"
#include <algorithm>
#include <cmath>
#include <filesystem>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <stdexcept>
#include <vector>

using namespace dynamics_solver;
namespace {
void check(bool ok,const char* why) { if (!ok) throw std::runtime_error(why); }
void near(double a,double b,double tol,const char* why) { check(std::abs(a-b)<=tol,why); }
std::ofstream table(const std::filesystem::path& path,const char* header) {
    std::ofstream f(path); f.exceptions(std::ios::failbit|std::ios::badbit);
    f<<std::setprecision(15)<<header<<'\n'; return f;
}
DynamicsSolver solver(const SolverCase& c,const SimulationState& s) {
    ForceAssembler f;
    f.addModel(std::make_unique<WetWeightForce>()); f.addModel(std::make_unique<MorisonDragForce>());
    f.addModel(std::make_unique<LinearDampingForce>()); f.addModel(std::make_unique<NodalExternalForce>());
    f.addModel(std::make_unique<ArcLengthDistributedForce>()); f.addModel(std::make_unique<SpringDamperForce>());
    f.addModel(std::make_unique<SeabedContactForce>());
    auto env=std::make_unique<ConstantEnvironmentField>(c.current_velocity,c.seabed_enabled,c.seabed_z);
    auto p=std::make_unique<UniformPropertyField>();
    auto b=std::make_unique<FixedTowPointBoundary>(c.tow_point_position);
    if (c.topology==TopologyMode::PayoutRetrieval) {
        check(c.element_model==ElementModelKind::DerAxial && c.integrator==IntegratorKind::ImexAxial,"unexpected wet model");
        return DynamicsSolver(c,s,std::make_unique<PayoutRetrievalTopology>(),std::move(p),std::move(env),std::move(b),
            std::make_unique<DerAxialModel>(),std::make_unique<ImexAxialIntegrator>(),std::move(f));
    }
    return DynamicsSolver(c,s,std::make_unique<FixedLengthTopology>(),std::move(p),std::move(env),std::move(b),
        std::make_unique<CenterlineLumpedModel>(),std::make_unique<SemiImplicitEulerIntegrator>(),std::move(f));
}
void advance(DynamicsSolver& d) {
    const double t=d.state().time; const auto r=d.step();
    if (r.status!=SolverStatus::Ok) throw std::runtime_error(r.message);
    check(d.state().time>t,"step did not advance");
}
void t01(const SolverCase& input,const std::filesystem::path& out,bool fine=false) {
    auto log=table(out/"t01.csv","dt,command,t,u,length,T0,T1,retrievals");
    const std::vector<double> steps=fine?std::vector<double>{.00025,.000125}:std::vector<double>{.001,.0005,.00025};
    for(double dt:steps) {
        auto c=input; c.dt=dt; c.t_end=36.; c.max_steps=500000;
        if(fine) {
            const auto original=makePayoutRetrievalInitialState(c);
            check(c.nodal_forces.size()==1 && c.nodal_forces[0].node==original.node_id.back(),"expected tip load");
            c.ds*=.5; c.fairlead_mesh.near_ds*=.5; c.payout_min_first_edge_length*=.5;
        }
        const auto initial=makePayoutRetrievalInitialState(c);
        if(fine) c.nodal_forces[0].node=initial.node_id.back();
        auto warm=solver(c,initial);
        while(warm.state().time<c.t_end) advance(warm);
        const auto snap=warm.state();
        near(snap.payout_deployed_length,7.,1e-8,"wrong dwell length");
        check(snap.payout_node_release_count==(fine?20:10) && snap.payout_node_retrieval_count==0,"unexpected warmup topology");
        for(const std::string mode:{"hold","linear","smooth32","smooth128"}) {
            if(fine && mode!="hold" && mode!="linear") continue;
            auto b=c; b.t_end=37.;
            auto& pts=b.payout_speed_time_function.points;
            if(mode!="linear") {
                pts={{0.,0.},{36.,0.}};
                int n=mode=="smooth128"?128:32;
                for(int i=1;i<=n;++i) {
                    const double x=double(i)/n;
                    pts.push_back({36.+x,mode=="hold"?0.:-x*x*(3.-2.*x)});
                }
            }
            auto d=solver(b,snap);
            for(;;) {
                const auto& s=d.state();
                log<<dt<<','<<mode<<','<<s.time<<','<<s.payout_speed<<','<<s.payout_deployed_length
                   <<','<<s.tension[0]<<','<<s.tension[1]<<','<<s.payout_node_retrieval_count<<'\n';
                if(s.time>=b.t_end || (fine && s.payout_node_retrieval_count>0)) break;
                advance(d);
            }
            if(fine && mode=="linear") {
                check(d.state().payout_node_retrieval_count==1,"missing first retrieval");
                continue;
            }
            near(d.state().payout_deployed_length,mode=="hold"?7.:6.9,2e-7,"unequal startup travel");
            near(d.state().payout_speed,mode=="hold"?0.:-.2,1e-9,"wrong final startup speed");
        }
    }
}

void t03(const SolverCase& input,const std::filesystem::path& out) {
    auto log=table(out/"t03.csv","load,t,releases,s,node_id,original_s,Fz,tag_s,tag_id");
    for(const std::string mode:{"point","spring","distributed","material"}) {
        const bool distributed = mode=="distributed" || mode=="material";
        auto c=input; c.dt=.001; c.t_end=6.; c.max_steps=10000;
        c.fairlead_mesh.enabled=false; c.ds=.25; c.payout_min_first_edge_length=.10;
        c.nodal_forces.clear(); c.spring_dampers.clear(); c.distributed_forces.clear();
        const auto initial=makePayoutRetrievalInitialState(c);
        const auto it=std::find_if(initial.s.begin(),initial.s.end(),[](double s){return std::abs(s-3.)<1e-10;});
        check(it!=initial.s.end(),"missing 3 m marker");
        const auto tag=static_cast<int>(it-initial.s.begin());
        // Keep a modest axial tip load in each run; inspect the test load separately.
        c.nodal_forces.push_back({static_cast<int>(initial.nodeCount()-1),{2,0,0},{}});
        if(mode=="point") c.nodal_forces.push_back({tag,{0,0,2},{}});
        if(distributed) {
            DistributedForceSpec load{3.,4.,{0,0,2},{}};
            if(mode=="material") {
                if (!input.distributed_forces.empty()) load=input.distributed_forces.at(0);
                else load.reference=DistributedForceReference::Material;
            }
            c.distributed_forces.push_back(load);
        }
        if(mode=="spring") {
            SpringDamperSpec spring; spring.node=tag; spring.anchor=initial.position[tag]+Vec3{0,0,1};
            spring.stiffness=2.; spring.damping=.2; c.spring_dampers.push_back(spring);
        }
        auto d=solver(c,initial);
        for(int frame=0;frame<2;++frame) {
            if(frame) while(d.state().time<c.t_end) advance(d);
            const auto& s=d.state(); const auto j=s.nodeIndexForInitialId(tag);
            near(s.s.at(j),3.+frame,1e-8,"material marker drift");
            if(frame) check(s.payout_node_release_count==4,"expected four releases");
            ConstantEnvironmentField env; ForceBuffer f; f.resize(s.nodeCount());
            if(mode=="point") NodalExternalForce{}.addForces(c,s,env,f);
            if(mode=="spring") SpringDamperForce{}.addForces(c,s,env,f);
            if(distributed) ArcLengthDistributedForce{}.addForces(c,s,env,f);
            double total=0.,moment=0.;
            for(size_t i=0;i<s.nodeCount();++i) {
                const double z=f.values[i].z;
                if(distributed) {
                    const int first=(mode=="distributed" && frame)?8:12;
                    const auto id=s.node_id[i];
                    const double expected=id==first || id==first+4 ? .25 : id>first && id<first+4 ? .5 : 0.;
                    near(z,expected,1e-8,"wrong force on material ID");
                }
                if(std::abs(z)<1e-12) continue;
                if(!distributed) check(i==j,"load left tagged node");
                auto id=s.node_id[i]; check(id>=0 && size_t(id)<initial.nodeCount(),"unexpected loaded material");
                log<<mode<<','<<s.time<<','<<s.payout_node_release_count<<','<<s.s[i]<<','<<id<<','
                   <<initial.s[id]<<','<<z<<','<<s.s[j]<<','<<s.node_id[j]<<'\n';
                total+=z; moment+=z*s.s[i];
            }
            check(total>0,"lost vertical load");
            if(mode!="spring") near(total,2.,1e-8,"wrong total vertical load");
            if(distributed) near(moment/total,3.5+(mode=="material"?frame:0),1e-8,"wrong distributed centre");
        }
    }
}

void t04ObliqueContact(double gx, double gy) {
    const double dt=.001;
    SolverCase cfg;
    cfg.seabed_enabled=cfg.seabed_friction_enabled=true;
    cfg.contact_stiffness=1000.; cfg.contact_damping=0.;
    cfg.seabed_static_friction_coefficient=.5; cfg.seabed_dynamic_friction_coefficient=.3;
    cfg.seabed_friction_regularization_velocity=.00025;
    auto bed=std::make_shared<RegularGridSeabedField>(-1.,-1.,2.,2.,2,2,
        std::vector<double>{-gx-gy,gx-gy,-gx+gy,gx+gy});
    ConstantEnvironmentField env({},bed);
    const Vec3 n=normalized(Vec3{-gx,-gy,1.}), dir=normalized(Vec3{1.,1.,gx+gy});
    const auto mass=[](Vec3 v){return Vec3{v.x,4*v.y,4*v.z};};
    const auto inv=[](Vec3 j){return Vec3{j.x,j.y*.25,j.z*.25};};
    const auto tangent=[&](Vec3 v){return v-n*dot(n,v);};
    SimulationState s; s.resizeNodes(1); s.active[0]=1;
    s.mass_matrix[0]=Mat3::identity(4.); s.mass_matrix[0].v[0][0]=1.;
    s.inverse_mass_matrix[0]=Mat3::identity(.25); s.inverse_mass_matrix[0].v[0][0]=1.;
    s.position[0]={0,0,-.01};

    // Manufacture a sliding step with known final slip and Coulomb impulse.
    const Vec3 end=dir*.0002, expected=dir*(-3.*dt);
    const Vec3 before=end-inv(expected);
    s.velocity[0]=before;
    solveSeabedContactConstraints(cfg,s,env,dt);
    Vec3 j=s.contact_friction_force[0]*dt;
    check(s.contact_slipping[0]!=0,"oblique step did not slide");
    near((j-expected).norm(),0.,1e-12,"oblique Coulomb impulse");
    near(dot(n,j),0.,1e-12,"non-tangent friction impulse");
    near((s.velocity[0]-end).norm(),0.,1e-12,"oblique velocity including normal response");
    const double work=.5*dot(j,before+s.velocity[0]);
    check(work<0.,"slip injected energy");
    near(.5*(dot(end,mass(end))-dot(before,mass(before))),work,1e-12,"impulse work balance");

    // No further tangential loads. The exact sticking impulse has J.n=0
    // and leaves the velocity parallel to n; solve that independently in 3D.
    s.position[0]+=s.velocity[0]*dt;
    const Vec3 rest=n*(dot(n,mass(end))/dot(n,mass(n)));
    solveSeabedContactConstraints(cfg,s,env,dt);
    check(s.contact_sticking[0]!=0,"unloaded contact did not re-stick");
    near((s.contact_friction_force[0]*dt-mass(rest-end)).norm(),0.,1e-12,"re-stick impulse");
    near((s.velocity[0]-rest).norm(),0.,1e-12,"unloading reversed slip");
    near((s.position[0]-s.contact_stick_anchor[0]).norm(),0.,1e-12,"new stick anchor");

    const Vec3 dv=inv(dir*(3.*dt));
    s.velocity[0]+=dv;
    s.position[0]+=s.velocity[0]*dt;
    solveSeabedContactConstraints(cfg,s,env,dt);
    check(s.contact_sticking[0]!=0,"lost oblique stick below static limit");
    near((s.contact_friction_force[0]+dir*3.).norm(),0.,1e-9,"oblique anchor force");
    near(tangent(s.position[0]-s.contact_stick_anchor[0]).norm(),0.,1e-12,"anchor slipped");
}

void t04(const std::filesystem::path& out) {
    auto log=table(out/"t04.csv","case,axis,drive,static_limit,threshold,mu_k_N,dt,m_dir,m_trace,N,Ffr,v,oracle_v,dv_fric,oracle_dv,slip");
    for(const std::string kind:{"none","iso","aniso"}) for(bool cross:{false,true}) {
        SolverCase c; c.topology=TopologyMode::FixedLength; c.dt=.001; c.t_end=.001; c.max_steps=10;
        c.ds=1.; c.line_length=4.; c.line.EA=1000.; c.line.mass_per_length=1.; c.line.wet_weight_per_length=10.;
        c.rho_water=1000.; c.line.diameter=std::sqrt(4./(c.rho_water*std::acos(-1.)));
        c.line.added_mass_enabled=kind!="none"; c.line.Ca_t=kind=="iso"?1.:0.;
        c.line.Ca_n=kind=="iso"?1.:(kind=="aniso"?3.:0.);
        c.line.Cd_n=c.line.Cd_t=0.; c.seabed_z=0.; c.tow_point_position={0,0,-.01};
        c.seabed_enabled=c.seabed_friction_enabled=true; c.contact_stiffness=1000.;
        c.seabed_static_friction_coefficient=.5; c.seabed_dynamic_friction_coefficient=.3;
        c.nodal_forces.push_back({4,{0,0,-5},{}}); // Half wet weight at the tip; N=10 N at every free node.
        auto prep=solver(c,makeFixedLengthInitialState(c)); advance(prep);
        const auto snap=prep.state(); const size_t j=2;
        check(snap.contact_sticking[j] && snap.velocity[j].norm()<1e-11,"initial state not at rest");
        const Vec3 axis=cross?Vec3{0,1,0}:Vec3{1,0,0};
        double m=1.+(cross?c.line.Ca_n:c.line.Ca_t);
        // One unclipped step, same pre-load state. The tested interior node represents exactly one metre.
        auto trial=[&](double load,bool friction) {
            auto b=c; b.t_end=.002; b.seabed_friction_enabled=friction;
            b.nodal_forces.push_back({int(j),axis*load,{}});
            auto d=solver(b,snap); advance(d); return d.state();
        };
        double lo=0.,hi=12.;
        for(int i=0;i<35;++i) {
            double mid=(lo+hi)*.5;
            if(trial(mid,true).contact_sticking[j]) lo=mid; else hi=mid;
        }
        for(double force:{4.,5.5,20.}) {
            const auto with=trial(force,true), without=trial(force,false);
            const double n=with.contact_normal_force[j].z, v=dot(with.velocity[j],axis);
            const double free=dot(without.velocity[j],axis);
            near(n,10.,1e-8,"normal reaction differs"); near(free,force*c.dt/m,1e-10,"incorrect free predictor");
            const double oracle=force<=.5*n?0.:(force-.3*n)*c.dt/m;
            log<<kind<<','<<(cross?"y":"x")<<','<<force<<','<<.5*n<<','<<(lo+hi)*.5<<','<<.3*n
               <<','<<c.dt<<','<<m<<','<<1.+(2*c.line.Ca_n+c.line.Ca_t)/3.<<','<<n<<','
               <<dot(with.contact_friction_force[j],axis)<<','<<v<<','<<oracle<<','<<v-free<<','<<oracle-free
               <<','<<int(with.contact_slipping[j])<<'\n';
            near((lo+hi)*.5,.5*n,1e-7,"T04 static threshold differs from mu_s*N");
            check(bool(with.contact_slipping[j])==(force>.5*n),"T04 wrong contact mode");
            near(v,oracle,1e-9,"T04 friction velocity mismatch");
            near(dot(with.contact_friction_force[j],axis),force<=.5*n?-force:-.3*n,1e-8,
                 "T04 reported friction force mismatch");
        }
    }
    t04ObliqueContact(0.,0.);
    t04ObliqueContact(.5,.25);
}
} // namespace
int main(int argc,char** argv) {
    try {
        if(argc==5 && std::string(argv[1])=="--t01-fine") {
            const auto c=readRunCaseConfig(argc-2,argv+2);
            const std::filesystem::path out=argv[2]; std::filesystem::create_directories(out);
            t01(c,out,true); return 0;
        }
        if(argc==5 && std::string(argv[1])=="--t03") {
            const auto c=readRunCaseConfig(argc-2,argv+2);
            check(c.distributed_forces.at(0).reference==DistributedForceReference::Material,
                  "JSON lost material reference");
            const std::filesystem::path out=argv[2]; std::filesystem::create_directories(out);
            t03(c,out); return 0;
        }
        if(argc==3 && std::string(argv[1])=="--t04") {
            const std::filesystem::path out=argv[2]; std::filesystem::create_directories(out);
            t04(out); return 0;
        }
        check(argc==4,"usage: dynamics_solver_t01_t03_t04 OUT --case-config physical_hold30s.json");
        const std::filesystem::path out=argv[1]; std::filesystem::create_directories(out);
        const auto c=readRunCaseConfig(argc-1,argv+1);
        t04(out); t03(c,out); t01(c,out);
        return 0;
    } catch(const std::exception& e) { std::cerr<<e.what()<<'\n'; return 1; }
}
