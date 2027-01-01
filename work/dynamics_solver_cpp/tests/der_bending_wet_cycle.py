"""Dynamic wet DER remeshing through the public JSON entry point."""
import argparse
import csv
import json
import math
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory


BASE = Path(__file__).resolve().parents[1]/"cases/f02_uniform_current/three_node_hold_cycle.json"


def table(path):
    with path.open() as f:
        return list(csv.DictReader(f))


def close(a, b, tol):
    if not abs(a-b) <= tol:
        raise AssertionError(f"{a} != {b} (tolerance {tol})")


def energy(x, lengths, ei):
    # Independent of solver curvature output: DER hinge kb = 2 tan(theta/2).
    total = 0.
    for i in range(1,len(x)-1):
        a=[u-v for u,v in zip(x[i],x[i-1])]
        b=[u-v for u,v in zip(x[i+1],x[i])]
        cross=[a[1]*b[2]-a[2]*b[1],a[2]*b[0]-a[0]*b[2],a[0]*b[1]-a[1]*b[0]]
        dot=sum(u*v for u,v in zip(a,b))
        angle=math.atan2(math.sqrt(sum(v*v for v in cross)),dot)
        total+=ei*(2*math.tan(angle/2))**2/(lengths[i-1]+lengths[i])
    return total


