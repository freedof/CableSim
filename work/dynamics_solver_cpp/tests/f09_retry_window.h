#pragma once

#include "dynamics_solver/model/der_axial_bending_model.h"
#include "dynamics_solver/model/payout_retrieval_topology.h"
#include "dynamics_solver/model/uniform_property_field.h"
#include "dynamics_solver/time/imex_axial.h"
#include <algorithm>
#include <array>
#include <cmath>
#include <filesystem>
#include <fstream>
#include <iomanip>
#include <limits>
#include <numeric>
#include <stdexcept>
#include <string>
#include <utility>

namespace dynamics_solver {
namespace f09_window {
constexpr int maxDepth=6, ticks=1<<maxDepth;
struct State { SimulationState s; PayoutRetrievalTopology topology; DerAxialBendingModel model; };
struct Counts { int attempts=0, rejected=0, leaves=0, acceptedTicks=0, deepest=0; };

inline std::ofstream csv(const std::filesystem::path& p,const char* header){
    std::ofstream f; f.exceptions(std::ios::failbit|std::ios::badbit); f.open(p);
    f<<std::setprecision(17)<<header<<'\n'; return f;
}

struct Audit {
    const SolverCase& c;
    const ForceBuffer& external;
    std::ostream& rejects;
    ImexAxialIntegrator integrator;
    UniformPropertyField props;
    int firstStep;

    // Only an accepted leaf replaces the working state. The caller owns the
    // macro-step transaction and discards ALL accepted leaves if any sibling fails.
    bool interval(State& work,int macro,int lane,int depth,int offset,Counts& stats){
        const int span=ticks>>depth;
        const double h=std::ldexp(c.dt,-depth);
        State trial=work;
        trial.topology.updateActiveSet(c,trial.s,h);
        props.updateEdgeProperties(c,trial.s);
        ++stats.attempts; stats.deepest=std::max(stats.deepest,depth);
        auto result=integrator.step(c,trial.s,external,trial.model,h);
        if(result.status==SolverStatus::Ok){
            trial.s.time=(firstStep-1.+macro-1.+(offset+span)/double(ticks))*c.dt;
            if(trial.topology.finalizeStep(c,trial.s,trial.s.time))
                throw std::runtime_error("retry audit only covers windows without topology events");
            work=std::move(trial); ++stats.leaves; stats.acceptedTicks+=span;
            return true;
        }
        ++stats.rejected;
        rejects<<macro<<','<<lane<<','<<offset<<','<<depth<<','<<work.s.time<<','<<h<<','<<std::quoted(result.message)<<'\n';
        if(result.message.find("nonlinear axial IMEX did not converge")!=0)
            throw std::runtime_error(result.message);
        if(depth==maxDepth)return false;
        return interval(work,macro,lane,depth+1,offset,stats) &&
               interval(work,macro,lane,depth+1,offset+span/2,stats);
    }
};

struct Shape { double ratio=std::numeric_limits<double>::infinity(), length=0., tension=0., moment=0.; size_t edge=0; };
inline Shape describe(State& lane,const SolverCase& c){
    SolverDiagnostics d; lane.model.updateDiagnostics(c,lane.s,d);
    const auto& s=lane.s; Shape v;
    for(size_t e=0;e<s.edgeCount();++e){
        const double r=s.edge_length[e]/s.rest_length[e];
        if(r<v.ratio){v.ratio=r;v.length=s.edge_length[e];v.edge=e;}
        v.tension=std::max(v.tension,std::abs(s.tension[e]));
    }
    for(double k:s.curvature)v.moment=std::max(v.moment,c.line.EI*std::abs(k));
    return v;
}
}

inline void auditRetryWindow(const SolverCase& c,const SimulationState& initial,const PayoutRetrievalTopology& topo,
                             const DerAxialBendingModel& model,const ForceBuffer& ext,const std::filesystem::path& dir,
                             int firstStep,int macroCount){
    using namespace f09_window;
    auto macroFile=csv(dir/"window_macro.csv","macro,roots_per_macro,accepted,last_committed_s,attempts,rejected,trial_leaves,trial_ticks,deepest,min_ratio,shortest_length_m,edge,peak_tension_N,peak_moment_Nm,length_inventory_error_m");
    auto rejected=csv(dir/"window_rejections.csv","macro,roots_per_macro,offset_ticks,depth,start_s,dt_s,message");
    auto diff=csv(dir/"window_compare.csv","macro,time_s,max_x_diff_m,max_v_diff_ms,max_T_diff_N,max_M_diff_Nm,ref_peak_T_N,ref_peak_M_Nm");
    State start{initial,topo,model}; std::array<State,2> states{start,start};
    bool running[2]={true,true};
    Audit audit{c,ext,rejected,{},{},firstStep};
    const auto restSum=[](const SimulationState& s){return std::accumulate(s.rest_length.begin(),s.rest_length.end(),0.);};
    const double inventory=restSum(initial);
    for(int m=1;m<=macroCount && (running[0] || running[1]);++m){
        std::array<Shape,2> shape;
        for(int lane=0;lane<2;++lane){
            if(!running[lane])continue;
            const int depth=lane?2:0, parts=1<<depth;
            State trial=states[lane]; Counts stats;
            for(int j=0;j<parts;++j){
                if(!audit.interval(trial,m,parts,depth,j*(ticks/parts),stats)){running[lane]=false;break;}
            }
            if(running[lane]){
                if(stats.acceptedTicks!=ticks)throw std::runtime_error("incomplete accepted macro step");
                states[lane]=std::move(trial);
            }
            auto& committed=states[lane];
            const double expectedTime=(firstStep-1.+m-(running[lane]?0:1))*c.dt;
            const double err=restSum(committed.s)-inventory-c.payout_speed*(committed.s.time-initial.time);
            if(committed.s.time!=expectedTime || committed.s.node_id!=initial.node_id || std::abs(err)>1e-9)
                throw std::runtime_error("bad committed time, identities or inventory");
            shape[lane]=describe(committed,c);
            const auto& v=shape[lane];
            macroFile<<m<<','<<parts<<','<<running[lane]<<','<<committed.s.time<<','<<stats.attempts<<','<<stats.rejected<<','
                     <<stats.leaves<<','<<stats.acceptedTicks<<','<<stats.deepest<<','<<v.ratio<<','<<v.length<<','<<v.edge<<','
                     <<v.tension<<','<<v.moment<<','<<err<<'\n';
        }
        if(running[0] && running[1]){
            const auto& a=states[0].s;const auto& b=states[1].s;
            double dx=0.,dv=0.,dT=0.,dM=0.;
            for(size_t i=0;i<a.nodeCount();++i){
                dx=std::max(dx,(a.position[i]-b.position[i]).norm());dv=std::max(dv,(a.velocity[i]-b.velocity[i]).norm());
                dM=std::max(dM,c.line.EI*std::abs(a.curvature[i]-b.curvature[i]));
                if(i<a.edgeCount())dT=std::max(dT,std::abs(a.tension[i]-b.tension[i]));
            }
            diff<<m<<','<<a.time<<','<<dx<<','<<dv<<','<<dT<<','<<dM<<','<<shape[1].tension<<','<<shape[1].moment<<'\n';
        }
    }
}
}
