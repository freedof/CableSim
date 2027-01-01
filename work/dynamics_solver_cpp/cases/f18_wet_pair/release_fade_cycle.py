"""Compare two independent 80 s projected-strain cycles, with and without a 16 ms release fade."""
import argparse
import csv
import math
from pathlib import Path

from compare_projection import load
from release_abc import read
from release_fade import DT_MS, rebounds, rms


def event_metrics(history,event):
    t = round(float(event["time"]),9)
    y = [history[t,"after"][1]]
    y += [history[round(t+j*DT_MS/1000,9),"step"][1] for j in range(1,321)]
    turns = rebounds(y)
    i,j = max(turns,key=lambda ab:y[ab[1]]-y[ab[0]],default=(0,0))
    return {
        "valley_ms":i*DT_MS,"next_peak_ms":j*DT_MS,"rebound_N":y[j]-y[i],
        "rms_16p25_41p25_N":rms(y[52:133]),"rms_50_100_N":rms(y[160:]),
        "at_100ms_N":y[-1],
    }


def check(normal,fade,folder):
    base,original = normal
    run,events = fade
    if list(base)!=list(run) or any(abs(base[key][0]-run[key][0])>1e-9 for key in run):
        raise ValueError("Time or stroke mismatch")
    if base[2.375,"after"]!=run[2.375,"after"]:
        raise ValueError("Different initial split state")
    for t,length in [(0,3.),(8,4.35),(50,4.35),(57,3.),(80,3.)]:
        if abs(run[t,"step"][0]-length)>1e-9:
            raise ValueError(f"Incorrect deployed length at {t} s")
    work = read(folder/"work.csv")
    if len(work)!=156:
        raise ValueError("Expected three non-overlapping 16 ms windows")
    records=[]
    for i,(old,e) in enumerate(zip(original,events)):
        if any(old[k]!=e[k] for k in ("time","event","pre_spans","post_spans")):
            raise ValueError("Different event order or material counts")
        row={"event":e["event"],"time_s":e["time"]}
        for tag,h,event in [("normal",base,old),("fade16",run,e)]:
            row[tag+"_jump_N"]=float(event["post_inlet_N"])-float(event["pre_inlet_N"])
            if i<3:
                row.update({tag+"_"+k:v for k,v in event_metrics(h,event).items()})
        if i<3:
            steps=[r for r in work if r["branch"]==f"release{i+1}"]
            impulse=sum(float(r["mean_weight"])*(float(r["end_ms"])-float(r["start_ms"])) for r in steps)
            if len(steps)!=52 or abs(impulse-8)>1e-8 or any(
                    abs(float(r["start_ms"])-j*DT_MS)>1e-7 or not 0<float(r["mean_weight"])<=1
                    for j,r in enumerate(steps)):
                raise ValueError("Incorrect reaction window")
            row["reduction_pct"]=100*(1-row["fade16_rebound_N"]/row["normal_rebound_N"])
            for field in ("control_work","relative_work"):
                row[field+"_uJ"]=1e6*sum(float(r[field+"_J"]) for r in steps)
        records.append(row)
    with (folder/"cycle_summary.csv").open("w",encoding="utf-8",newline="") as f:
        writer=csv.DictWriter(f,fieldnames=records[0].keys())
        writer.writeheader()
        writer.writerows(records)
    for name,lo,hi in [("whole",0,80),("hold",8,50),("retrieval to end",50,80)]:
        keys=[k for k in run if lo<=k[0]<=hi]
        print(name,"max absolute differences: inlet N, band N, tip z m:",
              [max(abs(run[k][i]-base[k][i]) for k in keys) for i in (1,2,3)])
    for h in (base,run):
        zeros=[t for (t,phase),v in h.items() if 8<=t<=50 and v[1]==0]
        print("zero tension samples:",len(zeros),zeros[:1],zeros[-1:])


def plot(normal,fade,folder):
    import matplotlib.pyplot as plt
    plt.rcParams.update({"font.family":"Microsoft YaHei","font.size":11,"axes.unicode_minus":False,
                         "axes.spines.right":False,"axes.spines.top":False})
    fig=plt.figure(figsize=(14,10))
    grid=fig.add_gridspec(3,6,top=.853,bottom=.095,left=.065,right=.965,hspace=.58,wspace=.92)
    full=fig.add_subplot(grid[0,:])
    releases=[fig.add_subplot(grid[1,2*i:2*i+2]) for i in range(3)]
    depth,start=fig.add_subplot(grid[2,:3]),fig.add_subplot(grid[2,3:])
    fig.suptitle("静水三放三收  |  每次释放后 16 ms 内逐渐撤掉约束反力",y=.98,fontsize=17,weight="bold")
    for (history,events),color,style,width,label in [
        (normal,"#bc4822","-",2.35,"正常释放"),(fade,"#006e70","--",1.85,"16 ms 渐进释放")]:
        t=[k[0] for k in history]
        y=[row[1] for row in history.values()]
        for ax in (full,start):
            ax.plot(t,y,style,lw=width,color=color,label=label)
        depth.plot(t,[row[3] for row in history.values()],style,lw=width,color=color)
        for i,ax in enumerate(releases):
            origin=round(float(events[i]["time"]),9)
            window=[((s-origin)*1000,v) for s,v in zip(t,y) if -.005001<=s-origin<=.035001]
            ax.plot(*zip(*window),style,lw=width,color=color)
            ax.set(title=f"第{i+1}次释放（{origin:.3f} s）",xlabel="相对释放时间（ms）",
                   ylabel="缆口张力（N）",xlim=(-5,35))
    for ax in releases:
        ax.axvspan(0,16,color="#10726a",alpha=.075)
        ax.axvline(16,ls=":",color="#687d7a",lw=1.)
    for ax in (full,depth):
        ax.axvspan(1,8,color="#10726a",alpha=.075)
        ax.axvspan(50,57,color="#8b6abe",alpha=.10)
    full.set(title="全程缆口张力（浅绿：放缆，浅紫：收缆）",xlim=(0,80),xlabel="时间（s）",ylabel="张力（N）")
    depth.set(title="末端下沉与回收",xlim=(0,80),xlabel="时间（s）",ylabel="末端 z（m）")
    start.set(title="收缆启动与首次回收",xlim=(49.9,51.3),ylim=(2,13),xlabel="时间（s）",ylabel="缆口张力（N）")
    start.axvline(50.625,color="#606470",ls=":",lw=1.)
    start.text(50.65,10.8,"首次回收")
    for ax in fig.axes:
        ax.grid(axis="y",alpha=.2)
    fig.legend(*full.get_legend_handles_labels(),loc="upper center",bbox_to_anchor=(.5,.948),ncol=2,frameon=False)
    fig.text(.5,.02,"中排阴影为撤力时段。两组均为二次杆线性投影应变，原始输出未经滤波；重合处可见两种线型。",
             ha="center",color="#444d55")
    fig.savefig(folder/"cycle.png",dpi=145)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("normal",type=Path)
    parser.add_argument("fade",type=Path)
    args=parser.parse_args()
    normal,fade=load(args.normal),load(args.fade)
    check(normal,fade,args.fade)
    plot(normal,fade,args.fade)
