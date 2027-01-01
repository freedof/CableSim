// Validation only: read dimensionless strains from stdin; no solver state is advanced.
#include "dynamics_solver/io/axial_curve_csv.h"
#include <fstream>
#include <iomanip>
#include <iostream>
#include <limits>
#include <sstream>

int main(int argc, char** argv) {
    try {
        if (argc != 2) throw std::invalid_argument("usage: dynamics_solver_axial_curve_probe curve.csv");
        std::ifstream input(argv[1], std::ios::binary);
        if (!input) throw std::runtime_error("cannot open axial CSV");
        const auto curve = dynamics_solver::readAxialCurveCsv(input);
        std::cin.tie(nullptr);
        std::cout << std::setprecision(std::numeric_limits<double>::max_digits10)
                  << "strain,force_N,tangent_N,energy_J_per_m,segment\n";
        std::string line;
        while (std::getline(std::cin, line)) {
            std::istringstream row(line);
            double strain;
            char extra;
            if (!(row >> strain) || (row >> extra))
                throw std::invalid_argument("expected one dimensionless strain per line");
            const auto sample = curve.sample(strain);
            const auto& response = sample.response;
            std::cout << strain << ',' << response.force << ',' << response.tangent << ','
                      << response.energy_density << ',';
            if (sample.segment) std::cout << *sample.segment;
            std::cout << '\n';
        }
        if (std::cin.bad() || !std::cout) throw std::runtime_error("axial probe I/O failure");
    } catch (const std::exception& e) {
        std::cerr << e.what() << '\n';
        return 1;
    }
}
