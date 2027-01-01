"""Compare the four inlet ramps on uniform meshes with a shared time step."""
import argparse
import base64
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np

from auto_fade import save
from ramp_report import PHASES, WINDOW, load_trial, measure, swing
from ramp_scan import MESHES, RAMPS, TRAVEL, case, folder
from run import check, rows


DIVISOR = 2
COLORS = ("#315b95", "#ba5514", "#007767")


def mesh_dir(root, mesh):
    return root / f"ds{round(1000*mesh)}_dt{DIVISOR}"


def hold_data(path):
    # Event substeps shift the saved records slightly. No remeshing occurs
    # within this interpolation interval, which lies entirely in the hold.
    sample = [(float(r["time"]), float(r["band_N"]), float(r["tip_z"]))
              for r in rows(path/"history.csv") if r["model"] == "rod"
              and r["phase"] == "step" and 9.75 <= float(r["time"]) <= 18.05]
    times, band, tip = np.array(sample).T
    check(times[0] <= 12 <= times[-1] and np.max(np.diff(times)) < .026, "missing hold data")
    return times, band, tip


def continuous_swing(trial, start):
    # A finer mesh divides a wave into more pieces in the split-window metric.
    # Check the full signal, with and without the instantaneous jumps.
    t, y, events = trial
    sel = (t >= start-1e-9) & (t <= start+WINDOW+1e-9)
    x, z = t[sel], y[sel]
    corrected = z.copy()
    for event in events:
        when = event["time_s"]
        if start+1e-9 < when <= start+WINDOW:
            corrected[x >= when] -= event["jump_N"]
    return dict(continuous_swing_N=swing(x, z)[0], without_steps_N=swing(x, corrected)[0])


def knot_stats(mesh, trial):
    t, y, events = trial
    result = []
    for e in events:
        i = t.searchsorted(e["time_s"])
        j = t.searchsorted(e["time_s"]+.025+1e-9)
        after, _ = swing(t[i:j], y[i:j])
        k = t.searchsorted(e["time_s"]-.025-1e-9)
        before, _ = swing(np.r_[t[k:i], e["time_s"]], np.r_[y[k:i], e["pre_N"]])
        result.append(dict(mesh_m=mesh, **e, before_swing25_N=before, after_swing25_N=after))
    return result


def compare(root):
    grid, phases, events, summaries = {}, [], [], []
    dt = case(1., divisor=DIVISOR)["time"]["dt"]
    for ramp in RAMPS:
        # Compare signals on identical clock samples, not by event index.
        for mesh in reversed(MESHES):
            directory = mesh_dir(root, mesh)
            trial = load_trial(directory, ramp, mesh, DIVISOR)
            grid[mesh, ramp] = trial
            t, y, knots = trial
            ref_t, ref_y, _ = grid[MESHES[-1], ramp]
            metrics = []
            for label, start in PHASES:
                m = measure(ramp, trial, label, start)
                clock = np.linspace(start, start+WINDOW, round(WINDOW/dt)+1)
                err = np.interp(clock, t, y)-np.interp(clock, ref_t, ref_y)
                metrics.append(dict(mesh_m=mesh, **m, **continuous_swing(trial, start),
                                    rms_to_finest_N=np.sqrt(np.mean(err**2))))
            phases.extend(metrics)
            audit = knot_stats(mesh, trial)
            events.extend(audit)
            n = len(knots)//2
            a, b = audit[:n], audit[n:]
            times, band, tip = hold_data(folder(directory, ramp))
            zero = (t[1:] >= 9.8) & (t[1:] <= 18.) & (y[1:] == 0)
            summaries.append(dict(mesh_m=mesh, ramp_s=ramp, pairs=n, hold_first_span_m=mesh+TRAVEL-n*mesh,
                                  inlet12_N=np.interp(12., t, y), band12_N=np.interp(12., times, band),
                                  tip12_m=np.interp(12., times, tip), zero_9p8_to_18_s=np.diff(t)[zero].sum(),
                                  release_abs_max_N=max(abs(e["jump_N"]) for e in a),
                                  retrieval_abs_max_N=max(abs(e["jump_N"]) for e in b),
                                  release_swing25_max_N=max(e["after_swing25_N"] for e in a),
                                  retrieval_swing25_max_N=max(e["after_swing25_N"] for e in b),
                                  final_inlet_N=y[-1]))
    for name, table in (("phases", phases), ("summary", summaries), ("events", events)):
        save(root/(name+".csv"), table)
    return grid, phases, summaries


