"""Extend the single-pair benchmark without modifying its input or outputs."""
import argparse
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from run import check, rows


def config():
    c=json.loads(Path(__file__).with_name("case.json").read_text())
    c["time"].update(t_end=80,max_steps=320000)
    speed=c["topology"]["payout_retrieval"]["speed_time_function"]
    speed["points"]=[[0,0],[1,0],[1.25,1],[7.75,1],[8,0],[50,0],[50.25,-1],
                     [56.75,-1],[57,0],[80,0]]
    return c


def audit(p):
    table=rows(p/"events.csv")
    times=[2.375,4.875,7.375,50.625,53.125,55.625]
    comparison=rows(p/"comparison.csv")
    check(len(comparison)==13 and comparison[-1]["phase"]=="final","missing cross-model samples")
    for j,t in enumerate(times):
        for phase,r in zip(("before","after"),comparison[2*j:2*j+2]):
            check(phase==r["phase"] and abs(float(r["time"])-t)<1e-7,"unpaired cross-model samples")
    h=rows(p/"history.csv")
    summary={}
    for model in ("rod","DER"):
        events=[r for r in table if r["model"]==model]
        check(len(events)==6,"wrong number of events")
        ks=0.;ka=0.;result=[]
        for j,(r,t) in enumerate(zip(events,times)):
            plus=j<3
            pre=(6+j if plus else 12-j);post=pre+(1 if plus else -1)
            check(r["event"]==("release" if plus else "retrieval") and abs(float(r["time"])-t)<1e-7 and
                  (int(r["pre_spans"]),int(r["post_spans"]))==(pre,post),"wrong stroke or node order")
            k=float(r["delta_water_J"]);dx=float(r["shape_jump_m"])
            check(float(r["pre_water_J"])>0. and float(r["momentum_jump_kgms"])<1e-9,"invalid frozen budget")
            if plus:check(dx<1e-10 and abs(k)<1e-9,"split altered shape or water energy")
            ks+=k;ka+=abs(k)
            result.append(dict(time=t,inlet_jump_N=float(r["post_inlet_N"])-float(r["pre_inlet_N"]),
                               band_jump_N=float(r["post_band_N"])-float(r["pre_band_N"]),
                               shape_jump_mm=dx*1000,water_jump_J=k,cumulative_water_J=ks,
                               cumulative_abs_water_J=ka))
        rec=[r for r in h if r["model"]==model]
        last=rec[-1]
        check(abs(float(last["time"])-80)<1e-7 and int(last["spans"])==6 and
              abs(float(last["length"])-3)<1e-8 and abs(float(last["tip_z"])+3.00045)<2e-5,
              "stroke/final suspension did not close")
        for t in times:
            check([r["phase"] for r in rec if r["phase"]!="step" and abs(float(r["time"])-t)<1e-7]
                  ==["before","after"],"missing frozen state")
        summary[model]=result
        # Observed numerical baselines, not tolerances on real cable response.
        bands=([.174,.171,.503,.0043,.0035,.0017] if model=="rod" else [0,0,0,-.402,-.398,-.394])
        shapes=([.035,.039,.028] if model=="rod" else [.455,.439,.318])
        for idx,r in enumerate(result):
            check(abs(r["band_jump_N"]-bands[idx])<.012, "frozen material-band tension changed")
            if idx>=3:
                check(abs(r["shape_jump_mm"]-shapes[idx-3])<.006, "frozen retrieval geometry changed")
        check(abs(ks*1e6-(.233 if model=="rod" else -1.566))<.04,"cumulative water budget changed")
    (p/"budget.json").write_text(json.dumps(summary,indent=2,allow_nan=False))
    return summary


def run(exe,root):
    result=[]
    for name,div in (("base",1),("half",2)):
        c=config();c["time"]["dt"]/=div;c["time"]["max_steps"]*=div
        p=root/name;p.mkdir(parents=True,exist_ok=True);inp=p/"input.json"
        inp.write_text(json.dumps(c,indent=2))
        subprocess.run([str(exe.resolve()),str(inp),str(p),"--three"],check=True)
        result.append(audit(p))
    for model in result[0]:
        for a,b in zip(result[0][model],result[1][model]):
            for field,tol in (("water_jump_J",1e-8),("inlet_jump_N",.015),
                              ("band_jump_N",.015),("shape_jump_mm",.003),("cumulative_water_J",2e-8)):
                check(abs(a[field]-b[field])<tol,"step sensitivity: "+model+" "+field)
    return result


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("solver",type=Path);parser.add_argument("out",nargs="?",type=Path)
    a=parser.parse_args()
    if a.out:run(a.solver,a.out)
    else:
        with TemporaryDirectory() as tmp:run(a.solver,Path(tmp))
