#include "combination_round2/probe.h"
#include "dynamics_solver/model/line_inertia.h"

using namespace round2;
namespace {
void updateMax(double& peak,double value){
    require(std::isfinite(value),"non-finite F02 reading");
    peak=std::max(peak,std::abs(value));
}
ForceBuffer drag(const SolverCase& c,const SimulationState& s){
    ConstantEnvironmentField env(c.current_velocity);
    ForceBuffer f;f.resize(s.nodeCount());
    MorisonDragForce{}.addForces(c,s,env,f);
    return f;
}
void framePair(SolverCase a) {
    a.line.damping_per_length=0.; // The independent dashpot refers to ground, not water.
    const Vec3 U=a.current_velocity;
    require(U.x==.3 && U.y==0 && U.z==0,"unexpected reference flow");
    auto b=a;b.current_velocity={};b.boundary=BoundaryConditionKind::PrescribedMotion;
    b.tow_point_motion=TowPointMotionKind::ConstantVelocity;b.tow_point_velocity=U*(-1.);
    auto sa=makePayoutRetrievalInitialState(a), sb=sa;
    for(auto& v:sb.velocity)v-=U;
    auto A=make(a,sa), B=make(b,sb);
    // At the horizontal inlet the water overtakes material at 0.30 - 0.05 m/s.
    const double f0=.5*a.rho_water*std::acos(-1.)*a.line.diameter*a.line.Cd_t*
        A.state().representative_length.front()*.25*.25;
    require(f0>0. && (drag(a,A.state()).values.front()-Vec3{f0,0,0}).norm()<1e-12,"initial inlet drag");
    double dx=0,dv=0,dT=0,dF=0,dP=0,dK=0,dL=0,maxL=0,peakK=0;
    for(;;){
        const auto& x=A.state();const auto& y=B.state();const double t=x.time;
        require(t==y.time && x.nodeCount()==7 && x.node_id==sa.node_id && y.node_id==sa.node_id &&
            A.diagnostics().topology_event_count==0 && B.diagnostics().topology_event_count==0,"mesh or time mismatch");
        const auto f=drag(a,x),g=drag(b,y);
        for(size_t i=0;i<x.nodeCount();++i){
            updateMax(dx,(x.position[i]-y.position[i]-U*t).norm());
            updateMax(dv,(x.velocity[i]-y.velocity[i]-U).norm());
            updateMax(dF,(f.values[i]-g.values[i]).norm());
        }
        for(size_t e=0;e<x.edgeCount();++e)updateMax(dT,x.tension[e]-y.tension[e]);
        const auto& da=A.diagnostics();const auto& db=B.diagnostics();
        updateMax(dP,(da.consistent_water_momentum-db.consistent_water_momentum).norm());
        updateMax(dK,da.consistent_water_kinetic_energy-db.consistent_water_kinetic_energy);
        updateMax(peakK,da.consistent_water_kinetic_energy);
        const double L=3.+.05*(t-t*t*.5);
        updateMax(dL,x.s.back()-L);updateMax(dL,y.s.back()-L);maxL=std::max(maxL,x.s.back());
        if(t==a.t_end)break;
        step(A);step(B);
    }
    std::cout<<std::setprecision(9)<<"frame max: dx="<<dx<<" dv="<<dv<<" dT="<<dT<<" dFdrag="<<dF
             <<" dPwater="<<dP<<" dKwater="<<dK<<" dL="<<dL<<" initial_inlet_drag="<<f0<<'\n';
    require(dx<1e-8 && dv<1e-7 && dF<1e-7 && dT<1e-5 && dP<1e-7 && dK<1e-7,"frame invariance failed");
    require(dL<1e-10 && std::abs(maxL-3.025)<1e-10 && peakK>.001,"missing payout or water inertia");
}
void comoving(SolverCase c) {
    // Use nonzero axial and transverse coefficients so an absolute-velocity reading cannot pass.
    c.payout_speed=0.;c.current_velocity={.3,.2,0};c.line.Ca_t=.25;
    auto s=makePayoutRetrievalInitialState(c);
    for(auto& v:s.velocity)v=c.current_velocity;
    auto w=sampleConsistentWaterInertia(c,s,0.);
    require(w.momentum.norm()<1e-13 && std::abs(w.kinetic_energy)<1e-13,"co-moving water is not at rest");
    for(auto f:drag(c,s).values)require(f.norm()<1e-13,"co-moving water drag");
    const auto body=integrateMaterialMoments(c,s,0.);
    require((body.momentum-c.current_velocity*body.mass).norm()<1e-12,"material momentum must stay in ground frame");
}
void guards(SolverCase c) {
    // Configuration and force sampling must describe the same background water.
    class ShearField final : public EnvironmentField {
        EnvironmentSample sample(const Vec3& p,double) const override {
            EnvironmentSample s;s.current_velocity={.3+p.z,0,0};return s;
        }
    };
    for(int mode=0;mode<2;++mode){
        std::unique_ptr<EnvironmentField> env;
        if(mode==0)env=std::make_unique<ConstantEnvironmentField>(Vec3{});
        else env=std::make_unique<ShearField>();
        try {
            DynamicsSolver run(c,makePayoutRetrievalInitialState(c),std::make_unique<PayoutRetrievalTopology>(),
                std::make_unique<UniformPropertyField>(),std::move(env),std::make_unique<FixedTowPointBoundary>(c.tow_point_position),
                std::make_unique<DerAxialModel>(),std::make_unique<ImexAxialIntegrator>(),ForceAssembler{});
        } catch(const std::invalid_argument& e) {
            require(std::string(e.what()).find("uniform steady environment")!=std::string::npos,"unexpected field rejection");
            continue;
        }
        throw std::runtime_error("inconsistent or nonuniform field admitted");
    }
    for(double speed:{.5,-.5}){
        auto k=c;k.payout_speed=speed;k.payout_speed_time_function={};
        auto initial=makePayoutRetrievalInitialState(k);auto run=make(k,initial);
        bool rejected=false;
        while(run.state().time<k.t_end){
            const auto before=run.state();auto r=run.step();
            if(r.status==SolverStatus::Ok)continue;
            require(r.message.find("8C-1")!=std::string::npos && before.time>0. && before.time==run.state().time
                && run.state().node_id==initial.node_id && run.state().rest_length==before.rest_length &&
                run.diagnostics().topology_event_count==0,"wet event failure did not roll back");
            rejected=true;break;
        }
        require(rejected,"wet crossing unexpectedly accepted");
    }
    for(int i=0;i<3;++i){
        auto k=c;
        if(i==0)k.water_collinear_events_enabled=true;
        if(i==1){k.topology=TopologyMode::FixedLength;k.consistent_mass_enabled=true;k.payout_material_transport_enabled=false;k.bidirectional_transport_enabled=false;}
        if(i==2)k.tension_control.enabled=true;
        try{validateLineInertia(k);}catch(const std::invalid_argument&){continue;}
        throw std::runtime_error("unverified current combination incorrectly admitted");
    }
}
}
int main(int argc,char** argv){
    try{
        require(argc==2,"provide F02 case.json");
        auto c=load(argv[1]);framePair(c);comoving(c);guards(c);return 0;
    }catch(const std::exception& e){std::cerr<<e.what()<<'\n';return 1;}
}
