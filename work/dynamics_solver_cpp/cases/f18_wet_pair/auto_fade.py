"""Exercise the local period estimate on the full cycle and short matched branches."""
import argparse
import csv
import json
import math
from pathlib import Path
import subprocess

from release_fade import read, rebounds, rms, series


def save(path, rows):
    with path.open("w",newline="",encoding="utf-8") as f:
        w=csv.DictWriter(f,fieldnames=rows[0].keys())
        w.writeheader()
        w.writerows(rows)


def verify_work(folder, label, stop):
    rows=[r for r in read(folder/"work.csv") if r["branch"]==label]
    impulse=0.
    last=0.
    prev=1.
    for r in rows:
        a,b,w=(float(r[k]) for k in ("start_ms","end_ms","mean_weight"))
        if abs(a-last)>1e-7 or not (a<b and 0<=w<=prev) or (a>=stop and w!=0):
            raise ValueError(f"Incorrect timing in {folder}, {label}")
        impulse+=w*(b-a)
        last,prev=b,w
    if last<stop or abs(impulse-stop/2)>1e-7:
        raise ValueError("Wrong integrated reaction weight")
    return sum(series(rows,"control_work_J"))*1e6


def compare(name, mode, curves, dt):
    period=float(mode["period_ms"])
    fade=float(mode["fade_ms"])
    early=round(2*period/dt)
    start=math.ceil(max(16.,fade)/dt)
    end=start+round(25/dt)+1
    if abs(fade-2*period)>1e-8 or end>len(curves["B"]):
        raise ValueError("Invalid comparison window")
    pair=rebounds(curves["B"])
    if len(pair)<2:
        raise ValueError(f"Could not observe two uncorrected troughs: {name}")
    row=dict(case=name,time_s=mode["time_s"],dt_ms=dt,near_m=mode["near_m"],far_m=mode["far_m"],
             estimate_ms=period,observed_ms=(pair[1][0]-pair[0][0])*dt,fade_ms=fade,
             early_end_ms=early*dt,rms_from_ms=start*dt)
    for kind,y in curves.items():
        if len(y)!=round(100/dt)+1 or y[0]!=curves["B"][0] or not all(map(math.isfinite,y)):
            raise ValueError(f"Unmatched branches: {name}, {kind}")
        # Judge both a reversal anywhere in the full record and the common
        # free response after the longer of the two transitions.
        turns=rebounds(y)
        i,j=max(turns,key=lambda ab:y[ab[1]]-y[ab[0]],default=(0,0))
        row[kind+"_rebound_N"]=y[j]-y[i]
        row[kind+"_valley_ms"]=i*dt if turns else None
        row[kind+"_peak_ms"]=j*dt if turns else None
        row[kind+"_early_rms_N"]=rms(y[:early+1])
        row[kind+"_rms_N"]=rms(y[start:end])
    row["reduction_pct"]=100*(1-row["Auto_rebound_N"]/row["B_rebound_N"])
    row["early_rms_reduction_pct"]=100*(1-row["Auto_early_rms_N"]/row["B_early_rms_N"])
    return row


