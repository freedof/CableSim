#pragma once

#include "dynamics_solver/io/result_writer.h"
#include "dynamics_solver/model/axial_material.h"
#include <algorithm>
#include <fstream>
#include <iomanip>

// Optional observer for the bending fixture, never part of the stepping path.
class F09CaseReplay {
    using State = dynamics_solver::SimulationState;
    std::filesystem::path dir_;
    std::ofstream nodes_, edges_, summary_;
    int frame_id_ = 0;
    dynamics_solver::SolverCase output_case_;

    static void append(const std::filesystem::path& file, std::ofstream& out,
                       bool node, int frame_id, int step, double t) {
        std::ifstream in(file);
        std::string row;
        if (!std::getline(in,row)) throw std::runtime_error("missing snapshot: "+file.string());
        if (frame_id==0) out << "frame_id,step,time," << (node ? "node," : "") << row << '\n';
        int i=0;
        while (std::getline(in,row)) {
            out << frame_id << ',' << step << ',' << t << ',';
            if (node) out << i++ << ',';
            out << row << '\n';
        }
    }
public:
    explicit F09CaseReplay(const std::filesystem::path& dir) : dir_(dir) {
        std::filesystem::create_directories(dir_);
        for (auto* out : {&nodes_,&edges_,&summary_}) {
            out->exceptions(std::ios::badbit | std::ios::failbit);
            *out << std::setprecision(15);
        }
        nodes_.open(dir_/"nodes_history.csv"); edges_.open(dir_/"edges_history.csv");
        summary_.open(dir_/"summary_history.csv");
        summary_ << "frame_id,step,time,payout_deployed_length,payout_first_edge_rest_length,"
                    "max_tension,fairlead_tension,payout_node_release_count,payout_node_retrieval_count\n";
    }
    void frame(int step,const State& s) {
        // Reuse the same snapshot columns as run_case; the last snapshot remains on disk.
        writeLineCsv(dir_/"line.csv",s); writeEdgeCsv(dir_/"edges.csv",s,&output_case_);
        append(dir_/"line.csv",nodes_,true,frame_id_,step,s.time);
        append(dir_/"edges.csv",edges_,false,frame_id_,step,s.time);
        summary_ << frame_id_ << ',' << step << ',' << s.time << ',' << s.s.back() << ',' << s.rest_length[0] << ','
                 << *std::max_element(s.tension.begin(),s.tension.end()) << ',' << s.tension[0] << ','
                 << s.payout_node_release_count << ',' << s.payout_node_retrieval_count << '\n';
        ++frame_id_;
    }
    void finish(const dynamics_solver::SolverCase& c,double endTime,double eventTime,const std::string& splitScheme={}) {
        // This fixture is initialized from a sampled arc, not a run_case geometry preset.
        std::ofstream out; out.exceptions(std::ios::badbit | std::ios::failbit);
        out.open(dir_/"case.json");
        output_case_ = c;
        out << std::setprecision(15) << "{\"fixture\":\"F09 moving circular arc component experiment\",";
        if (!splitScheme.empty()) out << "\"fixture_split_scheme\":\"" << splitScheme << "\",";
        if (c.compression==dynamics_solver::CompressionMode::LinearCompressionAllowed)
            out << "\"compression\":\"linear-compression-allowed\",\"edge_force_convention\":\"negative is compression\",";
        if (c.compression==dynamics_solver::CompressionMode::Bilinear)
            out << "\"compression\":\"bilinear\",\"compression_ratio\":" << c.compression_ratio << ',';
        out << "\"initial_geometry\":\"sampled circular arc, 2% continuum prestrain\","
            << "\"topology\":\"PayoutRetrieval\",\"element_model\":\"" << (c.element_model==dynamics_solver::ElementModelKind::CenterlineLumped?"CenterlineLumped":c.element_model==dynamics_solver::ElementModelKind::DerAxial?"DerAxial":"DerAxialBending") << "\","
            << "\"integrator\":\"" << (c.integrator==dynamics_solver::IntegratorKind::SemiImplicitEuler?"SemiImplicitEuler":"ImexAxial") << "\","
            << "\"material_transport_enabled\":" << (c.payout_material_transport_enabled?"true":"false") << ",\"boundary\":\"fixed inlet, free tip\","
            << "\"tow_point_position\":[0,0,0],\"current_velocity\":[0,0,0],"
            << "\"line_length\":" << c.line_length << ",\"ds\":" << c.ds << ",\"dt\":" << c.dt
            << ",\"t_end\":" << endTime << ",\"payout_speed\":" << c.payout_speed
            << ",\"comparison_event_time_s\":" << eventTime
            << ",\"line\":{\"EA\":" << c.line.EA << ",\"EI\":" << c.line.EI
            << ",\"mass_per_length\":" << c.line.mass_per_length << ",\"wet_weight_per_length\":"
            << c.line.wet_weight_per_length << "}}\n";
    }
};
