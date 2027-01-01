"""Retry across an interior release without accepting an incomplete nominal step."""
import json
import math
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
from f18_f09_abc import make_case
from f18_f09_ab import csv_rows, require


def main(exe):
    dt=.0002
    event=.25*dt
    cfg=make_case(dict(ds=.125,line_length=3.25,line={"EA":1000,"EI":1,"mass_per_length":.5},
                       dt=12.5e-6,payout_speed=.05,t_end=.07))
    cfg["time"].update(dt=dt,t_end=dt,max_iterations=6,relax_reversals=True)
    cfg["output"]["history_interval"]=1
    c=cfg["geometry"]["material_knots"]
    cfg["topology"]["payout_retrieval"]["min_first_edge_length"]=c[1]-c[0]-(c[2]-c[1])+.05*event
    with tempfile.TemporaryDirectory() as tmp:
        root=Path(tmp)
        def run(depth):
            cfg["time"]["max_retry_halvings"]=depth
            inp=root/"input.json";out=root/str(depth)
            inp.write_text(json.dumps(cfg),encoding="utf8")
            return subprocess.run([exe,"--case-config",inp,"--output",out],capture_output=True,text=True),out
        for depth in (-1,1.5,9):
            result,_=run(depth)
            require(result.returncode!=0 and "max_retry_halvings" in result.stderr,"invalid retry depth accepted")

        result,out=run(3)
        require(result.returncode==0,result.stderr)
        frames=list(csv_rows(out/"rod_history.csv"));log=list(csv_rows(out/"iterations.csv"))
        require([int(f["release_count"]) for f in frames]==[0,0,1,1],"release not recorded exactly once")
        require(all(math.isclose(float(f["time_s"]),t,abs_tol=1e-12) for f,t in zip(frames,[0,event,event,dt])),
                "incorrect event timing")
        require(all(r["nominal_committed"]=="1" for r in log) and any(r["accepted"]=="0" for r in log),
                "no genuine recovery")
        end=0.
        for r in (r for r in log if r["accepted"]=="1"):
            start=float(r["start_s"]);sub=float(r["dt_s"])
            require(abs(start-end)<1e-12 and float(r["raw_error_ms2"])<1e-7,"gap or relaxed tolerance")
            end=start+sub
            require(end<=event+1e-12 if r["release_count"]=="0" else start>=event-1e-12,"leaf crossed release")
        require(abs(end-dt)<1e-12,"incomplete nominal interval")

        result,out=run(1)
        require(result.returncode!=0 and "iteration limit" in result.stderr,"expected terminal rejection")
        log=list(csv_rows(out/"iterations.csv"))
        require(any(r["accepted"]=="1" and r["release_count"]=="0" for r in log) and
                log[-1]["release_count"]=="1" and log[-1]["accepted"]=="0" and log[-1]["retry_depth"]=="1",
                "test did not reach failure after provisional release")
        require(all(r["nominal_committed"]=="0" for r in log),"partial macro progress marked as accepted")
        for name in ("rod_history.csv","shape.csv","bands.csv"):
            frames=list(csv_rows(out/name))
            require(frames and all(float(r["time_s"])==0 and r["release_count"]=="0" for r in frames),
                    "rolled-back release leaked into "+name)

        require(not (out/"trace_iterations.csv").exists(),"trace should default to off")
        baseline=(out/"iterations.csv").read_bytes()
        cfg["output"]["trace_nominal_step"]=1
        result,out=run(1)
        require(result.returncode!=0 and (out/"iterations.csv").read_bytes()==baseline,"observer altered retry path")
        traces=list(csv_rows(out/"trace_iterations.csv"))
        knots=list(csv_rows(out/"trace_knots.csv"));controls=list(csv_rows(out/"trace_controls.csv"))
        for i,a in enumerate(log,1):
            trial=[r for r in traces if int(r["attempt"])==i]
            n=sum(int(r["attempt"])==i for r in knots)
            require(n>1 and sum(int(r["attempt"])==i for r in controls)==n+1,"missing restart coefficients")
            require(len(trial)==int(a["iterations"]) and math.isclose(float(trial[-1]["raw_error_ms2"]),
                    float(a["raw_error_ms2"]),rel_tol=1e-14),"trace and solver disagree")
            require(all(float(r["min_stretch"])>0 for r in trial),"invalid first span trace")


if __name__=="__main__":
    main(sys.argv[1])
