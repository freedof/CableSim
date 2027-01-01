#include "combination_round2/probe.h"

using namespace round2;
namespace {
double tangentNorm(Vec3 v) {return std::hypot(v.x,v.y);}
void near(double v,double ref,double tol,const char* msg) {require(std::abs(v-ref)<=tol,msg);}

void handCalculation(SolverCase c,int overloaded) {
    auto s=makePayoutRetrievalInitialState(c);
    s.constrained[0]=1;
    const double dt=.001, m=c.ds*(c.line.mass_per_length+
        .25*std::acos(-1.)*c.rho_water*c.line.diameter*c.line.diameter*c.line.Ca_n);
    // y is normal to both cable edges in the x-z plane, but tangential to the bed.
    const double factor=6./(7.*m), diag[2]={2.*factor,4.*factor}, off=-factor;
    double load[2]={.04,.06}, J[2]={}, drive[2]={};
    if(overloaded>=0) load[overloaded]=.8;
    for(int k=0;k<2;++k) {
        s.position[k+1].z=c.seabed_z-(k==overloaded?.0002:.0001);
        drive[k]=(diag[k]*load[k]+off*load[1-k])*dt;
        s.velocity[k+1].y=drive[k];
        J[k]=-load[k]*dt;
    }
    if(overloaded>=0) {
        const int k=overloaded, h=1-k;
        J[k]=-c.seabed_dynamic_friction_coefficient*c.contact_stiffness*.0002*dt;
        J[h]=-load[h]*dt-off/diag[h]*(load[k]*dt+J[k]);
        require(std::abs(J[h])<c.seabed_static_friction_coefficient*c.contact_stiffness*.0001*dt,"bad oracle");
    }
    ConstantEnvironmentField env({},true,c.seabed_z);
    const auto transfer=solveSeabedContactConstraints(c,s,env,dt);
    double endSpeed[2]{};
    for(int k=0;k<2;++k) {
        endSpeed[k]=drive[k]+diag[k]*J[k]+off*J[1-k];
        near(s.contact_friction_force[k+1].y,J[k]/dt,1e-9,"incorrect coupled friction impulse");
        near(s.velocity[k+1].y,endSpeed[k],1e-11,"wrong velocity response");
        require(s.contact_slipping[k+1]==(k==overloaded) && s.contact_sticking[k+1]==(k!=overloaded),
                "incorrect coupled mode");
    }
    // Material only: each edge has mass dm and a linear velocity profile; the inlet is at rest.
    const double dm=c.ds*c.line.mass_per_length;
    const auto kinetic=[dm](const double* v){return dm/6.*(2*v[0]*v[0]+v[0]*v[1]+v[1]*v[1]);};
    near(transfer.impulse.y,dm*((endSpeed[0]-drive[0])+.5*(endSpeed[1]-drive[1])),1e-11,"material impulse");
    near(transfer.work,kinetic(endSpeed)-kinetic(drive),1e-14,"material kinetic energy");
}

void obliqueSlip(const SolverCase& c) {
    auto s=makePayoutRetrievalInitialState(c);
    s.constrained[0]=1;
    for(int i:{1,2}) s.position[i].z=c.seabed_z-.0001;
    s.velocity[1]={.17,-.08,0}; s.velocity[2]={-.04,.2,0};
    ConstantEnvironmentField env({},true,c.seabed_z);
    solveSeabedContactConstraints(c,s,env,.001);
    for(int i:{1,2}) {
        const auto f=s.contact_friction_force[i],v=Vec3{s.velocity[i].x,s.velocity[i].y,0};
        require(s.contact_slipping[i] && dot(f,v)<0. && std::abs(cross(f,v).z)<1e-10,"wrong sliding direction");
        near(f.norm(),s.contact_normal_force[i].z*c.seabed_dynamic_friction_coefficient,1e-10,"sliding cone");
    }
}

void unsupported(SolverCase c,bool separated) {
    c.line_length=1.5;
    auto s=makePayoutRetrievalInitialState(c);
    for(int i:{1,2,3}) s.position[i].z=(separated && i==2)?c.seabed_z+.0002:c.seabed_z-.0002;
    s.markKinematicsDirty();
    auto run=make(c,s);
    const auto result=run.step();
    require(result.status!=SolverStatus::Ok && result.message.find(separated?"adjacent":"more than two")!=std::string::npos &&
            run.state().time==s.time && run.state().node_id==s.node_id && run.state().contact_mode==s.contact_mode,
            "unsupported contact set did not roll back");
}

struct Reading {double slipTime=-1., tipY=0., drift=0., slipWork=0.;};
Reading runCase(const SolverCase& c) {
    auto initial=makePayoutRetrievalInitialState(c);
    auto run=make(c,initial);
    Reading r;
    Vec3 anchor[2]{};
    bool captured=false;
    while(run.state().time<c.t_end) {
        step(run);
        const auto& s=run.state();const double t=s.time;
        require(s.node_id==initial.node_id && run.diagnostics().topology_event_count==0,"unexpected remesh");
        if(t<1.3)continue;
        for(int k:{1,2}) {
            const auto f=s.contact_friction_force[k];const double N=s.contact_normal_force[k].z;
            require(N>0. && s.contact_sticking[k]+s.contact_slipping[k]==1,"lost supported contact");
            const auto mu=s.contact_sticking[k]?c.seabed_static_friction_coefficient:c.seabed_dynamic_friction_coefficient;
            require(f.norm()<=mu*N+1e-9 && std::abs(f.z)<1e-14,"friction outside Coulomb cone");
            if(!captured)anchor[k-1]=s.contact_stick_anchor[k];
            if(k==1 || t<=2.1) {
                require(s.contact_sticking[k] && (s.contact_stick_anchor[k]-anchor[k-1]).norm()<1e-12,"anchor changed");
                r.drift=std::max(r.drift,tangentNorm(s.position[k]-anchor[k-1]));
            }
        }
        captured=true;
        if(t<=2.) {
            near(s.contact_friction_force[1].y,-.04,1e-5,"wrong node 1 reaction");
            near(s.contact_friction_force[2].y,-.06,1e-5,"wrong node 2 reaction");
        }
        if(s.contact_slipping[2]) {
            if(r.slipTime<0.) r.slipTime=t;
            const auto f=s.contact_friction_force[2];
            const double power=dot(f,s.velocity[2]);
            require(power<=1e-10,"positive sliding power");
            r.slipWork+=power*run.diagnostics().last_dt;
        }
        if(t>=2.2) {
            require(s.contact_slipping[2] && !s.contact_sticking[2] && s.contact_stick_anchor[2].norm()==0.,
                    "sliding tip relocked");
            near(s.contact_friction_force[2].norm(),c.seabed_dynamic_friction_coefficient*s.contact_normal_force[2].z,
                 1e-9,"sliding force not at kinetic limit");
        }
    }
    near(run.state().s.back(),1.0025,1e-10,"wrong no-event payout");
    r.tipY=run.state().position[2].y-anchor[1].y;
    std::cout<<std::setprecision(12)<<"dt="<<c.dt<<" slip t="<<r.slipTime<<" tip dy="<<r.tipY
             <<" max anchored drift="<<r.drift<<" sliding work="<<r.slipWork<<'\n';
    // N_tip = 0.25 N; the ramp first reaches 0.6*N at 2 + (0.15-0.06)/0.8.
    near(r.slipTime,2.1125,2.1*c.dt,"unexpected slip threshold time");
    require(r.drift<1e-10 && r.tipY>.11 && r.tipY<.12 && r.slipWork<-.01,"unexpected pair trajectory");
    return r;
}
}

int main(int argc,char** argv) {
    try {
        require(argc==2,"provide adjacent friction case");
        auto c=load(argv[1]);
        for(int k:{-1,0,1}) handCalculation(c,k);
        obliqueSlip(c); unsupported(c,false); unsupported(c,true);
        c.max_steps*=2;
        const auto coarse=runCase(c); c.dt*=.5; const auto fine=runCase(c);
        near(coarse.tipY,fine.tipY,5e-5,"step-sensitive sliding displacement");
        near(coarse.slipTime,fine.slipTime,.0006,"step-sensitive breakaway time");
        return 0;
    } catch(const std::exception& e) {std::cerr<<e.what()<<'\n';return 1;}
}
