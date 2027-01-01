"""Compare a shared split, a fading reaction and one axial balance initialization."""
import argparse
import csv
import math
from pathlib import Path

from auto_fade import verify_work
from release_fade import DT_MS, read, rebounds, series


STYLES = {
    "normal": ("A  正常释放", "#3463a2", "-"),
    "auto": ("B  渐进释放", "#c55715", "--"),
    "balanced": ("C  动力平衡初始化", "#00806b", "-"),
}


def mean(y):
    return (.5*(y[0]+y[-1])+sum(y[1:-1]))/(len(y)-1)


def analyze(root, archive):
    if (root/"start.csv").read_bytes() != (archive/"start.csv").read_bytes():
        raise ValueError("Different pre-release state")
    records = read(root/"fade.csv")
    before, = [r for r in records if r["phase"] == "before"]
    pre = float(before["inlet_N"])
    if abs(float(before["time_s"])-7.375) > 1e-10 or before["spans"] != "8":
        raise ValueError("Expected the third release")
    mode, = read(root/"modes.csv")
    stop = float(mode["fade_ms"])
    verify_work(root,"auto",stop)
    if {r["branch"] for r in read(root/"work.csv")} != {"auto"}:
        raise ValueError("Only the fade branch may apply a correction")
    check = series([r for r in read(archive/"fade.csv") if r["branch"]=="B"],"inlet_N")
    ys = {}
    for name in STYLES:
        group = [r for r in records if r["branch"] == name]
        if len(group)!=321 or any(abs(float(r["ms"])-i*DT_MS)>1e-7 or r["spans"]!="9"
                or abs(float(r["length_m"])-(4.25+i*DT_MS*.0002))>1e-10 for i,r in enumerate(group)):
            raise ValueError("Different time or material stroke: "+name)
        ys[name] = series(group,"inlet_N")
        if not all(map(math.isfinite,ys[name])):
            raise ValueError("Non-finite tension")
    normal = ys["normal"]
    if len(check)!=len(normal) or max(abs(a-b) for a,b in zip(check,normal))>1e-9 or normal[0]!=ys["auto"][0]:
        raise ValueError("Normal release differs from the archived trajectory")

    # One period is the observed separation between the first two troughs of A.
    # This reference is only used for postprocessing, never by the C++ replay.
    summary,centers,period=tension_metrics(root,pre,ys,float(mode["period_ms"]))
    return pre,ys,summary,centers,period,stop


def tension_metrics(root,pre,ys,period_ms):
    normal = ys["normal"]
    turns = rebounds(normal)
    n = turns[1][0]-turns[0][0]
    if abs(n*DT_MS-period_ms) > DT_MS:
        raise ValueError("Local period disagrees with the normal release")
    centers = [mean(normal[i:i+n+1]) for i in range(0,len(normal)-n,n)]
    summary = []
    for name,y in ys.items():
        i,j = max(rebounds(y),key=lambda pair:y[pair[1]]-y[pair[0]],default=(0,0))
        row = dict(branch=name,pre_N=pre,post_N=y[0],jump_N=y[0]-pre,
                   min_25_N=min(y[:81]),max_25_N=max(y[:81]),range_25_N=max(y[:81])-min(y[:81]),
                   rebound_N=y[j]-y[i],valley_ms=i*DT_MS,peak_ms=j*DT_MS)
        for index,center in enumerate(centers[:3]):
            part = y[index*n:(index+1)*n+1]
            row[f"mean_{index+1}_N"] = mean(part)
            row[f"bias_{index+1}_N"] = mean(part)-center
            row[f"rms_to_center_{index+1}_N"] = math.sqrt(mean([(v-center)**2 for v in part]))
        row["late_mean_N"] = mean(y[160:])
        row["late_range_N"] = max(y[160:])-min(y[160:])
        row["end_N"] = y[-1]
        summary.append(row)
    with (root/"summary.csv").open("w",encoding="utf-8",newline="") as f:
        writer = csv.DictWriter(f,fieldnames=summary[0].keys())
        writer.writeheader()
        writer.writerows(summary)
    return summary,centers,n*DT_MS


