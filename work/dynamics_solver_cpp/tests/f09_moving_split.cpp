#include "f09_moving_split.h"
#include "f09_case_replay.h"
#include "dynamics_solver/model/der_axial_bending_model.h"
#include "dynamics_solver/model/line_inertia.h"
#include "dynamics_solver/model/payout_retrieval_topology.h"
#include "dynamics_solver/model/uniform_property_field.h"
#include "dynamics_solver/time/imex_axial.h"

#include <algorithm>
#include <array>
#include <cmath>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <memory>
#include <stdexcept>
#include <vector>

using namespace dynamics_solver;
namespace {
void require(bool ok,const char* msg) { if (!ok) throw std::runtime_error(msg); }
struct Sample { double t,near,far; };
using Trace=std::vector<Sample>;
constexpr double window=.06;

double materialAverage(const SimulationState& s,double a,double b) {
    double weighted=0.,covered=0.;
    for (size_t e=0;e<s.edgeCount() && s.s[e]<b;++e) {
        const double overlap=std::max(0.,std::min(b,s.s[e+1])-std::max(a,s.s[e]));
        weighted+=overlap*s.tension[e];
        covered+=overlap;
    }
    require(std::abs(covered-(b-a))<1e-9,"material observation not fully covered");
    return weighted/covered;
}

// Isolated component experiment, not a validated run_case combination.
// Only the moving first edge changes length. The pin is stationary, the tip
// is free, and there are no external forces or subsequent topology events.
Trace advance(SolverCase c,SimulationState s,double dt,bool control,bool material=false,
              F09CaseReplay* replay=nullptr,double duration=window,double eventTime=0.,
              std::vector<SimulationState>* snapshots=nullptr) {
    if (control) c.payout_min_first_edge_length=c.payout_speed>0 ? .30 : .10;
    c.dt=dt;
    PayoutRetrievalTopology topology;
    DerAxialBendingModel model;
    ImexAxialIntegrator integrator;
    UniformPropertyField props;
    ForceBuffer external; external.resize(s.nodeCount()); external.clear();
    SolverDiagnostics diag;
    const auto ids=s.node_id;
    const int start=static_cast<int>(std::lround(s.time/dt));
    const int steps=static_cast<int>(std::lround(duration/dt));
    Trace out;
    const int stride=std::max(1,int(std::lround((s.nodeCount()>100 ? .002 : .0005)/dt)));
    auto sample=[&](int step) {
        model.updateDiagnostics(c,s,diag);
        const double delta=c.payout_speed*s.time;
        const double near=material ? materialAverage(s,(c.payout_speed<0. ? .005 : 0.)+delta,.25+delta) : s.tension[0];
        const double far=material ? materialAverage(s,.25+delta,.75+delta) : s.tension[control ? 0 : 1];
        require(std::isfinite(near) && std::isfinite(far),"nonfinite edge tension");
        out.push_back({s.time,near,far});
        const int absolute=start+step;
        if (step==0 || absolute%stride==0 || step==steps ||
            absolute==std::lround(eventTime/dt) || absolute==std::lround((eventTime+.0535)/dt)) {
            if (replay) replay->frame(absolute,s);
            if (snapshots) snapshots->push_back(s);
        }
    };
    props.updateEdgeProperties(c,s); s.markKinematicsDirty(); sample(0);
    for (int i=1;i<=steps;++i) {
        topology.updateActiveSet(c,s,dt);
        props.updateEdgeProperties(c,s);
        const auto result=integrator.step(c,s,external,model,dt);
        if (result.status!=SolverStatus::Ok) throw std::runtime_error(result.message);
        s.time=(start+i)*dt;
        // At the last approach step take the accepted old-mesh state before mapping it.
        const bool beforeEvent=snapshots && i==steps;
        require((beforeEvent || !topology.finalizeStep(c,s,s.time)) && s.node_id==ids &&
                s.position[0].norm()<1e-14 && s.velocity[0].norm()<1e-14 &&
                std::abs(s.s.back()-c.line_length-c.payout_speed*s.time)<1e-10,
                "unexpected event, tow point motion, or material stroke");
        sample(i);
    }
    if (replay) replay->finish(c,s.time,eventTime);
    return out;
}
struct Peak { double t,value; };
Peak firstPeak(const Trace& v,double minRise) {
    double trough=v.front().near;
    for (size_t i=1;i+1<v.size();++i) {
        if (v[i].near<v[i-1].near && v[i].near<=v[i+1].near) trough=v[i].near;
        if (v[i].near>v[i-1].near && v[i].near>=v[i+1].near && v[i].near-trough>=minRise)
            return {v[i].t,v[i].near};
    }
    throw std::runtime_error("no interior fairlead peak in observation window");
}
}

