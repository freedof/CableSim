"""Check the third-release fade branches against the saved wet-cycle baseline."""
import argparse
import csv
import math
from pathlib import Path
from statistics import fmean

from release_abc import read, series


RAMPS = {"B": 0, "D4": 4, "D8": 8, "D16": 16}
DT_MS = .3125


def rms(values):
    # Equal time spacing. Remove a new least-squares line for each window
    # so that a steady unloading slope isn't counted as ringing.
    mid = (len(values)-1)/2
    slope = sum((i-mid)*v for i, v in enumerate(values))/sum((i-mid)**2 for i in range(len(values)))
    avg = fmean(values)
    return math.sqrt(fmean((v-avg-slope*(i-mid))**2 for i, v in enumerate(values)))


def rebounds(y):
    # Use actual sampled extrema; neither filter the signals nor interpolate peaks.
    turns = [i for i in range(1, len(y)-1) if (y[i+1]-y[i])*(y[i]-y[i-1]) < 0]
    return [(i,j) for i,j in zip(turns,turns[1:]) if y[j]>y[i]]


def metrics(name, group, loads, pre):
    duration = RAMPS[name]
    start = math.ceil(duration/DT_MS)
    y = series(group, "inlet_N")
    band = series(group, "band_N")
    if len(y)!=321 or any(abs(float(r["ms"])-i*DT_MS)>1e-7 for i,r in enumerate(group)):
        raise ValueError("Wrong 100 ms clock: "+name)
    if any(int(r["spans"])!=9 or abs(float(r["length_m"])-(4.25+i*DT_MS*.0002))>1e-10
           for i,r in enumerate(group)):
        raise ValueError("Mismatched material stroke: "+name)
    if duration:
        if len(loads)!=320:
            raise ValueError("Incomplete load history")
        weights = series(loads,"mean_weight")
        if abs(sum(weights)*DT_MS-duration/2)>1e-8:
            raise ValueError("Wrong integrated fade weight")
        for i,(r,w) in enumerate(zip(loads,weights)):
            if not 0<=w<=1 or (i and w>weights[i-1]) or abs(float(r["start_ms"])-i*DT_MS)>1e-7:
                raise ValueError("Invalid weight or clock")
            if i>=start and any(float(r[k]) for k in ("mean_weight","lambda_x_N","lambda_y_N",
                                                      "lambda_z_N","control_work_J","relative_work_J")):
                raise ValueError("Correction persisted past cutoff")
    turns = rebounds(y)
    i,j = turns[0]
    return {
        "group":name,"duration_ms":duration,"jump_N":y[0]-pre,
        "first_min_ms":i*DT_MS,"first_min_N":y[i],"next_max_ms":j*DT_MS,"next_max_N":y[j],
        "rebound_N":y[j]-y[i],"largest_rebound_N":max(y[b]-y[a] for a,b in turns),
        "last_50ms_largest_rebound_N":max((y[b]-y[a] for a,b in turns if a>=160),default=0.),
        "first_free_sample_ms":start*DT_MS,"free_25ms_rms_N":rms(y[start:start+81]),
        "free_25ms_band_rms_N":rms(band[start:start+81]),
        "rms_0_25_N":rms(y[:81]),"rms_25_50_N":rms(y[80:161]),"rms_50_100_N":rms(y[160:]),
        "peak_axial_acc_mps2":max(map(abs,series(group[1:],"cut_axial_acc_mps2"))),
        "control_work_uJ":1e6*sum(series(loads,"control_work_J")),
        "relative_work_uJ":1e6*sum(series(loads,"relative_work_J")),
        "inlet_100ms_N":y[-1],"band_100ms_N":band[-1],
    }


