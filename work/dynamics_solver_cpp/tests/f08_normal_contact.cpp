#include "combination_round2/probe.h"
#include "dynamics_solver/model/line_inertia.h"

using namespace round2;
namespace {
// Integral of the prescribed half-second ramps around the 1 s cruise.
double paidOut(double u) {
    if (u <= 0.) return 0.;
    if (u < .5) return .04*u*u;
    if (u < 1.5) return .01+.04*(u-.5);
    if (u < 2.) return .06-.04*(2.-u)*(2.-u);
    return .06;
}

void deepBed(SolverCase c) {
    c.seabed_z=-30.;
    auto off=c;
    off.seabed_enabled=false;
    auto initial=makePayoutRetrievalInitialState(c);
    auto deep=make(c,initial), free=make(off,initial);
    double dx=0., dv=0., dT=0.;
    for (;;) {
        const auto& a=deep.state();
        const auto& b=free.state();
        require(a.time==b.time && a.node_id==initial.node_id && b.node_id==a.node_id,"deep-bed clock/identity");
        for (size_t i=0; i<a.nodeCount(); ++i) {
            require(a.contact_force[i].norm()==0. && a.contact_penetration[i]==0., "spurious deep-bed contact");
            dx=std::max(dx,(a.position[i]-b.position[i]).norm());
            dv=std::max(dv,(a.velocity[i]-b.velocity[i]).norm());
        }
        for (size_t e=0; e<a.edgeCount(); ++e) dT=std::max(dT,std::abs(a.tension[e]-b.tension[e]));
        if (a.time==c.t_end) break;
        step(deep); step(free);
    }
    require(dx<1e-12 && dv<1e-12 && dT<1e-10,"deep bed changed free-water dynamics");
    std::cout<<"deep bed dx="<<dx<<" dv="<<dv<<" dT="<<dT<<"\n";
}

struct Metrics {
    double touch=-1.,lift=-1.,penetration=0.,peakForce=0.,holdForce=0.,lengthError=0.,work=0.,finalGap=0.;
};

Metrics contactCycle(const SolverCase& c) {
    const auto initial=makePayoutRetrievalInitialState(c);
    auto run=make(c,initial);
    Metrics m;
    double prevTime=0.,prevGap=initial.position.back().z-c.seabed_z,prevPower=0.;
    for (;;) {
        const auto& s=run.state();
        const double t=s.time, gap=s.position.back().z-c.seabed_z;
        require(s.node_id==initial.node_id && run.diagnostics().topology_event_count==0,"unexpected topology change");
        const double expectedLength=3.+paidOut(t-.5)-paidOut(t-3.5);
        m.lengthError=std::max(m.lengthError,std::abs(s.s.back()-expectedLength));
        double power=0.;
        for (size_t i=0; i<s.nodeCount(); ++i) {
            const double d=std::max(0.,c.seabed_z-s.position[i].z);
            const double normal=d>0.?std::max(0.,c.contact_stiffness*d-c.contact_damping*s.velocity[i].z):0.;
            const auto F=s.contact_force[i];
            require(std::abs(s.contact_penetration[i]-d)<1e-12 &&
                (F-Vec3{0,0,normal}).norm()<1e-10 && s.contact_friction_force[i].norm()==0.,
                "non-normal, adhesive, or inconsistent contact");
            if (i+1!=s.nodeCount()) require(d==0.,"unexpected contact away from tip");
            m.peakForce=std::max(m.peakForce,F.z);
            m.penetration=std::max(m.penetration,d);
            power+=dot(F,s.velocity[i]);
        }
        if (t>prevTime && ((gap<0. && prevGap>=0.) || (gap>=0. && prevGap<0.))) {
            const double crossTime=prevTime+(t-prevTime)*prevGap/(prevGap-gap);
            if (gap<0. && m.touch<0.) m.touch=crossTime;
            if (gap>=0.) m.lift=crossTime;
        }
        if (t>=3.4 && t<=3.5) {
            m.holdForce=s.contact_force.back().z;
            // Only the slack end's half-element wet weight is supported here.
            const double endWeight=.5*s.rest_length.back()*c.line.wet_weight_per_length;
            require(std::abs(m.holdForce-endWeight)<.02,"incorrect supported wet weight during hold");
        }
        m.work+=(prevPower+power)*.5*(t-prevTime);
        prevPower=power; prevTime=t; prevGap=gap;
        if (t==c.t_end) { m.finalGap=gap; break; }
        step(run);
    }
    std::cout<<std::setprecision(10)<<"dt="<<c.dt<<" touch="<<m.touch<<" lift="<<m.lift
             <<" penetration="<<m.penetration<<" peak_N="<<m.peakForce<<" hold_N="<<m.holdForce
             <<" contact_work="<<m.work<<" length_error="<<m.lengthError<<" final_gap="<<m.finalGap<<'\n';
    require(m.touch>1.5 && m.touch<2. && m.lift>4. && m.lift<4.5 &&
        m.peakForce>.25 && m.penetration>0. && m.penetration<.0005 && m.finalGap>.035 &&
        m.lengthError<1e-10 && m.work<0., "invalid wet cycle, stroke or net bed energy input");
    return m;
}

void guards(const SolverCase& c) {
    for (int i=0;i<10;++i) {
        auto k=c;
        if (i==0) { k.seabed_friction_enabled=true; k.seabed_tangential_damping=1.; }
        if (i==1) k.water_collinear_events_enabled=true; // Legacy direct merge, not direct-2deg.
        if (i==2) k.seabed_grid_path="unverified";
        if (i==3) k.current_velocity={.3,0,0};
        if (i==4) k.line.EI=.1;
        if (i==5) k.boundary=BoundaryConditionKind::PrescribedMotion;
        if (i==6) k.seabed_z=k.tow_point_position.z;
        if (i==7) k.contact_damping=-1.;
        if (i>=8) {
            k.water_collinear_events_enabled=true;
            k.retrieval_merge_policy=RetrievalMergePolicy::DirectTwoDegrees;
            if (i==8) k.release_split_policy=ReleaseSplitPolicy::LoadBalanced;
            if (i==9) { k.seabed_friction_enabled=true; k.current_velocity={.1,0,0}; }
        }
        try { validateLineInertia(k); } catch (const std::invalid_argument&) { continue; }
        throw std::runtime_error("unsupported F08 combination accepted");
    }
    auto failedBed=[&](std::shared_ptr<const SeabedHeightField> bed) {
        try { make(c,makePayoutRetrievalInitialState(c),bed); }
        catch (const std::invalid_argument& e) { return std::string(e.what()).find("flat bed matching")!=std::string::npos; }
        return false;
    };
    require(failedBed(std::make_shared<FlatSeabedField>(-30.)) &&
            failedBed(std::make_shared<RegularGridSeabedField>(0,0,1,1,2,2,std::vector<double>(4,c.seabed_z))),
            "solver accepted mismatched or gridded bed through C++ API");
    for (double speed:{.3,-.6}) {
        auto k=c;
        k.payout_speed=speed;
        auto initial=makePayoutRetrievalInitialState(k);
        auto run=make(k,initial);
        for (;;) {
            const auto before=run.state();
            auto res=run.step();
            if (res.status!=SolverStatus::Ok) {
                require(res.message.find("8C-1")!=std::string::npos &&
                    run.state().time==before.time && run.state().rest_length==before.rest_length &&
                    run.state().node_id==initial.node_id && run.diagnostics().topology_event_count==0,
                    "unverified wet crossing did not roll back");
                break;
            }
            require(run.state().time<k.t_end,"unverified wet crossing was permitted");
        }
    }
}
}

int main(int argc,char** argv) {
    try {
        require(argc==3,"provide F08 case.json and check");
        auto c=load(argv[1]);
        std::string mode=argv[2];
        if (mode=="deep") deepBed(c);
        else if (mode=="guards") guards(c);
        else if (mode=="cycle") {
            auto a=contactCycle(c);
            c.dt*=.5;
            auto b=contactCycle(c);
            require(std::abs(a.touch-b.touch)<.002 && std::abs(a.lift-b.lift)<.002 &&
                    std::abs(a.penetration-b.penetration)<.05*b.penetration,
                    "touch/lift or maximum penetration is time-step sensitive");
        } else throw std::runtime_error("unknown F08 check");
        return 0;
    } catch (const std::exception& e) { std::cerr<<e.what()<<'\n'; return 1; }
}
