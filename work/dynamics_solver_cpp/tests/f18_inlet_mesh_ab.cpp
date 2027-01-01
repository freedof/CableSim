#include "../apps/quadratic_step_trace.h"
#include <iostream>
#include <optional>
#include <stdexcept>
#include <string>

using namespace dynamics_solver;
namespace {
std::ofstream output(const std::filesystem::path& path) {
    std::ofstream f; f.exceptions(std::ios::failbit|std::ios::badbit);
    f.open(path);f<<std::setprecision(17);return f;
}
struct Band { double length=0,minimum=std::numeric_limits<double>::infinity(),at=0; };
double stretchAt(const QuadraticRod& rod,double s){
    const auto& c=rod.cuts();const auto& p=rod.controlPositions();
    const size_t i=std::upper_bound(c.begin(),c.end(),s)-c.begin()-1;
    const auto l=(p[i+1]-p[i])*(2./(c[i+1]-c[i?i-1:0]));
    const auto r=(p[i+2]-p[i+1])*(2./(c[std::min(i+2,c.size()-1)]-c[i]));
    return (l+(r-l)*((s-c[i])/(c[i+1]-c[i]))).norm();
}
// The derivative of a quadratic spline is affine on each material span.
Band band(const QuadraticRod& rod,double lo,double hi) {
    const auto& c=rod.cuts();const auto& p=rod.controlPositions();Band b;
    for(size_t i=0;i+1<c.size() && c[i]<hi;++i){
        double a=std::max(lo,c[i]),z=std::min(hi,c[i+1]);if(a>=z)continue;
        const auto l=(p[i+1]-p[i])*(2./(c[i+1]-c[i?i-1:0]));
        const auto r=(p[i+2]-p[i+1])*(2./(c[std::min(i+2,c.size()-1)]-c[i]));
        const auto d=(r-l)*(1./(c[i+1]-c[i])); const auto left=l+d*(a-c[i]);
        const double offset=d.norm2()?std::clamp(-dot(left,d)/d.norm2(),0.,z-a):0.;
        const double m=(left+d*offset).norm();
        if(m<b.minimum){b.minimum=m;b.at=a+offset;}
        // Integrate speed on the clipped span (composite two-point Gauss).
        constexpr int panels=16;
        const double dh=(z-a)/panels;
        for(int j=0;j<panels;++j){
            const auto mid=left+d*((j+.5)*dh),off=d*(dh*.28867513459481288225);
            b.length+=.5*dh*((mid-off).norm()+(mid+off).norm());
        }
    }
    return b;
}
double peakTension(const QuadraticRod& rod,double lo,double hi){
    // Positive part of a linear field per span; check both one-sided limits at internal knots.
    double peak=0.;const auto& c=rod.cuts();
    for(size_t i=0;i+1<c.size() && c[i]<hi;++i){
        const double a=std::max(lo,c[i]),b=std::min(hi,c[i+1]);if(a>=b)continue;
        peak=std::max({peak,rod.sample(std::nextafter(a,b)).tension,rod.sample(std::nextafter(b,a)).tension});
    }
    return peak;
}
int secondRelease(QuadraticRod rod,const std::filesystem::path& out,double lo,double hi,
                  int start,int end,double dt,int depth,double u,double minimum){
    if(!(u>0.))throw std::runtime_error("positive payout required");
    auto hist=output(out/"history.csv"),events=output(out/"event.csv"),status=output(out/"status.csv");
    hist<<"step,time_s,branch,releases,spans,ref_active_m,arc_fixed_m,mean_signed_N,inlet_signed_N,avg_stretch,near_mean_N,far_mean_N\n";
    events<<"time_s,side,band,lo,hi,arc_m,mean_signed_N,positive_tension_N,axial_J,bending_J,kinetic_J,px,py,pz\n";
    status<<"branch,last_s,releases,retries,failed_step,failed_dt_s,raw_error\n";
    double parentLo=0.,childKnot=0.,parentHi=0.;
    auto frame=[&](int n,const QuadraticRod& r,const char* name,int count){
        const auto& c=r.cuts();const auto f=r.integrate(lo,hi);const auto arc=band(r,lo,hi).length;
        hist<<n<<','<<n*dt<<','<<name<<','<<count<<','<<c.size()-1<<','<<c.back()-c.front()<<','
            <<arc<<','<<f.axial_force/(hi-lo)<<','<<r.sample(c.front()).axial_force<<','<<arc/(hi-lo);
        if(parentHi>parentLo){
            hist<<','<<r.integrate(parentLo,childKnot).axial_force/(childKnot-parentLo)
                <<','<<r.integrate(childKnot,parentHi).axial_force/(parentHi-childKnot);
        }else hist<<",,";
        hist<<'\n';
    };
    auto snapshot=[&](double t,const char* side,const QuadraticRod& r,double a,double b,double z){
        const auto write=[&](const char* label,double left,double right){
            const auto f=r.integrate(left,right);
            events<<t<<','<<side<<','<<label<<','<<left<<','<<right<<','<<band(r,left,right).length
                  <<','<<f.axial_force/(right-left)<<','<<f.tension/(right-left)<<','<<f.axial<<','<<f.bending
                  <<','<<f.kinetic<<','<<f.momentum.x<<','<<f.momentum.y<<','<<f.momentum.z<<'\n';
        };
        write("original63",lo,hi);write("near_child",a,b);write("far_child",b,z);write("parent",a,z);
        write("whole",a,r.cuts().back());
    };
    auto advance=[&](QuadraticRod& r,int n,const char* name,int count,int& rejects){
        std::vector<RodStepAttempt> attempts;
        try{advanceQuadraticInterval(r,(n-1)*dt,dt,depth,attempts);}
        catch(const RodIterationLimit&){
            rejects+=int(std::count_if(attempts.begin(),attempts.end(),[](auto& a){return !a.accepted;}));
            status<<name<<','<<(n-1)*dt<<','<<count<<','<<rejects<<','<<n<<','<<attempts.back().dt
                  <<','<<attempts.back().stats.raw_error<<'\n';
            frame(n-1,r,name,count);
            return false;
        }
        rejects+=int(std::count_if(attempts.begin(),attempts.end(),[](auto& a){return !a.accepted;}));
        return true;
    };
    int count=1,rejects=0,forkStart=0;
    std::optional<QuadraticRod> before;
    frame(start,rod,"split",count);
    bool ok=true;
    for(int n=start+1;n<=end;++n){
        const auto& c=rod.cuts();
        const double wait=(c[2]-c[1]+minimum-(c[1]-c[0]))/u;
        const bool due=wait<=dt+1e-10;
        // This fixture's event is on a nominal-step boundary. Never snap an off-grid event here.
        if(due && (std::abs(wait-dt)>1e-10 || before))throw std::runtime_error("unexpected release schedule");
        if(!advance(rod,n,"split",count,rejects)){ok=false;break;}
        if(due){
            const auto& k=rod.cuts();const double a=k[0],z=k[1],b=z-(k[2]-z);
            parentLo=a;childKnot=b;parentHi=z;
            before=rod;forkStart=n;
            snapshot(n*dt,"before",rod,a,b,z);frame(n,rod,"before",count);
            rod.split(b);++count;snapshot(n*dt,"after",rod,a,b,z);
        }
        if(due || n%8==0 || n==end)frame(n,rod,"split",count);
    }
    if(ok){
        if(!before)throw std::runtime_error("target missed the second release");
        status<<"split,"<<end*dt<<','<<count<<','<<rejects<<",0,0,0\n";
    }
    if(before){
        int skips=0;bool completed=true;
        frame(forkStart,*before,"deferred",1);
        for(int n=forkStart+1;n<=end;++n){
            if(!advance(*before,n,"deferred",1,skips)){completed=false;break;}
            if(n%8==0 || n==end)frame(n,*before,"deferred",1);
        }
        if(completed)status<<"deferred,"<<end*dt<<",1,"<<skips<<",0,0,0\n";
    }
    return 0; // Convergence stops are explicit in status.csv, distinct from probe errors.
}
int run(int argc,char** argv){
    const bool second=argc==5 && std::string(argv[3])=="--second-release";
    const bool elastic=(argc==4 || argc==5) && std::string(argv[3])=="--elastic-bands";
    const bool writeBands=elastic || (argc==4 && std::string(argv[3])=="--bands");
    if(argc!=3 && !writeBands && !second)return 1;
    const std::filesystem::path out=argv[1];const std::string mode=argv[2];
    const bool four=mode=="quarter" || mode=="quarter-left" || mode=="quarter-right";
    if(mode!="single" && mode!="split" && !four)return 1;
    size_t nk;double ea,ei,rho,u;int cap,relax;
    if(!(std::cin>>nk>>ea>>ei>>rho>>u>>cap>>relax) || nk<3)return 1;
    std::vector<double> c(nk);for(auto& s:c)std::cin>>s;
    std::vector<Vec3> x(nk+1),v(nk+1);
    for(size_t j=0;j<x.size();++j)std::cin>>x[j].x>>x[j].y>>x[j].z>>v[j].x>>v[j].y>>v[j].z;
    int start,end,depth;double dt,weight,tol,minimum;
    if(!(std::cin>>start>>end>>dt>>depth>>weight>>tol>>minimum) || start>=end)return 1;
    QuadraticRod rod(c,ea,ei,rho,u,cap,relax!=0,RodBendingQuadrature::LocalGauss5,weight,
                     RodBendingCoordinates::NeighborDifferences,tol,(elastic || second)?RodAxialLaw::ElasticRod:RodAxialLaw::TensionOnly,
                     argc==5?std::stod(argv[4]):1.);
    rod.restoreControls(x,v);
    const double lo=c[0],hi=c[1];const auto original=rod;
    const double fraction=mode=="quarter-left"?.45:mode=="quarter-right"?.55:.5;
    const double centerKnot=lo+fraction*(hi-lo),materialMid=lo+.5*(hi-lo);
    if(mode!="single")rod.split(centerKnot);
    if(four){
        rod.split(lo+.25*(hi-lo));
        rod.split(lo+.75*(hi-lo));
    }
    const auto& cuts=rod.cuts();
    if(!second && (u<0 || (u>0 && (cuts[2]-cuts[1])+minimum-(cuts[1]-cuts[0])<=u*(double(end-start)*dt+1e-10))))
        throw std::runtime_error("a payout release lies in this comparison window");
    double dx=0.,dv=0.;
    for(size_t i=0;i+1<cuts.size();++i)for(int j=0;j<=8;++j){
        const double s=j==8?cuts[i+1]:cuts[i]+(cuts[i+1]-cuts[i])*(j/8.);
        const auto a=original.sample(s),b=rod.sample(s);
        dx=std::max(dx,(a.position-b.position).norm());dv=std::max(dv,(a.material_velocity-b.material_velocity).norm());
    }
    auto frozen=output(out/"mapping.csv");
    const auto b0=band(original,lo,hi),b1=band(rod,lo,hi);
    frozen<<"position_jump_m,velocity_jump_ms,min_stretch_jump,length_jump_m,material_lo,material_hi\n"
          <<dx<<','<<dv<<','<<b1.minimum-b0.minimum<<','<<b1.length-b0.length<<','<<lo<<','<<hi<<'\n';
    if(dx>1e-11 || dv>1e-10 || std::abs(b1.minimum-b0.minimum)>1e-11 || std::abs(b1.length-b0.length)>1e-11)
        throw std::runtime_error("insertion did not preserve the initial fields");
    if(second)return secondRelease(rod,out,lo,hi,start,end,dt,depth,u,minimum);
    auto hist=output(out/"history.csv"),work=output(out/"work.csv");
    std::ofstream bands;
    if(writeBands){
        bands=output(out/"bands.csv");
        bands<<"step,time_s,band,reference_m,arc_m,chord_m,mean_tension_N,peak_tension_N"
             <<(elastic?",mean_signed_axial_N\n":"\n");
    }
    std::ofstream mid;
    if(four){
        mid=output(out/"middle.csv");
        mid<<"step,time_s,center_knot_material,material_mid,stretch_at_knot,stretch_at_material_mid\n";
    }
    hist<<"step,time_s,inlet_material,fixed_length_m,fixed_min,fixed_min_material,near_min,near_min_material,inlet_projection";
    for(int j=0;j<=8;++j)hist<<",x"<<j<<",y"<<j<<",z"<<j;
    hist<<'\n';
    auto record=[&](int step){
        const auto& k=rod.cuts();const auto a=band(rod,lo,hi),b=band(rod,k.front(),hi);
        if(writeBands && ((step-start)%8==0 || step==end)){
            double parts=0.;
            for(int j=0;j<=8;++j){
                // 0: entire fixed material; 1..8: consecutive fixed eighths, from the inlet.
                const double s=j?lo+(hi-lo)*((j-1)/8.):lo;
                const double z=(j==0 || j==8)?hi:lo+(hi-lo)*(j/8.);
                const double arc=j?band(rod,s,z).length:a.length;
                const double chord=(rod.sample(z).position-rod.sample(s).position).norm();
                const double peak=peakTension(rod,s,z);
                const double mean=peak?rod.integrate(s,z).tension/(z-s):0.;
                if(arc+1e-11<chord || mean>peak+1e-9)throw std::runtime_error("invalid band diagnostic");
                if(j)parts+=arc;
                bands<<step<<','<<step*dt<<','<<j<<','<<z-s<<','<<arc<<','<<chord<<','<<mean<<','<<peak;
                if(elastic)bands<<','<<rod.integrate(s,z).axial_force/(z-s);
                bands<<'\n';
            }
            if(std::abs(parts-a.length)>1e-9)throw std::runtime_error("material arc partition mismatch");
        }
        if(four)mid<<step<<','<<step*dt<<','<<centerKnot<<','<<materialMid<<','
                   <<stretchAt(rod,centerKnot)<<','<<stretchAt(rod,materialMid)<<'\n';
        const auto chord=rod.sample(hi).position-rod.controlPositions()[0];
        const auto inlet=(rod.controlPositions()[1]-rod.controlPositions()[0])*(2./(k[1]-k[0]));
        hist<<step<<','<<step*dt<<','<<k.front()<<','<<a.length<<','<<a.minimum<<','<<a.at<<','<<b.minimum<<','<<b.at
            <<','<<dot(inlet,chord)/chord.norm();
        for(int j=0;j<=8;++j){const auto p=rod.sample(j==8?hi:lo+(hi-lo)*(j/8.)).position;hist<<','<<p.x<<','<<p.y<<','<<p.z;}
        hist<<'\n';
    };
    work<<"step,attempt,start_s,dt_s,depth,accepted,iterations,half_updates,raw_error_ms2,committed\n";
    record(start);
    for(int n=start+1;n<=end;++n){
        const double t=(n-1)*dt;std::vector<RodStepAttempt> attempts;bool success=true;
        try{advanceQuadraticInterval(rod,t,dt,depth,attempts);}catch(const RodIterationLimit&){success=false;}
        for(size_t i=0;i<attempts.size();++i){const auto& a=attempts[i];work<<n<<','<<i+1<<','<<a.start<<','<<a.dt<<','<<a.depth<<','<<a.accepted<<','<<a.stats.iterations<<','<<a.stats.half_updates<<','<<a.stats.raw_error<<','<<success<<'\n';}
        if(!success){
            QuadraticStepTrace trace(out);
            const RodAttemptObserver obs=[&](const QuadraticRod& state,double s,double d,int lev){return trace.begin(state,s,d,lev,u);};
            std::vector<RodStepAttempt> repeat;
            try{advanceQuadraticInterval(rod,t,dt,depth,repeat,&obs);}catch(const RodIterationLimit&){
                if(repeat.size()!=attempts.size())throw std::runtime_error("nonreproducible failure");
                for(size_t i=0;i<repeat.size();++i)
                    if(repeat[i].stats.raw_error!=attempts[i].stats.raw_error || repeat[i].accepted!=attempts[i].accepted)
                        throw std::runtime_error("different retry trajectory");
                return 0;
            }
            throw std::runtime_error("failed step unexpectedly committed on replay");
        }
        record(n);
    }
    return 0;
}
}
int main(int argc,char** argv){
    try{return run(argc,argv);}catch(const std::exception& e){std::cerr<<e.what()<<'\n';return 1;}
}
