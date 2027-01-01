"""Compare completed --long-mesh trajectories without fabricating missing tail frames."""
import argparse
from pathlib import Path

import numpy as np

from compare_tail_fields import save
from trace_event_velocity import measure, read_nodes, read_rows


def analyze(root):
    history, summary = [], []
    times = [round(42+i*.2, 8) for i in range(31)]
    dt, ref_h = .00125, .03125
    for direction in ("chord", "normal"):
        folder = root/direction
        raw = read_nodes(folder/"material_nodes.csv")
        frames = {(float(r["time"]), float(r["mesh"])): r for r in read_rows(folder/"frames.csv")}
        rejected = {float(r["mesh"]): r for r in read_rows(folder/"rejected.csv")}
        for h in (.5, .25, .125):
            row = dict(direction=direction, mesh=h, status="complete", stop_time=48.,
                       retrieved_m=2.4, events="", near_rms_mm_s="", near_end_mm_s="",
                       water_rms="", water_end="", water_relative_rms_pct="")
            if h in rejected:
                r = rejected[h]
                if r["direction"]!=direction or any((t,h) in frames for t in times):
                    raise ValueError("conflicting rejection and completed trajectory")
                row.update(status="rejected",stop_time=float(r["time"]),retrieved_m=float(r["retrieved"]),
                           events=int(r["accepted_events"]))
                summary.append(row)
                continue
            track = []
            for t in times:
                cur, ref = raw[t,(h,dt)], raw[t,(ref_h,dt)]
                wet = 6.75-.05*t
                # This fixed 0.70 m material interval is within one metre of the inlet
                # throughout 42-48 s, even as the outermost 0.30 m leaves the water.
                borders = np.unique(np.minimum([0.,3.65,4.35,wet],wet))
                _,bands,dp = measure([(1,cur),(-1,ref)],wet,borders)
                frame, base = frames[t,h],frames[t,ref_h]
                pc,pf = (np.array([float(r["P"+axis]) for axis in "xyz"]) for r in (frame,base))
                np.testing.assert_allclose(dp,pc-pf,atol=2e-11,rtol=0)
                value=dict(direction=direction,mesh=h,time=t,near_mm_s=1000*bands[3.65],
                           water_error=np.linalg.norm(dp),water_ref=np.linalg.norm(pf))
                history.append(value)
                track.append(value)
            def rms(field):
                return np.sqrt(np.mean([v[field]**2 for v in track]))
            row.update(near_rms_mm_s=rms("near_mm_s"),near_end_mm_s=track[-1]["near_mm_s"],
                       water_rms=rms("water_error"),water_end=track[-1]["water_error"],
                       water_relative_rms_pct=100*rms("water_error")/rms("water_ref"),
                       events=int(frames[48.,h]["events"]))
            summary.append(row)
    save(root/"tail_mesh_frames.csv",history)
    save(root/"tail_mesh_summary.csv",summary)
    return history


def plot(root,history):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    fig,axes=plt.subplots(2,2,figsize=(9,5.7),sharex=True,layout="constrained")
    for col,d in enumerate(("chord","normal")):
        for h in (.5,.25,.125):
            track=[r for r in history if r["direction"]==d and r["mesh"]==h]
            if not track:
                continue
            for ax,key in zip(axes[:,col],("near_mm_s","water_error")):
                ax.plot([r["time"] for r in track],[r[key] for r in track],label=f"{h:g} m")
                ax.grid(alpha=.2)
        axes[0,col].set_title("Along chord" if col==0 else "Normal to bend plane")
        axes[0,col].legend()
        axes[1,col].set_xlabel("Time (s)")
    axes[0,0].set_ylabel("Near-inlet velocity error (mm/s)")
    axes[1,0].set_ylabel("Water momentum error (kg m/s)")
    fig.suptitle("Last 0.30 m of retrieval: completed meshes only")
    fig.savefig(root/"tail_mesh.png",dpi=145)
    plt.close(fig)


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("directory",type=Path)
    p.add_argument("--plot",action="store_true")
    args=p.parse_args()
    samples=analyze(args.directory)
    if args.plot:
        plot(args.directory,samples)
