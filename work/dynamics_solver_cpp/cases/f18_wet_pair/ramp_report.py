"""Audit the wet three-point ramp sweep and render the saved, unfiltered inlet records."""
import argparse
import base64
import json
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np

from auto_fade import save
from ramp_scan import RAMPS, TRAVEL, case, folder
from run import check, rows


PHASES = (("放缆启动", 1.), ("放缆减速", 7.75), ("收缆启动", 50.), ("收缆减速", 56.75))
COLORS = ("#355f9d", "#b45513", "#007b68", "#873a86")
WINDOW = 2.5
EPS = 1e-9


def load_trial(root, ramp, mesh=.5, divisor=1):
    path = folder(root, ramp)
    cfg = case(ramp, mesh, divisor)
    check(json.loads((path/"input.json").read_text()) == cfg, "unexpected input")
    t, v, length, tension = np.loadtxt(path/"inlet_steps.csv", delimiter=",", skiprows=1, unpack=True)
    dt = np.diff(t)
    check(t[0] == 0 and abs(t[-1]-80) < EPS and np.all(dt > 0)
          and dt.max() <= cfg["time"]["dt"]+EPS, "incomplete accepted steps")
    check(np.isfinite(tension).all() and abs(tension[-1]-3.) < 1e-5, "invalid inlet tension")
    command = cfg["topology"]["payout_retrieval"]
    times, scales = zip(*command["speed_time_function"]["points"])
    check(np.max(np.abs(v-command["speed"]*np.interp(t, times, scales))) < EPS, "speed mismatch")
    ds = dt*(v[:-1]+v[1:])/2
    check(abs(ds.clip(min=0).sum()-TRAVEL) < EPS and abs(ds.clip(max=0).sum()+TRAVEL) < EPS
          and np.max(np.abs(3.+np.cumsum(ds)-length[1:])) < 1e-8, "stroke mismatch")
    events = [r for r in rows(path/"events.csv") if r["model"] == "rod"]
    targets = np.arange(mesh/2, TRAVEL, mesh) + cfg["geometry"]["line_length"]
    count = len(targets)
    check([e["event"] for e in events] == ["release"]*count+["retrieval"]*count, "incomplete events")
    audit = []
    for i, (event, target) in enumerate(zip(events, np.r_[targets, targets[::-1]])):
        when = float(event["time"])
        candidates = np.flatnonzero(np.abs(t-when) < EPS)
        pre, post = (float(event[key+"_inlet_N"]) for key in ("pre", "post"))
        idx = next((j for j in candidates if abs(tension[j]-post) < EPS), None)
        check(idx is not None and abs(length[idx]-target) < EPS,
              "event time or material position mismatch")
        after = tension[idx:t.searchsorted(t[idx]+.025+EPS)]
        audit.append(dict(ramp_s=ramp, event=event["event"], number=i%count+1, time_s=t[idx],
                          speed_mps=v[idx], pre_N=pre, post_N=post, jump_N=post-pre,
                          range25_N=np.ptp(after), shape_um=1e6*float(event["shape_jump_m"])))
    return t, tension, audit


def swing(t, y):
    # A one-way trend is not a rebound. Pair adjacent opposite excursions,
    # treating a flat section (including slack) as one turning point.
    keep = np.r_[True, np.diff(y) != 0]
    t, y = t[keep], y[keep]
    change = np.diff(y)
    turns = np.flatnonzero(change[1:]*change[:-1] < 0)+1
    if not len(turns):
        return 0., t[0]
    legs = np.abs(np.diff(y[np.r_[0, turns, len(y)-1]]))
    scores = np.minimum(legs[:-1], legs[1:])
    best = np.argmax(scores)
    return scores[best], t[turns[best]]


def measure(ramp, trial, label, start):
    t, y, events = trial
    select = (t >= start-EPS) & (t <= start+WINDOW+EPS)
    x, z = t[select], y[select]
    # Split at each knot change: end on its left limit, restart at its right limit.
    pieces = []
    first = 0
    for event in events:
        when = event["time_s"]
        if start+EPS < when <= start+WINDOW:
            j = x.searchsorted(when)
            pieces.append(swing(np.r_[x[first:j], when], np.r_[z[first:j], event["pre_N"]]))
            first = j
    pieces.append(swing(x[first:], z[first:]))
    height, when = max(pieces)
    end = start+ramp
    tail = z[(x >= end-EPS) & (x <= end+.5+EPS)]
    return dict(ramp_s=ramp, phase=label, start_s=start, end_s=end, accel_abs_mps2=.2/ramp,
                peak_N=z.max(), peak_s=x[z.argmax()], minimum_N=z.min(), minimum_s=x[z.argmin()],
                swing_N=height, turn_s=when, post_ramp_range500_N=np.ptp(tail),
                zero_ms=1000*np.diff(x)[z[1:] == 0.].sum())


def analyze(root):
    trials = [load_trial(root, r) for r in RAMPS]
    stats = [[measure(r, trial, *p) for p in PHASES] for r, trial in zip(RAMPS, trials)]
    save(root/"ramps.csv", [m for group in stats for m in group])
    save(root/"knots.csv", [event for _, _, events in trials for event in events])
    return trials, stats


