#include "dynamics_solver/model/quadratic_rod.h"
#include <algorithm>
#include <cmath>
#include <filesystem>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <stdexcept>

using namespace dynamics_solver;

namespace {
constexpr double length = 1., radius = 2.2, ea = 10000., ei = .1, compression = .1;
constexpr int samples = 8000;

void check(bool ok, const char* message) {
    if (!ok) throw std::runtime_error(message);
}

// s is the deformed arc length along the straight or circular target.
Vec3 target(double s, bool curved) {
    if (!curved) return {s, 0., 0.};
    const double angle = s / radius, z = std::sin(.5 * angle);
    return {radius * std::sin(angle), 0., 2. * radius * z * z};
}

QuadraticRod fit(int n, bool curved, double stretch = 1.,
                 RodAxialStrain rule = RodAxialStrain::Pointwise) {
    std::vector<double> cuts;
    for (int j = 0; j <= n; ++j) cuts.push_back(length * j / n);
    QuadraticRod rod(cuts, ea, ei, .5, 0., 100, false, RodBendingQuadrature::LocalGauss5,
                     .5, RodBendingCoordinates::NeighborDifferences, 1e-7,
                     RodAxialLaw::ElasticRod, compression, rule);
    std::vector<Vec3> positions;
    for (double s : rod.sites()) positions.push_back(target(stretch*s, curved));
    rod.initialize(positions, std::vector<Vec3>(positions.size()));
    for (double s : rod.sites())
        check((rod.sample(s).position - target(stretch*s, curved)).norm() < 1e-12, "site interpolation");
    return rod;
}

void compareRules(int n, double reference, std::ostream& summary, std::ostream& profile) {
    const double stretch=1.+reference/ea;
    const auto baseline=fit(n,true,stretch);
    const auto baseEnergy=baseline.integrate(0.,length);
    for (auto rule : {RodAxialStrain::TwoPointLinear, RodAxialStrain::Pointwise,
                      RodAxialStrain::LinearProjection}) {
        const char* name = rule==RodAxialStrain::TwoPointLinear ? "two-point-linear" :
                           rule==RodAxialStrain::Pointwise ? "pointwise" : "linear-projection";
        const auto rod=fit(n,true,stretch,rule), straight=fit(n,false,stretch,rule);
        const auto& knots=rod.cuts();
        const auto e=rod.integrate(0.,length);
        check(std::abs(e.bending-baseEnergy.bending)<1e-13 &&
              std::abs(e.length-baseEnergy.length)<1e-13,"geometry or bending changed");
        double left=0., mid=0., right=0., worst=0., rms2=0., maxJump=0., previous=0.;
        double low=rod.sample(0.).axial_force, high=low;
        constexpr int intervals=200;
        for(int i=0;i<n;++i) {
            const double a=knots[i], b=knots[i+1];
            for(int j=0;j<=intervals;++j) {
                const double u=double(j)/intervals;
                // sample(knot) uses the right span. Take this span's left limit at its far end.
                const double s=j==intervals ? std::nextafter(b,a) : a+(b-a)*u;
                const auto p=rod.sample(s);
                const double force=p.axial_force, err=force-reference;
                check(std::isfinite(force) && p.tension==std::max(0.,force),"bad signed/tensile force");
                check(std::abs(straight.sample(s).axial_force-reference)<1e-8,"straight reference failed");
                check((p.position-baseline.sample(s).position).norm()<1e-12,"different centerline");
                if(j==0) {
                    left+=force;
                    if(i) maxJump=std::max(maxJump,std::abs(force-previous));
                }
                if(j==intervals/2) mid+=force;
                if(j==intervals) {right+=force; previous=force;}
                worst=std::max(worst,std::abs(err));
                high=std::max(high,force);
                low=std::min(low,force);
                rms2+=(j==0 || j==intervals ? .5 : 1.)*err*err;
                profile<<name<<','<<reference<<','<<length/n<<','<<i+1<<','<<u<<','<<s<<','
                       <<force<<','<<p.tension<<','<<err<<'\n';
            }
        }
        summary<<name<<','<<reference<<','<<length/n<<','<<left/n<<','<<mid/n<<','<<right/n<<','
               <<low<<','<<high<<','<<worst<<','<<std::sqrt(rms2/(n*intervals))<<','<<maxJump<<','
               <<e.axial<<','<<e.bending<<'\n';
    }
}

// Manufactured uniform stretch, not an equilibrium solve with end loads.
// Keep the reference knots unchanged and increase the angle at fixed radius.
void tensionCheck(int n, bool curved, std::ostream& points, std::ostream& profile) {
    constexpr double reference = 2.;
    const auto rod = fit(n,curved,1.+reference/ea);
    const auto& cuts = rod.cuts();
    for (int i = 0; i < n; ++i) {
        const double a = cuts[i], b = cuts[i+1];
        for (int j = 0; j <= 100; ++j) {
            const double s = j==100 ? b : a+(b-a)*(j/100.);
            const auto p = rod.sample(s);
            check(std::isfinite(p.axial_force) && p.tension==std::max(0.,p.axial_force),
                  "invalid tension sample");
            if (!curved) check(std::abs(p.axial_force-reference)<1e-8,"straight 2 N control failed");
            if (j==0 || j==50 || j==100) {
                const char* site = j==0 ? "left" : (j==50 ? "mid" : "right");
                points << (curved ? "arc" : "straight") << ',' << length/n << ',' << i+1 << ','
                       << site << ',' << s << ',' << reference << ',' << p.axial_force << ','
                       << p.tension << ',' << p.tension-reference << ',' << p.axial_force-reference << '\n';
            }
            if (curved && (j<100 || i==n-1))
                profile << length/n << ',' << s << ',' << p.axial_force << ',' << p.tension << '\n';
        }
    }
}

struct Metrics {
    double maxT = 0., minN = 0., rms = 0., maxShapeError = 0.;
};

Metrics measure(const QuadraticRod& rod, const char* label, bool curved, std::ostream& summary,
                std::ostream& profile, const QuadraticRod* original = nullptr) {
    const auto& knots = rod.cuts();
    const auto n = knots.size() - 1;
    Metrics m;
    // The tangent is affine on each span. Its norm peaks at an end and
    // reaches its minimum at the projection of zero onto the tangent segment.
    for (size_t i = 0; i < n; ++i) {
        const double a = knots[i], b = knots[i+1], h = b-a;
        const auto l = rod.sample(a), r = rod.sample(b);
        const auto mid = rod.sample(a + .5*h).position;
        const Vec3 u = (mid - l.position) * (1./h), v = (r.position - mid) * (1./h);
        const Vec3 start = u*3. - v, delta = (v-u)*4.;
        const double z = delta.norm2() > 0. ? std::clamp(-dot(start,delta)/delta.norm2(),0.,1.) : 0.;
        m.maxT = std::max({m.maxT,l.tension,r.tension});
        m.minN = std::min(m.minN,rod.sample(std::clamp(a+h*z,a,b)).axial_force);
    }
    for (int j = 0; j <= samples; ++j) {
        const double s = length * j / samples;
        const auto p = rod.sample(s);
        const double error = (p.position - target(s, curved)).norm();
        check(std::isfinite(p.axial_force) && std::isfinite(error) &&
              p.tension == std::max(0.,p.axial_force), "invalid sample");
        check(p.axial_force >= m.minN-1e-8 && p.tension <= m.maxT+1e-8, "unresolved peak");
        if (original) {
            const auto q = original->sample(s);
            check((p.position-q.position).norm()<1e-11 && std::abs(p.axial_force-q.axial_force)<1e-8,
                  "knot insertion changed frozen field");
        }
        m.maxShapeError = std::max(m.maxShapeError, error);
        m.rms += (j==0 || j==samples ? .5 : 1.) * p.axial_force * p.axial_force;
        if (curved && !original && j%4==0)
            profile << length/n << ',' << s << ',' << p.axial_force << ',' << p.tension
                    << ',' << p.moment << ',' << error << '\n';
    }
    m.rms = std::sqrt(m.rms / samples);
    const auto e = rod.integrate(0.,length);
    summary << label << ',' << n << ',' << length/n << ',' << m.maxT << ',' << m.minN
            << ',' << m.rms << ',' << m.maxShapeError << ',' << e.length-length
            << ',' << e.bending << ',' << (curved ? .5*ei*length/(radius*radius) : 0.) << '\n';
    return m;
}
} // namespace

