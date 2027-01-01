"""Single wet knot pair on a shared material stroke. Keep the frozen event rows."""
import argparse
import csv
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory


def rows(path):
    with path.open(newline="") as file:
        return list(csv.DictReader(file))


def check(ok, message):
    if not ok:
        raise ValueError(message)


def run(exe, root):
    base = json.loads(Path(__file__).with_name("case.json").read_text())
    studies = {}
    for name, divisor in [("base",1), ("half",2)]:
        case = json.loads(json.dumps(base))
        case["time"]["dt"] /= divisor
        case["time"]["max_steps"] *= divisor
        out=root/name
        out.mkdir(parents=True,exist_ok=True)
        inp=out/"input.json"
        inp.write_text(json.dumps(case,indent=2))
        subprocess.run([str(exe.resolve()),str(inp),str(out)],check=True)
        event=rows(out/"events.csv")
        check(len(event)==4,"missing or repeated event")
        values={}
        for r in event:
            key=(r["model"],r["event"])
            release=r["event"]=="release"
            check(abs(float(r["time"])-(2.375 if release else 45.625))<1e-8,"event on wrong stroke")
            check((int(r["pre_spans"]),int(r["post_spans"]))==((6,7) if release else (7,6)),"wrong span count")
            dT=float(r["post_inlet_N"])-float(r["pre_inlet_N"])
            dB=float(r["post_band_N"])-float(r["pre_band_N"])
            dK=float(r["delta_water_J"])
            dx=float(r["shape_jump_m"])
            check(float(r["momentum_jump_kgms"])<1e-9 and float(r["pre_water_J"])>.02,"trivial or unbalanced event")
            if release:
                check(dx<1e-10 and abs(dK)<1e-10,"frozen split changed shape or water energy")
            else:
                check(1e-6<dx<5e-4 and 1e-10<abs(dK)<5e-7,"retrieval budget outside baseline")
            lower,upper={("rod","release"):(.60,.80),("rod","retrieval"):(.004,.014),
                         ("DER","release"):(-1e-7,1e-7),("DER","retrieval"):(-.45,-.35)}[key]
            check(lower<dT<upper,"unexpected inlet jump: "+str((key,dT)))
            values[key]=(dT,dB,dK,dx)
        check(len(values)==4,"duplicated model/event")
        hist=rows(out/"history.csv")
        for tag in ("DER","rod"):
            rec=[r for r in hist if r["model"]==tag]
            last=rec[-1]
            check(abs(float(last["time"])-70)<1e-8 and abs(float(last["length"])-3)<1e-8 and
                  abs(float(last["tip_z"])+3.00045)<2e-5 and int(last["spans"])==6,"incomplete final suspension")
            for ev in event:
                if ev["model"]!=tag: continue
                t=float(ev["time"])
                frozen=[r["phase"] for r in rec if abs(float(r["time"])-t)<1e-8 and r["phase"]!="step"]
                check(frozen==["before","after"],"frozen event is not paired")
        studies[name]=values
    for k,a in studies["base"].items():
        b=studies["half"][k]
        check(all(abs(x-y)<tol for x,y,tol in zip(a,b,[.02,.02,1e-8,5e-6])),
              "time-step sensitivity of frozen jump: "+str((k,a,b)))


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("solver",type=Path)
    p.add_argument("out",nargs="?",type=Path)
    args=p.parse_args()
    if args.out:
        run(args.solver,args.out)
    else:
        with TemporaryDirectory() as tmp:
            run(args.solver,Path(tmp))
