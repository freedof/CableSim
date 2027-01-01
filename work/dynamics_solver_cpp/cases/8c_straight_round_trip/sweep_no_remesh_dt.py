"""Fixed-connectivity full cycle: compare only dt using the production JSON runner."""
import argparse
import bisect
import csv
import json
import math
from pathlib import Path
import subprocess
import tempfile


BASE = Path(__file__).with_name("full_cycle.json")
GRID = 0.0005
TIMES = [i * GRID for i in range(8201)]
KEY = [5780, 8200]  # 2.89 s and 4.10 s


def require(ok, msg):
    if not ok:
        raise RuntimeError(msg)


def length(t):
    # Independent integral of the prescribed profile, with the inlet at the left end.
    for a, b, start, u, slope in [
        (0, .4, 1., 0., .625), (.4, 1.4, 1.05, .25, 0.),
        (1.4, 1.8, 1.30, .25, -.625), (1.8, 2.3, 1.35, 0., 0.),
        (2.3, 2.7, 1.35, 0., -.625), (2.7, 3.7, 1.30, -.25, 0.),
        (3.7, 4.1, 1.05, -.25, .625)
    ]:
        if t <= b + 1e-11:
            d = t - a
            return start + d * (u + .5 * slope * d)
    raise ValueError(t)


def run_case(exe, dt, cfg, tmp):
    cfg["time"]["dt"] = dt
    cfg["output"]["history_interval"] = round(GRID / dt)
    path = tmp / "input.json"
    path.write_text(json.dumps(cfg), encoding="utf-8")
    out = tmp / "run"
    subprocess.run([exe, "--case-config", str(path), "--output", str(out)], check=True,
                   stdout=subprocess.DEVNULL)
    summary = json.loads((out / "summary.json").read_text())
    require(summary["run_status"] == "completed" and summary["topology_event_count"] == 0
            and summary["payout_node_release_count"] == summary["payout_node_retrieval_count"] == 0,
            f"job failed or changed topology at dt={dt}")
    t, y = [], []
    with (out / "edges_history.csv").open(newline="") as f:
        rows = iter(csv.DictReader(f))
        for near in rows:
            far = next(rows)
            require((near["edge"], near["node_i"], near["node_j"]) == ("0", "0", "1")
                    and (far["edge"], far["node_i"], far["node_j"]) == ("1", "1", "2")
                    and near["step"] == far["step"], "not the two original edges")
            time, L, T = float(near["time"]), float(near["rest_length"]), float(near["tension"])
            require(math.isfinite(T) and abs(float(far["rest_length"]) - .5) < 1e-10
                    and abs(L + .5 - length(time)) < 1e-8, f"invalid state t={time}, L0={L}")
            if t and time <= t[-1]:
                require(time == t[-1] and abs(T-y[-1]) < 1e-8, "invalid duplicate frame")
                continue
            t.append(time)
            y.append(T)
    require(abs(t[0]) < 1e-12 and abs(t[-1] - TIMES[-1]) < 1e-10, "incomplete history")
    # Step alignment at speed knots can shift the history counter by a step. Use physical
    # time, not row number; for a shifted frame report the maximum alignment offset.
    common, skew = [], []
    for time in TIMES:
        j = bisect.bisect_left(t, time)
        k = min([i for i in (j-1, j) if 0 <= i < len(t)], key=lambda i: abs(t[i]-time))
        delta = abs(t[k]-time)
        skew.append(delta)
        if delta <= 2e-10:
            common.append(y[k])
        else:
            require(0 < j < len(t) and t[j]-t[j-1] <= GRID*1.01, "sampling gap")
            common.append(y[j-1] + (y[j]-y[j-1]) * ((time-t[j-1])/(t[j]-t[j-1])))
    return common, max(skew), [skew[k] for k in KEY], [max(y), t[y.index(max(y))]]


def compare(a, b):
    d = [x-y for x, y in zip(a, b)]
    i = max(range(len(d)), key=lambda k: abs(d[k]))
    rms = math.sqrt((sum(x*x for x in d) - .5*(d[0]**2+d[-1]**2)) / (len(d)-1))
    return rms, abs(d[i]), TIMES[i]