def plot(root, grid, phases):
    plt.rcParams.update({"font.family": "Microsoft YaHei", "axes.unicode_minus": False,
                         "axes.spines.top": False, "axes.spines.right": False, "font.size": 11})
    fig, axes = plt.subplots(2, 2, figsize=(14.2, 8))
    fig.subplots_adjust(left=.065, right=.98, top=.825, bottom=.113, wspace=.15, hspace=.38)
    fig.suptitle("不同网格下，放慢加减速能否减小张力回摆？", y=.977, weight="bold", fontsize=18)
    for ax, (title, start) in zip(axes.flat, PHASES):
        for i, (m, color) in enumerate(zip(MESHES, COLORS)):
            values = [p["continuous_swing_N"] for p in phases if p["mesh_m"] == m and p["start_s"] == start]
            bars = ax.bar(np.arange(4)+(i-1)*.275, values, .252, color=color, label=f"网格 {m:g} m")
            ax.bar_label(bars, fmt="%.2f", fontsize=9, padding=3, color=color)
        ax.set_title(f"{title}   |   {start:g}–{start+WINDOW:g} s", fontsize=13, weight="bold")
        ax.set_xticks(range(4), [f"{r:g} s" for r in RAMPS])
        ax.set_ylabel("最大回摆（N）")
        ax.grid(axis="y", alpha=.19)
        ax.margins(y=.18)
        ax.set_axisbelow(True)
    fig.legend(*axes[0, 0].get_legend_handles_labels(), loc="upper center", ncol=3,
               frameon=False, bbox_to_anchor=(.5, .936))
    fig.text(.5, .033, "横轴为一段加速或减速的用时。各组主时间步均为 0.15625 ms，按连续张力曲线统计，不在增删节点处截断。",
             ha="center", color="#425364")
    fig.savefig(root/"mesh_swings.png", dpi=135)
    plt.close(fig)

    fig, axes = plt.subplots(3, 3, figsize=(14.8, 8.4), sharex="col", sharey="col")
    fig.subplots_adjust(left=.108, right=.98, top=.83, bottom=.125, hspace=.28, wspace=.19)
    fig.suptitle("加减速各 1 s  |  同一时刻的缆口张力", y=.977, weight="bold", fontsize=18)
    fig.text(.54, .90, "实线为缆口点张力，黑色虚线为距口前 0.25 m 的平均张力。右侧两列的浅色区表示变速，竖虚线为回收节点。", ha="center")
    for i, (m, color) in enumerate(zip(MESHES, COLORS)):
        t, y, knots = grid[m, 1.]
        times, band, _ = hold_data(folder(mesh_dir(root, m), 1.))
        axes[i, 0].text(-.13, .5, f"{m:g} m", color=color, weight="bold", va="center",
                        ha="right", transform=axes[i, 0].transAxes)
        for j, (left, right, title) in enumerate(((9.8,18.,"停缆与卸载末段"), (50.,52.5,"启动收缆"),
                                                   (56.75,59.25,"减速停收"))):
            ax = axes[i, j]
            use = (t >= left-1e-9) & (t <= right+1e-9)
            ax.plot(t[use], y[use], color=color, lw=1.8)
            if j == 0:
                ax.plot(times, band, "--", color="#282f3a", lw=1.35)
                ax.scatter(12., np.interp(12., t, y), color=color, s=28, zorder=5)
            else:
                ax.axvspan(left, left+1., color="#e8eff3")
                for e in knots:
                    if left <= e["time_s"] <= right:
                        ax.axvline(e["time_s"], ls="--", lw=1., color="#606977")
            ax.set_xlim(left, right)
            ax.margins(y=.12)
            ax.grid(axis="y", alpha=.2)
            if i == 0:
                ax.set_title(title, weight="bold", pad=9)
    fig.text(.54, .035, "横轴为计算时间（s），纵轴为张力（N）。每列共用相同刻度，左列圆点标出 12 s 的缆口读数。",
             ha="center", color="#425364")
    fig.savefig(root/"mesh_history.png", dpi=135)
    plt.close(fig)


def report(root, phases, summaries):
    def picture(name, label):
        encoded = base64.b64encode((root/name).read_bytes()).decode("ascii")
        return f'<div><img alt="{label}" src="data:image/png;base64,{encoded}"></div>'

    def table(headings, lines):
        header = "".join(f"<th>{label}</th>" for label in headings)
        body = "".join("<tr>"+"".join(f"<td>{v}</td>" for v in line)+"</tr>" for line in lines)
        return f"<div><table><thead><tr>{header}</tr></thead><tbody>{body}</tbody></table></div>"

    hold, jumps, peaks = [], [], []
    for ramp in RAMPS:
        for mesh in MESHES:
            row = next(s for s in summaries if (s["mesh_m"], s["ramp_s"]) == (mesh, ramp))
            p = [item for item in phases if (item["mesh_m"], item["ramp_s"]) == (mesh, ramp)]
            if ramp == 1.:
                hold.append([f"{mesh:g}", f"{row['hold_first_span_m']:.2f}", f"{row['inlet12_N']:.3f}",
                             f"{row['band12_N']:.3f}", f"{-row['tip12_m']:.5f}", f"{row['zero_9p8_to_18_s']:.3f}"])
            peaks.append([f"{ramp:g}", f"{mesh:g}", f"{p[2]['peak_N']:.4f}", f"{p[2]['minimum_N']:.4f}",
                          f"{p[3]['minimum_N']:.4f}", f"{p[3]['post_ramp_range500_N']:.4f}"])
            jumps.append([f"{ramp:g}", f"{mesh:g}", row["pairs"], f"{row['release_abs_max_N']:.5f}",
                          f"{row['retrieval_abs_max_N']:.5f}", f"{row['release_swing25_max_N']:.5f}",
                          f"{row['retrieval_swing25_max_N']:.5f}"])
    diff = max(abs(p["continuous_swing_N"]-p["without_steps_N"]) for p in phases)
    html = f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>F18 | 网格尺度与收放缆加减速</title><style>
