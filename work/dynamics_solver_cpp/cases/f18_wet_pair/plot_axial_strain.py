"""Compare the third recorded release in two wet rod histories (optional matplotlib)."""
import argparse
import csv
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt


def window(folder):
    with (folder/"events.csv").open(newline="") as f:
        event = [r for r in csv.DictReader(f) if r["model"]=="rod" and r["event"]=="release"][2]
    origin = float(event["time"])
    pre, post = [], [(0.,float(event["post_inlet_N"]))]
    with (folder/"history.csv").open(newline="") as f:
        for r in csv.DictReader(f):
            t = round(1000*(float(r["time"])-origin), 8)
            if r["model"]=="rod" and r["phase"]=="step" and -30<=t<=50 and t!=0:
                (pre if t<0 else post).append((t,float(r["inlet_N"])))
    pre.append((0.,float(event["pre_inlet_N"])))
    return origin, pre, post


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ("legacy","pointwise","output"):
        parser.add_argument(name,type=Path)
    args=parser.parse_args()
    old,new = window(args.legacy),window(args.pointwise)
    if abs(old[0]-new[0])>1e-9:
        raise ValueError("unmatched release times")
    plt.rcParams.update({"font.family":"Microsoft YaHei","axes.unicode_minus":False,"font.size":12})
    fig,ax=plt.subplots(figsize=(8.8,4.6),layout="constrained")
    for data,name,color,style in [(old,"原方法：两点线性拟合","#236598","--"),(new,"新选项：按当地伸长","#aa461f","-")]:
        _,pre,post=data
        ax.plot(*zip(*(pre+post)),style,color=color,lw=1.9,label=name)
        ax.scatter([0,0],[pre[-1][1],post[0][1]],color=color,s=25,zorder=3)
    ax.axvline(0,color="0.4",ls=":",lw=.8)
    ax.set(title="静水二次杆 · 第三次释放前后的缆口张力",
           xlabel=f"相对释放时刻的时间（ms）；0 ms = {old[0]:.3f} s",ylabel="缆口轴向张力（N）",xlim=(-30,50))
    ax.legend(frameon=False,loc="upper right")
    ax.grid(axis="y",alpha=.2)
    fig.savefig(args.output,dpi=155)
