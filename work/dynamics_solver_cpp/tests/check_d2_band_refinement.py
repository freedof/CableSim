"""Audit the D2 material-band CSVs against the original run; optionally plot."""
import argparse
import csv
import math
from pathlib import Path


def rows(path):
    with path.open(newline="") as stream:
        return list(csv.DictReader(stream))


def audit(run, archive):
    hist = rows(run / "band_history.csv")
    groups = {k: [r for r in hist if int(r["parts"]) == k] for k in (1, 2, 4)}
    assert len(rows(run / "events.csv")) == 1
    statuses = rows(run / "band_outcomes.csv")
    assert [(int(r["parts"]), r["status"]) for r in statuses] == [(k, "completed") for k in groups]
    for k, data in groups.items():
        assert len(data) == 381
        for j, r in enumerate(data):
            assert abs(float(r["time_s"]) - (.01 + j*.0005)) < 1e-14
            lens = [float(r[f"child{i}_m"]) for i in range(1, k+1)]
            assert min(lens) > 0 and abs(sum(lens)-float(r["polyline_m"])) < 1e-13
            assert abs(min(lens)*k/.125 - float(r["min_child_ratio"])) < 1e-12
            assert float(r["chord_m"]) <= sum(lens)+1e-13
            baseline = groups[1][j]
            assert all(r[key] == baseline[key] for key in ("rest_m","time_s","left_id","right_id","releases"))
            assert float(r["rest_m"]) == .125 and int(r["releases"]) == 1
            assert abs(float(r["deployed_m"])-float(baseline["deployed_m"])) < 1e-12
        assert abs(float(data[0]["polyline_m"])-float(groups[1][0]["chord_m"])) < 1e-14
    # The source archive exports six significant digits. At 10 ms keep the
    # post-event frame, not row 1 of the pre-event mesh (a different material).
    source = {round(float(r["time"]), 8): r for r in rows(archive/"edges_history.csv") if r["edge"] == "1"}
    count = 0
    for r in groups[1]:
        orig = source.get(round(float(r["time_s"]),8))
        if orig:
            for new, old in (("chord_m","length"),("min_T_N","tension")):
                assert float(format(float(r[new]), ".6g")) == float(orig[old]), (r["time_s"],new)
            count += 1
    assert count >= 120 and .2 in source
    print(f"{len(hist)} material samples; {count} one-edge frames match archived length and tension.")
    return groups


def plot(groups, path):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    plt.rcParams.update({"font.sans-serif":["Microsoft YaHei","Noto Sans CJK SC","DejaVu Sans"],
                         "axes.unicode_minus":False})
    fig, axs = plt.subplots(3, 1, figsize=(9, 8), sharex=True, layout="constrained")
    for (k, data), color in zip(groups.items(), ("#53595e","#137565","#ae5126")):
        x = [float(r["time_s"]) for r in data]
        arc = [1000*float(r["polyline_m"]) for r in data]
        excess = [max(0., a-1000*float(r["chord_m"]))*1000 for a,r in zip(arc,data)]
        for ax, y in zip(axs,(arc,excess,[float(r["min_child_ratio"])*100 for r in data])):
            ax.plot(x,y,color=color,label=f"{k} 段",lw=1.7)
    axs[0].axhline(125,color="#777",ls=":",lw=1,label="材料原长")
    axs[0].legend(ncol=4,loc="lower left")
    axs[0].set_ylabel("子边总长（mm）")
    axs[1].set_ylabel("总长减端距（µm）")
    axs[2].set_ylabel("最短子边 / 其原长（%）")
    axs[2].set_xlabel("放缆算例时间（s）")
    for ax in axs:
        ax.grid(alpha=.2); ax.set_xlim(.01,.2)
    fig.suptitle("同一段 125 mm 材料：局部加点后，长度去了哪里？")
    fig.savefig(path,dpi=150)
    plt.close(fig)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run",type=Path)
    parser.add_argument("archive",type=Path)
    parser.add_argument("--plot",action="store_true")
    args = parser.parse_args()
    data = audit(args.run,args.archive)
    if args.plot: plot(data,args.run/"band_history.png")
