"""Plot the same wet three-event round trip under the three rod strain rules."""
import argparse
import csv
import math
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt


def rows(path):
    with path.open(newline="", encoding="utf-8") as stream:
        return [r for r in csv.DictReader(stream) if r["model"] == "rod"]


def load(folder):
    events = rows(folder / "events.csv")
    if [r["event"] for r in events] != ["release"] * 3 + ["retrieval"] * 3:
        raise ValueError(f"Incomplete event sequence in {folder}")
    times = {round(float(r["time"]), 9) for r in events}
    history = {}
    for r in rows(folder / "history.csv"):
        t = round(float(r["time"]), 9)
        if t in times and r["phase"] == "step":
            continue
        values = tuple(float(r[k]) for k in ("length", "inlet_N", "band_N", "tip_z"))
        key = (t, r["phase"])
        if key in history or not all(map(math.isfinite, values)):
            raise ValueError(f"Invalid history at {key} in {folder}")
        history[key] = values
    if (80., "step") not in history:
        raise ValueError(f"Missing final frame in {folder}")
    for event in events:
        t = round(float(event["time"]), 9)
        for phase, prefix in (("before","pre"), ("after","post")):
            if history[t, phase][1] != float(event[prefix + "_inlet_N"]):
                raise ValueError(f"Mismatched event at {t} in {folder}")
    return history, events


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for method in ("legacy", "pointwise", "projection"):
        parser.add_argument(method, type=Path)
    args = parser.parse_args()
    series = [
        ("线性投影", "#035f9a", "-", 2.8, *load(args.projection)),
        ("原两点拟合", "#94e1c2", "--", 1.6, *load(args.legacy)),
        ("逐点计算", "#bb4918", "-.", 1.35, *load(args.pointwise)),
    ]
    reference, events = series[0][-2:]
    for label, _, _, _, history, _ in series[1:]:
        if list(history) != list(reference) or any(abs(reference[k][0]-history[k][0]) > 1e-9 for k in reference):
            raise ValueError("Unmatched clock or stroke: " + label)
        for i, name in enumerate(("length", "inlet_N", "band_N", "tip_z")):
            key = max(reference, key=lambda k:abs(reference[k][i]-history[k][i]))
            print(label, name, key, abs(reference[key][i]-history[key][i]))
    with (args.projection / "strain_comparison.csv").open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["method", "time_s", "event", "pre_N", "post_N", "jump_N", "band_jump_N",
                         "shape_jump_mm", "water_jump_uJ"])
        for label, _, _, _, _, records in series:
            for e in records:
                writer.writerow([label, e["time"], e["event"], e["pre_inlet_N"], e["post_inlet_N"],
                                 float(e["post_inlet_N"])-float(e["pre_inlet_N"]),
                                 float(e["post_band_N"])-float(e["pre_band_N"]),
                                 1000*float(e["shape_jump_m"]), 1e6*float(e["delta_water_J"])])

    plt.rcParams.update({"font.family":"Microsoft YaHei", "font.size":11, "axes.unicode_minus":False,
                         "axes.spines.right":False, "axes.spines.top":False})
    fig = plt.figure(figsize=(13, 9))
    grid = fig.add_gridspec(3, 2, left=.075, right=.97, top=.85, bottom=.09, hspace=.63, wspace=.22)
    fig.suptitle("静水三放三收  |  二次杆的三种轴向应变算法", fontsize=17, weight="bold", y=.98)

    def panel(ax, title, lo, hi, field=1, origin=None):
        for label, color, style, width, history, _ in series:
            pts = []
            for (t, phase), values in history.items():
                x = t if origin is None else (t-origin)*1000
                if lo-1e-7 <= x <= hi+1e-7:
                    pts.append((x, values[field]))
                    if origin is not None and abs(x) < 1e-7:
                        ax.scatter(0, values[field], s=26, facecolors="white" if phase=="before" else color,
                                   edgecolors=color, zorder=5)
            ax.plot(*zip(*pts), color=color, ls=style, lw=width, label=label)
        ax.set(title=title, xlim=(lo,hi), ylabel="张力（N）",
               xlabel="时间（s）" if origin is None else "相对事件时间（ms）")
        ax.grid(axis="y", alpha=.2)
        if origin is not None:
            ax.axvline(0, color="#555", ls=":", lw=1)

    full = fig.add_subplot(grid[0,:])
    panel(full, "缆口点张力全程  ·  浅色区为放缆和收缆", 0, 80)
    for a,b in [(1,8),(50,57)]:
        full.axvspan(a,b,color="#626c77",alpha=.09)
    fig.legend(*full.get_legend_handles_labels(), loc="upper center", ncol=3, frameon=False,
               bbox_to_anchor=(.5,.948))
    panel(fig.add_subplot(grid[1,0]), "卸载结束附近  ·  缆口点张力", 9, 12)
    panel(fig.add_subplot(grid[1,1]), "卸载结束附近  ·  前 0.25 m 平均张力", 9, 12, 2)
    for i, label, e in [(0,"第三次释放", events[2]), (1,"第一次回收", events[3])]:
        t = float(e["time"])
        panel(fig.add_subplot(grid[2,i]), f"{label}（{t:.3f} s）  ·  缆口点张力", -15, 25, origin=t)
    fig.text(.5, .015, "蓝实线与浅绿虚线大部分重合。下排空心点为换网格前，实心点为换网格后，二者对应同一时刻。",
             ha="center", color="#354455")
    fig.savefig(args.projection / "strain_comparison.png", dpi=145)
