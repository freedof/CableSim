#include "dynamics_solver/io/axial_curve_csv.h"
#include "dynamics_solver/model/der_axial_model.h"
#include "dynamics_solver/model/fixed_length_topology.h"
#include "dynamics_solver/model/straight_axial.h"

#include <cmath>
#include <iostream>
#include <limits>
#include <sstream>
#include <stdexcept>
#include <string>

using namespace dynamics_solver;

namespace {

void check(bool ok, const char* message) {
    if (!ok) throw std::runtime_error(message);
}

void near(double actual, double expected, double relative = 1e-10) {
    if (!std::isfinite(actual) || std::abs(actual - expected) > 1e-12 + relative * std::abs(expected)) {
        std::ostringstream error;
        error.precision(17);
        error << "expected " << expected << ", got " << actual;
        throw std::runtime_error(error.str());
    }
}

template<class Error = std::invalid_argument, class Fn>
void rejects(const char* reason, Fn fn) {
    try {
        fn();
    } catch (const Error& e) {
        if (std::string(e.what()).find(reason) != std::string::npos) return;
        throw;
    }
    throw std::runtime_error(std::string("missing rejection: ") + reason);
}

AxialForceCurve csv(const std::string& text) {
    std::istringstream input(text);
    return readAxialCurveCsv(input);
}

void checkTable() {
    const auto c = csv("\xEF\xBB\xBF" "strain_percent,force_N\r\n0,0\r\n1,100\r\n2,250\r\n3,500\r\n5,1200\r\n");
    near(c.maxStrain(), .05);
    near(c.maxTangent(), 35000.);
    const auto slack = c.sample(-.01);
    check(!slack.segment, "negative strain must be slack");
    near(slack.response.force, 0.);
    near(slack.response.tangent, 0.);
    near(slack.response.energy_density, 0.);

    struct Reference { double strain, force, tangent, energy; std::size_t segment; };
    const Reference cases[] = {
        {0., 0., 10000., 0., 0}, {.01, 100., 15000., .5, 1}, {.015, 175., 15000., 1.1875, 1},
        {.02, 250., 25000., 2.25, 2}, {.025, 375., 25000., 3.8125, 2},
        {.03, 500., 35000., 6., 3}, {.05, 1200., 35000., 23., 3}
    };
    for (const auto& r : cases) {
        const auto s = c.sample(r.strain);
        check(s.segment == r.segment, "wrong segment at knot or end");
        near(s.response.force, r.force);
        near(s.response.tangent, r.tangent);
        near(s.response.energy_density, r.energy);
    }
    near(10. * evaluateAxialMaterial(c, .025).energy_density, 38.125);
    check(c.sample(std::nextafter(.02, 0.)).segment == 1, "left of knot");
    check(c.sample(std::nextafter(.02, 1.)).segment == 2, "right of knot");
    rejects<std::out_of_range>("exceeds maximum", [&] { c.sample(std::nextafter(.05, 1.)); });
    rejects("finite", [&] { c.sample(std::numeric_limits<double>::quiet_NaN()); });
    rejects("finite", [&] { c.sample(std::numeric_limits<double>::infinity()); });
    near(c.sample(.025).response.force, 375.); // A rejected trial must not affect unloading.

    for (double h : {1e-5, 1e-6, 1e-7}) {
        for (double e : {.005, .015, .025, .04}) {
            const auto lo = evaluateAxialMaterial(c, e-h);
            const auto hi = evaluateAxialMaterial(c, e+h);
            const auto mid = evaluateAxialMaterial(c, e);
            near((hi.energy_density - lo.energy_density)/(2.*h), mid.force, 1e-5);
            near((hi.force - lo.force)/(2.*h), mid.tangent, 1e-5);
        }
        near((250. - c.sample(.02-h).response.force)/h, 15000., 1e-5);
        near((c.sample(.02+h).response.force - 250.)/h, 25000., 1e-5);
    }

    // Load and unload with different subdivisions, splitting at every slope change.
    double work = 0., previous = 0., force = 0.;
    for (double e : {.01, .02, .03, .05, .04, .03, .025, .02, .015, .01, 0.}) {
        const auto r = evaluateAxialMaterial(c, e);
        work += .5*(force + r.force)*(e - previous);
        near(work, r.energy_density);
        previous = e;
        force = r.force;
    }
    near(work, 0.);
    const AxialForceCurve softening({{0., 0.}, {.01, 200.}, {.03, 300.}});
    near(softening.maxTangent(), 20000.);
    near(softening.sample(.02).response.tangent, 5000.);
}

void checkDerAssembly() {
    SolverCase c;
    c.line_length = c.ds = 10.;
    c.element_model = ElementModelKind::DerAxial;
    c.integrator = IntegratorKind::ImexAxial;
    c.imex_axial_nonlinear_enabled = true;
    c.line.axial_curve = std::make_shared<const AxialForceCurve>(
        std::vector<ForceStrainPoint>{{0.,0.}, {.01,100.}, {.02,250.}, {.03,500.}, {.05,1200.}});
    DerAxialModel model;
    for (const auto& p : std::vector<ForceStrainPoint>{{-.01,0.}, {.01,100.}, {.025,375.}, {.03,500.}, {.05,1200.}}) {
        c.initial_tip_offset.x = c.line_length*p.strain;
        auto s = makeFixedLengthInitialState(c);
        ForceBuffer f;
        f.resize(s.nodeCount());
        f.clear();
        model.addExplicitInternalForces(c, s, f);
        near(f.values[0].x, p.force);
        near(f.values[1].x, -p.force);
        if (p.strain == .025) {
            near(straightAxialEnergy(c,s), 38.125);
            std::vector<AxialImplicitBlock> blocks;
            model.assembleAxialImplicitBlocks(c,s,blocks);
            check(blocks.size() == 1, "one axial block expected");
            near(blocks.front().stiffness, 25000./10.);
            near(blocks.front().geometric_stiffness, 375./10.25);
        }
    }
}

void checkLinearLimit() {
    const AxialForceCurve c({{0., 0.}, {.01, 100.}, {.02, 200.}, {.05, 500.}});
    for (int i = -10; i <= 500; ++i) {
        const double strain = i / 10000.;
        const auto linear = evaluateAxialMaterial(10000., strain, 0.);
        const auto table = evaluateAxialMaterial(c, strain);
        near(table.force, linear.force);
        near(table.tangent, linear.tangent);
        near(table.energy_density, linear.energy_density);
    }
}

void checkInvalidInputs() {
    const std::string header = "strain_percent,force_N\n";
    rejects("row 1", [] { csv("strain,force_N\n0,0\n1,100\n"); });
    rejects("2 to 256", [&] { csv(header + "0,0\n"); });
    rejects("origin", [&] { csv(header + "0,1\n1,2\n"); });
    rejects("origin", [&] { csv(header + "1,0\n2,2\n"); });
    rejects("row 3", [&] { csv(header + "0,0\n1,2,3\n"); });
    for (const char* line : {"1%,2", "1,2 N", ",2", "1,", "1,NaN", "inf,2", "1e999,1", "1,\"2\""})
        rejects("row 3", [&] { csv(header + "0,0\n" + line); });
    for (const char* line : {"1,3", ".5,3", "2,2", "2,1"})
        rejects("point 3", [&] { csv(header + "0,0\n1,2\n" + line); });
    rejects("finite", [] { AxialForceCurve({{0., 0.}, {1., std::numeric_limits<double>::infinity()}}); });
    rejects("tangent", [] { AxialForceCurve({{0., 0.}, {1e-200, 1e200}}); });
    rejects("energy", [] { AxialForceCurve({{0., 0.}, {1e200, 1e200}}); });
    std::string large = header;
    for (int i = 0; i < 256; ++i) large += std::to_string(i) + "," + std::to_string(i) + "\n";
    near(csv(large).maxStrain(), 2.55);
    rejects("row 258", [&] { csv(large + "256,256\n"); });
}

}  // namespace

int main() {
    try {
        checkTable();
        checkDerAssembly();
        checkLinearLimit();
        checkInvalidInputs();
        std::cout << "PASS axial curve: response, work, derivatives, linear limit and invalid data\n";
    } catch (const std::exception& e) {
        std::cerr << e.what() << '\n';
        return 1;
    }
}