def figure(root, trials, stats, detail):
    plt.rcParams.update({"font.family": "Microsoft YaHei", "axes.unicode_minus": False,
                         "axes.spines.top": False, "axes.spines.right": False, "font.size": 10.5})
    panels = PHASES if detail else (("完整行程", 0.),)
    fig, axes = plt.subplots(4, len(panels), sharex="col", sharey="col", squeeze=False,
                             figsize=(15, 9.1 if detail else 7.8))
    fig.subplots_adjust(left=.09, right=.98, top=.846, bottom=.116, hspace=.25, wspace=.24)
    fig.suptitle("四段变速期间的缆口张力" if detail else "静水三放三收  |  80 s 缆口张力",
                 y=.975, fontsize=18, weight="bold")
    explanation = ("浅色区为变速时段，竖虚线为加点或删点。每列纵轴刻度一致，右上角标出最大回摆。"
                   if detail else "浅色区为放缆和收缆。四组的峰值速度均为 0.2 m/s，放出和收回的长度均为 1.35 m。")
    fig.text(.53, .903, explanation, ha="center", color="#435566", fontsize=12)
    for i, (ramp, (t, y, events), color) in enumerate(zip(RAMPS, trials, COLORS)):
        axes[i, 0].text(-.20 if detail else -.05, .5, f"{ramp:g} s", transform=axes[i, 0].transAxes,
                        ha="right", va="center", color=color, weight="bold", fontsize=13)
        # Include the left limit so the jump is vertical at the actual event time.
        index = t.searchsorted([e["time_s"] for e in events])
        clock = np.insert(t, index, t[index])
        values = np.insert(y, index, [e["pre_N"] for e in events])
        for j, (label, start) in enumerate(panels):
            ax = axes[i, j]
            end = start+WINDOW if detail else 80.
            sel = (clock >= start-EPS) & (clock <= end+EPS)
            if detail:
                ax.axvspan(0, ramp, color="#e8eef3")
                for event in events:
                    shift = event["time_s"]-start
                    if -EPS <= shift <= WINDOW:
                        ax.axvline(max(0., shift), color="#555b65", lw=.95, ls="--", zorder=3)
                ax.text(.965, .91, f"{stats[i][j]['swing_N']:.3f} N", ha="right", va="top",
                        transform=ax.transAxes, color=color, weight="bold", zorder=4,
                        bbox=dict(facecolor="white", edgecolor="none", pad=1.5))
                if not i:
                    ax.set_title(f"{label}   {start:g} s 起", pad=9, fontsize=12, weight="bold")
                ax.set_xticks(np.arange(0, WINDOW+.1, .5))
                ax.set_ylim([(19, 28), (-.5, 19), (2, 14), (-.2, 6.2)][j])
            else:
                for a in (1, 50):
                    ax.axvspan(a, a+6.75+ramp, color="#e8eef3")
                ax.set_ylim(-1, 28)
                ax.set_yticks([0, 10, 20])
                ax.set_ylabel("张力（N）")
            ax.plot(clock[sel]-start, values[sel], color=color, lw=1.65 if detail else 1.2)
            ax.grid(axis="y", alpha=.2)
            ax.set_axisbelow(True)
            ax.set_xlim(0., end-start)
    note = ("横轴：从该段变速开始计时（s）    /    纵轴：缆口张力（N）    /    左侧行标：加速或减速用时"
            if detail else "时间（s）    /    左侧行标为加速或减速用时。5–10 s 末端牵引从 25 N 降至 0。")
    fig.text(.53, .032, note, ha="center", color="#435566", fontsize=11)
    fig.savefig(root/("ramps.png" if detail else "cycle.png"), dpi=135)
    plt.close(fig)


def report(root, trials, stats):
    def embed(name, alt):
        data = base64.b64encode((root/name).read_bytes()).decode("ascii")
        return f'<img src="data:image/png;base64,{data}" alt="{alt}">'

    summary, events = [], []
    for ramp, trial, group in zip(RAMPS, trials, stats):
        _, stop, start, end = group
        summary.append(f"""<tr><td>{ramp:g}</td><td>{.2/ramp:.2f}</td>
          <td>{stop['end_s']:g} / {end['end_s']:g}</td><td>{stop['peak_N']:.3f}</td>
          <td>{start['peak_N']:.3f}</td><td>{start['post_ramp_range500_N']:.3f}</td>
          <td>{end['minimum_N']:.3f}</td><td>{end['post_ramp_range500_N']:.3f}</td></tr>""")
        third, first = trial[2][2:4]
        events.append(f"""<tr><td>{ramp:g}</td><td>{third['time_s']:.5f}</td>
          <td>{third['pre_N']:.3f} → {third['post_N']:.3f}</td><td>{third['jump_N']:+.3f}</td>
          <td>{third['range25_N']:.3f}</td><td>{first['time_s']:.5f}</td><td>{first['jump_N']:+.4f}</td></tr>""")
    zero_ms = stats[0][3]["zero_ms"]
    html = f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>F18 静水收放缆 | 加减速时间对照</title>
