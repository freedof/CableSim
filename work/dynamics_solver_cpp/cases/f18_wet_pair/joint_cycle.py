"""Check 80 s three-knot cycles. Keep frozen event jumps separate from trajectory differences."""
import argparse
import math
from pathlib import Path

from auto_fade import save
from compare_projection import load
from release_balance import mean
from release_fade import DT_MS, read, rebounds


STYLES = {
    "normal": ("正常释放", "#426698", "-"),
    "single": ("单点平衡", "#00806b", "--"),
    "joint": ("三点联合平衡", "#923987", "-"),
}
ENERGY = ("axial_J", "bending_J", "kinetic_J", "water_J", "potential_J")
MOMENTUM = ("px","py","pz","wx","wy","wz")


def budget(folder, history, events):
    times = {round(float(e["time"]),9) for e in events}
    frames = {}
    for r in read(folder/"cycle_budget.csv"):
        key = round(float(r["time"]),9),r["phase"]
        if key[0] in times and key[1]=="step":
            continue
        fields = {k:float(v) for k,v in r.items() if k not in ("time","phase") and v}
        if key in frames or not all(math.isfinite(v) for v in fields.values()):
            raise ValueError(f"Bad budget frame {folder}, {key}")
        frames[key] = fields
    if list(frames)!=list(history):
        raise ValueError("Budget and solution clocks differ")
    return frames


def series_after(history,t):
    return [history[t,"after"][1]] + [
        history[round(t+i*DT_MS/1000,9),"step"][1] for i in range(1,321)]


def norm(row, prefix):
    return math.hypot(*(row[prefix+axis] for axis in "xyz"))


def check(root, prior):
    runs = {name:load(root/name) for name in STYLES}
    ref,events = runs["normal"]
    if prior and load(prior)!=(ref,events):
        raise ValueError("Normal run differs from the archived projection baseline")
    clocks = [round(float(e["time"]),9) for e in events]
    if clocks!=[2.375,4.875,7.375,50.625,53.125,55.625]:
        raise ValueError("Unexpected event schedule")
    metrics,frames,totals = [],{},[]
    for name,(hist,ev) in runs.items():
        if list(hist)!=list(ref) or any(abs(hist[k][0]-ref[k][0])>1e-9 for k in hist):
            raise ValueError("Different time or material grid")
        for t,length in [(0,3.),(8,4.35),(50,4.35),(57,3.),(80,3.)]:
            if abs(hist[t,"step"][0]-length)>1e-9:
                raise ValueError(f"Unexpected stroke at {t}")
        if hist[clocks[0],"before"]!=ref[clocks[0],"before"]:
            raise ValueError("Different first release state")
        frames[name]=f=budget(root/name,hist,ev)
        cumulative = {k:0. for k in MOMENTUM+ENERGY}
        abs_energy=abs_material=abs_water=0.
        for i,(t,e) in enumerate(zip(clocks,ev)):
            if any(e[k]!=events[i][k] for k in ("time","pre_spans","post_spans","event")):
                raise ValueError("Different topology sequence")
            a,b=f[t,"before"],f[t,"after"]
            d={k:b[k]-a[k] for k in a}
            if norm(d,"p")>1e-9 or abs(norm(d,"p")-float(e["momentum_jump_kgms"]))>1e-12:
                raise ValueError("Material momentum discrepancy")
            if abs(d["water_J"]-float(e["delta_water_J"]))>1e-12:
                raise ValueError("Inconsistent water energy")
            for key in cumulative:
                cumulative[key]+=d[key]
            total=sum(d[k] for k in ENERGY)
            abs_energy+=abs(total)
            abs_material+=norm(d,"p")
            abs_water+=norm(d,"w")
            y=series_after(hist,t)
            before=hist[t,"before"][1]
            turns=rebounds(y)
            j,k=max(turns,key=lambda pair:y[pair[1]]-y[pair[0]],default=(0,0))
            row=dict(method=name,event=e["event"],time_s=t,pre_N=before,post_N=y[0],
                     jump_N=y[0]-before,range25_N=max(y[:81])-min(y[:81]),
                     rebound100_N=y[k]-y[j],valley_ms=j*DT_MS if turns else None,
                     peak_ms=k*DT_MS if turns else None,shape_um=1e6*float(e["shape_jump_m"]),
                     arc_change_um=1e6*d["arc_m"])
            if i<3:
                normal=series_after(ref,t)
                pairs=rebounds(normal)
                n=pairs[1][0]-pairs[0][0]
                center=mean(normal[:n+1])
                row.update(period_ms=n*DT_MS,normal_center_N=center,mean_N=mean(y[:n+1]),
                           center_rms_N=math.sqrt(mean([(v-center)**2 for v in y[:n+1]])))
                if name!="normal":
                    init=read(root/name/f"release{i+1}"/"initialization.csv")
                    chosen=next(r for r in init if r["branch"]==("joint" if name=="joint" else "balanced"))
                    if abs(float(chosen["delta_axial_J"])-d["axial_J"])>1e-12:
                        raise ValueError("Wrong balanced state applied")
            row.update({k+"_jump_kgms":d[k] for k in MOMENTUM})
            row.update({k.replace("_J","_uJ"):1e6*d[k] for k in ENERGY})
            row.update(near_axial_uJ=1e6*d["near_axial_J"],rest_axial_uJ=1e6*(d["axial_J"]-d["near_axial_J"]),
                       elastic_uJ=1e6*(d["axial_J"]+d["bending_J"]),mechanical_uJ=1e6*total,
                       material_kgms=norm(d,"p"),water_kgms=norm(d,"w"),
                       net_material_kgms=norm(cumulative,"p"),net_water_kgms=norm(cumulative,"w"),
                       net_mechanical_uJ=1e6*sum(cumulative[k] for k in ENERGY))
            metrics.append(row)
        totals.append(dict(method=name,net_mechanical_uJ=row["net_mechanical_uJ"],
                           absolute_mechanical_uJ=1e6*abs_energy,
                           net_elastic_uJ=1e6*(cumulative["axial_J"]+cumulative["bending_J"]),
                           net_water_kinetic_uJ=1e6*cumulative["water_J"],
                           net_material_kgms=norm(cumulative,"p"),absolute_material_kgms=abs_material,
                           net_water_kgms=norm(cumulative,"w"),absolute_water_kgms=abs_water,
                           final_length_m=hist[80,"step"][0],final_N=hist[80,"step"][1],
                           final_z_m=hist[80,"step"][3]))
    save(root/"events_summary.csv",metrics)
    save(root/"event_totals.csv",totals)
    # Compare accepted frames at the same physical time, not a sum of external work.
    diff=[]
    for other in ("normal","single"):
        for key in ref:
            a,b=frames[other][key],frames["joint"][key]
            d={k:b[k]-a[k] for k in MOMENTUM+ENERGY}
            x,y=runs[other][0][key],runs["joint"][0][key]
            diff.append(dict(reference=other,time_s=key[0],phase=key[1],inlet_N=y[1]-x[1],
                             band_N=y[2]-x[2],tip_z_m=y[3]-x[3],material_kgms=norm(d,"p"),
                             water_kgms=norm(d,"w"),mechanical_J=sum(d[k] for k in ENERGY)))
    save(root/"trajectory_differences.csv",diff)
    return runs,metrics


