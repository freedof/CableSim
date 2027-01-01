"""Compare transverse material velocity across events and between them (--event-fields)."""
import argparse
import csv
from collections import defaultdict
from pathlib import Path

import numpy as np

from compare_tail_fields import COARSE, FINE, HALF, fields, proj, save


def read_rows(path):
    with path.open() as f:
        return list(csv.DictReader(f))


def read_nodes(path, event=False):
    grouped = defaultdict(list)
    with path.open() as f:
        for r in csv.DictReader(f):
            t = round(float(r["time"]), 8)
            key = (t, r["side"]) if event else (t, (float(r["mesh"]), float(r["dt"])))
            grouped[key].append([float(r[k]) for k in
                                 ("from_tip", "x", "y", "z", "vx", "vy", "vz", "normal_added_mass_per_m")])
    out = {}
    for k, rows in grouped.items():
        a = np.array(rows[::-1])
        wet = 6.75-.05*k[0]
        if abs(a[-1, 0]-wet)>2e-9 or abs(a[0, 0])>1e-12 or not np.all(np.diff(a[:, 0])>0):
            raise ValueError(f"invalid material domain {k}")
        a[0, 0], a[-1, 0] = 0., wet
        out[k] = a
    return out


def measure(terms, wet, borders=None):
    # A linear combination of vector fields, squared only after subtraction.
    # The common domain excludes material already retrieved in comparisons across time.
    if borders is None:
        borders = np.r_[np.arange(0., wet-1e-9, .5), wet]
    knots = np.unique(np.clip(np.concatenate([borders]+[a[:, 0] for _, a in terms]), 0., wet))
    half = np.diff(knots)/2
    mid = knots[:-1]+half
    q = np.r_[mid-half/np.sqrt(3), mid+half/np.sqrt(3)]
    w = np.tile(half, 2)
    dv = np.zeros((len(q), 3))
    for sign, nodes in terms:
        if nodes[-1, 0]<wet-1e-9:
            raise ValueError("cannot compare a material point outside water")
        _, v, tangent = fields(nodes, q)
        dv += sign*proj(tangent, v)
    squared = np.sum(dv*dv, axis=1)
    idx = np.clip(np.searchsorted(borders, q, side="right")-1, 0, len(borders)-2)
    band_rms = np.sqrt(np.bincount(idx, weights=w*squared)/np.diff(borders))
    return np.sqrt((w@squared)/wet), dict(zip(borders[:-1], band_rms)), terms[0][1][0, 7]*(w@dv)


def reference_check(p, row, prefix):
    np.testing.assert_allclose(p, [float(row[f"P{i}{prefix}"]) for i in "xyz"], atol=2e-11, rtol=0)


