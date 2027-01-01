"""Check the 25 ms branch replay against the normal wet cycle and plot the three histories."""
import argparse
import csv
import math
from pathlib import Path


def read(path):
    with path.open(newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def series(rows, field):
    return [float(r[field]) for r in rows]


def plot(root, pre, groups):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    plt.rcParams.update({"font.family":"Microsoft YaHei", "font.size":11, "axes.unicode_minus":False,
                         "axes.spines.right":False, "axes.spines.top":False})
    fig = plt.figure(figsize=(12, 7.8))
    grid = fig.add_gridspec(2, 2, left=.08, right=.965, top=.82, bottom=.125,
                            hspace=.47, wspace=.23, height_ratios=[1.32, 1])
    top, band, acc = fig.add_subplot(grid[0,:]), fig.add_subplot(grid[1,0]), fig.add_subplot(grid[1,1])
    fig.suptitle("第三次释放  |  拆分单元和放开运动分别带来什么变化？", y=.982, weight="bold", fontsize=16)
    past = [r for r in read(root/"warmup"/"history.csv") if r["model"]=="rod"
            and 7.37-1e-10 <= float(r["time"]) < 7.375-1e-10]
    top.plot([1000*(float(r["time"])-7.375) for r in past]+[0.],
             series(past,"inlet_N")+[pre], color="#333f4d", lw=2.3)
    styles = [("A", "暂不拆分", "#3c5267", "--"), ("C", "拆分，约束新增运动", "#007c68", "-."),
              ("B", "正常释放", "#bd451a", "-")]
    for key, label, color, style in styles:
        g = groups[key]
        x = series(g,"ms")
        top.plot(x, series(g,"inlet_N"), style, lw=2.1, color=color, label=key+"   "+label)
        band.plot(x, series(g,"band_N"), style, color=color, lw=2)
        acc.plot(x[1:], series(g[1:],"cut_axial_acc_mps2"), style, color=color, lw=2)
    jump = float(groups["B"][0]["inlet_N"])
    top.plot([0.,0.],[pre,jump],color="#333f4d", lw=1.5, marker="o", ms=5)
    top.text(-.36, jump, f"B、C  {jump:.3f}", va="center", ha="right")
    top.text(-.36, pre-.15, f"拆前  {pre:.3f}", va="top", ha="right")
    top.set(title="缆口点张力（N）", xlim=(-5,25))
    band.set(title="同一段 0.25 m 材料的平均张力（N）", xlim=(0,25))
    acc.set(title="分点处材料的轴向加速度（m/s²）", xlim=(0,25))
    for ax in (top,band,acc):
        ax.grid(axis="y",alpha=.22)
        ax.set_xlabel("相对释放时刻（ms）")
    handles, labels = top.get_legend_handles_labels()
    fig.legend([handles[i] for i in (0,2,1)], [labels[i] for i in (0,2,1)],
               loc="upper center", ncol=3, frameon=False, bbox_to_anchor=(.5,.938))
    fig.text(.5,.022,"0 ms 对应 7.375 s。下排追踪释放前靠口的同一段材料及其远端；加速度由相邻步材料速度差计算。",
             ha="center", color="#344553")
    fig.savefig(root/"abc.png",dpi=145)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder",type=Path)
    parser.add_argument("normal_cycle",type=Path)
    parser.add_argument("--plot",action="store_true")
    args = parser.parse_args()
    rows = read(args.folder/"abc.csv")
    pre = float(rows[0]["inlet_N"])
    groups = {name:[r for r in rows if r["branch"]==name] for name in "ABC"}
    old = {(round(float(r["time"]),9),r["phase"]):float(r["inlet_N"])
           for r in read(args.normal_cycle/"history.csv") if r["model"]=="rod"}
    for name, group in groups.items():
        if len(group)!=81 or any(abs(float(r["ms"])-j*.3125)>1e-7 for j,r in enumerate(group)):
            raise ValueError(f"Incorrect clock for {name}")
        if any(not math.isfinite(float(v)) for r in group for k,v in r.items()
               if k not in ("branch","phase") and v):
            raise ValueError(f"Non-finite results in {name}")
    err = max(abs(old[round(float(r["time_s"]),9),r["phase"]]-float(r["inlet_N"]))
              for r in [rows[0]]+groups["B"])
    if err>1e-8 or groups["B"][0]["inlet_N"]!=groups["C"][0]["inlet_N"]:
        raise ValueError("Unmatched normal release or initial fields")
    print("Max B vs recorded inlet difference (N):",err)
    with (args.folder/"summary.csv").open("w",newline="",encoding="utf-8") as f:
        writer=csv.writer(f)
        writer.writerow(["branch","jump_N","inlet_min_N","inlet_max_N","inlet_turns",
                         "band_min_N","band_max_N","first_axial_acc_mps2","local_energy_jump_uJ",
                         "peak_departure_m","peak_constraint_gap_m","inlet_25ms_N"])
        for name, group in groups.items():
            ys=series(group,"inlet_N")
            ts=series(group,"band_N")
            turns=sum((y-x)*(z-y)<0 for x,y,z in zip(ys,ys[1:],ys[2:]))
            writer.writerow([name,ys[0]-pre,min(ys),max(ys),turns,min(ts),max(ts),
                group[1]["cut_axial_acc_mps2"],
                1e6*(float(group[0]["local_axial_J"])-float(rows[0]["local_axial_J"])),
                max(series(group,"departure_m")),max(series(group,"constraint_gap_m")),ys[-1]])
    if args.plot:
        plot(args.folder,pre,groups)


if __name__=="__main__":
    main()