def plot_windows(root,runs):
    import matplotlib.pyplot as plt
    # Show each run on its own axes, including the ramps where all three overlap.
    windows = [
        ("第三次释放  |  7.375 s",7.37,7.4,None,[-5,0,5,10,15,20,25]),
        ("放缆减速至停止",7.65,8.65,(7.75,8.),[7.75,8,8.25,8.5]),
        ("启动收缆",49.85,50.60,(50.,50.25),[49.9,50,50.25,50.5]),
        ("收缆减速至停止",56.65,57.65,(56.75,57.),[56.75,57,57.25,57.5]),
    ]
    fig,axes=plt.subplots(len(runs),len(windows),sharex="col",sharey="col",figsize=(14.8,7.7))
    fig.subplots_adjust(left=.117,right=.98,bottom=.165,top=.83,hspace=.28,wspace=.28)
    fig.suptitle("缆口张力  |  释放节点与改变收放速度时的波动",fontsize=17,weight="bold",y=.973)
    fig.text(.54,.89,"每行一种算法，每列使用相同的张力刻度（N）。竖虚线为释放时刻，浅色区间为收放速度变化时段。",
             ha="center",color="#435566")
    for i,(name,(label,color,_)) in enumerate(STYLES.items()):
        hist=runs[name][0]
        axes[i,0].text(-.19,.5,label,ha="right",va="center",transform=axes[i,0].transAxes,
                       color=color,weight="bold",fontsize=11)
        for j,(title,left,right,ramp,ticks) in enumerate(windows):
            ax=axes[i,j]
            data=[(t,r[1]) for (t,_),r in hist.items() if left<=t<=right]
            if ramp:
                ax.axvspan(*ramp,color="#e5ebef")
                ax.set_xlim(left,right)
            else:
                ax.axvline(0,color="#596673",lw=1,ls="--")
                data=[((t-7.375)*1000,y) for t,y in data]
                ax.set_xlim(-5,25)
            ax.plot(*zip(*data),color=color,lw=1.8)
            ax.set_xticks(ticks,[f"{t:g}" for t in ticks])
            ax.grid(axis="y",alpha=.20)
            ax.margins(y=.10)
            if i==0:
                ax.set_title(title,pad=11,weight="bold",fontsize=12)
            if i==len(runs)-1:
                ax.set_xlabel("相对释放时刻（ms）" if not ramp else "时间（s）")
    fig.text(.54,.037,"第一列按 0.3125 ms 记录，其余三列按原始存档连线，常规输出间隔为 25 ms。第一次回收节点在 50.625 s，晚于第三列窗口。",
             ha="center",fontsize=10,color="#435566")
    fig.savefig(root/"tension_windows.png",dpi=130)
    plt.close(fig)


