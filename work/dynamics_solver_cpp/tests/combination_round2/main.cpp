#include "probe.h"
int main(int argc,char** argv){
    using namespace round2;
    try{
        require(argc==4,"usage: probe Txx cases_dir output_dir");
        fs::create_directories(argv[3]);const std::string id=argv[1];
        if(id=="T05"||id=="T06"||id=="T06-dt"||id=="T06-mesh"||id=="T06-gauge"||id=="T07"||id=="T08")fixed(id,argv[2],argv[3]);
        else transport(id,argv[2],argv[3]);
    }catch(const std::exception& e){std::cerr<<e.what()<<'\n';return 1;}return 0;
}
