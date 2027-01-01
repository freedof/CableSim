#include "dynamics_solver/model/quadratic_rod.h"
#include <iomanip>
#include <iostream>

using namespace dynamics_solver;

// Input per frozen panel: material length, EA, EI, midpoint and endpoint
// positions relative to its left end. Output: bending energy and Bezier forces.
int main() {
    std::cout << std::setprecision(17);
    double h, ea, ei;
    Vec3 mid, end;
    while (std::cin >> h) {
        if (!(std::cin >> ea >> ei >> mid.x >> mid.y >> mid.z >> end.x >> end.y >> end.z))
            return 1;
        const std::vector<Vec3> x{{}, mid, end}, v(3);
        QuadraticRod rod({0., h}, ea, ei, 1., 0.), axial({0., h}, ea, 0., 1., 0.);
        rod.initialize(x, v);
        axial.initialize(x, v);
        const auto f = rod.internalForces(), fa = axial.internalForces();
        std::cout << rod.integrate(0., h).bending;
        for (size_t i = 0; i < f.size(); ++i) {
            const auto bend = f[i] - fa[i];
            std::cout << ' ' << bend.x << ' ' << bend.y << ' ' << bend.z;
        }
        std::cout << '\n';
    }
    return std::cin.eof() ? 0 : 1;
}