def scan(exe,source,root,runs):
    results=[]
    for name,scale,step,changes in [
        ("base",1,1,{}),("half_dt",1,.5,{}),("half_ds",.5,.5,{}),
        ("EA_x2",1,1,{"EA":20000}),("EA_half",1,1,{"EA":5000}),
        ("Ca_t_zero",1,1,{"Ca_t":0.}),("Ca_t_one",1,1,{"Ca_t":1.})]:
        cfg=json.loads(source.read_text(encoding="utf-8"))
        cfg["time"]["dt"]*=step
        cfg["time"]["max_steps"]=int(cfg["time"]["max_steps"]/step)
        cfg["line"].update(changes)
        cfg["geometry"]["ds"]*=scale
        drive=cfg["topology"]["payout_retrieval"]
        drive["initial_first_edge_length"]*=scale
        drive["min_first_edge_length"]*=scale
        for force in cfg["loads"]["nodal_forces"]:
            force["node"]=round(cfg["geometry"]["line_length"]/cfg["geometry"]["ds"])
        path=root/"scan"/name
        path.mkdir(parents=True,exist_ok=True)
        config=path/"input.json"
        config.write_text(json.dumps(cfg,indent=2),encoding="utf-8")
        subprocess.run([exe,config,path,"--first-fade-scan"],check=True)
        dt=cfg["time"]["dt"]*1000
        mode,=read(path/"modes.csv")
        data=read(path/"fade.csv")
        curves={}
        for arm in ("B","D16","Auto"):
            g=[r for r in data if r["branch"]==arm]
            if any(abs(float(r["ms"])-j*dt)>1e-7 for j,r in enumerate(g)):
                raise ValueError("Inconsistent step times")
            curves[arm]=series(g,"inlet_N")
            if name=="base":
                history,events=runs[arm]
                t=round(float(events[0]["time"]),9)
                expected=[history[t,"after"][1]]
                expected.extend(history[round(t+j*dt/1000,9),"step"][1] for j in range(1,len(g)))
                if max(abs(x-y) for x,y in zip(curves[arm],expected))>1e-9:
                    raise ValueError(f"First release differs from full cycle: {arm}")
        row=compare(name,mode,curves,dt)
        row["fixed_work_uJ"]=verify_work(path,"D16",16.)
        row["auto_work_uJ"]=verify_work(path,"Auto",row["fade_ms"])
        results.append(row)
    base,half,small,hard,soft,light,heavy=[r["fade_ms"] for r in results]
    if not (abs(base-half)<.01*base and .45<small/half<.55 and hard<base<soft and light<base<heavy):
        raise ValueError("Periodic scaling or added mass response failed")
    save(root/"scan.csv",results)
    return results


def cycle(root, baseline, fixed):
    # The three whole trajectories are independent after the first split.
    from compare_projection import load
    from release_fade_cycle import event_metrics
    runs={"B":load(baseline),"D16":load(fixed),"Auto":load(root)}
    base,events=runs["B"]
    modes=read(root/"modes.csv")
    if len(modes)!=3:
        raise ValueError("Expected three period estimates")
    for hist,ev in runs.values():
        if list(base)!=list(hist) or any(abs(base[k][0]-hist[k][0])>1e-9 for k in base):
            raise ValueError("Mismatched stroke or output clock")
        if any(a[k]!=b[k] for a,b in zip(events,ev) for k in ("time","event","pre_spans","post_spans")):
            raise ValueError("Unmatched event")
    out=[]
    for i,mode in enumerate(modes):
        time=float(events[i]["time"])
        if abs(time-float(mode["time_s"]))>1e-9:
            raise ValueError("Unmatched period estimate")
        row=dict(release=i+1,time_s=time,fade_ms=mode["fade_ms"])
        for name,(hist,ev) in runs.items():
            metrics=event_metrics(hist,ev[i])
            row[name+"_jump_N"]=float(ev[i]["post_inlet_N"])-float(ev[i]["pre_inlet_N"])
            row[name+"_rebound_N"]=metrics["rebound_N"]
            row[name+"_rms_N"]=metrics["rms_16p25_41p25_N"]
        row["reduction_pct"]=100*(1-row["Auto_rebound_N"]/row["B_rebound_N"])
        row["work_uJ"]=verify_work(root,f"release{i+1}",float(mode["fade_ms"]))
        out.append(row)
    save(root/"cycle_summary.csv",out)
    auto=runs["Auto"][0]
    print("Max tip depth difference (m):",max(abs(base[k][3]-auto[k][3]) for k in base))
    print("Max retrieval inlet difference (N):",max(abs(base[k][1]-auto[k][1]) for k in base if k[0]>=50))
    print("End (L, inlet, band, tip z):",auto[80,"step"])
    return runs