std::vector<SimulationState> f09Approach(const SolverCase& c,const SimulationState& initial,
                                         double dt,double duration) {
    std::vector<SimulationState> prefix;
    advance(c,initial,dt,false,true,nullptr,duration,duration,&prefix);
    const double limit=c.payout_min_first_edge_length+(c.payout_speed>0 ? initial.rest_length[1] : 0.);
    require(prefix.size()>2 && std::abs(prefix.back().rest_length[0]-limit)<1e-12,
            "approach did not reach the event threshold");
    return prefix;
}

void verifyMovingSplit(const SolverCase& c,const SimulationState& pre,const SimulationState& direct,
                       const Vec3& arc,const std::string& tracePath) {
    bool blocked=false;
    try { validateLineInertia(c); }
    catch(const std::invalid_argument& e) {blocked=std::string(e.what()).find("material transport requires")!=std::string::npos;}
    require(blocked,"revisit experimental comparison if production support changes");
    const auto before=integrateMaterialMoments(c,pre,0.);
    require(before.kinetic_energy>0 && before.momentum.norm()>0 && direct.payout_node_release_count==1 &&
            direct.nodeCount()==pre.nodeCount()+1,"not a moving one-release fixture");
    constexpr std::array<double,3> alphas={0.,.35,1.};
    std::array<SimulationState,3> trials;
    std::cout<<"before: mass_kg="<<before.mass<<" P_xyz="<<before.momentum.x<<' '<<before.momentum.y<<' '
             <<before.momentum.z<<" K_J="<<before.kinetic_energy<<" parent_N="<<pre.tension[0]<<'\n';
    for (size_t i=0;i<trials.size();++i) {
        auto& s=trials[i]; s=direct;
        s.position[1]+=(arc-direct.position[1])*alphas[i]; s.markKinematicsDirty();
        const auto after=integrateMaterialMoments(c,s,0.);
        const auto dp=after.momentum-before.momentum;
        const double dk=after.kinetic_energy-before.kinetic_energy;
        // Only the inlet material velocity changes relative to the chord
        // projection: u * delta_x / L. Integrate that linear velocity field.
        const double mass=c.line.mass_per_length*s.rest_length[0];
        const Vec3 inlet=inletMaterialVelocity(c,direct,0.);
        const Vec3 dv=(s.position[1]-direct.position[1])*(c.payout_speed/s.rest_length[0]);
        const double expectedK=mass/6.*(dot(inlet*2.+s.velocity[1],dv)+dv.norm2());
        require(std::abs(after.mass-before.mass)<1e-12 && (dp-dv*(mass*.5)).norm()<1e-12 &&
                std::abs(dk-expectedK)<1e-13,"material split budget differs from its independent integral");
        if (i>0) require(dp.norm()>1e-5 && dk>0.,"curved split did not exercise the inlet velocity change");
        std::cout<<"alpha="<<alphas[i]<<" deltaP_xyz="<<dp.x<<' '<<dp.y<<' '<<dp.z<<" |deltaP|="<<dp.norm()
                 <<" deltaK_J="<<dk<<'\n';
    }
    std::ofstream csv;
    if (!tracePath.empty()) {
        csv.exceptions(std::ios::failbit|std::ios::badbit); csv.open(tracePath);
        csv<<std::setprecision(14)<<"dt_s,time_s,scheme,near_N,far_N,control_N\n";
    }
    std::array<Peak,4> preceding{};
    for (double dt:{.00005,.000025,.0000125,.00000625}) {
        const auto control=advance(c,pre,dt,true);
        for (size_t i=0;i<=trials.size();++i) {
            const bool isControl=i==trials.size();
            const auto tr=isControl ? control : advance(c,trials[i],dt,false);
            const auto label=isControl ? "no-split" : (i==0 ? "chord" : i==1 ? "35pct" : "arc");
            const auto literal=firstPeak(tr,0.),peak=firstPeak(tr,.10);
            require(peak.t==firstPeak(tr,.05).t && peak.t==firstPeak(tr,.20).t,
                    "first substantial peak depends on small changes to rise threshold");
            const auto maximum=std::max_element(tr.begin(),tr.end(),[](const Sample& a,const Sample& b){
                return a.near<b.near;
            });
            const size_t index=static_cast<size_t>(std::lround(peak.t/dt));
            double maxDiff=0.;
            for (size_t j=0;j<tr.size();++j) {
                maxDiff=std::max(maxDiff,std::abs(tr[j].near-control[j].near));
                if (csv.is_open()) csv<<dt<<','<<tr[j].t<<','<<label<<','<<tr[j].near<<','<<tr[j].far<<','<<control[j].near<<'\n';
            }
            std::cout<<"dt="<<dt<<" "<<label<<" T0="<<tr.front().near<<" literal_N="<<literal.value
                     <<" literal_s="<<literal.t<<" substantial_N="<<peak.value<<" substantial_s="<<peak.t
                     <<" control_at_peak_N="<<control[index].near<<" max_abs_diff_N="<<maxDiff
                     <<" window_max_N="<<maximum->near<<" window_max_s="<<maximum->t<<'\n';
            if (preceding[i].t>0.) require(std::abs(peak.value-preceding[i].value)<.10 &&
                                           std::abs(peak.t-preceding[i].t)<.0005,
                                           "first peak is not resolved across time steps");
            if (dt==.00000625) {
                // Feature regressions, not engineering accuracy against a real cable.
                constexpr double peakN[]={18.368,18.420,17.798,17.527};
                constexpr double peakMs[]={23.25,23.925,25.256,21.438};
                constexpr double maxN[]={22.776,22.540,22.821,17.705};
                require(std::abs(peak.value-peakN[i])<.025 && std::abs(peak.t*1000-peakMs[i])<.15 &&
                        maximum!=tr.begin() && maximum+1!=tr.end() && std::abs(maximum->near-maxN[i])<.10,
                        "short-time fairlead pulse changed");
            }
            preceding[i]=peak;
        }
    }
}