<style>
body{{margin:0 auto;max-width:1300px;padding:24px;color:#193148;background:white;font:16px/1.7 "Microsoft YaHei",sans-serif}}
h1{{font-size:27px;margin:0}} h2{{font-size:21px;border-top:1px solid #cad5dc;padding-top:18px;margin-top:32px}}
p{{max-width:72em;margin:12px 0}} b{{color:#006657}} img{{display:block;width:100%;height:auto;min-width:850px}}
section{{overflow:auto}} table{{width:100%;border-collapse:collapse;white-space:nowrap;font-size:15px;font-variant-numeric:tabular-nums}}
th,td{{padding:10px 12px;text-align:right;border-bottom:1px solid #dce4e8}} th{{background:#edf3f6}}td:first-child{{font-weight:bold}}
small{{display:block;color:#465d6b;font-size:14px;margin-top:12px}} @media print{{section{{break-inside:avoid;overflow:visible}}img{{min-width:0}}}}
</style><main>
<h1>F18 静水收放缆：加减速时间与缆口张力</h1>
<p><b>延长加减速时间，四段变速中的来回摆动都减小了。</b>收缆启动阶段，最高张力从
{stats[0][2]['peak_N']:.2f} N 降到 {stats[-1][2]['peak_N']:.2f} N，最大回摆从 {stats[0][2]['swing_N']:.2f} N 降到 {stats[-1][2]['swing_N']:.2f} N。放缆启动时最高张力仍约 25.4 N，减小的是随后的振荡。</p>
<p>静水，二次曲线杆，线性投影应变，三点联合平衡仅在释放时使用。网格 0.50 m，主步长 0.3125 ms，记录每个接受步。
每组独立计算 80 s，均完成三次释放、三次回收，水中参考长度 3 → 4.35 → 3 m。</p>
<h2>变速期间：按相同时间窗口比较</h2>
<section>{embed('ramps.png','四组缆口张力在放缆启动、放缆减速、收缆启动和收缆减速时的对照')}</section>
<small>每列从变速开始取 2.5 s。最大回摆只数折返的部分：例如张力从 4 升到 10 再降到 7 N，回摆为 3 N。
逐个转折取相邻两段变化量中较小的一个，再取最大值；窗口边界和拆合时刻分段，不把瞬时阶跃当成一次回摆。原始曲线未滤波。</small>
<h2>峰值、最低值与变速结束后的波动</h2>
<section><table><thead><tr><th>用时 (s)</th><th>加速度绝对值<br>(m/s²)</th><th>放完 / 收完<br>(s)</th>
<th>放缆减速<br>最高 (N)</th><th>收缆启动<br>最高 (N)</th><th>达到收缆速度后<br>峰谷差 (N)</th>
<th>收缆减速<br>最低 (N)</th><th>收缆停止后<br>峰谷差 (N)</th></tr></thead>
<tbody>{''.join(summary)}</tbody></table></section>
<small>最高和最低值取上图各列的 2.5 s，同一列各组起点相同。两项峰谷差分别取各组变速结束后 0.5 s 的最大值减最小值，包含张力趋势和期间发生的网格事件。</small>
<p>0.25 s 组收缆减速时缆口张力短暂归零，按步末读数合计约 {zero_ms:.2f} ms，其余三组在此窗口均未归零。这里是缆口点的拉力读数，不表示整根缆都松弛。</p>
<h2>加减速变慢，不等于节点释放阶跃减小</h2>
<section><table><thead><tr><th>用时 (s)</th><th>第三次释放 (s)</th><th>释放前 → 后 (N)</th>
<th>阶跃 (N)</th><th>释放后 25 ms<br>峰谷差 (N)</th><th>首次回收 (s)</th><th>回收阶跃 (N)</th></tr></thead>
<tbody>{''.join(events)}</tbody></table></section>
<p>第三次释放的张力下降量从 {abs(trials[0][2][2]['jump_N']):.3f} N 增至 {abs(trials[-1][2][2]['jump_N']):.3f} N。四组释放的材料位置相同，但时刻不同。1 s 组恰好开始减速，2 s 组已在减速，且末端牵引还在下降。
25 ms 峰谷差不含拆前读数，但包含变速影响。这不是从同一状态单独检验拆边算法。</p>
<h2>全程记录与对照条件</h2>
<section>{embed('cycle.png','四档加减速时间的完整八十秒张力记录')}</section>
<p>速度按直线升降，峰值固定 0.2 m/s。匀速持续时间为 6.75 s 减去一段加速用时。
放缆和收缆分别从 1 s、50 s 开始，减速分别从 7.75 s、56.75 s 开始。加减速越长，停止越晚，停缆等待时间越短。
末端水平牵引在 0–0.25 s 加到 25 N，5–10 s 降到零。四组约 10 s 附近都有缆口失张，不能把这段下降全部归因于放缆减速。</p>
</main></html>"""
    (root/"report.html").write_text(html, encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    args = parser.parse_args()
    trials, stats = analyze(args.root)
    for detail in (True, False):
        figure(args.root, trials, stats, detail)
    report(args.root, trials, stats)
