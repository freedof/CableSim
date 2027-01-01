"""Analyze --early-pair on identical material intervals (velocity output in mm/s)."""
import argparse
from pathlib import Path

import numpy as np

from compare_tail_fields import fields, save
from trace_event_velocity import measure, read_nodes, read_rows


def analyze(directory):
    arms = ("A", "B", "F", "A_half", "B_half", "F_half", "M")
    nodes = {a: {t: v for (t, _), v in read_nodes(directory/(a+".csv")).items()} for a in arms}
    frames = {(r["arm"], round(float(r["time"]), 8)): r for r in read_rows(directory/"audit.csv")}
    rows, local = [], []
    for i in range(31):
        t = round(.01*i, 2)
        wet = 6.75-.05*t
        row = dict(time=t)
        for l, r in (("A","F"), ("B","F"), ("A","B"), ("M","F"), ("F_half","F"),
                     ("A_half","F_half"), ("B_half","F_half"), ("A_half","B_half"),
                     ("A","M"), ("B","M")):
            a, b = nodes[l][t], nodes[r][t]
            rms, bands, dp = measure([(1,a), (-1,b)], wet)
            expected = [float(frames[l,t]["P"+j])-float(frames[r,t]["P"+j]) for j in "xyz"]
            np.testing.assert_allclose(dp, expected, atol=2e-11, rtol=0)
            row[l+"_"+r] = 1000*rms
            if l in ("A","B") and r in ("F","B"):
                row["dP_"+l+"_"+r] = np.linalg.norm(dp)
                for q0, value in bands.items():
                    local.append(dict(time=t, pair=l+"_"+r, from_tip=q0,
                                      to_tip_coordinate=min(wet,q0+.5), rms_mm_s=1000*value))
        if i==0:
            # Check that B and the reference represent the same physical initial state.
            a,b=nodes["B"][t],nodes["F"][t]
            q=np.unique(np.r_[a[:,0],b[:,0]])
            x,v,_=fields(a,q)
            xf,vf,_=fields(b,q)
            np.testing.assert_allclose(x,xf,atol=1e-12,rtol=0)
            np.testing.assert_allclose(v,vf,atol=1e-12,rtol=0)
            np.testing.assert_allclose(row["B_F"],0.,atol=1e-8,rtol=0)
        rows.append(row)
    save(directory/"paired_history.csv", rows)
    save(directory/"paired_bands.csv", local)
    return rows


def plot(directory,rows):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    fig, ax = plt.subplots(figsize=(8,4),layout="constrained")
    for name,label,style in (("A_F","A: early remap vs fine","-"), ("B_F","B: no remap vs fine","-"),
                             ("A_B","Direct A vs B","--"), ("F_half_F","Fine time-step check",":")):
        ax.plot([r["time"] for r in rows], [r[name] for r in rows], style, label=label)
    ax.axhline(2, color="#888888", lw=.8, ls=":")
    ax.set(xlabel="Time since early reconstruction (s)",ylabel="Transverse velocity RMS error (mm/s)")
    ax.legend()
    ax.grid(alpha=.18)
    fig.savefig(directory/"paired_velocity.png",dpi=145)
    plt.close(fig)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory",type=Path)
    parser.add_argument("--plot",action="store_true")
    args=parser.parse_args()
    history=analyze(args.directory)
    if args.plot:
        plot(args.directory,history)