def plot(root,runs,metrics):
    import matplotlib.pyplot as plt
    plt.rcParams.update({"font.family":"Microsoft YaHei","font.size":10.5,"axes.unicode_minus":False,
                         "axes.spines.right":False,"axes.spines.top":False})
    plot_windows(root,runs)
    fig=plt.figure(figsize=(14.6,14.3))
    grid=fig.add_gridspec(4,6,top=.892,bottom=.07,left=.073,right=.97,hspace=.62,wspace=1.08,
                          height_ratios=[2.46,1,1,.95])
    full=grid[0,:].subgridspec(len(runs),1,hspace=.17).subplots(sharex=True,sharey=True)
    zoom=[fig.add_subplot(grid[1+i//3,2*(i%3):2*(i%3)+2]) for i in range(6)]
    energy,water=fig.add_subplot(grid[3,:3]),fig.add_subplot(grid[3,3:])
    fig.suptitle("静水三放三收  |  三点联合平衡能否连续使用？",fontsize=17,weight="bold",y=.983)
    labels=["放 1","放 2","放 3","收 1","收 2","收 3"]
    for panel,(name,(label,color,style)) in zip(full,STYLES.items()):
        hist,events=runs[name]
        panel.plot([t for t,_ in hist],[r[1] for r in hist.values()],color=color,lw=1.5)
        panel.text(.98,.72,label,transform=panel.transAxes,color=color,weight="bold",ha="right")
        panel.axvspan(1,8,color="#037469",alpha=.08)
        panel.axvspan(50,57,color="#923987",alpha=.07)
        panel.set(ylabel="张力（N）",xlim=(0,80),ylim=(-1,28),yticks=[0,10,20])
        for i,ax in enumerate(zoom):
            t0=round(float(events[i]["time"]),9)
            xy=[((t-t0)*1000,v[1]) for (t,_),v in hist.items() if -.005001<=t-t0<=.025001]
            ax.plot(*zip(*xy),style,color=color,lw=2. if name=="joint" else 1.6,label=label)
            if name=="joint":
                ax.axvline(0,color="#6b7981",lw=1.,ls=":")
                ax.set(title=f"{labels[i]}   {t0:.3f} s",xlabel="相对事件时间（ms）",ylabel="张力（N）",xlim=(-5,25))
        rows=[r for r in metrics if r["method"]==name]
        for ax,key,scale in [(energy,"net_mechanical_uJ",1.),(water,"net_water_kgms",1e6)]:
            ax.plot(range(7),[0.]+[scale*r[key] for r in rows],style,marker="o",ms=4,color=color,lw=1.9)
    full[0].set_title("全程缆口张力  |  1–8 s 放缆，8–50 s 停缆，50–57 s 收缆",pad=10)
    full[-1].set_xlabel("时间（s）")
    energy.set(title="六次拆合瞬间：机械能跳量的有符号累加",ylabel="累计变化（μJ）")
    water.set(title="附加水动量：先按方向累加，再取大小",ylabel="累计变化（$10^{-6}$ kg·m/s）")
    for ax in (energy,water):
        ax.set_xticks(range(7),["初始"]+labels)
    for ax in fig.axes:
        ax.grid(axis="y",alpha=.20)
        ax.set_axisbelow(True)
    fig.legend(*zoom[0].get_legend_handles_labels(),loc="upper center",bbox_to_anchor=(.5,.954),ncol=3,frameon=False)
    fig.text(.515,.021,"平衡只用于三次释放。回收算法相同，三条收缆曲线几乎重合。底排只累计换网格瞬间的变化，不是全程能量与动量误差。",
             ha="center",color="#435566")
    fig.savefig(root/"cycle.png",dpi=130)
    plt.close(fig)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root",type=Path)
    parser.add_argument("--prior",type=Path,help="Original --three-projection output")
    args=parser.parse_args()
    plot(args.root,*check(args.root,args.prior))
