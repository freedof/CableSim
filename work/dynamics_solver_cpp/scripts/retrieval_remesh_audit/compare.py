"""Compare on a common clock and material intervals; input is replay.cpp output."""
import bisect
import csv
import json
import math
from pathlib import Path


def groups(path):
    out = {}
    with path.open() as f:
        for row in csv.DictReader(f):
            key = row.pop("method"), int(row.pop("event"))
            values = {k: float(v) for k, v in row.items()}
            if not all(math.isfinite(x) for x in values.values()):
                raise ValueError("nonfinite data")
            out.setdefault(key, []).append(values)
    return out


def regular(rows):
    times = [0 if abs(r["tau_s"]) < 1e-8 else r["tau_s"] for r in rows]
    if not (times[0] <= 0 and times[-1] >= .1 and all(b>a for a,b in zip(times,times[1:]))):
        raise ValueError("missing/unsorted observation window")
    result = []
    for ms in range(101):
        t = ms / 1000
        i = min(bisect.bisect_right(times, t)-1,len(times)-2)
        w = (t-times[i]) / (times[i+1]-times[i])
        result.append({k: v*(1-w)+w*rows[i+1][k] for k,v in rows[i].items()})
    return result


def rms(squares):
    return math.sqrt(sum(squares)/len(squares))


def plot(root, windows):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    fig, axes = plt.subplots(1, 3, figsize=(12, 4))
    for i, ax in enumerate(axes, 1):
        for method, name, color, style in (
                ("direct", "Direct merge", "#a45931", "-"),
                ("local", "Local remesh", "#00786c", "-"),
                ("ref0625", "Fine (0.0625 m)", "#2b334c", "--")):
            rows = [r for r in windows[method,i] if -1e-8 <= r["tau_s"] <= .100001]
            ax.plot([1000*r["tau_s"] for r in rows], [r["near_N"] for r in rows],
                    color=color, ls=style, lw=2, label=name)
        ax.set_title(f"Retrieval at {6+10*(i-1)} s", loc="left")
        ax.set_xlabel("Time after merge (ms)")
        ax.grid(axis="y", alpha=.22)
        ax.spines["right"].set_visible(False)
        ax.spines["top"].set_visible(False)
    axes[0].set_ylabel("Proximal material-band tension (N)")
    fig.legend(*axes[0].get_legend_handles_labels(),loc="upper center",ncol=3,frameon=False)
    fig.tight_layout(rect=(0,0,1,.90))
    fig.savefig(root/"material_band_comparison.png",dpi=155)
    plt.close(fig)


def continuous(path):
    root = Path(path)
    windows = groups(root / "traces.csv")
    summary = []
    for i in range(1,4):
        ref = regular(windows["ref0625",i])
        for method in ("direct","adaptive","ref125","ref0625"):
            w = regular(windows[method,i])
            row = dict(event=i, method=method, initial_first_N=w[0]["first_N"])
            for key in ("near_N","far_N"):
                row["rmse_"+key] = rms([(a[key]-b[key])**2 for a,b in zip(w,ref)])
                row["mean_"+key] = sum(a[key] for a in w)/len(w)
            summary.append(row)
    (root/"continuous_comparison.json").write_text(json.dumps(summary,indent=2,allow_nan=False))
    for row in summary:
        print("{event} {method:8} rms near/far={rmse_near_N:.5f}/{rmse_far_N:.5f} N".format(**row))


def main(path, make_plot=False):
    root = Path(path)
    windows = groups(root / "traces.csv")
    events = groups(root / "events.csv")
    report = []
    for i in range(1, 4):
        ref = regular(windows["ref0625", i])
        for method in ("direct", "local", "ref125", "ref0625"):
            raw = windows[method,i]
            r = regular(raw)
            d = {"event": i, "method": method}
            if method in ("direct","local"):
                (ev,) = events[method,i]
                d.update(ev)
                d["dE_mJ"] = 1000*(ev["dK_J"]+ev["dU_J"]+ev["dV_J"])
            for k in ("near_N","far_N"):
                d["initial_"+k] = r[0][k]
                d["rmse_"+k] = rms([(a[k]-b[k])**2 for a,b in zip(r,ref)])
                d["peak_"+k] = max(a[k] for a in raw if -1e-8<=a["tau_s"]<=.1)
            d["min_near_N"] = min(a["near_N"] for a in raw if -1e-8<=a["tau_s"]<=.1)
            d["shape_rmse_mm"] = 1000*rms([sum((a[h+str(j)]-b[h+str(j)])**2 for h in "xz")
                                            for a,b in zip(r,ref) for j in range(1,6)])
            report.append(d)
    # Independent check against the established case.json / run_case evidence.
    for d, t0, peak in zip([x for x in report if x["method"]=="direct"],
                           (0.,0.,1.47235), (5.18731,2.98215,1.56434)):
        if abs(d["T1_N"]-t0)>.003 or abs(d["peak_near_N"]-peak)>.01:
            raise ValueError("audit baseline differs from run_case; review before interpreting comparison")
    (root / "comparison.json").write_text(json.dumps(report,indent=2,allow_nan=False))
    if make_plot:
        plot(root, windows)
    for d in report:
        print("{event} {method:8} T(0)={initial_near_N:.5f} peak={peak_near_N:.5f} "
              "rms near/far={rmse_near_N:.5f}/{rmse_far_N:.5f} shape={shape_rmse_mm:.4f} mm".format(**d))


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output_directory")
    parser.add_argument("--plot",action="store_true")
    parser.add_argument("--continuous",action="store_true",help="compare continuous policies at adaptive event times")
    args = parser.parse_args()
    if args.continuous:
        continuous(args.output_directory)
    else:
        main(args.output_directory,args.plot)