void verifyMaterialReference(const SolverCase& c,const SimulationState& pre,const SimulationState& mapped,
                             const Vec3& arc,const SimulationState& fine,double dt,const std::string& path,
                             const std::string& replayDir,const std::vector<SimulationState>& approach) {
    const bool split=c.payout_speed>0.;
    require(mapped.payout_node_release_count==int(split) && mapped.payout_node_retrieval_count==int(!split),
            "expected one initial event");
    if (!split) require(mapped.node_id[1]==pre.node_id[2] &&
                        std::find(mapped.node_id.begin(),mapped.node_id.end(),pre.node_id[1])==mapped.node_id.end(),
                        "wrong material node deleted");
    const auto before=integrateMaterialMoments(c,pre,0.),after=integrateMaterialMoments(c,mapped,0.);
    const auto dp=after.momentum-before.momentum;
    require(std::abs(before.mass-after.mass)<1e-12 && dp.norm()<1e-12,"direct mapping lost mass or momentum");
    if (!split && approach.empty()) {
        const auto tension=[&](double l){return c.line.EA*(2.*1.02*std::sin(.4*l/2.)/(.4*l)-1.);};
        require(std::abs(pre.tension[0]-tension(.25))<1e-7 && std::abs(pre.tension[1]-tension(.50))<1e-7 &&
                std::abs(mapped.tension[0]-tension(.75))<1e-7 &&
                std::abs(after.kinetic_energy-before.kinetic_energy-.000243244)<1e-7,
                "direct retrieval no longer matches the moving circular fixture");
    }
    std::cout<<"direct dP_norm="<<dp.norm()<<" dK_J="<<after.kinetic_energy-before.kinetic_energy<<'\n';
    SolverCase fc=c; fc.ds=fine.rest_length.front(); fc.payout_min_first_edge_length=.5*fc.ds;
    auto observer=[&](const char* name) -> std::unique_ptr<F09CaseReplay> {
        if (replayDir.empty()) return nullptr;
        return std::make_unique<F09CaseReplay>(std::filesystem::path(replayDir)/name);
    };
    auto fineReplay=observer("fine");
    const double eventTime=pre.time;
    const auto offset=static_cast<size_t>(std::lround(eventTime/dt));
    const auto ref=advance(fc,fine,dt,false,true,fineReplay.get(),eventTime+window,eventTime);
    require(std::abs(ref.front().near-20.)<.12 && std::abs(ref.front().near-ref.front().far)<1e-9,
            "reference does not match uniform circular prestrain");
    const bool regression=approach.empty() && std::abs(fc.ds-1./32)<1e-12 && std::abs(dt-6.25e-6)<1e-15;
    if (regression) {
        // Protect both material masks and both wave windows, not a peak on a single edge.
        const auto early=ref.at(std::lround(.024/dt)),late=ref.at(std::lround(.0535/dt));
        require(std::abs(early.near-(split ? 19.099 : 21.334))<.025 &&
                std::abs(early.far -(split ? 18.714 : 20.798))<.025 &&
                std::abs(late.near -(split ? 14.970 : 17.031))<.05 &&
                std::abs(late.far  -(split ? 14.911 : 16.935))<.05,
                "material reference changed at a comparison frame");
    }
    std::ofstream csv;
    if (!path.empty()) {
        csv.exceptions(std::ios::failbit|std::ios::badbit); csv.open(path);
        csv<<std::setprecision(14)<<"scheme,time_s,near_N,far_N,ref_near_N,ref_far_N\n";
    }
    auto compare=[&](const char* name,const SimulationState& state,bool control) {
        auto replay=observer(name);
        if (replay && !control) {
            for (const auto& s:approach) replay->frame(static_cast<int>(std::lround(s.time/dt)),s);
            if (approach.empty()) replay->frame(0,pre);
        }
        const bool fromStart=control && !approach.empty();
        const auto tr=advance(c,fromStart ? approach.front() : state,dt,control,true,replay.get(),
                              fromStart ? eventTime+window : window,eventTime);
        const size_t first=fromStart ? 0 : offset;
        double sum=0.,farSum=0.;
        size_t postSamples=0;
        for (size_t j=0;j<tr.size();++j) {
            const auto& same=ref.at(first+j);
            require(tr[j].t==same.t,"reference time mismatch");
            const double dn=tr[j].near-same.near, df=tr[j].far-same.far;
            if (first+j>=offset) { sum+=dn*dn; farSum+=df*df; ++postSamples; }
            if (csv.is_open()) csv<<name<<','<<tr[j].t<<','<<tr[j].near<<','<<tr[j].far
                                 <<','<<same.near<<','<<same.far<<'\n';
        }
        const double nearRms=std::sqrt(sum/postSamples),farRms=std::sqrt(farSum/postSamples);
        if (regression) {
            const std::string scheme=name;
            const double nearTarget=control ? (split ? 2.180 : 3.292) :
                (!split ? 2.359 : scheme=="chord" ? 3.528 : scheme=="35pct" ? 3.336 : 3.175);
            const double farTarget=control ? (split ? 2.022 : 2.387) :
                (!split ? 1.876 : scheme=="chord" ? 2.664 : scheme=="35pct" ? 2.658 : 2.338);
            require(std::abs(nearRms-nearTarget)<.03 && std::abs(farRms-farTarget)<.03,
                    "60 ms material comparison changed");
        }
        std::cout<<name<<" RMS_near_far_N="<<nearRms<<','<<farRms<<'\n';
    };
    compare("no-event",pre,true);
    compare(split ? "chord" : "direct-merge",mapped,false);
    if (split) for (double alpha:{.35,1.}) {
        auto s=mapped; s.position[1]+=(arc-mapped.position[1])*alpha;
        compare(alpha==1. ? "arc" : "35pct",s,false);
    }
}
