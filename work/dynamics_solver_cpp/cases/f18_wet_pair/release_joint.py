"""Recheck the shared third release and compare Q1 against Q1-Q3 axial balance."""
import argparse
import math
from pathlib import Path

from auto_fade import save
from release_balance import DT_MS, read, series, tension_metrics


STYLES = {
    "balanced": ("单点平衡  Q1", "#00806b", "--"),
    "joint": ("三点联合平衡  Q1–Q3", "#8f3387", "-"),
}


def compare(root, archive):
    if (root/"start.csv").read_bytes() != (archive/"start.csv").read_bytes():
        raise ValueError("Changed pre-release controls or clock")
    data = read(root/"joint.csv")
    old = read(archive/"fade.csv")
    pre, = [r for r in data if r["phase"]=="before"]
    if pre!=old[0] or abs(float(pre["time_s"])-7.375)>1e-10:
        raise ValueError("Different parent state")
    curves,initial = {},{}
    for arm in ["normal", *STYLES]:
        rows = [r for r in data if r["branch"]==arm]
        if len(rows)!=321 or any(abs(float(r["ms"])-i*DT_MS)>1e-7 or r["spans"]!="9"
                or abs(float(r["length_m"])-4.25-i*DT_MS*.0002)>1e-10
                for i,r in enumerate(rows)):
            raise ValueError("Changed event or material stroke: "+arm)
        initial[arm] = rows[0]
        curves[arm] = series(rows,"inlet_N")
        if not all(map(math.isfinite,curves[arm])):
            raise ValueError("Non-finite tension")
        if arm!="joint":
            ref = series([r for r in old if r["branch"]==arm],"inlet_N")
            if len(ref)!=len(rows) or max(abs(a-b) for a,b in zip(ref,curves[arm]))>1e-9:
                raise ValueError("Archived tension mismatch: "+arm)
    mode, = read(archive/"modes.csv")
    before = float(pre["inlet_N"])
    stats,centers,period = tension_metrics(root,before,curves,float(mode["period_ms"]))
    for row in stats:
        print(row["branch"],"range 25 ms, mean and RMS to center in cycle 1 (N):",
              row["range_25_N"],row["mean_1_N"],row["rms_to_center_1_N"])

    residuals = read(root/"residuals.csv")
    estimates = {r["branch"]:r for r in read(root/"initialization.csv")}
    budget = read(root/"budget.csv")
    frozen = []
    for arm,label,n in [("balanced","single-parent",1),("joint","joint-parent",3)]:
        f = [r for r in residuals if r["branch"]==arm]
        if len(f)<5 or max(abs(v) for v in series(f[:n],"axial_N"))>1e-9:
            raise ValueError("Initialization did not balance the requested coordinates")
        m = estimates[arm]
        check, = [r for r in budget if r["comparison"]==label]
        for k in ("max_dx_m","delta_arc_m","delta_momentum_kgms","delta_axial_J","delta_bending_J"):
            if not math.isclose(float(m[k]),float(check[k]),abs_tol=1e-13):
                raise ValueError("Inconsistent frozen budget: "+k)
        if float(m["delta_momentum_kgms"])>1e-10:
            raise ValueError("Material momentum jump")
        axial,bending = (1e6*float(m[k]) for k in ("delta_axial_J","delta_bending_J"))
        near = 1e6*(float(initial[arm]["local_axial_J"])-float(pre["local_axial_J"]))
        frozen.append(dict(branch=arm,max_dx_um=1e6*float(m["max_dx_m"]),
                           arc_change_nm=1e9*float(m["delta_arc_m"]),
                           momentum_jump_kgms=float(m["delta_momentum_kgms"]),
                           water_momentum_jump_kgms=float(check["delta_water_momentum_kgms"]),
                           near_axial_uJ=near,rest_axial_uJ=axial-near,axial_uJ=axial,
                           bending_uJ=bending,stored_uJ=axial+bending,
                           stored_pct=100*(axial+bending)/(1e6*(float(pre["total_axial_J"])+float(pre["total_bending_J"])))))
    save(root/"frozen_summary.csv",frozen)
    diff = [r for r in budget if r["comparison"]=="joint-single"]
    if len(diff)!=321 or any(abs(float(r["ms"])-i*DT_MS)>1e-7 for i,r in enumerate(diff)):
        raise ValueError("Incomplete solution difference history")
    for k in ("max_dx_m","delta_momentum_kgms","delta_water_momentum_kgms","delta_axial_J"):
        print("Joint minus single",k,"max abs, final:",max(map(abs,series(diff,k))),diff[-1][k])
    return before,curves,centers,period


