"""End-to-end 70 ms quadratic free-tip payout; no saved run directories needed."""
import json
import math
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
from f18_f09_abc import make_case, read_c
from f18_f09_ab import csv_rows, require


def main(exe):
    with tempfile.TemporaryDirectory() as tmp:
        root=Path(tmp)
        cfg=make_case(dict(ds=.125,line_length=3.25,line={"EA":1000,"EI":1,"mass_per_length":.5},
                           dt=12.5e-6,payout_speed=.05,t_end=.07))
        source=root/"input.json"
        source.write_text(json.dumps(cfg),encoding="utf8")
        cmd=[exe,"--case-config",source,"--output",root/"out"]
        subprocess.run(cmd,check=True)
        history=read_c(root/"out")
        short_bands=(root/"out"/"bands.csv").read_bytes()
        require(history.keys()=={(i*.5,int(i>=0)) for i in range(-20,121)}|{(0.,0)},"missing event side or frame")
        require(abs(history[(53.5,1)]["near_T"]-13.27557)<.002,"near-band axial trace changed")
        require(abs(history[(0.,0)]["near_M"]-history[(0.,1)]["near_M"])<1e-9,"frozen bending field jumped")
        require(abs(history[(53.5,1)]["far_M"]-.187316)<.0002,"far-band bending trace changed")
        rows=list(csv_rows(root/"out"/"rod_history.csv"))
        left,right=[r for r in rows if abs(float(r["time_s"])-.01)<1e-11]
        def jump(k):
            return float(right[k])-float(left[k])
        require(jump("spans")==1 and abs(jump("geom_length_m"))<1e-9,"bad split geometry")
        require(math.hypot(*(jump(k) for k in ("px","py","pz")))<1e-10 and
                abs(jump("kinetic_J"))<1e-10 and abs(jump("bending_J"))<1e-9 and
                abs(jump("axial_J"))<1e-7,"split budget out of bounds")
        cfg["current_velocity"]=[.3,0,0];source.write_text(json.dumps(cfg),encoding="utf8")
        failed=subprocess.run(cmd,capture_output=True,text=True)
        require(failed.returncode!=0 and "unsupported quadratic case field" in failed.stderr,
                "unsupported environmental input was not rejected")
        del cfg["current_velocity"]
        cfg["model"]["bending_quadrature"]="not-a-rule"
        source.write_text(json.dumps(cfg),encoding="utf8")
        failed=subprocess.run(cmd,capture_output=True,text=True)
        require(failed.returncode!=0 and "bending_quadrature" in failed.stderr,"unknown quadrature accepted")
        del cfg["model"]["bending_quadrature"]
        for invalid in (0,-2,1.5,2**31):
            cfg["time"]["max_iterations"]=invalid
            source.write_text(json.dumps(cfg),encoding="utf8")
            failed=subprocess.run(cmd,capture_output=True,text=True)
            require(failed.returncode!=0 and "time.max_iterations" in failed.stderr,"invalid cap accepted")
        # The previous 40-iteration run stopped on step 14435. Omitting the new
        # option and requesting 100 explicitly must both reach this step identically.
        del cfg["time"]["max_iterations"]
        cfg["time"]["t_end"]=14435*cfg["time"]["dt"]
        source.write_text(json.dumps(cfg),encoding="utf8")
        subprocess.run(cmd,check=True)
        path=root/"out"/"rod_history.csv"
        default_trace=path.read_bytes()
        require(abs(float(list(csv_rows(path))[-1]["time_s"])-cfg["time"]["t_end"])<1e-12,"old stop not crossed")
        cfg["time"]["max_iterations"]=100
        source.write_text(json.dumps(cfg),encoding="utf8")
        subprocess.run(cmd,check=True)
        require(path.read_bytes()==default_trace,"default and explicit 100 disagree")
        cfg["time"].update(relax_reversals=True,t_end=14486*cfg["time"]["dt"])
        source.write_text(json.dumps(cfg),encoding="utf8")
        subprocess.run(cmd,check=True)
        diag=list(csv_rows(root/"out"/"iterations.csv"))
        require(len(diag)==14486 and all(r["accepted"]=="1" and float(r["raw_error_ms2"])<1e-7
                and abs(float(r["dt_s"])-cfg["time"]["dt"])<1e-13 for r in diag),
                "unexpected time subdivision or accepted raw defect")
        require(any(int(r["half_updates"]) for r in diag if r["release_count"]=="1"),
                "slow-reversal policy was never triggered after release")
        require(all(int(r["half_updates"])==0 for r in diag if float(r["start_s"])<.07) and
                (root/"out"/"bands.csv").read_bytes().startswith(short_bands),
                "ordinary early steps or pre/post material readings changed")
        for weight,enabled in ((0,True),(1.01,True),(.25,False)):
            cfg["time"].update(reversal_weight=weight,relax_reversals=enabled)
            source.write_text(json.dumps(cfg),encoding="utf8")
            failed=subprocess.run(cmd,capture_output=True,text=True)
            require(failed.returncode!=0 and "reversal_weight" in failed.stderr,"invalid relaxation setting accepted")
        cfg["time"].update(reversal_weight=.25,relax_reversals=True,max_retry_halvings=3)
        source.write_text(json.dumps(cfg),encoding="utf8")
        subprocess.run(cmd,check=True)
        kept=[r for r in csv_rows(root/"out"/"iterations.csv") if r["accepted"]=="1" and r["nominal_committed"]=="1"]
        original={r["start_s"]:r for r in diag}
        require(any(r["release_count"]=="1" and int(r["half_updates"])>0 and
                    r["start_s"] in original and r["raw_error_ms2"]!=original[r["start_s"]]["raw_error_ms2"]
                    for r in kept),"new weight not active after split")
        require(all(float(r["raw_error_ms2"])<1e-7 for r in kept),"weighted defect used for acceptance")
        # Same post-release case, varying the stopping rule rather than the physics.
        cfg["time"]["t_end"]=.012
        cfg["model"]["bending_coordinates"]="neighbor-differences"
        def check_run():
            source.write_text(json.dumps(cfg),encoding="utf8")
            return subprocess.run(cmd,capture_output=True,text=True)
        require(check_run().returncode==0,"implicit default tolerance failed")
        log=root/"out"/"iterations.csv"
        baseline=log.read_bytes()
        shape_path=root/"out"/"shape.csv"
        legacy_shape=shape_path.read_bytes()
        cfg["model"]["axial_strain"]="two-point-linear"
        require(check_run().returncode==0 and shape_path.read_bytes()==legacy_shape,"explicit legacy strain differs")
        cfg["model"]["axial_strain"]="pointwise"
        require(check_run().returncode==0 and shape_path.read_bytes()!=legacy_shape,"pointwise strain not active")
        frames=[r for r in csv_rows(shape_path) if abs(float(r["time_s"])-.01)<1e-11]
        ends=[min((r for r in frames if int(r["release_count"])==n),key=lambda r:float(r["material"])) for n in (0,1)]
        require(abs(float(ends[0]["tension_N"])-float(ends[1]["tension_N"]))<1e-8,"pointwise split changed inlet tension")
        cfg["model"]["axial_strain"]="linear-projection"
        rejected=check_run()
        require(rejected.returncode!=0 and "requires fixed material length" in rejected.stderr,
                "linear projection must not silently enable payout")
        drive=cfg["topology"]["payout_retrieval"]
        speed=drive["speed"]
        drive["speed"]=0.
        initial=[]
        for rule in ("linear-projection","two-point-linear","pointwise"):
            cfg["model"]["axial_strain"]=rule
            require(check_run().returncode==0,"fixed-length strain rule failed: "+rule)
            initial.append(float(next(iter(csv_rows(shape_path)))["tension_N"]))
        require(all(abs(initial[0]-v)>1e-7 for v in initial[1:]),"linear projection not active")
        drive["speed"]=speed
        cfg["model"]["axial_strain"]="unknown"
        require("axial_strain" in check_run().stderr,"unknown axial strain accepted")
        del cfg["model"]["axial_strain"]
        cfg["time"]["raw_tolerance_ms2"]=1e-7
        require(check_run().returncode==0 and log.read_bytes()==baseline,"explicit default changed convergence")
        cfg["time"]["raw_tolerance_ms2"]=5e-7
        require(check_run().returncode==0,"looser tolerance failed")
        after=[float(r["raw_error_ms2"]) for r in csv_rows(log) if r["release_count"]=="1" and r["accepted"]=="1"]
        require(after and 1e-7<=max(after)<5e-7,"configured raw tolerance lost on split")
        cfg["time"]["raw_tolerance_ms2"]=0
        require("time.raw_tolerance_ms2" in check_run().stderr,"zero tolerance accepted")
        del cfg["time"]["raw_tolerance_ms2"]
        cfg["model"]["bending_coordinates"]="unknown"
        require("bending_coordinates" in check_run().stderr,"unknown bending coordinates accepted")


if __name__=="__main__":
    main(sys.argv[1])