def plot(root,pre,ys,summary,centers,period,stop):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    plt.rcParams.update({"font.family":"Microsoft YaHei","font.size":11,"axes.unicode_minus":False,
                         "axes.spines.right":False,"axes.spines.top":False})
    fig = plt.figure(figsize=(13.6,8.7))
    grid = fig.add_gridspec(2,2,top=.847,bottom=.115,left=.075,right=.966,
                            height_ratios=[1.42,1],width_ratios=[1.12,1],hspace=.48,wspace=.22)
    top,late,table = fig.add_subplot(grid[0,:]),fig.add_subplot(grid[1,0]),fig.add_subplot(grid[1,1])
    fig.suptitle("第三次释放  |  先平衡新增轴向自由度，张力能否接近原波动中心？",
                 fontsize=17,weight="bold",y=.98)
    past = [r for r in read(root/"warmup"/"history.csv") if r["model"]=="rod"
            and 7.37-1e-10 <= float(r["time"]) < 7.375-1e-10]
    top.plot([1000*(float(r["time"])-7.375) for r in past]+[0.],series(past,"inlet_N")+[pre],
             color="#343f49",lw=2.4)
    top.axvline(0,ls=":",color="#77818b")
    top.axvline(stop,ls=":",color=STYLES["auto"][1],lw=1.1)
    top.text(stop+.2,13.46,f"B 撤力结束  {stop:.2f} ms",color=STYLES["auto"][1])
    for name,(label,color,style) in STYLES.items():
        y = ys[name]
        x = [j*DT_MS for j in range(len(y))]
        top.plot([0.,0.],[pre,y[0]],style,color=color,lw=2.)
        top.scatter([0.],[y[0]],s=28,color=color,zorder=5)
        for ax in (top,late):
            ax.plot(x,y,style,color=color,lw=2.45 if name=="balanced" else 1.95,label=label)
    top.stairs(centers,[j*period for j in range(len(centers)+1)],baseline=None,
               color="#26323b",linestyle=":",lw=1.9,label="A 每周期平均张力")
    for value,txt in [(ys["auto"][0],"A、B"),(pre,"拆前"),(ys["balanced"][0],"C")]:
        top.text(-.34,value+.065,f"{txt}  {value:.3f}",ha="right",va="bottom")
    top.set(xlim=(-5,25),ylim=(8.95,13.98),title="释放前 5 ms 至释放后 25 ms  |  零点为 7.375 s")
    late.set(xlim=(25,100),ylim=(10.3,11.06),title="25–100 ms 放大  |  三组均无修正力")
    for ax in (top,late):
        ax.grid(axis="y",alpha=.18)
        ax.set(xlabel="相对释放时间（ms）",ylabel="缆口张力（N）")
    table.axis("off")
    table.set_title("按相同时间段比较（N）")
    rows = [("首周期均值","mean_1_N"),("第二周期均值","mean_2_N"),("第三周期均值","mean_3_N"),
            ("首周期距中心的均方根","rms_to_center_1_N"),("前 25 ms 峰谷差","range_25_N"),
            ("100 ms 内最大回弹","rebound_N")]
    for i,(tag,color) in enumerate(zip("ABC",[s[1] for s in STYLES.values()])):
        table.text(.52+.187*i,.91,tag,color=color,weight="bold",ha="center")
    for j,(label,k) in enumerate(rows):
        y = .79-j*.143
        table.text(.015,y,label,va="center",fontsize=10.5)
        table.axhline(y+.071,color="#dce2e8",lw=.9)
        for i,r in enumerate(summary):
            table.text(.52+.187*i,y,f"{r[k]:.3f}",ha="center",va="center")
    table.set(xlim=(0,1),ylim=(0,1))
    fig.legend(*top.get_legend_handles_labels(),loc="upper center",bbox_to_anchor=(.5,.947),
               ncol=4,frameon=False)
    fig.text(.52,.025,f"沿用 A 前两个谷底的间隔 {period:.4f} ms 分段。黑色点线只表示 A 的周期平均值，不代表实缆真值。三组共用拆边前状态，C 只在拆边瞬间调整。",
             ha="center",color="#424e5f",fontsize=10.5)
    fig.savefig(root/"tension.png",dpi=145)
    plt.close(fig)


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("root",type=Path)
    p.add_argument("archive",type=Path,help="Prior --third-release-fade directory")
    args=p.parse_args()
    plot(args.root,*analyze(args.root,args.archive))