body{{max-width:1260px;margin:auto;padding:24px;font:16px/1.75 "Microsoft YaHei",sans-serif;color:#1c3145}}
h1{{font-size:26px;margin:0}}h2{{font-size:21px;margin-top:30px;border-top:1px solid #c9d4dd;padding-top:18px}}
p{{max-width:72em}}b{{color:#006755}}div{{overflow:auto}}img{{display:block;width:100%;min-width:850px}}
table{{border-collapse:collapse;width:100%;white-space:nowrap;text-align:right;font-variant-numeric:tabular-nums}}
th,td{{padding:7px 12px;border-bottom:1px solid #e1e7ea}}th{{background:#eaf0f4}}
tbody tr:nth-child(3n+1){{border-top:2px solid #cad6df}}small{{display:block;color:#455a70;margin-top:12px}}
</style><main><h1>F18 静水收放缆：网格尺度与变速时间</h1>
<p><b>启停波动主要随加减速时间变化。网格加密明显减小了拆合阶跃，但停缆后的缆口点张力仍对网格敏感。</b></p>
<p>12 组独立计算，均完成 80 s。静水、二次曲线杆、线性投影应变，释放时使用三点联合平衡，回收方法不变。
主时间步统一为 0.15625 ms，收放速度峰值 0.2 m/s，每程 1.35 m，水中参考长度 3 → 4.35 → 3 m。末端牵引始终施加在自由端，5–10 s 从 25 N 降至零。</p>
<h2>1. 启停时，减慢变速能否减小振荡？</h2>
{picture("mesh_swings.png","四个变速窗口的最大回摆")}
<p>每段从变速开始取 2.5 s。回摆只数张力折返的部分，例如 4 → 10 → 7 N，回摆为 3 N。
对各转折点取相邻两段变化量中的较小值，再取最大值。不同网格的事件次数不同，拆合时强行截断可能低估一整次振荡。
改用连续记录后，另从信号中扣除每次瞬时阶跃复核，48 个窗口最大回摆的最大差为 {diff:.3g} N。未对曲线滤波。</p>
<h2>2. 为什么停缆时，粗网格读出零张力？</h2>
{picture("mesh_history.png","加减速均为一秒时的停缆和收缆过程")}
{table(["网格 (m)", "停缆首跨 (m)", "12 s 缆口 (N)", "前 0.25 m 均值 (N)", "末端深度 (m)", "9.8–18 s 零张力累计 (s)"], hold)}
<p>上表取加减速各 1 s。缆口读数只取轴力的正值，不能把单点为零当成整段无拉力。改变网格还会改变首跨和相邻跨对弯曲形状的表示。
即使前两档停缆时的首跨同为 0.35 m，点张力也不一致。两档细网格的区间均值只差约 1.4%，但点张力仍差约 0.43 N。区间均值和点张力均不是支座反力。</p>
<small>12 s 读数在无拓扑事件的停缆段插值对时。缆口点张力每步保存，区间均值和末端深度采用常规存档，间隔约 25 ms。</small>
<h2>3. 收缆启动与停止的实际张力</h2>
{table(["变速 (s)", "网格 (m)", "启动最高 (N)", "启动最低 (N)", "减速最低 (N)", "停止后 0.5 s 峰谷差 (N)"], peaks)}
<small>启动和减速窗口分别为 50–52.5 s 和 56.75–59.25 s。最后一列以各自停止时刻为起点。</small>
<h2>4. 节点释放和回收：阶跃与后续回摆</h2>
{table(["变速 (s)", "网格 (m)", "每程次数", "释放阶跃 (N)", "回收阶跃 (N)", "释放后回摆 (N)", "回收后回摆 (N)"], jumps)}
<p>阶跃取同一时刻前后张力差的绝对值，回摆只取随后 25 ms 的张力。表中均为该程所有事件的最大值，不是同一材料位置之间的逐点比较。
后续窗口可能包含收放变速或外载变化，不能全算在增删节点上。网格变细时，每次阶跃一般更小，但后续回摆不一定同步减小。</p>
<h2>验证边界</h2>
<p>首跨初始长度等于网格尺寸，最小长度为其一半。放缆从 1 s 开始，收缆从 50 s 开始；减速分别从 7.75 s、56.75 s 开始，匀速用时随变速时间调整。
0.125 m 网格使用原 0.3125 ms 步长在第二步未收敛，因此横向比较全部以减半后的步长重算。未用旧时间步的结果拼接，也未将最细网格视作真值。</p>
</main></html>"""
    (root/"report.html").write_text(html, encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    args = parser.parse_args()
    grid, phases, summaries = compare(args.root)
    plot(args.root, grid, phases)
    report(args.root, phases, summaries)
