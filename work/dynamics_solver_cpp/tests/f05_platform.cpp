#include "combination_round2/probe.h"
#include <limits>

using namespace round2;
namespace {
void close(double v,double ref,double tol,const char* why){require(std::abs(v-ref)<=tol,why);}
void translation(SolverCase c){
    auto direct=c;
    direct.tow_point_motion=TowPointMotionKind::ConstantVelocity;
    direct.tow_point_position={1.5,-1.75,.25};direct.tow_point_velocity={.125,0,-.0625};
    auto a=make(c,makeFixedLengthInitialState(c)), b=make(direct,makeFixedLengthInitialState(direct));
    const auto pose=makeTowPointTrajectory(c);
    double dx=0.,dT=0.;
    for(;;){
        const auto& s=a.state();const auto& r=b.state();
        close(s.time,r.time,0,"clock mismatch");
        auto p=pose->evaluate(s.time);
        require(nearlyEqual(p.position,direct.tow_point_position+direct.tow_point_velocity*s.time) &&
                nearlyEqual(p.velocity,direct.tow_point_velocity) && p.acceleration.norm()<1e-12,"platform translation kinematics");
        require(nearlyEqual(s.position[0],p.position) && nearlyEqual(s.velocity[0],p.velocity),"boundary state");
        for(size_t i=0;i<s.nodeCount();++i)dx=std::max(dx,(s.position[i]-r.position[i]).norm());
        for(size_t e=0;e<s.edgeCount();++e)dT=std::max(dT,std::abs(s.tension[e]-r.tension[e]));
        if(s.time==c.t_end)break;
        step(a);step(b);
    }
    require(dx<1e-10 && dT<1e-7,"translating platform differs from directly prescribing tow motion");
    std::cout<<"translation max dx="<<dx<<" dT="<<dT<<" N\n";
}

void rotation(SolverCase c){
    for(double radius:{.6,0.}){
        c.fairlead_offset_body={radius,0,0};
        auto run=make(c,makeFixedLengthInitialState(c));
        double err=0.;
        for(;;){
            const auto& s=run.state();const double theta=.3+.3*s.time;
            const Vec3 arm{radius*std::cos(theta),radius*std::sin(theta),0.};
            err=std::max(err,(s.position[0]-Vec3{1,-2,.25}-arm).norm());
            require(nearlyEqual(s.velocity[0],{-.3*arm.y,.3*arm.x,0.},1e-10) &&
                    nearlyEqual(s.acceleration[0],arm*(-.09),1e-10),"tangential speed or centripetal acceleration");
            require(s.nodeCount()==7 && s.s.back()==3. && run.diagnostics().topology_event_count==0,"rotation paid out material");
            if(s.time==0.)close(s.strain[0],0,1e-12,"artificial start strain");
            if(s.time==c.t_end)break;
            step(run);
        }
        require(err<1e-10,"wrong circular orbit");
        std::cout<<"rotation radius="<<radius<<" orbit_error="<<err<<" m\n";
    }
    c.fairlead_offset_body={.7,-.3,.2};
    c.platform_pose_samples={{0,{},{.1,.2,-.3}},{.4,{.1,.2,.3},{.3,.1,.2}},{1,{.2,.22,-.1},{.4,-.6,.1}}};
    const auto pose=makeTowPointTrajectory(c);
    for(double t:{.19,.4,.72}){
        constexpr double h=1e-5;
        auto p=pose->evaluate(t), l=pose->evaluate(t-h), r=pose->evaluate(t+h);
        require(nearlyEqual((r.position-l.position)*(.5/h),p.velocity,1e-7) &&
                nearlyEqual((r.velocity-l.velocity)*(.5/h),p.acceleration,5e-4),"compound rotation derivatives");
    }
    const auto knot=pose->evaluate(.4);
    const auto q=c.fairlead_offset_body;
    const Vec3 rx{q.x,std::cos(.3)*q.y-std::sin(.3)*q.z,std::sin(.3)*q.y+std::cos(.3)*q.z};
    const Vec3 ry{std::cos(.1)*rx.x+std::sin(.1)*rx.z,rx.y,-std::sin(.1)*rx.x+std::cos(.1)*rx.z};
    require(nearlyEqual(knot.position,Vec3{.1,.2,.3}+Vec3{std::cos(.2)*ry.x-std::sin(.2)*ry.y,
                 std::sin(.2)*ry.x+std::cos(.2)*ry.y,ry.z}),"wrong roll/pitch/yaw composition");
    for(int mode=0;mode<4;++mode){
        auto bad=c;
        if(mode==0)bad.platform_pose_samples[1].time=0.;
        if(mode==1)bad.t_end=2.;
        if(mode==2)bad.fairlead_offset_body.z=std::numeric_limits<double>::quiet_NaN();
        if(mode==3)bad.platform_pose_samples[1].rpy_rad.z=6.;
        try{makeTowPointTrajectory(bad);}catch(const std::invalid_argument&){continue;}
        throw std::runtime_error("bad platform trajectory accepted");
    }
}

double stroke(double t){
    if(t<=.5)return .25*t*t;
    if(t<=4.5)return .0625+.25*(t-.5);
    return 1.125-.25*(5.-t)*(5.-t);
}
void heave(const SolverCase& c){
    auto init=makePayoutRetrievalInitialState(c);
    auto run=make(c,init);
    auto ids=init.node_id;
    std::vector<int> added;
    size_t events=0;
    double maxLengthError=0.,zMin[2]={1,1},zMax[2]={-1,-1},peak=0.;
    for(;;){
        const auto& s=run.state();const double t=s.time;
        const auto& d=run.diagnostics();
        const double length=3.+(t<5.?stroke(t):t<35.?1.125:t<40.?stroke(40.-t):0.);
        maxLengthError=std::max(maxLengthError,std::abs(s.s.back()-length));
        // Independent expression for a natural cubic through the quarter-period heave samples.
        const double phase=std::fmod(t,10.);
        const double f=std::min({phase,std::abs(5.-phase),10.-phase})/2.5;
        const double z=(phase<=5.?.04:-.04)*(.5*f*(3.-f*f));
        require(nearlyEqual(s.position[0],{0,0,z},1e-10),"wrong heave boundary");
        if(d.topology_event_count!=events){
            require(d.topology_event_count==events+1 && events<6,"unexpected event count");
            if(events<3){
                require(d.last_topology_event_kind==TopologyEventKind::PayoutRelease,"wrong release");
                const int id=s.node_id.at(1);
                require(std::find(ids.begin(),ids.end(),id)==ids.end(),"duplicate material ID");
                added.push_back(id);ids.insert(ids.begin()+1,id);
            }else{
                require(d.last_topology_event_kind==TopologyEventKind::Retrieval && ids.at(1)==added.at(5-events),"wrong retrieval");
                ids.erase(ids.begin()+1);
            }
            const double times[]={.65,2.65,5.-std::sqrt(.1),35.+std::sqrt(.1),37.35,39.35};
            close(d.topology_event_time,times[events],1e-9,"platform motion changed event time");
            ++events;
        }
        require(s.node_id==ids,"incorrect material sequence");
        if((t>=5. && t<=35.) || t>=40.){
            const int k=t>=40.?1:0;
            require(events==(k?6u:3u),"remeshing during hold");
            zMin[k]=std::min(zMin[k],z);zMax[k]=std::max(zMax[k],z);
        }
        if(t>=35. && t<=35.5)peak=std::max(peak,s.tension.front());
        if(t==c.t_end)break;
        step(run);
    }
    require(events==6 && ids==init.node_id && maxLengthError<1e-10,"incomplete material cycle");
    for(int k=0;k<2;++k)close(zMax[k]-zMin[k],.08,1e-7,"missing motion during hold");
    std::cout<<"heave dt="<<c.dt<<" max length error="<<maxLengthError
             <<" m; restart peak="<<peak<<" N; final T="<<run.state().tension.front()<<" N\n";
}
}
int main(int argc,char** argv){
    try{
        require(argc==3,"provide case.json and verification kind");
        auto c=load(argv[1]);std::string kind=argv[2];std::cout<<std::setprecision(12);
        if(kind=="translation")translation(c);
        else if(kind=="rotation")rotation(c);
        else if(kind=="heave_hold"){heave(c);c.dt*=.5;c.payout_event_step_safety_factor*=.5;heave(c);}
        else throw std::runtime_error("unknown verification kind");
        return 0;
    }catch(const std::exception& e){std::cerr<<e.what()<<'\n';return 1;}
}
