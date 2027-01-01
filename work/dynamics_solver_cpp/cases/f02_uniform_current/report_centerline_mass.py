"""Make a synchronized offline comparison; never interpolate across a node event."""
import csv
import json
from pathlib import Path
import math
import sys
from collections import defaultdict
from centerline_mass_cycle import GROUPS


def rows(path):
    with path.open(encoding="utf-8") as f:
        yield from csv.DictReader(f)


def render(root):
    data, reference = [], None
    for key, mass, integrator in GROUPS:
        path = root / key / "result"
        meta = json.loads((path / "case.json").read_text())
        end = json.loads((path / "summary.json").read_text())
        if not (end["completed"] and end["final_time"] == 70 and
                end["payout_node_release_count"] == end["payout_node_retrieval_count"] == 3 and
                meta["current_velocity"] == [.02,0,0] and meta["consistent_mass_enabled"] == (mass=="consistent")):
            raise ValueError(f"wrong or incomplete run: {path}")
        # s is measured from the fairlead. Equal payout schedules + equal s
        # in the same frame identify the same material point across the runs.
        nodes = defaultdict(list)
        for r in rows(path/"nodes_history.csv"):
            nodes[int(r["step"])].append([int(r["node"]), *map(float,(r["s"],r["x"],r["y"],r["z"]))])
        grid, trace, shape = [], [], []
        for r in rows(path/"edges_history.csv"):
            if r["edge"]!="0": continue
            step, t = int(r["step"]), float(r["time"])
            ordered = sorted(nodes.pop(step))
            grid.append((step,t,[(n,s) for n,s,x,y,z in ordered]))
            if any(y!=0 for n,s,x,y,z in ordered):
                raise ValueError("not a planar trajectory")
            coords = [[x,z] for n,s,x,y,z in ordered]
            shape.append(coords)
            trace.append(float(r["tension"]))
        if nodes or reference is not None and reference!=grid:
            raise ValueError("history is incomplete or material positions/time grids differ")
        reference=grid
        data.append(dict(tension=trace,shape=shape))
    times = [t for _,t,_ in reference]
    if times[0]!=0 or times[-1]!=70: raise ValueError("missing endpoints")
    a,b=data[:2]
    dtension=[y-x for x,y in zip(a["tension"],b["tension"])]
    dshape=[max(math.dist(x,y) for x,y in zip(u,v)) for u,v in zip(a["shape"],b["shape"])]
    ii=max(range(len(times)),key=lambda i:abs(dtension[i]))
    jj=max(range(len(times)),key=dshape.__getitem__)
    peaks=[]
    for d in data:
        k=max(range(len(times)),key=d["tension"].__getitem__)
        peaks.append([times[k],d["tension"][k]])
    info=dict(samples=len(times),max_tension_difference=[times[ii],dtension[ii]],
              max_node_separation_mm=[times[jj],1000*dshape[jj]],peaks=peaks,
              final_tension=[d["tension"][-1] for d in data],
              final_min_z=[min(p[1] for p in d["shape"][-1]) for d in data])
    (root/"comparison.json").write_text(json.dumps(info,indent=2))
    template=Path(__file__).with_name("centerline_mass_report.html").read_text(encoding="utf-8")
    payload=dict(t=times,d=data,delta=dtension,info=info)
    (root/"report.html").write_text(template.replace("/*DATA*/null",json.dumps(payload,separators=(",",":"))),
                                    encoding="utf-8")
    print(json.dumps(info))


if __name__=="__main__":
    render(Path(sys.argv[1]))