def plot(root,runs,results):
    import matplotlib.pyplot as plt
    plt.rcParams.update({"font.family":"Microsoft YaHei","font.size":11,"axes.unicode_minus":False,
                         "axes.spines.right":False,"axes.spines.top":False})
    fig=plt.figure(figsize=(14,10.4))
    grid=fig.add_gridspec(3,6,top=.86,bottom=.10,left=.073,right=.97,hspace=.62,wspace=1.0)
    releases=[fig.add_subplot(grid[0,2*i:2*i+2]) for i in range(3)]
    near,wide=fig.add_subplot(grid[1,:3]),fig.add_subplot(grid[1,3:])
    bars=fig.add_subplot(grid[2,:])
    fig.suptitle("二次杆 · 按局部振动周期逐渐释放新节点",fontsize=18,weight="bold",y=.98)
    modes=read(root/"modes.csv")
    for i,ax in enumerate(releases):
        t=round(float(modes[i]["time_s"]),9)
        fade=float(modes[i]["fade_ms"])
        ax.set(title=f"第{i+1}次释放 {t:.3f} s   |   自动 {fade:.2f} ms",xlim=(-5,35))
        ax.axvspan(0,fade,color="#006864",alpha=.065)
    fine=root/"scan"/"half_ds"
    data=read(fine/"fade.csv")
    t0=float(data[0]["time_s"])
    past=[(1000*(float(r["time"])-t0),float(r["inlet_N"])) for r in read(fine/"warmup"/"history.csv")
          if r["model"]=="rod" and float(r["time"])>=t0-.005001]
    past.append((0.,float(data[0]["inlet_N"])))
    for index,(arm,label,color,style,width) in enumerate([
            ("B","正常释放","#b54b22","-",1.85),("D16","固定 16 ms","#7246af","-",2.6),
            ("Auto","自动：两个局部周期","#007675","--",1.95)]):
        hist,events=runs[arm]
        for ax,event in zip(releases,events):
            t=round(float(event["time"]),9)
            xy=[((s-t)*1000,v[1]) for (s,_),v in hist.items() if -.005001<=s-t<=.035001]
            ax.plot(*zip(*xy),style,color=color,lw=width,label=label)
        points=past+[(float(r["ms"]),float(r["inlet_N"])) for r in data if r["branch"]==arm]
        for ax in (near,wide):
            ax.plot(*zip(*points),style,color=color,lw=width)
        bars.bar([j+.24*(index-1) for j in range(len(results))],
                 [r[arm+"_early_rms_N"] for r in results],.225,color=color)
    near.set(title="0.25 m 网格首次释放（1.750 s） |  快速起伏",xlim=(-3,18))
    near.axvspan(0,float(read(fine/"modes.csv")[0]["fade_ms"]),color="#006864",alpha=.065)
    wide.set(title="同一次释放  |  放大时间范围看随后回升",xlim=(-3,100))
    for ax in releases+[near,wide]:
        ax.axvline(0,color="#858a90",ls=":",lw=1.)
        ax.set(xlabel="相对释放时间（ms）",ylabel="缆口张力（N）")
    bars.set(title="七组首次释放对照  |  前两个估计周期内的张力波动（去除直线趋势）",
             ylabel="均方根（N）",xticks=range(len(results)))
    bars.set_xticklabels(["原工况","仅步长减半","网格和步长减半","轴向刚度加倍","轴向刚度减半","切向附加系数 0","切向附加系数 1"])
    for ax in fig.axes:
        ax.grid(axis="y",alpha=.2)
        ax.set_axisbelow(True)
    fig.legend(*releases[0].get_legend_handles_labels(),loc="upper center",bbox_to_anchor=(.5,.95),
               ncol=3,frameon=False)
    fig.text(.5,.025,"上排为 0.50 m 网格完整往返，紫线与绿虚线接近重合。浅绿底为自动过渡时段。中排和下排只重放各工况首次释放后的 100 ms。",
             ha="center",color="#414e59")
    fig.savefig(root/"auto_fade.png",dpi=140)
    plt.close(fig)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exe",type=Path)
    parser.add_argument("config",type=Path)
    parser.add_argument("output",type=Path)
    parser.add_argument("normal",type=Path)
    parser.add_argument("fixed",type=Path)
    args=parser.parse_args()
    runs=cycle(args.output,args.normal,args.fixed)
    results=scan(args.exe,args.config,args.output,runs)
    plot(args.output,runs,results)