def plot(out, steps, curves, data):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    fig = plt.figure(figsize=(11, 8.5), constrained_layout=True)
    grid = fig.add_gridspec(3, 2, height_ratios=(1.1, 1., 1.))
    full = fig.add_subplot(grid[0,:])
    middle, end = fig.add_subplot(grid[1,0]), fig.add_subplot(grid[1,1])
    chosen = sorted({0, min(2,len(steps)-1), len(steps)//2, len(steps)-2, len(steps)-1})
    for ax, lo, hi, target in [(full,0,4.1,None), (middle,2.86,2.92,2.89), (end,4.04,4.1,4.10)]:
        mask = [i for i,t in enumerate(TIMES) if lo-1e-12 <= t <= hi+1e-12]
        for j in chosen:
            ax.plot([TIMES[i] for i in mask], [curves[j][i] for i in mask],
                    lw=1, label=f"{steps[j]*1e6:g} us")
        ax.set(xlabel="Time (s)", ylabel="Fairlead tension (N)", xlim=(lo,hi))
        ax.grid(alpha=.25)
        if target is not None:
            ax.set_title(f"Detail at {target:.2f} s")
            ax.axvline(target,color="0.4",ls=":",lw=1)
    full.legend(ncol=len(chosen), fontsize=8)
    ax=fig.add_subplot(grid[2,:])
    for key, name in [("rms_delta_N","Full-curve RMS"),("max_delta_N","Full-curve max"),
                      ("delta_2p89_N","At 2.89 s"),("delta_end_N","At 4.10 s")]:
        ax.semilogx([s*1e6 for s in steps[1:]], [abs(r[key]) for r in data[1:]], "o-",ms=3,label=name)
    ax.set_yscale("symlog",linthresh=.01)  # Exact zero is meaningful when both terminal states are slack.
    ax.invert_xaxis()
    ax.set(xlabel="Finer timestep in each successive pair (microseconds)",ylabel="Absolute difference (N)")
    ax.grid(which="both",alpha=.25); ax.legend(ncol=4,fontsize=8)
    fig.suptitle("Full retrieval cycle | fixed connectivity: 3 nodes, 2 edges")
    fig.savefig(out/"fairlead_dt.png", dpi=150)
    plt.close(fig)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exe",type=Path)
    parser.add_argument("out",type=Path)
    parser.add_argument("--levels",type=int,default=10)
    parser.add_argument("--plot",action="store_true")
    parser.add_argument("--replot",action="store_true",help="only draw the existing CSV results")
    args = parser.parse_args()
    if args.replot:
        with (args.out/"dt_summary.csv").open(newline="") as f:
            data = [{k:float(v) for k,v in row.items() if v} for row in csv.DictReader(f)]
        with (args.out/"fairlead_curves.csv").open(newline="") as f:
            rows=csv.reader(f)
            next(rows)
            time,*curves=zip(*([float(v) for v in row] for row in rows))
        require(list(time)==TIMES,"invalid stored sample times")
        plot(args.out,[r["dt_s"] for r in data],curves,data)
        return
    require(args.levels >= 2,"need at least two timestep levels")
    cfg = json.loads(BASE.read_text(encoding="utf-8"))
    # Same initial-mesh reference as full_cycle.md; this threshold is constant across all levels.
    cfg["topology"]["payout_retrieval"]["min_first_edge_length"] = .45
    # Request full precision history. Without events this adds no extra event frames.
    cfg["output"]["release_history_window_s"] = 1e-6
    out = args.out; out.mkdir(parents=True,exist_ok=True)
    steps, curves, data = [], [], []
    with tempfile.TemporaryDirectory() as tmp:
        for n in range(args.levels):
            dt = cfg["time"]["dt"] if not steps else steps[-1]/2
            y, skew, keys_skew, peak = run_case(str(args.exe.resolve()), dt, cfg, Path(tmp))
            row = dict(dt_s=dt,T_2p89_N=y[KEY[0]],T_end_N=y[KEY[1]],sampled_peak_N=peak[0],
                       peak_time_s=peak[1],max_time_offset_s=skew,offset_2p89_s=keys_skew[0],offset_end_s=keys_skew[1])
            if curves:
                rms,mx,t = compare(y, curves[-1])
                row.update(delta_2p89_N=y[KEY[0]]-curves[-1][KEY[0]],delta_end_N=y[-1]-curves[-1][-1],
                           rms_delta_N=rms,max_delta_N=mx,max_delta_time_s=t)
            data.append(row); curves.append(y); steps.append(dt)
            print(f"{dt:.10g} s: T(2.89)={y[KEY[0]]:.8f}, T(end)={y[-1]:.8f} N, "
                  f"adjacent RMS / max={row.get('rms_delta_N',0):.6g} / {row.get('max_delta_N',0):.6g} N",flush=True)
    with (out/"dt_summary.csv").open("w",newline="") as f:
        writer = csv.DictWriter(f,fieldnames=list(data[-1]))
        writer.writeheader(); writer.writerows(data)
    with (out/"fairlead_curves.csv").open("w",newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["time_s"]+[f"T_N_dt_{v:.12g}" for v in steps])
        writer.writerows(zip(TIMES,*curves))
    if args.plot:
        plot(out,steps,curves,data)


if __name__ == "__main__":
    main()
