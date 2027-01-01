#include "dynamics_solver/model/quadratic_rod.h"
#include "dynamics_solver/model/axial_force_curve.h"
#include "dynamics_solver/model/axial_material.h"
#include <algorithm>
#include <array>
#include <cmath>
#include <iomanip>
#include <sstream>
#include <stdexcept>
#include <string>

namespace dynamics_solver {
namespace {
void need(bool ok,const char* msg) { if(!ok) throw std::invalid_argument(msg); }
constexpr double gp[]={.046910077030668,.230765344947158,.5,.769234655052842,.953089922969332};
constexpr double gw[]={.118463442528095,.239314335249683,.284444444444444,.239314335249683,.118463442528095};
constexpr double g=.28867513459481288225;
using Triple=std::array<double,3>;
// Time derivatives at fixed material, not at a fixed fraction of a growing span.
struct Jet { double a=0.,d=0.,dd=0.; };
Jet operator-(Jet x,Jet y){return {x.a-y.a,x.d-y.d,x.dd-y.dd};}
Jet operator*(Jet x,Jet y){return {x.a*y.a,x.d*y.a+x.a*y.d,x.dd*y.a+2*x.d*y.d+x.a*y.dd};}
Jet operator/(Jet x,Jet y){
    const double a=x.a/y.a,d=(x.d-a*y.d)/y.a;
    return {a,d,(x.dd-a*y.dd-2*d*y.d)/y.a};
}
struct Basis { Triple n,ds,dss,dt,dtt; };
Basis basis(const std::vector<double>& c,size_t i,double s,double speed,double rate=0.) {
    const auto knot=[&](size_t k){return Jet{c[k],k==0?-speed:0.,k==0?-rate:0.};};
    const Jet a=knot(i), b=knot(i+1), h=b-a, z=(Jet{s}-a)/h, one{1.}, u=one-z;
    const Jet l=h/(b-knot(i?i-1:0)),r=h/(knot(std::min(i+2,c.size()-1))-a);
    const Jet n0=l*u*u,n2=r*z*z,n1=one-n0-n2;
    const double d0=-2*l.a*u.a/h.a,d2=2*r.a*z.a/h.a;
    const double dd0=2*l.a/(h.a*h.a),dd2=2*r.a/(h.a*h.a);
    return {{n0.a,n1.a,n2.a},{d0,-d0-d2,d2},{dd0,-dd0-dd2,dd2},
        {n0.d,n1.d,n2.d},{n0.dd,n1.dd,n2.dd}};
}
Vec3 field(const std::vector<Vec3>& x,size_t i,const Triple& w) {
    return x[i]*w[0]+x[i+1]*w[1]+x[i+2]*w[2];
}
size_t span(const std::vector<double>& c,double s) {
    need(s>=c.front() && s<=c.back(),"sample outside active material");
    return std::min(size_t(std::upper_bound(c.begin(),c.end(),s)-c.begin()-1),c.size()-2);
}
struct Strains { double e[2]; Vec3 t[2]; Basis b[2]; };
Strains axial(const std::vector<double>& c,const std::vector<Vec3>& x,size_t i) {
    Strains a{};
    for(int j=0;j<2;++j){
        const double z=.5+(j?g:-g);
        a.b[j]=basis(c,i,c[i]+z*(c[i+1]-c[i]),0.);
        const Vec3 dx=field(x,i,a.b[j].ds);const double l=dx.norm();
        need(l>1e-10 && std::isfinite(l),"collapsed quadratic tangent");
        a.t[j]=dx*(1./l);a.e[j]=l-1.;
    }
    return a;
}
Vec3 derivative(const std::vector<Vec3>& x,size_t i,const Triple& w,RodBendingCoordinates coordinates) {
    // Both derivative bases sum to zero; their middle control can be the local origin.
    if(coordinates==RodBendingCoordinates::NeighborDifferences)
        return (x[i]-x[i+1])*w[0]+(x[i+2]-x[i+1])*w[2];
    return field(x,i,w);
}
struct Geometry {double l; Vec3 t, h, k;};
Geometry geom(const std::vector<Vec3>& x,size_t i,const Basis& b,RodBendingCoordinates coordinates) {
    const Vec3 dx=derivative(x,i,b.ds,coordinates),h=derivative(x,i,b.dss,coordinates);const double l=dx.norm();
    need(l>1e-10 && std::isfinite(l),"invalid quadratic tangent");
    const Vec3 t=dx*(1./l);
    return {l,t,h,(h-t*dot(t,h))*(1./l)};
}
double twoPointStrain(const Strains& a,double z) {
    const double w=.5+(z-.5)/(2*g);
    return (1-w)*a.e[0]+w*a.e[1];
}
// L2 projection on one reference span, in the orthogonal basis {1, xi},
// xi = 2*z-1. Project the strain variation with exactly the same weights.
struct ProjectedStrain {
    double mean=0., slope=0.;
    std::array<Vec3,3> dMean{}, dSlope{};
    double value(double z) const {return mean+slope*(2.*z-1.);}

