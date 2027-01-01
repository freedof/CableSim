"""Render the strict/projected/half wet-cycle outputs as one offline HTML."""
import argparse
import csv
import json
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[4] / "tools/dynamics_solver_report"))
import render_report as base


def read_run(root, arm):
    directory = root / arm
    case, summary = (json.loads((directory / f).read_text(encoding="utf-8"))
                     for f in ("case.json", "summary.json"))
    with (directory / "summary_history.csv").open(encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    events = {}
    for r in rows:
        n = int(r["payout_node_retrieval_count"])
        if n and r["last_retrieval_merge"] == "water-projected":
            events.setdefault(n, r)
    if list(events) != list(range(1, summary["payout_node_retrieval_count"] + 1)):
        raise ValueError(f"Missing event records: {arm}")
    return case, summary, rows, list(events.values())


def delta(r):
    t = float(r["retrieval_merged_tension"])
    return max(abs(t / float(r[k]) - 1) for k in ("retrieval_near_tension", "retrieval_far_tension"))


def trace(rows, field):
    return [(float(r["time"]), float(r[field])) for r in rows]


def chart(traces, first_event, end, unit, zero=True):
    """Shared time scale; markers use the event time, not the next output frame."""
    values = [v for _, _, points in traces for _, v in points]
    lo, hi = (min(0., min(values)) if zero else min(values)), max(values)
    span = max(hi - lo, 1e-9)
    lo -= .04 * span
    hi += .07 * span
    x = lambda t: 60 + 584 * t / end
    y = lambda v: 166 - 132 * (v - lo) / (hi - lo)
    parts = ['<svg role="img" viewBox="0 0 670 207" xmlns="http://www.w3.org/2000/svg">',
             f'<title>{unit} 随时间变化；虚线为首次回收</title>',
             '<g font-family="Segoe UI, sans-serif" font-size="12" fill="#475569">']
    for i in range(5):
        val = (0 if zero else min(values)) + i * (max(values) - (0 if zero else min(values))) / 4
        parts.append(f'<path d="M60 {y(val):.2f}H644" stroke="#dce3e7"/>'
                     f'<text x="51" y="{y(val)+4:.2f}" text-anchor="end">{val:.2f}</text>')
    for t in (0, 2, 4, 6, 7, 9, 11, end):
        parts.append(f'<text x="{x(t):.2f}" y="185" text-anchor="middle">{t:g}</text>')
    for _, color, points in traces:
        xy = " ".join(f'{x(t):.2f},{y(v):.2f}' for t, v in points)
        parts.append(f'<polyline fill="none" stroke="{color}" stroke-width="1.7" points="{xy}"/>')
    parts.append(f'<path d="M{x(first_event):.2f} 32V169" stroke="#923a24" stroke-dasharray="4 4"/>'
                 f'<text x="{x(first_event):.2f}" y="21" text-anchor="middle" fill="#873b29">首次回收</text>'
                 f'<text x="60" y="21">{unit}</text><text x="644" y="202" text-anchor="end">时间 (s)</text></g></svg>')
    legend = "　".join(f'<span style="color:{color}">━ {name}</span>' for name, color, _ in traces)
    return "".join(parts) + '<div class="legend">' + legend + '</div>'


def render(root):
    c, s, rows, ev = read_run(root, "projected")
    hc, hs, half, hev = read_run(root, "half")
    _, strict, _, _ = read_run(root, "strict")
    if not (s["completed"] and hs["completed"] and not strict["completed"] and len(ev) == len(hev) == 10):
        raise ValueError("Expected two completed wet cycles and the rejected strict control.")
    if any(abs(float(a["topology_event_time"]) - float(b["topology_event_time"])) > 1e-5 for a,b in zip(ev,hev)):
        raise ValueError("Retrievals of the two runs do not align in time.")
    first = ev[0]
    t0 = float(first["topology_event_time"])
    end = s["final_time"]
    limits = c["water_retrieval_trial"]
    d1, d2 = (f'{1000*z["dt"]:g} ms' for z in (c, hc))
    tension = chart([(d2, "#b34e1a", trace(half,"fairlead_tension")),
                     (d1, "#007487", trace(rows,"fairlead_tension"))], t0, end, "张力 (N)")
    length = chart([("水中材料长度", "#007487", trace(rows,"payout_deployed_length"))], t0, end, "长度 (m)", False)
    records = []
    for i,(r,h) in enumerate(zip(ev,hev),1):
        records.append("<tr>" + "".join(f"<td>{v}</td>" for v in (
            i, r["topology_event_time"], r["retrieval_near_tension"], r["retrieval_far_tension"],
            r["retrieval_merged_tension"], f"{delta(r):.2%}", h["retrieval_merged_tension"],
            f'{float(r["topology_event_material_kinetic_energy_jump"]):+.2e}',
            f'{float(r["topology_event_water_kinetic_energy_jump"]):+.2e}'))+"</tr>")
    title = "湿缆收放往返：渐进网格与回收张力"
    metrics = []
    for k in ("material","water"):
        p, e = (max(abs(float(r["topology_event_"+k+"_"+f+"_jump"])) for r in ev)
                for f in ("momentum","kinetic_energy"))
        metrics.append(f'{"缆体" if k=="material" else "附加水"}：{p:.2g} kg·m/s，{e:.3g} J')
    intro = f'''<section id="cycle"><h2>01　行程与缆口张力</h2><div class="content">
<p>固定缆口，6 m 水平直缆，末端轴向拉力 2 N，静水、含附加质量，湿重为零。0–6 s 放出 1 m，6–7 s 停缆，7–13 s 收回 1 m。下方播放使用 {d1} 正式解的实际保存帧。</p>
<div class="chart-grid"><div><h3>水中材料长度：6 → 7 → 6 m</h3>{length}</div>
<div><h3>缆口首边张力：两档步长对照</h3>{tension}</div></div>
<p><b>严格策略</b>在 {strict["final_time"]:g} s 接受最后一步，此后首次合边被拒；虚线是试合边组的实际事件时刻 {t0:g} s。两条张力曲线均为试合边组的已保存帧，未绘制严格组曲线。</p>
<p><a href="#snapshots">查看 10 次回收快照</a>　·　<a href="#geometry">进入 3D 播放</a></p></div></section>
<section id="snapshots"><h2>02　节点回收瞬间</h2><div class="content">
<p>第一次合边（{d1}）：靠缆口 <b>{first["retrieval_near_tension"]} N</b>，远侧 <b>{first["retrieval_far_tension"]} N</b>，合并后 <b>{first["retrieval_merged_tension"]} N</b>。三者来自同一次事件，不是三个相邻播放帧。</p>
<div class="events-scroll"><table><thead><tr><th>回收序号</th><th>时刻 (s)</th><th>近侧·合前 (N)</th><th>远侧·合前 (N)</th><th>合后 (N)</th><th>最大单端变化</th><th>合后·{d2} (N)</th><th>缆体 ΔK (J)</th><th>附加水 ΔK (J)</th></tr></thead><tbody>{"".join(records)}</tbody></table></div>
<p>除标注的复核列外，事件表使用 {d1} 结果。最大单端变化为合后相对两侧原张力变化率中的较大值。</p>
<p>10 次回收的最大单端变化：{d1} 为 <b>{max(map(delta,ev)):.2%}</b>，{d2} 为 <b>{max(map(delta,hev)):.2%}</b>；本算例限额 {limits["max_relative_tension_change"]:.0%}。{d1} 各事件的最大动量差模、最大动能变化绝对值分别为：{"；".join(metrics)}。两类动能分别与 {limits["max_kinetic_energy_change_j"]:.0e} J 比较。</p>
<p><b>结果边界：</b>两档步长均走完整个行程，但首次合并后张力相差 {abs(float(hev[0]["retrieval_merged_tension"])/float(first["retrieval_merged_tension"])-1):.1%}。行程闭合不代表动态张力已收敛。</p></div></section>'''
    output = root / "report.html"
    base.render_report(root/"projected", output, presentation={"title":title})
    document = output.read_text(encoding="utf-8").replace("<main>", "<main>"+intro, 1)
    css = """main,main>*{min-width:0} .events-scroll{overflow-x:auto}.events-scroll table{min-width:850px;font-variant-numeric:tabular-nums}
.events-scroll td,.events-scroll th{width:auto;text-align:right;white-space:nowrap}.events-scroll tbody tr:first-child{background:#eaf5f4}
#cycle h3{font-size:15px}#cycle svg{height:auto}#cycle p,#snapshots p{line-height:1.65}.legend{font-size:13px}
@media(max-width:600px){main{padding:10px}.content{padding:10px}.chart-grid,.grid,.canvas-wrap{grid-template-columns:minmax(0,1fr)}.grid>*,.chart-grid>*{min-width:0}.grid td{overflow-wrap:anywhere}}"""
    output.write_text(document.replace("</style>",css+"</style>",1), encoding="utf-8")
    print(output.resolve())


if __name__ == "__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root",type=Path,help="output directory containing strict, projected and half")
    render(parser.parse_args().root)