def audit(directory):
    nodes = read_nodes(directory/"material_nodes.csv")
    exact = read_nodes(directory/"event_nodes.csv", True)
    events = read_rows(directory/"events.csv")
    coarse = [r for r in events if r["policy"]=="adaptive"]
    times = sorted(t for t, k in nodes if k==COARSE)
    event_times = [round(float(r["time"]), 8) for r in coarse]
    ref_times = {round(float(r["time"]), 8) for r in events if r["policy"]=="reference"}
    if (ref_times.intersection(event_times) or len(coarse)!=12 or len(exact)!=2*len(coarse)
            or times!=sorted({round(.2*i, 8) for i in range(241)} | {round(.01*i, 8) for i in range(1,20)})):
        raise ValueError("incomplete time history or simultaneous fine event; a two-sided reference is required")
    solver = {(round(float(r["time"]),8),(float(r["mesh"]),float(r["timestep"]))):r
              for r in read_rows(directory/"frames.csv")}
    timeline, bands, summary, isolations = [], [], [], []
    for t in times:
        wet = 6.75-.05*t
        c, f, h = (nodes[t,k] for k in (COARSE, FINE, HALF))
        err, b, dp = measure([(1,c),(-1,f)], wet)
        spread, sens, _ = measure([(1,f),(-1,h)], wet)
        if (t,COARSE) in solver:
            expected = [float(solver[t,COARSE]["P"+i])-float(solver[t,FINE]["P"+i]) for i in "xyz"]
            np.testing.assert_allclose(dp, expected, atol=2e-11, rtol=0)
        timeline.append(dict(time=t, whole_rms=err, fine_spread=spread, dP=np.linalg.norm(dp)))
        for l in b:
            bands.append(dict(time=t,q0=l,q1=min(l+.5,wet),rms=b[l],fine_spread=sens[l]))
    by_time = {r["time"]:r for r in timeline}
    for n,(row,t) in enumerate(zip(coarse,event_times)):
        t1 = event_times[n+1] if n+1<len(coarse) else times[-1]
        wet, wet1 = 6.75-.05*t, 6.75-.05*t1
        c0, c1, f = exact[t,"before"], exact[t,"after"], nodes[t,FINE]
        # The ordinary output at an event is its right-hand (post-event) limit.
        np.testing.assert_allclose(c1, nodes[t,COARSE], atol=2e-9, rtol=0)
        a, ba, _ = measure([(1,c0),(-1,f)], wet)
        d, bd, _ = measure([(1,c1),(-1,f)], wet)
        jump, bj, pj = measure([(1,c1),(-1,c0)], wet)
        for s, phase in [(c0,"before"),(c1,"after")]:
            reference_check(measure([(1,s)],wet)[2], row, "_"+phase)
        np.testing.assert_allclose(np.linalg.norm(pj), float(row["dP"]), atol=2e-11, rtol=0)
        if n==0:
            np.testing.assert_allclose(a,0.,atol=1e-12,rtol=0)
        cnext = exact[t1,"before"] if n+1<len(coarse) else nodes[t1,COARSE]
        fnext = nodes[t1,FINE]
        drift, drift_b, _ = measure([(1,cnext),(-1,fnext),(-1,c1),(1,f)],wet1)
        jump_surv, _, _ = measure([(1,c1),(-1,c0)],wet1)
        next_rms, _, _ = measure([(1,cnext),(-1,fnext)],wet1)
        max_sample = max([by_time[t0]["whole_rms"] for t0 in times if t<=t0<t1]+[next_rms])
        lmax = max(bj,key=bj.get)
        summary.append(dict(event=n+1,time=t,action=row["action"],pre=a,post=d,jump=jump,
                            local_jump=bj[lmax],local_q0=lmax,local_q1=min(lmax+.5,wet),
                            interval_end=t1,next_pre_or_final=next_rms,interval_peak=max_sample,
                            surviving_jump=jump_surv,between_field_change=drift,
                            fine_events_in_interval=sum(t<rt<t1 for rt in ref_times)))
        for l in ba:
            isolations.append(dict(event=n+1,time=t,q0=l,q1=min(l+.5,wet),pre=ba[l],post=bd[l],
                                   jump=bj[l],between_field_change=drift_b.get(l,""),
                                   surviving_length=max(0,min(.5,wet1-l))))
    save(directory/"event_comparison.csv",summary)
    save(directory/"event_bands.csv",isolations)
    save(directory/"velocity_history.csv",timeline)
    save(directory/"velocity_bands.csv",bands)
    # Detect a sustained difference; a single isolated jump is reported separately.
    threshold_rows = []
    tracks = {"whole":[(r["time"],r["whole_rms"],r["fine_spread"]) for r in timeline]}
    for b in bands:
        if b["q1"]-b["q0"]>=.20-1e-9:
            tracks.setdefault(str(b["q0"]),[]).append((b["time"],b["rms"],b["fine_spread"]))
    for name,track in tracks.items():
        for threshold in (.001,.002,.005):
            flags = [rms>max(threshold,2*spread) for _,rms,spread in track]
            i = next((i for i in range(len(flags)-1) if flags[i] and flags[i+1]), None)
            threshold_rows.append(dict(region=name,threshold=threshold,first=track[i][0] if i is not None else "",
                                       rms=track[i][1] if i is not None else "",
                                       next=track[i+1][0] if i is not None else ""))
    save(directory/"onsets.csv",threshold_rows)
    return timeline, summary


def plot(directory,timeline,events):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    fig,axes=plt.subplots(3,1,figsize=(10,8),layout="constrained")
    for ax in axes[:2]:
        ax.plot([r["time"] for r in timeline],[1000*r["whole_rms"] for r in timeline],
                color="#245690",label="Coarse vs fine (whole-line RMS)")
        ax.plot([r["time"] for r in timeline],[1000*r["fine_spread"] for r in timeline],
                color="#777777",ls="--",label="Fine time-step sensitivity")
        ax.scatter([e["time"] for e in events],[1000*e["pre"] for e in events],
                   facecolors="white",edgecolors="#c13d2b",label="Immediately before")
        ax.scatter([e["time"] for e in events],[1000*e["post"] for e in events],
                   marker="+",color="#c13d2b",label="Immediately after")
        ax.vlines([e["time"] for e in events],[1000*e["pre"] for e in events],
                  [1000*e["post"] for e in events],color="#c13d2b",lw=1)
        ax.axhline(2.,lw=.8,ls=":",color="black")
        ax.set_ylabel("Velocity error RMS (mm/s)")
        ax.set_xlabel("Retrieval time (s)")
        ax.grid(alpha=.18)
    axes[0].set_title("First two events")
    axes[0].set_xlim(-.04,2.1)
    axes[0].set_ylim(bottom=-.12,top=max(3.,1.15*max(1000*r["whole_rms"] for r in timeline if r["time"]<=2.2)))
    axes[1].set_title("All 12 coarse reconstruction events")
    axes[1].legend(fontsize=8,ncol=2)
    numbers=np.arange(1,len(events)+1)
    axes[2].bar(numbers-.18,[1000*e["surviving_jump"] for e in events],.36,color="#c13d2b",label="Instantaneous remap")
    axes[2].bar(numbers+.18,[1000*e["between_field_change"] for e in events],.36,color="#245690",label="Following interval")
    axes[2].set(xticks=numbers,xlabel="Coarse reconstruction number",ylabel="Change of error field (mm/s RMS)",
                title="Same surviving material for each pair")
    axes[2].legend(fontsize=8)
    fig.savefig(directory/"velocity_events.png",dpi=145)
    plt.close(fig)


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("directory",type=Path)
    p.add_argument("--plot",action="store_true")
    args=p.parse_args()
    result=audit(args.directory)
    if args.plot:
        plot(args.directory,*result)