    // On each side of zero strain, both energy and virtual work are quadratic.
    template<class F> void visit(double lo,double hi,F fn) const {
        auto panel=[&](double a,double b){
            for (double u : {.5-g,.5+g}) {
                const double z=a+(b-a)*u;
                fn(2.*z-1.,value(z),.5*(b-a));
            }
        };
        if (slope!=0.) {
            const double zero=.5*(1.-mean/slope);
            if (lo<zero && zero<hi) {
                panel(lo,zero);
                panel(zero,hi);
                return;
            }
        }
        panel(lo,hi);
    }
};
ProjectedStrain projectStrain(const std::vector<double>& c,const std::vector<Vec3>& x,
                              size_t i,RodBendingCoordinates coordinates) {
    ProjectedStrain p;
    for(int j=0;j<5;++j) {
        const auto b=basis(c,i,c[i]+(c[i+1]-c[i])*gp[j],0.);
        const auto k=geom(x,i,b,coordinates);
        const double w=gw[j], wx=3.*w*(2.*gp[j]-1.);
        p.mean+=w*(k.l-1.);
        p.slope+=wx*(k.l-1.);
        for(int m=0;m<3;++m) {
            p.dMean[m]+=k.t*(w*b.ds[m]);
            p.dSlope[m]+=k.t*(wx*b.ds[m]);
        }
    }
    return p;
}
// On a quadratic span r_s is affine. Resolve the most compressed point
// (including either endpoint) before sampling the bending integrand.
struct BendPanel {
    double a,b;
    Vec3 left,right;
    bool refine(double relative_limit2=.25) const {
        const Vec3 d=right-left;
        const double dd=d.norm2(),z=dd>0.?std::clamp(-dot(left,d)/dd,0.,1.):0.;
        const double min2=(left+d*z).norm2();
        need(std::isfinite(min2) && min2>1e-20,"degenerate quadratic tangent in bending panel");
        return dd>relative_limit2*min2;
    }
    template<class Sample> void visit(const Sample& sample,double relative_limit2=.25) const {
        if(refine(relative_limit2)){
            const double mid=a+.5*(b-a);
            need(a<mid && mid<b,"unresolvable quadratic bending panel");
            const auto tangent=(left+right)*.5;
            BendPanel{a,mid,left,tangent}.visit(sample,relative_limit2);
            BendPanel{mid,b,tangent,right}.visit(sample,relative_limit2);
        }else{
            for(int j=0;j<5;++j)sample(a+(b-a)*gp[j],(b-a)*gw[j]);
        }
    }
};
BendPanel bendingPanel(const std::vector<double>& c,size_t i,const std::vector<Vec3>& x,double a,double b){
    const auto tangent=[&](double s){
        const auto ds=basis(c,i,s,0.).ds;
        return (x[i]-x[i+1])*ds[0]+(x[i+2]-x[i+1])*ds[2];
    };
    return {a,b,tangent(a),tangent(b)};
}
double curveStrain(const AxialForceCurve& curve,double stretch,size_t i,double s) {
    // At the representable end stretch, subtraction can round above the last strain.
    if(stretch==1.+curve.maxStrain() && stretch>1.)return curve.maxStrain();
    if(stretch>1.+curve.maxStrain()){
        std::ostringstream message;
        message<<std::setprecision(17)<<"quadratic-rod line.EA: span="<<i<<" material_s="<<s
               <<" strain="<<stretch-1.<<" exceeds maximum "<<curve.maxStrain();
        throw std::out_of_range(message.str());
    }
    return stretch-1.;
}
struct CurveSpan {
    Vec3 left,delta;
    double minimum;
    Vec3 tangent(double z) const {return left+delta*z;}
};
CurveSpan curveSpan(const AxialForceCurve& curve,const std::vector<double>& c,const std::vector<Vec3>& x,
                    size_t i,double a,double b,RodBendingCoordinates coordinates) {
    const auto left=derivative(x,i,basis(c,i,a,0.).ds,coordinates);
    const auto right=derivative(x,i,basis(c,i,b,0.).ds,coordinates);
    // |r_s| is convex on a quadratic span. Both ends must be in range,
    // even when the entire overstretched region falls between Gauss samples.
    curveStrain(curve,left.norm(),i,a);
    curveStrain(curve,right.norm(),i,b);
    const auto d=right-left;
    const double dd=d.norm2(),z=dd>0.?std::clamp(-dot(left,d)/dd,0.,1.):0.;
    const double min2=(left+d*z).norm2();
    need(std::isfinite(min2) && min2>1e-20,"degenerate quadratic tangent in material curve span");
    return {left,d,z};
}
void validateCurveState(const AxialForceCurve& curve,const std::vector<double>& c,const std::vector<Vec3>& x,
                        RodBendingCoordinates coordinates) {
    for(size_t i=0;i+1<c.size();++i)curveSpan(curve,c,x,i,c[i],c[i+1],coordinates);
}

// Integrate virtual work and stored energy on identical material intervals.
// On each side of minimum stretch every table breakpoint has at most one root.
template<class Sample>
void visitCurveSpan(const AxialForceCurve& curve,const std::vector<double>& c,const std::vector<Vec3>& x,
                    size_t i,double a,double b,RodBendingCoordinates coordinates,const Sample& sample) {
    const auto span=curveSpan(curve,c,x,i,a,b,coordinates);
    const auto panel=[&](double lo,double hi){
        const double first=a+(b-a)*lo,last=a+(b-a)*hi;
        if(first>=last)return;
        BendPanel{first,last,span.tangent(lo),span.tangent(hi)}.visit([&](double s,double w){
            const auto ds=basis(c,i,s,0.).ds;
            const auto dx=derivative(x,i,ds,coordinates);
            const double l=dx.norm();
            const auto response=evaluateAxialMaterial(curve,curveStrain(curve,l,i,s));
            sample(ds,dx*(1./l),response,w);
        },.01);
    };
    for(double end : {0.,1.}){
        const double low=span.tangent(span.minimum).norm(),high=span.tangent(end).norm();
        if(high<=1. || end==span.minimum)continue;
        double start=span.minimum;
        for(size_t j=0;j<curve.size();++j){
            const double target=1.+curve.point(j).strain;
            if(target<=low)continue;
            if(target>=high)break;
            double inner=start,outer=end;
            for(int k=0;k<53;++k){
                const double mid=.5*(inner+outer);
                if(mid==inner || mid==outer)break;
                if(span.tangent(mid).norm()<target)inner=mid;else outer=mid;
            }
            const double root=.5*(inner+outer);
            if(j!=0)panel(std::min(start,root),std::max(start,root));
            start=root;
        }
        panel(std::min(start,end),std::max(start,end));
    }
}
std::vector<Vec3> forces(const std::vector<double>& c,const std::vector<Vec3>& x,double ea,double ei,RodBendingQuadrature rule,RodBendingCoordinates coordinates,double compression_ratio,RodAxialStrain strain_rule,const AxialForceCurve* curve=nullptr) {
    std::vector<Vec3> f(x.size());
    const bool pointwise=strain_rule==RodAxialStrain::Pointwise;
    const bool projected=strain_rule==RodAxialStrain::LinearProjection;
    for(size_t i=0;i+1<c.size();++i) {
        const double h=c[i+1]-c[i];const auto a=pointwise||projected?Strains{}:axial(c,x,i);
        if(curve) {
            visitCurveSpan(*curve,c,x,i,c[i],c[i+1],coordinates,
                [&](const Triple& ds,Vec3 t,const AxialResponse& response,double w){
                    for(int m=0;m<3;++m)f[i+m]-=t*(response.force*ds[m]*w);
                });
        }
        if(projected) {
            const auto p=projectStrain(c,x,i,coordinates);
            p.visit(0.,1.,[&](double xi,double strain,double w){
                const double load=h*w*evaluateAxialMaterial(ea,strain,compression_ratio).force;
                for(int m=0;m<3;++m) f[i+m]-=(p.dMean[m]+p.dSlope[m]*xi)*load;
            });
        }
        const bool local=ei>0. && rule==RodBendingQuadrature::LocalGauss5 &&
            bendingPanel(c,i,x,c[i],c[i+1]).refine();
        const double base_ei=local?0.:ei;
        for(int j=0;j<5;++j) {
            const double z=gp[j],w=.5+(z-.5)/(2*g),dw=h*gw[j];
            const auto b=basis(c,i,c[i]+h*z,0.);
            const auto k=geom(x,i,b,coordinates);
            const Vec3 dh=k.k*(base_ei/k.l);
            const Vec3 dg=(k.t*k.k.norm2()+k.k*(dot(k.t,k.h)/k.l))*(-base_ei/k.l);
            if(projected || curve) {
                for(int m=0;m<3;++m) f[i+m]-=(dg*b.ds[m]+dh*b.dss[m])*dw;
                continue;
            }
            const double strain=pointwise?k.l-1.:twoPointStrain(a,z);
            const double T=evaluateAxialMaterial(ea,strain,compression_ratio).force;
            for(int m=0;m<3;++m){
                // Variation of the same axial strain used in the energy.
                const Vec3 de=pointwise?k.t*b.ds[m]:(1-w)*a.b[0].ds[m]*a.t[0]+w*a.b[1].ds[m]*a.t[1];
                f[i+m]-=(dg*b.ds[m]+dh*b.dss[m]+T*de)*dw;
            }
        }
        if(local)bendingPanel(c,i,x,c[i],c[i+1]).visit([&](double s,double dw){
            const auto b=basis(c,i,s,0.);const auto k=geom(x,i,b,coordinates);
            const Vec3 dh=k.k*(ei/k.l);
            const Vec3 dg=(k.t*k.k.norm2()+k.k*(dot(k.t,k.h)/k.l))*(-ei/k.l);
            for(int m=0;m<3;++m)f[i+m]-=(dg*b.ds[m]+dh*b.dss[m])*dw;
        });
    }
    return f;
}
std::vector<Vec3> interpolate(const std::vector<double>& c,const std::vector<double>& s,std::vector<Vec3> rhs) {
    std::vector<Triple> m(s.size());
    for(size_t j=0;j<s.size();++j){
        const size_t i=span(c,s[j]);const auto b=basis(c,i,s[j],0.);
        for(int k=0;k<3;++k) if(b.n[k]!=0.) m[j].at(i+k+1-j)=b.n[k];
    }
    for(size_t i=1;i<s.size();++i){
        double l=m[i][0]/m[i-1][1];m[i][1]-=l*m[i-1][2];rhs[i]-=rhs[i-1]*l;
    }
    for(size_t i=s.size();i-->0;) rhs[i]=(rhs[i]-(i+1<s.size()?rhs[i+1]*m[i][2]:Vec3{}))*(1./m[i][1]);
    return rhs;
}
// Lower band of M and its Cholesky factor (three nonzero entries per row).
template<size_t B> void factor(std::vector<std::array<double,B>>& m){
    for(size_t i=0;i<m.size();++i) for(size_t j=i>=B?i+1-B:0;j<=i;++j){
        double a=m[i][i-j];
        for(size_t k=i>=B?i+1-B:0;k<j;++k) a-=m[i][i-k]*m[j][j-k];
        if(i==j) {need(a>0.,"singular rod mass");m[i][0]=std::sqrt(a);}
        else m[i][i-j]=a/m[j][0];
    }
}
template<size_t B,class T> void solveMass(const std::vector<std::array<double,B>>& m,std::vector<T>& v){
    for(size_t i=0;i<v.size();++i){
        for(size_t d=1;d<B && d<=i;++d)v[i]-=v[i-d]*m[i][d];v[i]=v[i]*(1./m[i][0]);
    }
    for(size_t i=v.size();i-->0;){
        for(size_t d=1;d<B && i+d<v.size();++d)v[i]-=v[i+d]*m[i+d][d];v[i]=v[i]*(1./m[i][0]);
    }
}
}

QuadraticRod::QuadraticRod(std::vector<double> c,double ea,double ei,double rho,double u,int max_iterations,bool relax_reversals,RodBendingQuadrature bending_rule,double reversal_weight,RodBendingCoordinates coordinates,double raw_tolerance,RodAxialLaw law,double compression_ratio,RodAxialStrain strain_rule,std::shared_ptr<const AxialForceCurve> curve)
    :cuts_(std::move(c)),ea_(ea),ei_(ei),rho_(rho),speed_(u),max_iterations_(max_iterations),relax_reversals_(relax_reversals),bending_rule_(bending_rule),reversal_weight_(reversal_weight),coordinates_(coordinates),raw_tolerance_(raw_tolerance),axial_law_(law),compression_ratio_(law==RodAxialLaw::ElasticRod?compression_ratio:0.),axial_strain_(strain_rule),axial_curve_(std::move(curve)){
    if(axial_curve_) {
        need(ea==0.,"quadratic-rod requires either scalar EA or an axial curve");
        need(u==0. && law==RodAxialLaw::TensionOnly,"quadratic-rod curve requires fixed length and tension only");
        need(strain_rule==RodAxialStrain::Pointwise,"quadratic-rod curve requires model.axial_strain=pointwise");
    }
    need(std::isfinite(compression_ratio) && compression_ratio>=0. && std::isfinite(ea*compression_ratio),"invalid compression stiffness ratio");
    need(std::isfinite(raw_tolerance_) && raw_tolerance_>0.,"time.raw_tolerance_ms2 must be positive and finite");
    need(reversal_weight>0. && reversal_weight<=1.,"invalid quadratic reversal_weight");
    need(max_iterations_>0,"quadratic max_iterations must be a positive integer");
    need(cuts_.size()>=2 && (axial_curve_ || ea>0.) && ei>=0. && rho>0. && u>=0. && std::isfinite(ea+ei+rho+u),"invalid rod parameters");
    for(size_t i=0;i<cuts_.size();++i)need(std::isfinite(cuts_[i]) && (!i || cuts_[i]>cuts_[i-1]),"invalid material knots");
}
std::vector<double> QuadraticRod::sites() const {
    std::vector<double> s{cuts_.front()};
    for(size_t i=1;i<cuts_.size();++i)s.push_back(.5*(cuts_[i-1]+cuts_[i]));
    s.push_back(cuts_.back());return s;
}
void QuadraticRod::initialize(const std::vector<Vec3>& p,const std::vector<Vec3>& v) {
    const auto s=sites();need(p.size()==s.size() && v.size()==s.size(),"wrong number of Greville samples");
    auto x=interpolate(cuts_,s,p);auto rhs=v;
    for(size_t j=0;j<s.size();++j) {
        need(std::isfinite(p[j].norm2()) && std::isfinite(v[j].norm2()),"nonfinite initial state");
        const auto i=span(cuts_,s[j]);rhs[j]-=field(x,i,basis(cuts_,i,s[j],speed_).dt);
    }
    rhs[0]={}; // fixed spatial fairlead; its material velocity includes the inlet flux
    if(axial_curve_)validateCurveState(*axial_curve_,cuts_,x,coordinates_);
    v_=interpolate(cuts_,s,rhs);x_=std::move(x);
}
void QuadraticRod::restoreControls(const std::vector<Vec3>& p,const std::vector<Vec3>& v){
    need(p.size()==cuts_.size()+1 && v.size()==p.size(),"wrong number of rod control coefficients");
    for(size_t j=0;j<p.size();++j)need(std::isfinite(p[j].norm2()) && std::isfinite(v[j].norm2()),"nonfinite rod controls");
    need(v.front().norm2()==0.,"fixed inlet must have zero control velocity");
    if(axial_curve_)validateCurveState(*axial_curve_,cuts_,p,coordinates_);
    x_=p;v_=v;
}
RodSample QuadraticRod::sample(double s) const {
    return sampleImpl(s,nullptr);
}
RodSample QuadraticRod::sampleImpl(double s,double* energy_density) const {
    need(!x_.empty(),"uninitialized rod");const auto i=span(cuts_,s);const auto b=basis(cuts_,i,s,speed_);
    const auto k=geom(x_,i,b,coordinates_);
    const double z=(s-cuts_[i])/(cuts_[i+1]-cuts_[i]);
    double strain;
    if(axial_strain_==RodAxialStrain::LinearProjection)
        strain=projectStrain(cuts_,x_,i,coordinates_).value(z);
    else if(axial_strain_==RodAxialStrain::Pointwise)
        strain=k.l-1.;
    else strain=twoPointStrain(axial(cuts_,x_,i),z);
    const auto response=axial_curve_?evaluateAxialMaterial(*axial_curve_,curveStrain(*axial_curve_,k.l,i,s)):
        evaluateAxialMaterial(ea_,strain,compression_ratio_,AxialEnergyForm::LegacyForce);
    if(energy_density) *energy_density=response.energy_density;
    const double n=response.force;
    return {field(x_,i,b.n),field(v_,i,b.n)+field(x_,i,b.dt),std::max(0.,n),ei_*k.k.norm(),n};
}
RodIntegral QuadraticRod::integrate(double first,double last) const {
    need(!x_.empty() && first>=cuts_.front() && last<=cuts_.back() && first<last,"invalid rod integral");
    RodIntegral sum;
    const bool projected=axial_strain_==RodAxialStrain::LinearProjection;
    for(size_t i=0;i+1<cuts_.size();++i){
        const double a=std::max(first,cuts_[i]),b=std::min(last,cuts_[i+1]);if(b<=a)continue;
        if(axial_curve_) {
            visitCurveSpan(*axial_curve_,cuts_,x_,i,a,b,coordinates_,
                [&](const Triple&,Vec3,const AxialResponse& response,double w){
                    sum.axial+=w*response.energy_density;
                    sum.axial_force+=w*response.force;
                    sum.tension+=w*response.force;
                });
        }
        if(projected) {
            // A material-band query must not refit the field on the shorter interval.
            const double h=cuts_[i+1]-cuts_[i];
            const auto p=projectStrain(cuts_,x_,i,coordinates_);
            p.visit((a-cuts_[i])/h,(b-cuts_[i])/h,[&](double,double strain,double w){
                const auto response=evaluateAxialMaterial(ea_,strain,compression_ratio_);
                sum.axial+=h*w*response.energy_density;
                sum.axial_force+=h*w*response.force;
                sum.tension+=h*w*std::max(0.,response.force);
            });
        }
        const bool local=ei_>0. && bending_rule_==RodBendingQuadrature::LocalGauss5 &&
            bendingPanel(cuts_,i,x_,a,b).refine();
        for(int j=0;j<5;++j){
            const double s=a+(b-a)*gp[j],w=(b-a)*gw[j];
            RodSample p{};
            if(projected || axial_curve_) {
                const auto q=basis(cuts_,i,s,speed_);
                p.material_velocity=field(v_,i,q.n)+field(x_,i,q.dt);
                p.moment=ei_*geom(x_,i,q,coordinates_).k.norm();
            } else {
                double density;
                p=sampleImpl(s,&density);
                sum.axial+=density*w;
                sum.tension+=w*p.tension;sum.axial_force+=w*p.axial_force;
            }
            sum.length+=w*field(x_,i,basis(cuts_,i,s,0.).ds).norm();
            sum.momentum+=p.material_velocity*(rho_*w);sum.kinetic+=.5*rho_*w*p.material_velocity.norm2();
            if(!local)sum.bending+=ei_>0.?.5*w*p.moment*p.moment/ei_:0.;
            sum.moment+=w*p.moment;
        }
        if(local)bendingPanel(cuts_,i,x_,a,b).visit([&](double s,double w){
            sum.bending+=.5*w*ei_*geom(x_,i,basis(cuts_,i,s,0.),coordinates_).k.norm2();
        });
    }return sum;
}
std::vector<Vec3> QuadraticRod::internalForces() const {
    need(!x_.empty(),"uninitialized rod");return forces(cuts_,x_,ea_,ei_,bending_rule_,coordinates_,compression_ratio_,axial_strain_,axial_curve_.get());
}
double QuadraticRod::meanSpanTension(std::size_t i) const {
    need(!x_.empty() && i<cuts_.size()-1,"invalid rod span");
    if(axial_strain_!=RodAxialStrain::TwoPointLinear)
        return integrate(cuts_[i],cuts_[i+1]).tension/(cuts_[i+1]-cuts_[i]);
    const auto a=axial(cuts_,x_,i);
    // The positive part of the linear strain is a triangle on a partly slack span.
    // Use the signed extension of the tensile branch to locate zero tension.
    const double left=evaluateAxialMaterial(ea_,twoPointStrain(a,0.),1.).force;
    const double right=evaluateAxialMaterial(ea_,twoPointStrain(a,1.),1.).force;
    const double hi=std::max(left,right),lo=std::min(left,right);
    if(hi<=0.)return 0.;
    if(lo>=0.)return .5*(lo+hi);
    return .5*hi*(hi/(hi-lo));
}
std::vector<RodLoadPoint> QuadraticRod::fixedLoadPoints() const {
    need(speed_==0. && !x_.empty(),"wet quadrature requires an initialized fixed-length rod");
    return wetLoadPoints(0.);
}
std::vector<RodLoadPoint> QuadraticRod::wetLoadPoints(double rate) const {
    need(!x_.empty() && std::isfinite(rate),"invalid wet rod quadrature");
    std::vector<RodLoadPoint> points;points.reserve(5*(cuts_.size()-1));
    for(size_t i=0;i+1<cuts_.size();++i)for(int j=0;j<5;++j){
        const double h=cuts_[i+1]-cuts_[i];
        const auto b=basis(cuts_,i,cuts_[i]+h*gp[j],speed_,rate);
        points.push_back({i,h*gw[j],b.n,field(x_,i,b.n),field(v_,i,b.n)+field(x_,i,b.dt),
            geom(x_,i,b,coordinates_).t,2.*field(v_,i,b.dt)+field(x_,i,b.dtt)});
    }
    return points;
}
void QuadraticRod::stepFixedWet(double dt,const RodWetTerms& wet) {
    need(speed_==0. && wet.added_mass.size()==x_.size() && wet.forces.size()==x_.size(),"invalid fixed rod wet terms");
    stepImpl(dt,wet.forces,nullptr,nullptr,reversal_weight_,&wet);
}
void QuadraticRod::stepMovingWet(double dt,double end_speed,const RodWetTerms& wet) {
    need(!axial_curve_,"quadratic-rod curve does not support moving length");
    need(dt>0. && std::isfinite(end_speed) && wet.added_mass.size()==x_.size() && wet.forces.size()==x_.size(),
         "invalid moving rod wet step");
    stepImpl(dt,wet.forces,nullptr,nullptr,reversal_weight_,&wet,(end_speed-speed_)/dt);
    speed_=end_speed;
}
void QuadraticRod::split(double s) {
    need(!axial_curve_,"quadratic-rod curve does not support knot insertion");
    const auto i=span(cuts_,s);
    need(s>cuts_[i] && s<cuts_[i+1],"split must be inside a span");
    auto c=cuts_;c.insert(c.begin()+i+1,s);
    auto next=*this;next.cuts_=std::move(c);
    std::vector<Vec3> p,v;
    for(double site:next.sites()){const auto old=sample(site);p.push_back(old.position);v.push_back(old.material_velocity);}
    next.initialize(p,v);*this=std::move(next);
}
void QuadraticRod::removeFirstKnot() {
    need(!axial_curve_,"quadratic-rod curve does not support knot removal");
    need(cuts_.size()>=3,"no interior inlet knot to remove");
    auto next=*this;
    next.cuts_.erase(next.cuts_.begin()+1);
    // Knot insertion only mixes the first inner control with its neighbors.
    // Retain both endpoints and all unaffected controls. Fit position in L2
    // over the old spans, then use the remaining velocity to preserve momentum.
    next.x_.erase(next.x_.begin()+1);next.v_.erase(next.v_.begin()+1);
    next.x_[1]={};next.v_[1]={};
    Vec3 rhs{};double gram=0.,mass=0.;
    auto visit=[&](auto fn){
        for(size_t i=0;i<std::min(size_t(3),cuts_.size()-1);++i)
            for(int j=0;j<5;++j){
                const double h=cuts_[i+1]-cuts_[i],s=cuts_[i]+gp[j]*h;
                const auto k=span(next.cuts_,s);const auto b=basis(next.cuts_,k,s,speed_);
                const double n=k<=1?b.n[1-k]:0.;
                fn(i,basis(cuts_,i,s,speed_),k,b,n,h*gw[j]);
            }
    };
    visit([&](size_t i,const Basis& old,size_t k,const Basis& b,double n,double w){
        rhs+=(field(x_,i,old.n)-field(next.x_,k,b.n))*(w*n);gram+=w*n*n;mass+=w*n;
    });
    need(gram>0. && mass>0.,"singular knot removal");
    next.x_[1]=rhs*(1./gram);rhs={};
    visit([&](size_t i,const Basis& old,size_t k,const Basis& b,double,double w){
        rhs+=(field(v_,i,old.n)+field(x_,i,old.dt)-field(next.v_,k,b.n)-field(next.x_,k,b.dt))*w;
    });
    next.v_[1]=rhs*(1./mass);
    *this=std::move(next);
}
void QuadraticRod::step(double dt,const std::vector<Vec3>& external,RodIterationStats* stats,const RodIterationObserver* observe){
    step(dt,external,stats,observe,reversal_weight_);
}
void QuadraticRod::step(double dt,const std::vector<Vec3>& external,RodIterationStats* stats,const RodIterationObserver* observe,double reversal_weight){
    stepImpl(dt,external,stats,observe,reversal_weight,nullptr);
}
void QuadraticRod::stepImpl(double dt,const std::vector<Vec3>& external,RodIterationStats* stats,const RodIterationObserver* observe,double reversal_weight,const RodWetTerms* wet,double speed_rate){
    need(reversal_weight>0. && reversal_weight<=1.,"invalid quadratic reversal weight");
    need(!x_.empty() && dt>0 && std::isfinite(dt) && (external.empty() || external.size()==x_.size()),"invalid rod step");
    auto c=cuts_;c[0]-=dt*(speed_+.5*dt*speed_rate);const auto n=x_.size();
    need(c[0]<c[1],"rod step crosses first material knot");
    std::vector<Triple> m(n);std::vector<Vec3> rhs(n),base=x_,trial(n),dq(n);
    const auto& inertia_knots=wet?cuts_:c;
    for(size_t i=0;i+1<c.size();++i)for(int j=0;j<5;++j){
        const double h=inertia_knots[i+1]-inertia_knots[i],w=rho_*gw[j]*h;
        const auto b=basis(inertia_knots,i,inertia_knots[i]+h*gp[j],speed_,speed_rate);
        const Vec3 transport=2.*field(v_,i,b.dt)+field(x_,i,b.dtt);
        for(int r=0;r<3;++r){
            rhs[i+r]-=transport*(w*b.n[r]);
            for(int k=0;k<=r;++k)m[i+r][r-k]+=w*b.n[r]*b.n[k];
        }
    }
    std::vector<std::array<double,9>> tensor;
    std::vector<double> flat;
    if(wet){
        // Three neighboring controls, three DOFs per control: scalar half-bandwidth 8.
        tensor.resize(3*n);flat.resize(3*n);
        for(int r=0;r<3;++r)tensor[r][0]=1.;
        for(size_t i=1;i<n;++i)for(size_t d=0;d<3 && d<i;++d)
            for(int r=0;r<3;++r)for(int k=0;k<3;++k){
                if(!d && k>r)continue;
                tensor[3*i+r][3*d+r-k]=wet->added_mass[i][d].v[r][k]+(r==k?m[i][d]:0.);
            }
        factor(tensor);
    }else{
        m[0][0]=1.;m[1][1]=0.;m[2][2]=0.;factor(m);
    }
    for(size_t i=0;i<n;++i){base[i]+=v_[i]*dt;if(!external.empty())rhs[i]+=external[i];}
    if(stats)*stats={};
    std::vector<Vec3> previous(relax_reversals_?n:0);
    // Only the trial update may be shortened, never the strain or the defect.
    // The last accepted state is a feasible starting point for a fixed inlet.
    std::vector<Vec3> feasible(axial_curve_?n:0);
    if(axial_curve_)for(size_t i=0;i<n;++i)feasible[i]=x_[i]-base[i];
    int backtracks=0;
    double previous_error=0.;
    int reversals=0;
    bool relaxed=false;
    for(int it=0;it<max_iterations_;++it){
        for(size_t i=0;i<n;++i)trial[i]=base[i]+dq[i];
        std::vector<Vec3> a;
        try {
            a=forces(c,trial,ea_,ei_,bending_rule_,coordinates_,compression_ratio_,axial_strain_,axial_curve_.get());
        } catch(const std::out_of_range& error) {
            if(!axial_curve_)throw;
            if(it+1==max_iterations_ || backtracks>=12)
                throw std::out_of_range(std::string(error.what())+"; backtracks="+std::to_string(backtracks));
            for(size_t i=0;i<n;++i)dq[i]=it==0?feasible[i]:(dq[i]+feasible[i])*.5;
            ++backtracks;
            continue;
        }
        if(axial_curve_)feasible=dq;
        for(size_t i=0;i<n;++i)a[i]+=rhs[i];a[0]={};
        if(wet){
            for(size_t i=0;i<n;++i){flat[3*i]=a[i].x;flat[3*i+1]=a[i].y;flat[3*i+2]=a[i].z;}
            solveMass(tensor,flat);
            for(size_t i=0;i<n;++i)a[i]={flat[3*i],flat[3*i+1],flat[3*i+2]};
        }else solveMass(m,a);
        double err=0.,product=0.,norm2=0.,previous_norm2=0.;
        for(size_t i=0;i<n;++i){
            const Vec3 next=a[i]*(dt*dt);
            need(std::isfinite(next.norm2()),"nonfinite quadratic rod step");
            const Vec3 change=next-dq[i];
            err=std::max(err,change.norm()/(dt*dt));
            if(relax_reversals_ && !relaxed){
                product+=dot(change,previous[i]);norm2+=change.norm2();previous_norm2+=previous[i].norm2();
                previous[i]=change;
            }
            a[i]=next;
        }
        if(stats){stats->iterations=it+1;stats->raw_error=err;}
        if(observe)(*observe)(it+1,err,forces(c,trial,0.,ei_,bending_rule_,coordinates_,compression_ratio_,axial_strain_).front(),dq,a);
        // Judge the original fixed-point defect, never the shortened update.
        if(err<raw_tolerance_){
            if(axial_curve_){
                for(size_t i=0;i<n;++i)trial[i]=base[i]+a[i];
                validateCurveState(*axial_curve_,c,trial,coordinates_);
            }
            for(size_t i=0;i<n;++i){x_[i]=base[i]+a[i];v_[i]+=a[i]*(1./dt);}
            cuts_=std::move(c);return;
        }
        if(relax_reversals_ && !relaxed){
            const bool slow_flip=previous_norm2>0. && norm2>0. && err>=.70*previous_error &&
                product<=-.8*std::sqrt(norm2)*std::sqrt(previous_norm2);
            reversals=slow_flip?reversals+1:0;
            relaxed=reversals>=2;
            previous_error=err;
        }
        if(relaxed){
            for(size_t i=0;i<n;++i)dq[i]+=(a[i]-dq[i])*reversal_weight;
            if(stats)++stats->half_updates;
        }else dq.swap(a);
    }
    throw RodIterationLimit("quadratic implicit force iteration did not converge (iteration limit="+
                             std::to_string(max_iterations_)+"); reduce dt");
}
}
