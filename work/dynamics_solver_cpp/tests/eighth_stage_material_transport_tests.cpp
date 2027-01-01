#include <cmath>
#include <cstdlib>
#include <iostream>
#include <memory>
#include <stdexcept>
#include <string>

#include "dynamics_solver/dynamics_solver.h"
#include "dynamics_solver/model/line_inertia.h"
#include "dynamics_solver/model/der_axial_model.h"
#include "dynamics_solver/model/fixed_length_topology.h"
#include "dynamics_solver/model/payout_retrieval_topology.h"
#include "dynamics_solver/model/uniform_property_field.h"
#include "dynamics_solver/physics/basic_force_models.h"
#include "dynamics_solver/physics/constant_environment_field.h"
#include "dynamics_solver/physics/fixed_tow_point_boundary.h"
#include "dynamics_solver/time/imex_axial.h"
#include "dynamics_solver/time/block_tridiagonal_solver.h"

using namespace dynamics_solver;
namespace {
void check(bool ok, const char* message) {
    if (!ok) { std::cerr << message << '\n'; std::exit(1); }
}
void near(double a, double b, const char* message, double tol = 1e-9) {
    if (!std::isfinite(a) || !std::isfinite(b) || std::abs(a - b) > tol) {
        std::cerr << a << " != " << b << ' '; check(false, message);
    }
}
void near(Vec3 a, Vec3 b, const char* message, double tol = 1e-9) { near((a-b).norm(), 0.0, message, tol); }

SolverCase config() {
    SolverCase c;
    c.line_length = 3.0; c.ds = 0.5; c.dt = 0.0025; c.t_end = 0.1; c.max_steps = 200000;
    c.element_model = ElementModelKind::DerAxial;
    c.integrator = IntegratorKind::ImexAxial;
    c.topology = TopologyMode::PayoutRetrieval;
    c.payout_material_transport_enabled = true;
    c.payout_event_substepping_enabled = true;
    c.payout_initial_first_edge_length = 0.25;
    c.payout_min_first_edge_length = 0.25;
    c.payout_speed = 0.05;
    c.line.mass_per_length = 0.5; c.line.EA = 10000.0;
    c.line.wet_weight_per_length = 0.0; c.line.damping_per_length = 0.0;
    c.line.Cd_n = c.line.Cd_t = 0.0;
    return c;
}
DynamicsSolver solver(SolverCase c, SimulationState state) {
    ForceAssembler f;
    f.addModel(std::make_unique<WetWeightForce>());
    f.addModel(std::make_unique<LinearDampingForce>());
    f.addModel(std::make_unique<MorisonDragForce>());
    std::unique_ptr<LineTopology> topology;
    if (c.topology == TopologyMode::PayoutRetrieval) topology = std::make_unique<PayoutRetrievalTopology>();
    else topology = std::make_unique<FixedLengthTopology>();
    return DynamicsSolver(c, std::move(state), std::move(topology), std::make_unique<UniformPropertyField>(),
        std::make_unique<ConstantEnvironmentField>(Vec3{}), std::make_unique<FixedTowPointBoundary>(c.tow_point_position),
        std::make_unique<DerAxialModel>(), std::make_unique<ImexAxialIntegrator>(), std::move(f));
}

void testTransportIdentities() {
    auto c = config();
    c.payout_speed = 0.3;
    c.payout_speed_time_function.kind = LoadTimeFunctionKind::Ramp;
    c.payout_speed_time_function.ramp_t0 = 0; c.payout_speed_time_function.ramp_t1 = 1;
    c.payout_speed_time_function.ramp_start_scale = 0;
    c.payout_speed_time_function.ramp_end_scale = 1;
    auto s = makePayoutRetrievalInitialState(c);
    s.time = 0.4;
    for (std::size_t i = 0; i < s.nodeCount(); ++i) {
        const double q = static_cast<double>(i);
        s.position[i] = {0.2 + q * 0.3, 0.1 * q, -0.2 * q};
        s.velocity[i] = {0.13 + 0.04 * q, 0.06 * q, -0.1};
        s.acceleration[i] = {-0.05, 0.03 * q, 0.12};
    }
    const double u = payoutInstantaneousSpeed(c, s.time), du = payoutSpeedDerivative(c, s.time);
    near(u, 0.12, "ramp material speed"); near(du, 0.3, "ramp material acceleration");
    const double h = 1e-4;
    auto shifted = [&](double dt) {
        auto t = s; t.time += dt; t.rest_length[0] += u*dt + 0.5*du*dt*dt;
        for (std::size_t i = 0; i < s.nodeCount(); ++i) {
            t.position[i] += s.velocity[i]*dt + s.acceleration[i]*(0.5*dt*dt);
            t.velocity[i] += s.acceleration[i]*dt;
        }
        return t;
    };
    const auto plus = shifted(h), minus = shifted(-h);
    const auto p0 = integrateMaterialMoments(c, s, s.time);
    const auto pp = integrateMaterialMoments(c, plus, plus.time);
    const auto pm = integrateMaterialMoments(c, minus, minus.time);
    const auto m = assembleLineInertia(c, s, s.time);
    const auto ma = m.apply(s.acceleration);
    Vec3 force{}; double power = 0;
    for (std::size_t i = 0; i < s.nodeCount(); ++i) {
        const Vec3 fi = ma[i] + m.transport[i];
        force += fi;
        power += dot(i == 0 ? inletMaterialVelocity(c,s,s.time) : s.velocity[i], fi);
    }
    const auto v0 = inletMaterialVelocity(c,s,s.time);
    near((pp.momentum-pm.momentum)*(0.5/h), force + v0*(c.line.mass_per_length*u),
         "moving-domain momentum derivative includes inlet flux", 1e-8);
    near((pp.kinetic_energy-pm.kinetic_energy)/(2*h), power+0.5*c.line.mass_per_length*u*v0.norm2(),
         "moving-domain kinetic power identity", 1e-8);
    for (double fraction : {0.0, 0.2, 0.6, 1.0}) {
        const double sigma = fraction * s.rest_length[0];
        auto material_position = [&](const SimulationState& t, double dt) {
            const double eta = (sigma + u*dt + 0.5*du*dt*dt) / t.rest_length[0];
            return t.position[0]*(1-eta) + t.position[1]*eta;
        };
        const Vec3 fd = (material_position(plus,h) + material_position(minus,-h) -
                         material_position(s,0)*2.0)*(1/(h*h));
        const Vec3 g = m.transport[0]*(3.0/(c.line.mass_per_length*s.rest_length[0]));
        near(fd, s.acceleration[0]*(1-fraction)+s.acceleration[1]*fraction+g*(1-fraction),
             "material acceleration finite difference", 1e-7);
    }
    near(p0.mass, c.line.mass_per_length*s.payout_deployed_length, "integrated material mass");
}

void testPureReleaseConservation() {
    for (double u : {0.0, 0.05, 0.3}) {
        auto c = config(); c.payout_speed = u;
        auto s = makePayoutRetrievalInitialState(c);
        s.rest_length[0] = 0.75;
        s.position[0] = {0.1,-0.2,0.4}; s.position[1] = {0.7,0.25,-0.05};
        s.velocity[0] = {0.1,0.2,-0.3}; s.velocity[1] = {-0.2,0.4,0.7};
        const auto before = integrateMaterialMoments(c,s,0);
        PayoutRetrievalTopology topology;
        check(topology.updateActiveSet(c,s,0), "stage pure remesh");
        check(topology.finalizeStep(c,s,0), "pure remesh executes");
        const auto after = integrateMaterialMoments(c,s,0);
        near(after.mass,before.mass,"pure release mass");
        near(after.momentum,before.momentum,"pure release material momentum");
        near(after.kinetic_energy,before.kinetic_energy,"pure release consistent kinetic energy");
    }
}

void testZeroSpeedConsistentRegression(bool water=false) {
    auto c = config(); c.payout_speed = 0; c.line.wet_weight_per_length = 1;
    c.line.added_mass_enabled=water;
    auto state = makePayoutRetrievalInitialState(c);
    auto moving = solver(c,state);
    c.topology = TopologyMode::FixedLength; c.payout_material_transport_enabled = false;
    c.consistent_mass_enabled = true;
    c.imex_axial_nonlinear_enabled = true;
    auto fixed = solver(c,state);
    while (moving.state().time < c.t_end-1e-12) {
        check(moving.step().status == SolverStatus::Ok, "u=0 moving solve");
        check(fixed.step().status == SolverStatus::Ok, "u=0 fixed solve");
    }
    for (std::size_t i=0; i<state.nodeCount(); ++i) {
        near(moving.state().position[i],fixed.state().position[i],"u=0 same mass discretization positions");
        near(moving.state().velocity[i],fixed.state().velocity[i],"u=0 same mass discretization velocity");
    }
}

void testWaterMassAndInlet() {
    auto c=config();
    c.line_length=c.ds=1.; c.payout_initial_first_edge_length=.5;
    c.line.added_mass_enabled=true; c.line.diameter=.05; c.bidirectional_transport_enabled=true;
    auto s=makePayoutRetrievalInitialState(c);
    const Vec3 t=normalized(Vec3{1,2,2}), n=normalized(Vec3{-2,1,0});
    const double L=s.rest_length[0], displaced=std::acos(-1.)*.25*.05*.05*1025.;
    s.position[1]=t*L;
    s.velocity[0]=t*.07; s.velocity[1]=t*.12+n*.3;
    const std::vector<Vec3> acceleration={t*.3+n*.8,t*(-.2)+n*.5};
    for (double cat:{0.,.25}) {
        c.line.Ca_t=cat; UniformPropertyField{}.updateEdgeProperties(c,s);
        auto J=[&](Vec3 x) { return t*(dot(x,t)*cat*displaced)+n*(dot(x,n)*displaced); };
        auto H=[&](Vec3 x) { return x*c.line.mass_per_length+J(x); };
        for (double u:{-.05,0.,.05}) {
            c.payout_speed=u;
            const auto M=assembleLineInertia(c,s,0.);
            const auto p=M.apply(acceleration);
            near(p[0],H(acceleration[0]*2.+acceleration[1])*(L/6),"consistent near block");
            near(p[1],H(acceleration[0]+acceleration[1]*2.)*(L/6),"consistent far block");
            const Vec3 g=(s.velocity[1]-s.velocity[0])*(2*u/L)-t*(2*u*u/L);
            near(M.transport[0],H(g)*(L/3),"inlet transport includes water");
            near(M.transport[1],H(g)*(L/6),"adjacent transport includes water");
            // Uniform force density 1 N/m; both free ends must have the same acceleration.
            if (u==0.) for (Vec3 dir:{t,n}) {
                auto a=M.acceleration(s,{dir*(L/2),dir*(L/2)});
                const double density=.5+displaced*(dot(dir,t)>.9 ? cat : 1.);
                for (auto x:a) near(x,dir*(1./density),"uniform line acceleration");
            }
            const auto w=sampleConsistentWaterInertia(c,s,0.,&acceleration);
            const Vec3 v=s.velocity[0]+t*u, z=s.velocity[1];
            near(w.momentum,J(v+z)*(L/2),"water momentum uses inlet material speed");
            near(w.kinetic_energy,L/6*(dot(v,J(v))+dot(v,J(z))+dot(z,J(z))),"water energy");
            near(w.inertial_load[1],J(acceleration[0]+g+acceleration[1]*2.)*(L/6),"water load");
            const auto material=integrateMaterialMoments(c,s,0.);
            near(material.mass,.5*L,"water is not cable mass");
            near(material.momentum,(v+z)*(.5*L/2),"material momentum excludes water");
        }
    }
    c.line.Ca_t=.25; c.payout_speed=.4;
    c.payout_speed_time_function.kind=LoadTimeFunctionKind::Ramp;
    c.payout_speed_time_function.ramp_t0=0.; c.payout_speed_time_function.ramp_t1=2.;
    c.payout_speed_time_function.ramp_start_scale=0.; c.payout_speed_time_function.ramp_end_scale=1.;
    const double u=.2, udot=.2;
    const Vec3 g=(s.velocity[1]-s.velocity[0])*(2*u/L)+t*(udot-2*u*u/L);
    const Vec3 hg=g*.5+t*(.25*displaced*dot(g,t))+n*(displaced*dot(g,n));
    near(assembleLineInertia(c,s,1.).transport[0],hg*(L/3),"nonzero reel acceleration with added water");
}

// At a frozen event the exact material velocity is b+d*s, including at the
// inlet where it differs from the velocity of the fixed geometric endpoint.
void testWaterEvents() {
    const Vec3 t=normalized(Vec3{1,2,2}), n=normalized(Vec3{-2,1,0});
    const Vec3 d=t*.10+n*.16;
    constexpr double stretch=1.0002, L=1.25, tol=1e-12;
    double max_dp=0, max_dk=0;
    for (double cat:{0.,.25}) for (double u:{-.05,0.,.05}) {
        auto c=config();
        c.bidirectional_transport_enabled=c.line.added_mass_enabled=c.water_collinear_events_enabled=true;
        c.line_length=1.; c.payout_speed=u; c.line.diameter=.05; c.line.Ca_n=1.; c.line.Ca_t=cat;
        auto s=makePayoutRetrievalInitialState(c);
        s.rest_length[0]=.75;
        const Vec3 b=t*(stretch*u);
        for (std::size_t i=0;i<s.nodeCount();++i) {
            s.s[i]=i==0 ? 0. : .75+(i-1)*.50;
            s.position[i]=c.tow_point_position+t*(stretch*s.s[i]);
            s.velocity[i]=i==0 ? Vec3{} : b+d*s.s[i];
        }
        s.payout_deployed_length=L; s.payout_first_edge_rest_length=.75;
        s.markKinematicsDirty();
        UniformPropertyField{}.updateEdgeProperties(c,s);
        const auto coarse=s;
        const double j=1025.*std::acos(-1.)*.25*.05*.05, m=c.line.mass_per_length;
        auto J=[&](Vec3 v){ return (t*(cat*dot(t,v))+n*dot(n,v))*j; };
        const Vec3 pm=(b+d*(L/2))*(m*L), pw=J(b+d*(L/2))*L;
        const double km=.5*m*L*(b.norm2()+L*dot(b,d)+L*L*d.norm2()/3);
        const double kw=.5*L*(dot(b,J(b))+L*dot(b,J(d))+L*L*dot(d,J(d))/3);
        auto audit=[&](const SimulationState& v) {
            const auto body=integrateMaterialMoments(c,v,0.);
            const auto water=sampleConsistentWaterInertia(c,v,0.);
            near(body.mass,m*L,"event structural mass",tol);
            near(body.momentum,pm,"event structural P",tol); near(body.kinetic_energy,km,"event structural K",tol);
            near(water.momentum,pw,"event transverse/axial water P",tol); near(water.kinetic_energy,kw,"event water K",tol);
        };
        audit(s);
        auto atThreshold=[&](bool release) {
            auto trigger=c; trigger.payout_speed=release ? .05 : -.05;
            PayoutRetrievalTopology topology;
            check(topology.stageStartEvent(trigger,s,.01),"stage threshold test");
            const auto old=sampleConsistentWaterInertia(c,s,0.);
            check(topology.finalizeStep(c,s,0.),"execute frozen water event");
            audit(s);
            const auto now=sampleConsistentWaterInertia(c,s,0.);
            max_dp=std::max(max_dp,(now.momentum-old.momentum).norm());
            max_dk=std::max(max_dk,std::abs(now.kinetic_energy-old.kinetic_energy));
        };
        atThreshold(true);
        check(s.nodeCount()==coarse.nodeCount()+1,"release adds one node");
        near(s.rest_length[0],.25,"near child length"); near(s.rest_length[1],.50,"far child length");
        near(s.velocity[1],b+d*.25,"new node material velocity",tol);
        // Fine consistent mass restricted to the old nodal basis is exactly
        // the coarse matrix. Try independent vectors in all three directions.
        auto oldM=assembleLineInertia(c,coarse,0.), newM=assembleLineInertia(c,s,0.);
        for (std::size_t i=0;i<coarse.nodeCount();++i) for (Vec3 axis:{t,n,cross(t,n)}) {
            std::vector<Vec3> a(coarse.nodeCount()); a[i]=axis;
            auto fine=a; fine.insert(fine.begin()+1,a[0]*(2./3)+a[1]*(1./3));
            auto coarseF=oldM.apply(a), fineF=newM.apply(fine);
            near(coarseF[0],fineF[0]+fineF[1]*(2./3),"near restricted mass",tol);
            near(coarseF[1],fineF[2]+fineF[1]*(1./3),"far restricted mass",tol);
            near(coarseF[2],fineF[3],"unchanged downstream mass",tol);
        }
        if (u!=0.) {
            auto run=solver(c,u>0 ? coarse : s);
            const auto step=run.step();
            if (step.status!=SolverStatus::Ok) std::cerr<<step.message<<'\n';
            check(step.status==SolverStatus::Ok,"solver accepts frozen water event");
            const auto& e=run.diagnostics();
            check(e.topology_event_count==1 && e.topology_event_time==0. &&
                  e.last_topology_event_kind==(u>0 ? TopologyEventKind::PayoutRelease : TopologyEventKind::Retrieval),
                  "solver records correct water event");
            near(e.topology_event_momentum_before,pm+pw,"total consistent momentum",tol);
            near(e.topology_event_kinetic_energy_before,km+kw,"total consistent energy",tol);
            near(e.topology_event_inertial_mass_before,L*(m+j*(2+cat)/3),"trace-equivalent inertia",tol);
            near(e.topology_event_material_mass_jump,0.,"mass jump",tol);
            near(e.topology_event_water_momentum_jump,Vec3{},"water P jump",tol);
            near(e.topology_event_water_kinetic_energy_jump,0.,"water K jump",tol);
            near(e.topology_event_momentum_after,pm+pw,"remapped total momentum",tol);
            near(e.topology_event_kinetic_energy_after,km+kw,"remapped total energy",tol);
        }
        if (u<0. && cat>0.) {
            for (int mode=0;mode<6;++mode) {
                auto bad=c; auto v=s; const char* reason="collinear";
                if (mode==0) v.position[1]+=n*.01;
                if (mode==1) v.position[1]=v.position[2]+t*.05;
                if (mode==2) { v.position[1]+=t*.01; reason="stretches"; }
                if (mode==3) { v.velocity[1]+=n*.01; reason="non-affine"; }
                if (mode==4) { bad.retrieval_merge_policy=RetrievalMergePolicy::AdaptiveArc; reason="direct retrieval"; }
                if (mode==5) { bad.payout_speed=-u; bad.release_split_policy=ReleaseSplitPolicy::LoadBalanced;
                               v=coarse; reason="equal-tension"; }
                v.markKinematicsDirty();
                auto run=solver(bad,v); const auto step=run.step();
                check(step.status!=SolverStatus::Ok && step.message.find(reason)!=std::string::npos,"unsupported water remesh reason");
                check(run.state().time==0. && run.state().node_id==v.node_id && run.state().rest_length==v.rest_length &&
                      run.diagnostics().topology_event_count==0,"rejected event rolls back");
            }
        }
        atThreshold(false);
        check(s.node_id==coarse.node_id && s.rest_length==coarse.rest_length,"round trip restores mesh and material IDs");
        for (std::size_t i=0;i<s.nodeCount();++i) {
            near(s.position[i],coarse.position[i],"round trip geometry",tol);
            near(s.velocity[i],coarse.velocity[i],"round trip velocity",tol);
        }
        if (cat==.25 && u==.05) std::cout<<"water_P_norm="<<pw.norm()<<" water_K="<<kw<<" structural_K="<<km<<'\n';
    }
    std::cout<<"max_frozen_water_delta_P="<<max_dp<<" max_frozen_water_delta_K="<<max_dk<<'\n';
}

void testWaterLimits() {
    for (double u:{-.05,.05}) {
        auto c=config(); c.payout_speed=u; c.bidirectional_transport_enabled=true;
        c.payout_initial_first_edge_length=.4; c.line.wet_weight_per_length=1.;
        auto s=makePayoutRetrievalInitialState(c);
        auto baseline=solver(c,s);
        c.line.added_mass_enabled=true; c.line.Ca_n=c.line.Ca_t=0.;
        auto zero=solver(c,s);
        check(zero.run().status==SolverStatus::Ok && baseline.run().status==SolverStatus::Ok,"Ca=0 run");
        for (size_t i=0;i<s.nodeCount();++i) {
            near(zero.state().velocity[i],baseline.state().velocity[i],"Ca=0 velocity");
            near(zero.state().position[i],baseline.state().position[i],"Ca=0 position");
        }
        near(zero.diagnostics().consistent_water_kinetic_energy,0.,"Ca=0 water energy");
        c.line.Ca_n=1.; c.payout_speed=u>0 ? 1. : -1.; c.line.EA=0.;
        c.dt=.01; c.t_end=.6;
        auto guarded=solver(c,makePayoutRetrievalInitialState(c));
        while (guarded.state().time<c.t_end) {
            auto prev=guarded.state();
            const auto step=guarded.step();
            if (step.status==SolverStatus::Ok) continue;
            check(step.message.find("8C-1")!=std::string::npos,"unexpected rejection");
            check(prev.time>0 && prev.time==guarded.state().time && prev.node_id==guarded.state().node_id &&
                  prev.rest_length==guarded.state().rest_length && guarded.diagnostics().topology_event_count==0,
                  "failed crossing must preserve last accepted state");
            break;
        }
        check(guarded.state().time<c.t_end,"unverified water crossing accepted");
    }
}

void testWaterStructuralBudget() {
    auto c=config();
    c.line_length=c.ds=1.; c.payout_initial_first_edge_length=1.; c.payout_speed=0.;
    c.line.wet_weight_per_length=1.; c.line.EA=0.; c.line.diameter=.05;
    c.line.added_mass_enabled=true; c.line.Ca_n=c.line.Ca_t=1.;
    // Isotropic water inertia stays constant while the edge rotates. For one
    // pinned end, free-end wet load is wL/2 and consistent mass is (m+j)L/3.
    const double j=1025.*std::acos(-1.)*.25*.05*.05, m=c.line.mass_per_length;
    auto run=solver(c,makePayoutRetrievalInitialState(c));
    check(run.run().status==SolverStatus::Ok,"analytical water budget run");
    const double v=-1.5*c.t_end/(m+j);
    near(run.state().velocity[1].z,v,"consistent free-end acceleration");
    const auto& d=run.diagnostics();
    near(d.material_momentum,Vec3{0,0,.5*m*v},"structural momentum only");
    near(d.material_energy,m*v*v/6.,"structural energy only");
    near(d.consistent_water_momentum,Vec3{0,0,.5*j*v},"effective water momentum");
    near(d.consistent_water_kinetic_energy,j*v*v/6.,"effective water kinetic energy");
    near(d.material_momentum_balance_error,0.,"structural impulse including water reaction");
    near(d.material_energy_balance_error,0.,"structural work including water reaction");
    c.topology=TopologyMode::FixedLength; c.consistent_mass_enabled=true; c.payout_material_transport_enabled=false;
    auto fixed=solver(c,makeFixedLengthInitialState(c));
    check(fixed.run().status==SolverStatus::Ok,"linear fixed consistent water run");
    near(fixed.state().velocity[1].z,v,"linear fixed consistent free-end acceleration");
    near(fixed.diagnostics().consistent_water_kinetic_energy,j*v*v/6.,"linear fixed water energy");
}

void testMultipleReleaseAndBalance() {
    auto c = config(); c.t_end = 31; c.line.wet_weight_per_length = 1; c.line.damping_per_length = 2;
    auto run = solver(c,makePayoutRetrievalInitialState(c));
    int events = 0;
    while (run.state().time < c.t_end-1e-12) {
        check(run.step().status == SolverStatus::Ok,"multiple release solve");
        const auto& d = run.diagnostics();
        if (d.topology_event_count != events) {
            events = d.topology_event_count;
            near(d.topology_event_material_momentum_jump,Vec3{},"multiple release momentum",1e-10);
            near(d.topology_event_material_kinetic_energy_jump,0,"multiple release kinetic energy",1e-10);
            near(d.topology_event_first_strain_rate_after,d.topology_event_first_strain_rate_before,"event rate",1e-8);
        }
        check(std::isfinite(d.material_energy_balance_error),"finite energy balance");
    }
    check(events==3,"three material releases");
    check(run.diagnostics().material_momentum_balance_error < 0.02,
          "multiple release integrated momentum balance");
    check(std::abs(run.diagnostics().material_energy_balance_error) < 0.02,
          "multiple release integrated energy balance");
}

void testUnsupportedModesFail() {
    for (int kind=0;kind<7;++kind) {
        auto c=config();
        if (kind==0) { c.line.added_mass_enabled=true; c.current_velocity={.1,0,0}; c.water_collinear_events_enabled=true; }
        if (kind==1) c.seabed_enabled=true;
        if (kind==2) c.line.EI=1;
        if (kind==3) c.payout_event_residual_smoothing_enabled=true;
        if (kind==4) c.integrator=IntegratorKind::SemiImplicitEuler;
        if (kind==5) c.payout_speed=-0.1;
        if (kind==6) { c.payout_speed_time_function.kind=LoadTimeFunctionKind::Sinusoidal;
            c.payout_speed_time_function.sinusoidal_offset=0; c.payout_speed_time_function.sinusoidal_amplitude=1; }
        bool rejected=false;
        try { validateLineInertia(c); } catch (const std::invalid_argument&) { rejected=true; }
        check(rejected,"unsupported material transport combination must fail explicitly");
    }
}

void testWithinStepTensionActivation() {
    for (bool consistent : {false,true}) {
        for (double direction : {-1.0,1.0}) {
            auto c=config(); c.topology=TopologyMode::FixedLength;
            c.payout_material_transport_enabled=false; c.imex_axial_nonlinear_enabled=true;
            c.consistent_mass_enabled=consistent; c.line_length=1; c.ds=1; c.dt=.01; c.t_end=.01;
            c.line.mass_per_length=1; c.line.EA=1000;
            auto s=makeFixedLengthInitialState(c);
            const double x0=1-direction*.01, v0=direction*2;
            s.position[1].x=x0; s.velocity[1].x=v0; s.markKinematicsDirty();
            auto run=solver(c,s);
            check(run.step().status==SolverStatus::Ok,"tension active-set solve");
            const double m=consistent ? 1.0/3.0 : .5;
            const double dx=direction>0 ? (m*v0*c.dt-c.line.EA*c.dt*c.dt*(x0-1))/(m+c.line.EA*c.dt*c.dt) : v0*c.dt;
            near(run.state().position[1].x,x0+dx,"backward Euler slack-taut analytical root",1e-10);
            near(run.state().tension[0],direction>0 ? c.line.EA*(x0+dx-1) : 0,"end-step tension",1e-8);
        }
    }
}

void testAxialTangent() {
    for (double length : {0.8, 1.2}) {
        auto c = config();
        c.line_length = 1.0;
        c.ds = 1.0;
        c.compression = CompressionMode::LinearCompressionAllowed;
        auto state = makeFixedLengthInitialState(c);
        UniformPropertyField properties;
        properties.updateEdgeProperties(c, state);
        state.position[1] = {length, 0.1, -0.1};
        state.markKinematicsDirty();
        DerAxialModel model;
        std::vector<AxialImplicitBlock> blocks;
        model.assembleAxialImplicitBlocks(c, state, blocks);
        check(blocks.size() == 1, "one axial tangent block");
        const auto& block = blocks[0];
        const Mat3 stiffness =
            outerProduct(block.direction, block.direction, block.stiffness - block.geometric_stiffness) +
            Mat3::identity(block.geometric_stiffness);
        const Vec3 direction{0.2, -0.3, 0.4};
        const double h = 1e-6;
        auto force = [&](double offset) {
            auto shifted = state;
            shifted.position[1] += direction * offset;
            shifted.markKinematicsDirty();
            ForceBuffer buffer;
            buffer.resize(2);
            model.addExplicitInternalForces(c, shifted, buffer);
            return buffer.values[1];
        };
        near((force(h) - force(-h)) * (0.5 / h), stiffness * direction * -1.0,
             "axial tangent includes signed geometric stiffness", 1e-5);
    }
}

void testTranslatedNonlinearSolve() {
    for (bool consistent : {false, true}) {
        auto c = config();
        c.topology = TopologyMode::FixedLength;
        c.payout_material_transport_enabled = false;
        c.imex_axial_nonlinear_enabled = true;
        c.consistent_mass_enabled = consistent;
        c.line_length = c.ds = 1.0;
        c.dt = 0.0001; c.t_end = 0.1;
        c.line.mass_per_length = 1.0; c.line.wet_weight_per_length = 0.1;
        auto origin = solver(c, makeFixedLengthInitialState(c));
        check(origin.run().status == SolverStatus::Ok, "origin nonlinear solve");
        check(origin.state().position[1].z < -0.0004, "gravity must produce sag");
        for (Vec3 offset : {Vec3{1e6, 0, 0}, Vec3{-1e6, 1e6, -1e6}}) {
            c.tow_point_position = offset;
            auto translated = solver(c, makeFixedLengthInitialState(c));
            check(translated.run().status == SolverStatus::Ok, "translated nonlinear solve");
            near(translated.state().position[1] - offset, origin.state().position[1],
                 "translation invariant position", 2e-7);
            near(translated.state().velocity[1], origin.state().velocity[1],
                 "translation invariant velocity (global coordinate quantization)", 3e-6);
            near(translated.state().tension[0], origin.state().tension[0],
                 "translation invariant tension (global coordinate quantization)", 1e-4);
        }
    }
}

void testOverlappingMaterialEvents() {
    auto c = config(); c.payout_speed = 1; c.t_end = 2;
    auto run = solver(c, makePayoutRetrievalInitialState(c));
    int events = 0;
    while (run.state().time < c.t_end) {
        check(run.step().status == SolverStatus::Ok, "overlapping material event solve");
        if (run.diagnostics().topology_event_count != events) {
            ++events;
            near(run.diagnostics().topology_event_time, 0.5 * events, "exact repeated material event", 1e-10);
            near(run.state().rest_length[0], 0.25, "no overshoot in released first edge", 1e-10);
            near(run.diagnostics().topology_event_material_momentum_jump, Vec3{},
                 "overlapping releases preserve material momentum", 1e-10);
        }
    }
    check(events == 4, "four releases including final time");
}

double uniformTransportError(double dt) {
    auto c=config(); c.payout_speed=.1; c.dt=dt; c.t_end=.5;
    auto s=makePayoutRetrievalInitialState(c);
    for (std::size_t i=1;i<s.nodeCount();++i) s.velocity[i]={c.payout_speed,0,0};
    auto run=solver(c,s);
    while (run.state().time<c.t_end-1e-12) check(run.step().status==SolverStatus::Ok,"uniform material transport");
    double error=0;
    for (std::size_t i=1;i<s.nodeCount();++i) {
        error=std::max(error,(run.state().position[i]-s.position[i]-Vec3{c.payout_speed*c.t_end,0,0}).norm());
    }
    check(error<2e-5,"uniform flow manufactured-solution error");
    check(run.diagnostics().material_momentum_balance_error<2e-5,"uniform flow momentum balance");
    return error;
}

void runMeshStudy() {
    std::cout << "ds,initial_deployed_length,event_time,event_tension,peak,increment,momentum_error,energy_error\n";
    for (double ds : {.5,.25,.125}) {
        auto c=config(); c.ds=ds; c.payout_initial_first_edge_length=ds/2;
        c.payout_min_first_edge_length=ds/2; c.dt=.00125*ds/.5;
        c.payout_event_step_safety_factor=.175; c.t_end=11.1;
        c.line_length=ds*(1+std::ceil((2.75-ds/2)/ds));
        c.line.wet_weight_per_length=1; c.line.damping_per_length=2;
        c.line.diameter=.05; c.line.Cd_n=1.2; c.line.Cd_t=.05;
        c.payout_speed_time_function.kind=LoadTimeFunctionKind::Ramp;
        c.payout_speed_time_function.ramp_t0=0; c.payout_speed_time_function.ramp_t1=2;
        c.payout_speed_time_function.ramp_start_scale=0; c.payout_speed_time_function.ramp_end_scale=1;
        auto s=makePayoutRetrievalInitialState(c);
        double total=0; for (double L:s.rest_length) total+=L;
        s.rest_length.back()-=total-2.75;
        double arc=0;
        for (std::size_t i=0;i<s.nodeCount();++i) {
            s.s[i]=arc; s.position[i]={arc,0,0};
            const double rep=.5*((i>0?s.rest_length[i-1]:0)+(i<s.edgeCount()?s.rest_length[i]:0));
            const double m=c.line.mass_per_length*rep;
            s.representative_length[i]=rep; s.mass_inertia[i]=s.mass_gravity[i]=m;
            s.inverse_mass[i]=1/m; s.mass_matrix[i]=Mat3::identity(m); s.inverse_mass_matrix[i]=Mat3::identity(1/m);
            if (i<s.edgeCount()) arc+=s.rest_length[i];
        }
        s.payout_deployed_length=arc; s.markKinematicsDirty();
        auto run=solver(c,s);
        double at_event=0, peak=0, event_time=-1;
        while (run.state().time<c.t_end-1e-12) {
            check(run.step().status==SolverStatus::Ok,"mesh-study solve");
            const auto& st=run.state();
            if (std::abs(st.payout_last_topology_event_time-11)<1e-7) {
                if (event_time<0) { event_time=st.payout_last_topology_event_time; at_event=st.tension[0]; }
                peak=std::max(peak,st.tension[0]);
            }
        }
        check(event_time>0,"mesh-study common material-length event");
        std::cout << ds << ",2.75," << event_time << ',' << at_event << ',' << peak << ',' << peak-at_event << ','
                  << run.diagnostics().material_momentum_balance_error << ',' << run.diagnostics().material_energy_balance_error << '\n';
    }
}
} // namespace
int main(int argc, char** argv) {
    if (argc>1 && std::string(argv[1])=="--water-events") { testWaterEvents(); return 0; }
    if (argc>1 && std::string(argv[1])=="--water") {
        testWaterMassAndInlet(); testZeroSpeedConsistentRegression(true); testWaterLimits(); testWaterStructuralBudget();
        std::cout<<"8c1_added_mass_ok\n"; return 0;
    }
    if (argc>1 && std::string(argv[1])=="--mesh-scan") { runMeshStudy(); return 0; }
    testTransportIdentities(); testPureReleaseConservation(); testZeroSpeedConsistentRegression();
    testMultipleReleaseAndBalance(); testUnsupportedModesFail();
    testWithinStepTensionActivation();
    testAxialTangent();
    testTranslatedNonlinearSolve();
    testOverlappingMaterialEvents();
    const double coarse=uniformTransportError(.0025), fine=uniformTransportError(.00125);
    check(fine<0.7*coarse+1e-10,"uniform transport converges under time refinement");
    std::cout << "eighth_stage_material_transport_tests_ok\n";
}