int main(int argc, char** argv) try {
    check(argc==2,"usage: dynamics_solver_f18_pure_bending output_dir");
    const std::filesystem::path dir(argv[1]);
    std::filesystem::create_directories(dir);
    std::ofstream summary(dir/"summary.csv"), profile(dir/"profile.csv");
    std::ofstream points(dir/"tension_sites.csv"), loaded(dir/"tension_profile.csv");
    std::ofstream compare(dir/"comparison.csv"), detail(dir/"comparison_profile.csv");
    compare << std::setprecision(15) << "rule,reference_N,h_m,mean_left_N,mean_mid_N,mean_right_N,"
        "min_N,max_N,max_abs_error_N,rms_error_N,max_interface_jump_N,axial_J,bending_J\n";
    detail << std::setprecision(15) << "rule,reference_N,h_m,span,u,s_m,axial_N,tension_N,error_N\n";
    points << std::setprecision(15) << "case,h_m,span,site,s_m,reference_N,axial_N,tension_N,"
        "tension_error_N,axial_error_N\n";
    loaded << std::setprecision(15) << "h_m,s_m,axial_N,tension_N\n";
    summary << std::setprecision(15) << "case,spans,h_m,max_tension_N,min_axial_N,rms_axial_N,"
        "max_shape_error_m,length_error_m,bending_J,reference_bending_J\n";
    profile << std::setprecision(15) << "h_m,s_m,axial_N,tension_N,moment_Nm,shape_error_m\n";
    const auto coarse = fit(5,true);
    auto split = coarse;
    Metrics prev;
    for (int n : {5,10,20,40}) {
        for(double tension:{0.,2.}) compareRules(n,tension,compare,detail);
        tensionCheck(n,false,points,loaded);
        tensionCheck(n,true,points,loaded);
        const auto straight = measure(fit(n,false),"straight",false,summary,profile);
        check(std::max(straight.maxT,-straight.minN)<1e-8,"straight control is not force-free");
        const auto arc = measure(fit(n,true),"arc",true,summary,profile);
        if (n>5) {
            const auto old = split.cuts();
            for (size_t i = 1; i < old.size(); ++i) split.split(.5*(old[i-1]+old[i]));
            measure(split,"split_only",true,summary,profile,&coarse);
            check(arc.maxT<prev.maxT && arc.minN>prev.minN && arc.rms<prev.rms,
                  "refinement did not reduce all axial errors");
        }
        prev=arc;
    }
    check(summary.flush() && profile.flush() && points.flush() && loaded.flush(),"cannot write bending results");
    check(compare.flush() && detail.flush(),"cannot write strain comparison");
    std::cout << "Checked straight controls and subdivision; sampled circular rods at 0 and 2 N.\n";
    return 0;
} catch (const std::exception& e) {
    std::cerr << e.what() << '\n';
    return 1;
}
