#pragma once

#include "dynamics_solver/model/der_axial_bending_model.h"
#include "dynamics_solver/model/line_inertia.h"
#include "dynamics_solver/model/payout_retrieval_topology.h"
#include "dynamics_solver/model/uniform_property_field.h"
#include "dynamics_solver/time/imex_axial.h"
#include <algorithm>
#include <cmath>
#include <filesystem>
#include <fstream>
#include <iomanip>
#include <numeric>
#include <stdexcept>

namespace dynamics_solver::f09_band {

inline SimulationState refine(const SimulationState& a,int parts){
    if(parts==1) return a;
    auto b=a;
    b.resizeNodes(a.nodeCount()+parts-1);
    b.resizeEdges(b.nodeCount()-1);
    b.initial_node_count=a.initial_node_count;
    b.next_node_id=a.next_node_id;
    for(size_t i=0;i<b.nodeCount();++i){
        const bool inserted=i>1 && i<=size_t(parts);
        const size_t j=inserted?1:i<=1?i:i-(parts-1);
        if(inserted){
            const double f=(i-1)/double(parts);
            auto interp=[&](const auto& v){return v[j]+(v[j+1]-v[j])*f;};
            b.s[i]=interp(a.s); b.position[i]=interp(a.position);
            b.velocity[i]=interp(a.velocity); b.acceleration[i]=interp(a.acceleration);
            b.node_id[i]=b.next_node_id++;
        }else{
            b.s[i]=a.s[j]; b.node_id[i]=a.node_id[j]; b.position[i]=a.position[j];
            b.velocity[i]=a.velocity[j]; b.acceleration[i]=a.acceleration[j];
            b.active[i]=a.active[j]; b.constrained[i]=a.constrained[j];
            b.constrained_displacement[i]=a.constrained_displacement[j];
            b.constrained_step_acceleration[i]=a.constrained_step_acceleration[j];
        }
        if(i<b.edgeCount()){
            b.edge_i[i]=int(i); b.edge_j[i]=int(i+1);
            b.rest_length[i]=(i>=1 && i<=size_t(parts))?a.rest_length[1]/parts:a.rest_length[j];
        }
    }
    return b;
}

struct Frozen { MaterialMoments m; double eb=0.,ea=0.; Vec3 left{},right{},projectedLeft{},projectedRight{}; };
inline Frozen frozen(const SolverCase& c,SimulationState& s,int parts){
    UniformPropertyField{}.updateEdgeProperties(c,s);
    s.markKinematicsDirty();
    ForceBuffer f; f.resize(s.nodeCount()); f.clear();
    DerAxialBendingModel{}.addExplicitInternalForces(c,s,f);
    Frozen v; v.m=integrateMaterialMoments(c,s,s.time); v.left=f.values[1]; v.right=f.values[1+parts];
    v.projectedLeft=v.left; v.projectedRight=v.right;
    // Virtual work on the two original endpoint DOFs of the material patch.
    for(int j=1;j<parts;++j){
        const double t=double(j)/parts;
        v.projectedLeft+=f.values[1+j]*(1.-t); v.projectedRight+=f.values[1+j]*t;
    }
    for(size_t i=0;i<s.edgeCount();++i){
        v.ea+=.5*s.tension[i]*s.strain[i]*s.rest_length[i];
        if(i) v.eb+=.125*(s.edge_EI[i-1]+s.edge_EI[i])*(s.rest_length[i-1]+s.rest_length[i])*s.curvature[i]*s.curvature[i];
    }
    return v;
}
inline std::ofstream table(const std::filesystem::path& file,const char* header){
    std::ofstream o; o.exceptions(std::ios::badbit|std::ios::failbit); o.open(file);
    o<<std::setprecision(17)<<header<<'\n'; return o;
}
inline bool run(const SolverCase& c, const SimulationState& initial,const PayoutRetrievalTopology& topology,
                const std::filesystem::path& dir){
    auto hist=table(dir/"band_history.csv","parts,time_s,chord_m,polyline_m,min_child_ratio,rest_m,deployed_m,releases,left_id,right_id,min_T_N,max_T_N,child1_m,child2_m,child3_m,child4_m");
    auto map=table(dir/"band_mapping.csv","parts,bending_J,delta_bending_J,delta_axial_J,delta_mass_kg,delta_momentum_kgms,delta_kinetic_J,left_force_change_N,right_force_change_N,projected_left_change_N,projected_right_change_N");
    auto end=table(dir/"band_outcomes.csv","parts,last_accepted_s,attempted_s,status,detail");
    auto base=initial; const auto old=frozen(c,base,1);
    const auto start=int(std::lround(initial.time/c.dt)),stop=int(std::lround(c.t_end/c.dt));
    const int stride=int(std::lround(.0005/c.dt));
    bool ok=true;
    for(int parts:{1,2,4}){
        auto s=refine(initial,parts);
        auto v=frozen(c,s,parts);
        auto dp=(v.m.momentum-old.m.momentum).norm();
        map<<parts<<','<<v.eb<<','<<v.eb-old.eb<<','<<v.ea-old.ea<<','<<v.m.mass-old.m.mass<<','<<dp<<','<<v.m.kinetic_energy-old.m.kinetic_energy
           <<','<<(v.left-old.left).norm()<<','<<(v.right-old.right).norm()
           <<','<<(v.projectedLeft-old.left).norm()<<','<<(v.projectedRight-old.right).norm()<<'\n';
        if(dp>1e-12 || std::abs(v.ea-old.ea)>1e-10 || std::abs(v.m.mass-old.m.mass)>1e-12 || std::abs(v.m.kinetic_energy-old.m.kinetic_energy)>1e-12)
            throw std::runtime_error("band mapping violated a conserved quantity");
        auto topo=topology; auto schedule=c;
        // Only the event scheduler sees the fixed original payout spacing.
        // The mass, transport and force operators always receive the original c.
        schedule.fairlead_mesh.enabled=true; schedule.fairlead_mesh.near_ds=initial.rest_length[1];
        ForceBuffer ext; ext.resize(s.nodeCount()); ext.clear();
        DerAxialBendingModel model; UniformPropertyField props; ImexAxialIntegrator integrator; SolverDiagnostics diag;
        const auto sample=[&](){
            model.updateDiagnostics(c,s,diag);
            double arc=0.,ref=0.,ratio=1e30,loT=1e30,hiT=0.;
            for(int e=1;e<=parts;++e){
                arc+=s.edge_length[e]; ref+=s.rest_length[e]; ratio=std::min(ratio,s.edge_length[e]/s.rest_length[e]);
                loT=std::min(loT,s.tension[e]); hiT=std::max(hiT,s.tension[e]);
            }
            const double budget=initial.s.back()+c.payout_speed*(s.time-initial.time);
            if(s.node_id[1]!=initial.node_id[1] || s.node_id[1+parts]!=initial.node_id[2] ||
               s.nodeCount()!=initial.nodeCount()+parts-1 || s.payout_node_release_count!=1 ||
               s.payout_node_retrieval_count || std::abs(ref-initial.rest_length[1])>1e-13 ||
               std::abs(s.s.back()-budget)>1e-9) throw std::runtime_error("tracked band or payout inventory changed");
            hist<<parts<<','<<s.time<<','<<(s.position[1+parts]-s.position[1]).norm()<<','<<arc<<','<<ratio<<','<<ref<<','<<s.s.back()
                <<','<<s.payout_node_release_count<<','<<s.node_id[1]<<','<<s.node_id[1+parts]<<','<<loT<<','<<hiT;
            for(int i=1;i<=4;++i){hist<<','; if(i<=parts) hist<<s.edge_length[i];}
            hist<<'\n';
        };
        sample();
        for(int step=start+1;step<=stop;++step){
            topo.updateActiveSet(schedule,s,c.dt); props.updateEdgeProperties(c,s);
            const auto r=integrator.step(c,s,ext,model,c.dt);
            if(r.status!=SolverStatus::Ok){
                end<<parts<<','<<s.time<<','<<step*c.dt<<",failed,"<<std::quoted(r.message)<<'\n'; ok=false; break;
            }
            s.time=step*c.dt;
            if(topo.finalizeStep(schedule,s,s.time)) throw std::runtime_error("unexpected release in band window");
            if(step%stride==0 || step==stop) sample();
            if(step==stop) end<<parts<<','<<s.time<<','<<s.time<<",completed,\"\"\n";
        }
    }
    return ok;
}
}
