#pragma once

#include "dynamics_solver/core/math_types.h"
#include <functional>
#include <memory>
#include <array>
#include <stdexcept>
#include <vector>

namespace dynamics_solver {

class AxialForceCurve;

enum class RodBendingQuadrature { Gauss5, LocalGauss5 };
enum class RodBendingCoordinates { Absolute, NeighborDifferences };
enum class RodAxialLaw { TensionOnly, ElasticRod };
enum class RodAxialStrain { TwoPointLinear, Pointwise, LinearProjection };

struct RodSample {
    Vec3 position, material_velocity;
    double tension, moment, axial_force; // axial_force is signed; tension is never negative.
};
struct RodIntegral {
    Vec3 momentum{};
    double length=0., kinetic=0., axial=0., bending=0., tension=0., moment=0., axial_force=0.;
};
struct RodLoadPoint {
    size_t span;
    double weight; // reference material length
    std::array<double,3> basis;
    Vec3 position,velocity,tangent,transport_acceleration;
};
struct RodWetTerms {
    std::vector<Vec3> forces;
    // Lower block bands indexed by control point and distance from diagonal.
    std::vector<std::array<Mat3,3>> added_mass;
    Vec3 weight,drag,damping,tip;
    double water_kinetic=0.;
};
struct RodIterationStats {
    int iterations=0, half_updates=0;
    double raw_error=0.;
};
// Read-only trace of a trial: index, raw defect norm, inlet bending force,
// current displacement correction, and its undamped fixed-point image.
using RodIterationObserver = std::function<void(int,double,Vec3,const std::vector<Vec3>&,const std::vector<Vec3>&)>;
class RodIterationLimit : public std::runtime_error {
public:
    using std::runtime_error::runtime_error;
};

// Open C1 quadratic spline in a permanent material coordinate. Only the
// inlet knot moves. Samples for initialization are at the Greville sites.
class QuadraticRod {
public:
    static constexpr int default_max_iterations = 100;
    static constexpr double default_raw_tolerance = 1e-7; // Acceleration defect, m/s^2.
    QuadraticRod(std::vector<double> cuts, double EA, double EI, double density, double payout,
                 int max_iterations = default_max_iterations, bool relax_reversals = false,
                 RodBendingQuadrature bending_rule = RodBendingQuadrature::Gauss5,
                 double reversal_weight = .5,
                 RodBendingCoordinates coordinates = RodBendingCoordinates::Absolute,
                 double raw_tolerance = default_raw_tolerance,
                 RodAxialLaw axial_law = RodAxialLaw::TensionOnly,
                 double compression_ratio = 1.,
                 RodAxialStrain axial_strain = RodAxialStrain::TwoPointLinear,
                 std::shared_ptr<const AxialForceCurve> axial_curve = {});
    const std::vector<double>& cuts() const { return cuts_; }
    const std::vector<Vec3>& controlPositions() const { return x_; }
    const std::vector<Vec3>& controlVelocities() const { return v_; }
    std::vector<double> sites() const;
    void initialize(const std::vector<Vec3>& positions, const std::vector<Vec3>& material_velocities);
    // Restore actual coefficients of this knot vector, without fitting sampled fields.
    void restoreControls(const std::vector<Vec3>& positions,const std::vector<Vec3>& velocities);
    RodSample sample(double material) const;
    RodIntegral integrate(double first,double last) const;
    std::vector<Vec3> internalForces() const;
    std::vector<RodLoadPoint> fixedLoadPoints() const;
    std::vector<RodLoadPoint> wetLoadPoints(double speed_rate) const;
    double inletSpeed() const {return speed_;}
    void stepMovingWet(double dt,double end_speed,const RodWetTerms& wet);
    void removeFirstKnot();
    double meanSpanTension(std::size_t span_index) const;
    void stepFixedWet(double dt,const RodWetTerms& wet);
    // Fixed inlet, natural free end. Optional supplied generalized loads are
    // already assembled; the rod does not construct environmental loads.
    void step(double dt, const std::vector<Vec3>& external={}, RodIterationStats* stats=nullptr,
              const RodIterationObserver* observe=nullptr);
    void step(double dt, const std::vector<Vec3>& external, RodIterationStats* stats,
              const RodIterationObserver* observe, double reversal_weight);
    void split(double material);
private:
    RodSample sampleImpl(double material, double* energy_density) const;
    void stepImpl(double dt,const std::vector<Vec3>& external,RodIterationStats* stats,
                  const RodIterationObserver* observe,double reversal_weight,const RodWetTerms* wet,double speed_rate=0.);
    std::vector<double> cuts_;
    std::vector<Vec3> x_,v_;
    double ea_,ei_,rho_,speed_;
    int max_iterations_;
    bool relax_reversals_;
    RodBendingQuadrature bending_rule_;
    double reversal_weight_;
    RodBendingCoordinates coordinates_;
    double raw_tolerance_;
    RodAxialLaw axial_law_;
    double compression_ratio_;
    RodAxialStrain axial_strain_;
    std::shared_ptr<const AxialForceCurve> axial_curve_;
};
}
