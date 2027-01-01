"""Spatial refinement on B's unreconstructed 0.30 s interval (--early-mesh)."""
import argparse
from pathlib import Path

import numpy as np

from compare_tail_fields import fields, proj, save
from trace_event_velocity import measure, read_nodes, read_rows


L, DT = 6.75, .00125
MESH = {"B": .5, "B2": .25, "B4": .125, "F": .03125}
# Distances from the initial inlet, not the moving inlet: all are material labels.
EDGES = np.array([.02, .25, .375, .75, 1.])
PROBES = np.array([.10, .28, .34, .55, .85])


def analyze(directory):
    raw = {arm: read_nodes(directory/(arm+".csv")) for arm in MESH}
    audit = {(r["arm"],round(float(r["time"]),8)):r for r in read_rows(directory/"audit.csv")}
    history, point_rows = [], []
    for i in range(31):
        t = round(i*.01,2)
        wet = L-.05*t
        ref = raw["F"][t, (MESH["F"],DT)]
        q = L-PROBES
        _, vf, nf = fields(ref,q)
        vpf = proj(nf,vf)
        for arm,h in MESH.items():
            a = raw[arm][t,(h,DT)]
            rec = audit[arm,t]
            if int(rec["early_remaps"]) or float(rec["first"])<=.5*h:
                raise ValueError("not an event-free B trajectory")
            if i==0:
                knots = np.unique(np.r_[a[:,0],ref[:,0]])
                xa,va,_ = fields(a,knots)
                xf,v0,_ = fields(ref,knots)
                np.testing.assert_allclose(xa,xf,atol=1e-12,rtol=0)
                np.testing.assert_allclose(va,v0,atol=1e-12,rtol=0)
                if np.min(np.abs(a[:,0]-(L-.3125)))>1e-12:
                    raise ValueError("mesh does not preserve the initial material corner")
            if arm=="F":
                continue
            borders=np.r_[0., (L-EDGES)[::-1], wet]
            whole,bands,dp=measure([(1,a),(-1,ref)],wet,borders)
            expected=[float(rec["P"+j])-float(audit["F",t]["P"+j]) for j in "xyz"]
            np.testing.assert_allclose(dp,expected,atol=2e-11,rtol=0)
            errors=np.array([bands[L-end]*1000 for end in EDGES[1:]])
            near=np.sqrt(np.average(errors**2,weights=np.diff(EDGES)))
            def record(region,rms):
                history.append(dict(mesh=h,time=t,region=region,rms_mm_s=rms))
            record("whole",whole*1000)
            record("near",near)
            for j,e in enumerate(errors):
                record(f"{EDGES[j]:g}-{EDGES[j+1]:g}",e)
            _, vc, nc=fields(a,q)
            vpc=proj(nc,vc)
            for s,coarse,fine in zip(PROBES,vpc,vpf):
                point_rows.append(dict(mesh=h,time=t,initial_inlet_distance=s,
                                       error_norm_mm_s=1000*np.linalg.norm(coarse-fine),
                                       vz_mm_s=1000*coarse[2],ref_vz_mm_s=1000*fine[2]))
    summary=[]
    for h in list(MESH.values())[:-1]:
        for region in dict.fromkeys(r["region"] for r in history):
            e=np.array([r["rms_mm_s"] for r in history if r["mesh"]==h and r["region"]==region])
            summary.append(dict(mesh=h,region=region,window_rms=np.sqrt(np.mean(e**2)),
                                final=e[-1],peak=e.max(),peak_time=.01*e.argmax()))
    save(directory/"mesh_history.csv",history)
    save(directory/"mesh_probes.csv",point_rows)
    save(directory/"mesh_summary.csv",summary)
    return history,summary


def plot(directory,history,summary):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    fig, axes=plt.subplots(1,2,figsize=(10,4),layout="constrained")
    labels=["near","0.02-0.25","0.25-0.375","0.375-0.75","0.75-1"]
    for j,h in enumerate((.5,.25,.125)):
        rows=[r for r in history if r["mesh"]==h and r["region"]=="near"]
        axes[0].plot([r["time"] for r in rows],[r["rms_mm_s"] for r in rows],label=f"{h:g} m")
        values={r["region"]:r["window_rms"] for r in summary if r["mesh"]==h}
        axes[1].bar(np.arange(len(labels))+(j-1)*.25,[values[k] for k in labels],.24,label=f"{h:g} m")
    axes[0].set(xlabel="Time (s)",ylabel="Transverse velocity error (mm/s RMS)",title="Same near-inlet material, 0.02 to 1 m")
    axes[1].set(xticks=np.arange(len(labels)),xticklabels=["All","0.02-0.25","0.25-0.375","0.375-0.75","0.75-1"],
                xlabel="Initial distance from inlet (m)",ylabel="Space-time RMS error (mm/s)",title="Where refinement helps")
    axes[1].tick_params(axis="x",labelrotation=18)
    for ax in axes:
        ax.legend()
        ax.grid(axis="y",alpha=.18)
    fig.savefig(directory/"near_inlet_mesh.png",dpi=145)
    plt.close(fig)


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("directory",type=Path)
    p.add_argument("--plot",action="store_true")
    args=p.parse_args()
    data=analyze(args.directory)
    if args.plot:
        plot(args.directory,*data)