def plot(root,before,curves,centers,period):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    plt.rcParams.update({"font.family":"Microsoft YaHei","font.size":11,"axes.unicode_minus":False,
                         "axes.spines.right":False,"axes.spines.top":False})
    fig = plt.figure(figsize=(13.6,8.5))
    grid = fig.add_gridspec(2,2,top=.839,bottom=.119,left=.078,right=.969,
                            height_ratios=[1.38,1],hspace=.51,wspace=.24)
    top,late,shape = fig.add_subplot(grid[0,:]),fig.add_subplot(grid[1,0]),fig.add_subplot(grid[1,1])
    fig.suptitle("第三次释放  |  一个控制点与三个控制点的轴向平衡对照",
                 fontsize=17,weight="bold",y=.98)
    past = [r for r in read(root/"warmup"/"history.csv") if r["model"]=="rod"
            and 7.37-1e-10 <= float(r["time"]) < 7.375-1e-10]
    top.plot([1000*(float(r["time"])-7.375) for r in past]+[0.],series(past,"inlet_N")+[before],
             color="#323e4f",lw=2.4)
    top.text(-.35,before+.064,f"拆前  {before:.3f}",ha="right")
    top.axvline(0,ls=":",color="#94a0ac")
    profile = read(root/"shape_change.csv")
    for arm,(label,color,style) in STYLES.items():
        y = curves[arm]
        x = [j*DT_MS for j in range(len(y))]
        top.plot([0.,0.],[before,y[0]],style,color=color,lw=2.)
        top.scatter([0.],[y[0]],s=28,color=color,zorder=5)
        top.text(-.33,y[0],f"拆后  {y[0]:.3f}",color=color,ha="right",va="center")
        for ax in (top,late):
            ax.plot(x,y,style,color=color,lw=2.3,label=label)
        rows = [r for r in profile if r["branch"]==arm]
        shape.plot(series(rows,"distance_m"),[1e6*d for d in series(rows,"displacement_m")],
                   style,color=color,lw=2.3)
    top.stairs(centers,[i*period for i in range(len(centers)+1)],baseline=None,
               color="#313e4a",ls=":",lw=1.8,label="正常释放的周期均值")
    top.set(xlim=(-5,25),ylim=(10.36,11.69),title="缆口张力  |  释放前 5 ms 至释放后 25 ms，零点为 7.375 s")
    late.set(xlim=(25,100),ylim=(10.30,11.02),title="随后 75 ms 的缆口张力")
    for ax in (top,late):
        ax.set(xlabel="相对释放时间（ms）",ylabel="张力（N）")
    shape.set(title="拆边瞬间：同一材料点相对拆前的位移",xlim=(0,2.),ylim=(-.4,28),
              xlabel="拆前距缆口的材料距离（m）",ylabel="位移大小（μm）")
    shape.axvline(.75,ls=":",color="#6e7681")
    shape.text(.78,23,"原首跨末端")
    for ax in fig.axes:
        ax.grid(axis="y",alpha=.19)
    fig.legend(*top.get_legend_handles_labels(),loc="upper center",bbox_to_anchor=(.5,.945),
               ncol=3,frameon=False)
    fig.text(.52,.026,f"两组只在拆边瞬间调整，不增加阻尼或后续修正力。黑色点线为未平衡组每 {period:.4f} ms 的平均张力，仅作波动中心参考。",
             ha="center",color="#424e5f",fontsize=10.5)
    fig.savefig(root/"tension.png",dpi=145)
    plt.close(fig)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root",type=Path)
    parser.add_argument("archive",type=Path,help="Previous --third-release-balance output")
    args=parser.parse_args()
    plot(args.root,*compare(args.root,args.archive))