def run(exe,root,name,element="der-axial-bending",ei=.1,dt=.00125,flow=.02,ds=.5,weight=1.,limit=None):
    cfg=json.loads(BASE.read_text())
    cfg["model"]=dict(element=element+"-bilinear",integrator="imex-axial",compression_ratio=.1)
    cfg["environment"]["water"]["current"]["velocity"][0]=flow
    cfg["line"].update(EI=ei,wet_weight_per_length=weight)
    cfg["geometry"]["ds"]=ds
    cfg["loads"]["nodal_forces"][0]["node"]=round(cfg["geometry"]["line_length"]/ds)
    drive=cfg["topology"]["payout_retrieval"]
    drive.update(initial_first_edge_length=ds,min_first_edge_length=.2*ds)
    if limit is not None: drive["event_bending_energy_limit_j"]=limit
    cfg["time"]["dt"]=dt
    cfg["output"].update(history_interval=100,release_history_window_s=1.e-8,retrieval_history_window_s=1.e-8)
    out=root/name
    out.mkdir(parents=True,exist_ok=True)
    inp=out/"input.json"
    inp.write_text(json.dumps(cfg,indent=2))
    ret=subprocess.run([exe,"--case-config",inp,"--output",out],capture_output=True,text=True)
    (out/"run.log").write_text(ret.stdout+ret.stderr)
    summary=json.loads((out/"summary.json").read_text())
    if limit is not None:
        assert ret.returncode and not summary["completed"] and "event_bending_energy_limit_j" in summary["run_message"]
        splits=0 if limit==0. else 3
        assert summary["payout_node_release_count"]==summary["topology_event_count"]==splits
        assert summary["payout_node_retrieval_count"]==0
        assert (0.64<summary["final_time"]<.65 if not splits else 35.30<summary["final_time"]<35.317)
        return
    if ret.returncode or not summary["completed"]:
        raise AssertionError(f"{name}: {summary['final_time']} s: {summary['run_message']}")
    rows=table(out/"summary_history.csv")
    nodes={}
    identities={}
    for r in table(out/"nodes_history.csv"):
        ids=identities.setdefault(r["step"], [])
        assert int(r["node"]) == len(ids)
        ids.append(int(r["node_id"]))
        nodes.setdefault(r["step"],[]).append(tuple(float(r[k]) for k in ("x","y","z")))
    # In this cycle only the first interior node is inserted/removed.
    initial_count=round(cfg["geometry"]["line_length"]/ds)+1
    initial=list(range(initial_count))
    for r in rows:
        added=int(r["payout_node_release_count"])
        removed=int(r["payout_node_retrieval_count"])
        active=list(reversed(range(initial_count, initial_count+added-removed)))
        assert identities[r["step"]] == initial[:1]+active+initial[1:], (name, r["step"])
    assert [int(r["node_id"]) for r in table(out/"line.csv")] == initial
    rest={}
    for r in table(out/"edges_history.csv"):
        rest.setdefault(r["step"],[]).append(float(r["rest_length"]))
    events=[]
    count=0
    for r in rows:
        n=int(r["topology_event_count"])
        if n==count: continue
        assert n==count+1
        count=n
        t=float(r["time"])
        close(t,float(r["topology_event_time"]),1.e-9)
        split=int(r["payout_node_retrieval_count"])==0
        before=float(r["release_parent_tension" if split else "retrieval_near_tension"])
        after=float(r["release_near_tension" if split else "retrieval_merged_tension"])
        if split:
            close(before,after,1.e-8)
        close(float(r["topology_event_material_momentum_jump"]),0,1.e-10)
        pre=post=0.
        if ei:
            pre,post=(float(r[k]) for k in ("event_bending_energy_before_J","event_bending_energy_after_J"))
            pts=nodes[r["step"]]; ls=rest[r["step"]]
            close(post,energy(pts,ls,ei),1.e-10)
            if split:
                close(pre,energy([pts[0]]+pts[2:],[ls[0]+ls[1]]+ls[2:],ei),1.e-10)
            close(post-pre,float(r["event_bending_energy_jump_J"]),1.e-12)
        events.append(dict(time=t,kind="release" if split else "retrieval",tension_before=before,
                           tension_after=after,bend_before_J=pre,bend_after_J=post,bend_jump_J=post-pre))
    assert count==summary["payout_node_release_count"]+summary["payout_node_retrieval_count"]
    assert summary["payout_node_release_count"]==summary["payout_node_retrieval_count"]>=2
    close(summary["final_time"],70.,1.e-10)
    close(summary["payout_deployed_length"],3.,1.e-8)
    max_bend=max(float(r["max_bending_force"]) for r in rows)
    if not weight or not ei: close(max_bend,0.,1.e-10)
    else:
        assert max_bend>.001 and any(abs(e["bend_jump_J"])>1.e-10 for e in events[:count//2])
        assert any(abs(e["bend_jump_J"])>1.e-10 for e in events[count//2:])
    print(name,"complete;",count,"events; max bending force (N)",max_bend,flush=True)
    return rows,nodes,dict(events=events,max_bending_force=max_bend,
                           final_tension=summary["fairlead_tension"],energy_balance_error_J=summary["material_energy_balance_error"])


def verify(exe,root):
    a,pa,_=run(exe,root,"axial",element="der-axial",ei=0.)
    b,pb,_=run(exe,root,"zero-EI",ei=0.)
    assert pa==pb and len(a)==len(b)
    for x,y in zip(a,b):
        assert all(x[k]==y[k] for k in ("time","fairlead_tension","topology_event_count","release_parent_tension","retrieval_merged_tension"))
    stats={}
    for key,kwargs in [("bend",{}),("half-step",dict(dt=.000625)),("straight",dict(weight=0.)),
                       ("other-grid",dict(ds=.375,flow=.1,ei=.25)),("refined-grid",dict(ds=.25))]:
        _,_,stats[key]=run(exe,root,key,**kwargs)
    for u,v in zip(stats["bend"]["events"],stats["half-step"]["events"]):
        close(u["time"],v["time"],5.e-8)
        close(u["tension_after"],v["tension_after"],.12)
        close(u["bend_jump_J"],v["bend_jump_J"],1.e-8)
    run(exe,root,"rejected-budget",limit=0.)
    run(exe,root,"rejected-merge",limit=6.e-6)
    (root/"verification.json").write_text(json.dumps(stats,indent=2))


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("solver",type=Path)
    p.add_argument("output",type=Path,nargs="?")
    args=p.parse_args()
    if args.output: verify(args.solver.resolve(),args.output)
    else:
        with TemporaryDirectory() as tmp: verify(args.solver.resolve(),Path(tmp))
