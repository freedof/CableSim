#include "probe.h"
namespace round2 {
namespace {
SolverCase base(){
    SolverCase c;c.line_length=2;c.ds=.25;c.dt=.001;c.t_end=1;c.max_steps=1000000;
    c.element_model=ElementModelKind::DerAxial;c.integrator=IntegratorKind::ImexAxial;
    c.line.EA=1000;c.line.wet_weight_per_length=.2;c.line.diameter=.03;return c;
}
void t05(const fs::path& out){
    auto f=csv(out/"T05.csv","Cd_n,Cd_t,max_position_err,max_relative_velocity_err,max_T_err,max_T");
    for(int mode:{1,2,3}){
        auto a=base();a.current_velocity={.4,.23,0};a.boundary=BoundaryConditionKind::PrescribedMotion;
        a.tow_point_motion=TowPointMotionKind::ConstantVelocity;a.tow_point_velocity={.05,-.02,0};
        a.line.Cd_n=(mode&1)?1.2:0.;a.line.Cd_t=(mode&2)?.1:0.;
        auto b=a;Vec3 u{.27,-.18,.11};b.current_velocity+=u;b.tow_point_velocity+=u;
        auto x=makeFixedLengthInitialState(a),y=x;for(auto& v:y.velocity)v+=u;
        auto d=make(a,x),e=make(b,y);double pos=0,vel=0,ten=0,signal=0;
        while(d.state().time<a.t_end){step(d);step(e);auto& s=d.state();auto& q=e.state();
            for(size_t i=0;i<s.nodeCount();++i){
                pos=std::max(pos,(q.position[i]-s.position[i]-u*s.time).norm());
                vel=std::max(vel,(q.velocity[i]-s.velocity[i]-u).norm());
            }
            for(size_t i=0;i<s.edgeCount();++i)ten=std::max(ten,std::abs(s.tension[i]-q.tension[i]));
            signal=std::max(signal,maxT(s));
        }f<<a.line.Cd_n<<','<<a.line.Cd_t<<','<<pos<<','<<vel<<','<<ten<<','<<signal<<'\n';
    }
}
SolverCase t06Case(double ds,double dt,double mz){
    auto c=base();c.ds=ds;c.dt=dt;c.line.EI=.02;c.element_model=ElementModelKind::DerAxialBending;
    c.line.wet_weight_per_length=0.;c.line.Cd_n=c.line.Cd_t=0.;
    c.boundary=BoundaryConditionKind::PrescribedMotion;c.tow_point_motion=TowPointMotionKind::ConstantVelocity;
    c.tow_point_velocity={.03,0,0};c.tow_connection=TowConnectionKind::AppliedBendingMoment;c.tow_applied_moment={0,0,mz};
    return c;
}
SimulationState t06Initial(SolverCase& c){
    auto s=makeFixedLengthInitialState(c);for(size_t i=0;i<s.nodeCount();++i){s.position[i].x*=1.002;s.velocity[i]=c.tow_point_velocity;}
    s.markKinematicsDirty();c.nodal_forces.push_back({int(s.nodeCount()-1),{2,0,0},{}});
    return s;
}
void t06(const fs::path& out,const std::string& id){
    const bool time_sweep=id=="T06-dt",mesh_sweep=id=="T06-mesh";
    auto f=csv(out/"T06.csv","ds,dt,Mz,max_bc_error,max_moment_error,kappa1_end,kappa1_peak,peak_T,tip_y,kappa_at_025_end");
    std::ofstream trace;
    if(time_sweep)trace=csv(out/"T06_trace.csv","dt,Mz,t,kappa_at_025");
    if(mesh_sweep)trace=csv(out/"T06_mesh_trace.csv","ds,dt,Mz,t,kappa_at_025");
    for(double ds:{.25,.125,.0625,.03125})for(double dt:{.001,.0005,.00025,.000125})for(double mz:{0.,.03}){
        if(mesh_sweep){if(dt!=.000125 || ds>.0625)continue;}
        else if(time_sweep ? ds!=.03125 : dt<.0005)continue;
        auto c=t06Case(ds,dt,mz);auto s=t06Initial(c);
        auto d=make(c,s);double be=0,me=0,k=0,t=0;
        const auto probe=size_t(std::lround(.25/ds));
        require(std::abs(s.s.at(probe)-.25)<1e-12,"T06 probe must follow the same material point");
        auto record=[&](const SimulationState& q){
            if(mesh_sweep)trace<<ds<<',';
            if(time_sweep||mesh_sweep)trace<<dt<<','<<mz<<','<<q.time<<','<<q.curvature.at(probe)<<'\n';
        };
        record(d.state());
        while(d.state().time<c.t_end){step(d);auto& q=d.state();
            record(q);
            be=std::max(be,(q.position.front()-c.tow_point_velocity*q.time).norm());
            auto moment=computeTowConnectionDiagnostics(c,q);
            me=std::max(me,(moment.recovered_moment-c.tow_applied_moment).norm());
            k=std::max(k,std::abs(q.curvature.at(1)));t=std::max(t,maxT(q));}
        f<<ds<<','<<dt<<','<<mz<<','<<be<<','<<me<<','<<d.state().curvature[1]<<','<<k<<','<<t<<','<<d.state().position.back().y<<','<<d.state().curvature.at(probe)<<'\n';
    }
}
// Verification-only planar force couple spanning a fixed interval of material.
class GaugeCouple final : public ForceModel {
public:
    GaugeCouple(size_t end,double mz):end_(end),moment_{0,0,mz}{}
    double max_error=0.;
    void addForces(const SolverCase&,const SimulationState& s,const EnvironmentField&,ForceBuffer& forces) override{
        const auto arm=s.position.at(end_)-s.position.front();
        require(arm.norm2()>1e-12,"degenerate T06 force arm");
        const auto force=cross(arm,moment_)*(-1./arm.norm2());
        forces.values[0]-=force;forces.values[end_]+=force;
        max_error=std::max(max_error,(cross(arm,force)-moment_).norm());
    }
private:
    size_t end_;
    Vec3 moment_;
};
void t06CommonGauge(const fs::path& out){
    constexpr double H=.0625, dt=.000125;
    auto trace=csv(out/"T06_gauge_trace.csv","ds,dt,Mz,t,kappa_at_025,kappa_linear");
    auto stats=csv(out/"T06_gauge_checks.csv","ds,Mz,max_bc_error,max_moment_error");
    for(double ds:{.0625,.03125})for(double mz:{0.,.03}){
        auto c=t06Case(ds,dt,0.);c.tow_connection=TowConnectionKind::Pinned;
        auto s=t06Initial(c);
        const size_t n=size_t(std::lround(H/ds)), mid=4*n;
        for(auto i:{n,mid-n,mid,mid+n})require(std::abs(s.s.at(i)-i*ds)<1e-12,"wrong T06 material gauge");
        auto pair=std::make_unique<GaugeCouple>(n,mz);const auto* applied=pair.get();
        auto d=make(c,s,{},std::move(pair));
        double bc=0.;
        for(;;){
            const auto& q=d.state();const auto& x=q.position;
            const auto a=x[mid]-x[mid-n], b=x[mid+n]-x[mid];
            const double chi=a.norm()*b.norm()+dot(a,b);
            require(chi>1e-12,"degenerate T06 curvature gauge");
            const double curvature=(cross(a,b)*(2./chi)).norm()/H;
            const double linear=std::abs(b.y-a.y)/(H*H);
            trace<<ds<<','<<dt<<','<<mz<<','<<q.time<<','<<curvature<<','<<linear<<'\n';
            bc=std::max(bc,(x.front()-c.tow_point_velocity*q.time).norm());
            if(q.time>=c.t_end)break;
            step(d);
        }
        require(applied->max_error<1e-12 && bc<1e-12,"T06 boundary or force couple changed");
        stats<<ds<<','<<mz<<','<<bc<<','<<applied->max_error<<'\n';
    }
}
class Plane final:public SeabedHeightField{
public:SeabedSurfaceSample sample(double,double y)const override{return {true,.08*y,normalized(Vec3{0,-.08,1})};}
std::string kind()const override{return "validation_plane";}};
void t07(const fs::path& out){
    auto f=csv(out/"T07.csv","bed,friction,axis,rest_speed,sticking_samples,sliding_samples,max_stick_offset,max_Fn_cross_n,max_Ft_dot_n,max_sliding_power,sum_sliding_work,max_penetration,tip_dx,tip_dy");
    for(std::string surface:{"flat","plane","grid","mound"})for(bool friction:{false,true})for(bool along:{false,true}){
        std::shared_ptr<const SeabedHeightField> bed;
        if(surface=="grid"){std::vector<double> z;for(int j=0;j<5;++j)for(int i=0;i<5;++i)z.push_back(.08*(-4+2*j));
            bed=std::make_shared<RegularGridSeabedField>(-4,-4,2,2,5,5,z);}
        else if(surface=="mound"){std::vector<double> z;
            for(int j=0;j<41;++j)for(int i=0;i<41;++i){double x=(i-15)*.2-.7,y=(j-20)*.2-1.1;z.push_back(.12*std::exp(-.15*x*x-.6*y*y));}
            bed=std::make_shared<RegularGridSeabedField>(-3,-4,.2,.2,41,41,z);}
        else if(surface=="plane")bed=std::make_shared<Plane>();else bed=std::make_shared<FlatSeabedField>(0.);
        auto c=base(); c.line.wet_weight_per_length=1.;c.line.Cd_n=1.2;c.line.Cd_t=.4;
        c.seabed_enabled=c.seabed_friction_enabled=true;c.contact_stiffness=1000;c.contact_damping=12;
        c.seabed_static_friction_coefficient=.5;c.seabed_dynamic_friction_coefficient=.3;
        c.tow_point_position.z=-.00025;c.nodal_forces.push_back({8,{0,0,-.125},{}});
        c.tow_point_position.z+=bed->sample(0,0).height;
        auto start=makeFixedLengthInitialState(c);
        for(auto& x:start.position)x.z=bed->sample(x.x,x.y).height-.00025;
        start.markKinematicsDirty();
        c.t_end=2;auto p=make(c,start,bed);while(p.state().time<c.t_end)step(p);
        auto snap=p.state();double rest=0;for(auto v:snap.velocity)rest=std::max(rest,v.norm());
        c.current_velocity=along?Vec3{0,-.55,0}:Vec3{.55,0,0};c.t_end=3;c.seabed_friction_enabled=friction;
        auto d=make(c,snap,bed);int stick=0,slide=0;
        double off=0,normal=0,tan=0,pow=0,work=0,pen=0;
        while(d.state().time<c.t_end){step(d);auto& s=d.state();
            for(size_t i=1;i<s.nodeCount();++i){
                // The normal is evaluated at the uncorrected predicted position by the solver;
                // a mound can change its normal across a cell boundary during correction.
                auto n=surface=="mound"?bed->sample(s.position[i].x,s.position[i].y).normal:
                    normalized(Vec3{0,surface=="flat"?0.:-.08,1});
                normal=std::max(normal,cross(s.contact_normal_force[i],n).norm());tan=std::max(tan,std::abs(dot(s.contact_friction_force[i],n)));
                pen=std::max(pen,s.contact_penetration[i]);
                if(s.contact_sticking[i]){++stick;auto dx=s.position[i]-s.contact_stick_anchor[i];off=std::max(off,(dx-n*dot(n,dx)).norm());}
                if(s.contact_slipping[i]){++slide;double w=dot(s.contact_friction_force[i],s.velocity[i]);pow=std::max(pow,w);work+=w*d.diagnostics().last_dt;}
            }}
        auto delta=d.state().position.back()-snap.position.back();
        f<<surface<<','<<friction<<','<<(along?"downslope_y":"cross_x")<<','<<rest<<','<<stick<<','<<slide<<','<<off<<','<<normal<<','<<tan<<','<<pow<<','<<work<<','<<pen<<','<<delta.x<<','<<delta.y<<'\n';
    }
}
void t08(const fs::path& cases,const fs::path& out){
    auto c=load(cases/"7b_config_equivalence/time_varying_load.json");c.max_steps=50000;
    auto& q=c.distributed_forces.at(0);q.s0=4.43;q.s1=5.52;
    SpringDamperSpec sp;sp.node=40;sp.anchor={10,0,0};sp.stiffness=.8;sp.damping=.3;c.spring_dampers.push_back(sp);
    auto d=make(c,makeFixedLengthInitialState(c));auto f=csv(out/"T08.csv","t,point_z,distributed_z,spring_z,tip_z,min_z,err_theory,err_assembly");
    for(double t:{0.,12.5,20.,37.5,62.5,87.5,120.}){
        while(d.state().time<t-1e-9)step(d);auto& s=d.state();ConstantEnvironmentField env(c.current_velocity);
        ForceBuffer all,a,b,h;for(auto* buf:{&all,&a,&b,&h})buf->resize(s.nodeCount());
        NodalExternalForce nf;ArcLengthDistributedForce df;SpringDamperForce sf;
        nf.addForces(c,s,env,all);df.addForces(c,s,env,all);sf.addForces(c,s,env,all);
        nf.addForces(c,s,env,a);df.addForces(c,s,env,b);sf.addForces(c,s,env,h);
        double ea=0;Vec3 point{},dist{},spring{};for(size_t i=0;i<s.nodeCount();++i){
            ea=std::max(ea,(all.values[i]-a.values[i]-b.values[i]-h.values[i]).norm());
            point+=a.values[i];dist+=b.values[i];spring+=h.values[i];}
        auto theory=(sp.anchor-s.position.back())*.8-s.velocity.back()*.3;
        double er=std::max({(theory-spring).norm(),std::abs(point.z+5*std::min(s.time/20.,1.)),
             std::abs(dist.z-2*1.09*(1+.25*std::sin(2*std::acos(-1.)*.02*s.time)))});
        double z=0;for(auto x:s.position)z=std::min(z,x.z);
        f<<s.time<<','<<point.z<<','<<dist.z<<','<<spring.z<<','<<s.position.back().z<<','<<z<<','<<er<<','<<ea<<'\n';
    }
}
}
void fixed(const std::string& id,const fs::path& cases,const fs::path& out){
    if(id=="T05")t05(out);else if(id=="T06"||id=="T06-dt"||id=="T06-mesh")t06(out,id);else if(id=="T06-gauge")t06CommonGauge(out);else if(id=="T07")t07(out);else t08(cases,out);
}
}