def plot(folder,groups):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    plt.rcParams.update({"font.family":"Microsoft YaHei","axes.unicode_minus":False,
                         "font.size":11,"axes.spines.right":False,"axes.spines.top":False})
    fig = plt.figure(figsize=(12.6,8.2))
    grid = fig.add_gridspec(2,2,left=.075,right=.97,top=.82,bottom=.12,hspace=.5,wspace=.23,
                            height_ratios=[1.1,1])
    early = fig.add_subplot(grid[0,:])
    full,late = fig.add_subplot(grid[1,0]),fig.add_subplot(grid[1,1])
    fig.suptitle("第三次释放  |  约束撤掉以后，张力还会反复起落吗？", y=.98,weight="bold",fontsize=16)
    hist = read(folder/"warmup"/"history.csv")
    past = [r for r in hist if r["model"]=="rod" and 7.37-1e-10<=float(r["time"])<7.375-1e-10]
    before = float(read(folder/"fade.csv")[0]["inlet_N"])
    early.plot([1000*(float(r["time"])-7.375) for r in past]+[0.,0.],
               series(past,"inlet_N")+[before,float(groups["B"][0]["inlet_N"])],lw=1.8,color="#414d57")
    early.text(-.35,before-.13,"拆前 11.542",ha="right",va="top")
    early.text(-.35,13.553,"拆后 13.553",ha="right",va="center")
    for name,color,ls in [("B","#bb3b19","-"),("D4","#9367ad","--"),("D8","#215aab","-."),
                          ("D16","#007e5f","-")]:
        stop = RAMPS[name]
        t,y = series(groups[name],"ms"),series(groups[name],"inlet_N")
        label = "正常释放" if not stop else f"{stop} ms 渐退"
        for ax in (early,full,late):
            ax.plot(t,y,ls,color=color,lw=2.1 if name=="D16" else 1.7,label=label)
        if stop:
            early.axvline(stop,ls=":",color=color,lw=1.)
            early.text(stop+.16,13.72,f"{stop} ms",ha="left",va="center",color=color)
    early.set(xlim=(-5,32),ylim=(9,13.98),title="释放前后局部放大（竖虚线为各组撤力结束时刻）")
    full.set(xlim=(0,100),title="释放后全部 100 ms")
    late.set(xlim=(25,100),ylim=(10.33,11.14),title="25–100 ms 放大：四组均已撤力")
    for ax in (early,full,late):
        ax.grid(axis="y",alpha=.2)
        ax.set(xlabel="相对第三次释放的时间（ms）",ylabel="缆口张力（N）")
    fig.legend(*early.get_legend_handles_labels(),loc="upper center",bbox_to_anchor=(.5,.94),ncol=4,frameon=False)
    fig.text(.5,.022,"同一 7.375 s 拆前状态，步长 0.3125 ms。图中为原始张力，没有滤波；四组保留原有水阻及阻尼。",
             ha="center",color="#414d57")
    fig.savefig(folder/"fade.png",dpi=145)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder",type=Path)
    parser.add_argument("normal_cycle",type=Path)
    parser.add_argument("abc",type=Path)
    parser.add_argument("--plot",action="store_true")
    args=parser.parse_args()
    root=args.folder
    if (root/"start.csv").read_bytes()!=(args.abc/"start.csv").read_bytes():
        raise ValueError("Different pre-release state from ABC")
    raw,work=read(root/"fade.csv"),read(root/"work.csv")
    groups={name:[r for r in raw if r["branch"]==name] for name in RAMPS}
    old={(round(float(r["time"]),9),r["phase"]):float(r["inlet_N"])
         for r in read(args.normal_cycle/"history.csv") if r["model"]=="rod"}
    err=max(abs(old[round(float(r["time_s"]),9),r["phase"]]-float(r["inlet_N"]))
            for r in [raw[0]]+groups["B"])
    if err>1e-8 or any(len({g[0][k] for g in groups.values()})!=1
                       for k in ("inlet_N","band_N","local_axial_J","total_axial_J","total_bending_J")):
        raise ValueError("Mismatched release or replay")
    results=[metrics(name,g,[r for r in work if r["branch"]==name],float(raw[0]["inlet_N"]))
             for name,g in groups.items()]
    with (root/"summary.csv").open("w",encoding="utf-8",newline="") as f:
        writer=csv.DictWriter(f,fieldnames=results[0].keys())
        writer.writeheader()
        writer.writerows(results)
    print("Max normal-cycle error (N):",err)
    if args.plot:
        plot(root,groups)
