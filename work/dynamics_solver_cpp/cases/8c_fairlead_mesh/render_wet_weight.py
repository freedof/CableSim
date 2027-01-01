"""Render the zero/weighted outputs of the single-variable wet-weight experiment."""
import argparse
import html
import json
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[4] / "tools/dynamics_solver_report"))
import render_report as base


def load(path):
    cfg, summary = [json.loads((path / name).read_text(encoding="utf-8"))
                    for name in ("case.json", "summary.json")]
    frames = base.make_history(path)["frames"]
    if not frames or frames[-1]["time"] != summary["final_time"]:
        raise ValueError(f"Missing last accepted frame: {path}")
    return cfg, summary, frames


def inclination(p, q):
    dx, dy, dz = [q[k] - p[k] for k in ("x", "y", "z")]
    return math.degrees(math.atan2(dz, math.hypot(dx, dy)))


def angle(line):
    a, b, c = ([r[k] for k in ("x", "y", "z")] for r in line[:3])
    u, v = ([j-i for i,j in zip(p,q)] for p,q in ((a,b),(b,c)))
    cross = [u[(i+1)%3]*v[(i+2)%3]-u[(i+2)%3]*v[(i+1)%3] for i in range(3)]
    return math.degrees(math.atan2(math.hypot(*cross),sum(i*j for i,j in zip(u,v))))


def profiles(samples):
    colors = ["#657585","#a04722","#985b04","#4d5faf","#00766d"]
    xmin = math.floor(min(p["x"] for f in samples for p in f["line"])*10)/10
    xmax = math.ceil(max(p["x"] for f in samples for p in f["line"])*10)/10
    depth_cm = max(-100*p["z"] for f in samples for p in f["line"])
    tick = next(step*10**power for power in range(-1,6) for step in (1,2,5) if step*10**power >= depth_cm/6)
    zmax = math.ceil(depth_cm/tick)*tick
    x = lambda v: 50+560*(v-xmin)/(xmax-xmin)
    y = lambda z: 38+154*(-100*z)/zmax
    parts = ['<svg viewBox="0 0 640 235" role="img"><title>各保存时刻缆形侧视图，横纵坐标独立缩放</title>']
    for i in range(round(zmax/tick)+1):
        depth=i*tick
        py=y(-depth/100)
        parts.append(f'<path d="M50 {py}H610" stroke="#dce3e7"/><text x="40" y="{py+4}" text-anchor="end">{-depth}</text>')
    for metre in range(math.ceil(xmin),math.floor(xmax)+1):
        parts.append(f'<text x="{x(metre)}" y="211" text-anchor="middle">{metre}</text>')
    parts.append('<text x="12" y="20">z (cm)</text><text x="606" y="230" text-anchor="end">x (m)</text>')
    legend=[]
    for f, color in zip(samples,colors):
        xy=" ".join(f'{x(p["x"]):.2f},{y(p["z"]):.2f}' for p in f["line"])
        parts.append(f'<polyline points="{xy}" fill="none" stroke="{color}" stroke-width="2"/>')
        legend.append(f'<span style="color:{color}">━ {f["time"]:g} s</span>')
    return "".join(parts)+'</svg><div>'+"　".join(legend)+'</div>'


def corner(line):
    a,b,c=line[:3]
    # Keep equal physical scales, including when the inlet points towards -x.
    xmin,xmax=min(r["x"] for r in (a,b,c)),max(r["x"] for r in (a,b,c))
    zmin,zmax=min(r["z"] for r in (a,b,c)),max(r["z"] for r in (a,b,c))
    scale=min(420/max(xmax-xmin,1e-12),125/max(zmax-zmin,1e-12))
    xy=[(65+(p["x"]-xmin)*scale,40+(zmax-p["z"])*scale) for p in (a,b,c)]
    (x0,y0),(x1,y1),(x2,y2)=xy
    ratio=math.hypot(x2-x1,y2-y1)/math.hypot(x1-x0,y1-y0)
    ex,ey=x1+(x1-x0)*ratio,y1+(y1-y0)*ratio
    parts=['<svg viewBox="0 0 540 210" role="img"><title>最后接受帧，前三个节点，横纵等比例</title>',
           f'<path d="M35 {y0}H495" stroke="#88939e" stroke-dasharray="4 4"/>',
           f'<polyline points="{x0},{y0} {x1},{y1} {x2},{y2}" stroke="#00766d" stroke-width="3" fill="none"/>',
           f'<path d="M{x1} {y1}L{ex} {ey}" stroke="#975127" stroke-dasharray="5 3"/>']
    for (x,y),label in zip(xy,["A · 缆口","B · 第一水中节点","C"]):
        parts.append(f'<circle cx="{x}" cy="{y}" r="4" fill="#183d43"/><text x="{x-5}" y="{y-11}">{label}</text>')
    return "".join(parts)+'</svg>'


def render(root):
    zcfg, zero, zframes=load(root/"zero")
    cfg, wet, frames=load(root/"weighted")
    zcfg["line"]=zcfg["line"].copy()
    if (zcfg["line"]["wet_weight_per_length"],cfg["line"]["wet_weight_per_length"])!=(0,1):
        raise ValueError("Expected 0 and 1 N/m.")
    zcfg["line"]["wet_weight_per_length"]=1
    if zcfg!=cfg:
        raise ValueError("Another resolved configuration field differs.")
    releases, retrieved=wet["payout_node_release_count"],wet["payout_node_retrieval_count"]
    if wet["completed"] or "codirectional collinear" not in wet["run_message"] or retrieved!=0:
        raise ValueError("Expected the guarded first release or first retrieval.")
    recovering="retrieval requires" in wet["run_message"] and wet["payout_speed"]<0
    if bool(releases)!=recovering:
        raise ValueError("Event counts do not match the rejection reason.")
    if not zero["completed"] or any(p["z"]!=0 for f in zframes for p in f["line"]):
        raise ValueError("Invalid zero-weight reference.")
    final=frames[-1]
    targets=(0,2,4,6,final["time"]) if recovering else (0,.1,.25,.5,final["time"])
    picks=[min(frames,key=lambda f:abs(f["time"]-t)) for t in targets]
    rows=[]
    for f in picks:
        line=f["line"]; low=min(line,key=lambda p:p["z"])
        rows.append(f'<tr><td>{f["time"]:.3f}</td><td>{line[-1]["z"]*100:.3f}</td>'
                    f'<td>{low["z"]*100:.3f}</td><td>{angle(line):.2f}°</td></tr>')
    line=final["line"]; low=min(line,key=lambda p:p["z"])
    a,b,c=line[:3]
    why=html.escape(wet["run_message"])
    event="首次回收" if recovering else "首次放缆拆边"
    title=f"湿重 1 N/m：缆形下垂与{event}"
    result=("已完成放出 1 m 和停缆，开始收缆后在第一次删点时停止。" if recovering else
            "旧放缆判据在首次拆边时拒绝，未进入回收。")
    reason=("放缆拆边保留原折点，不再要求邻边共线；回收将删除节点，仍要求同向共线。"
            if recovering else "历史对照保留旧放缆共线判据；没有发生回收尝试，不能将此结果记作回收失败。")
    panel=f'''<section id="weight"><h2>零湿重对照 · 相同收放指令</h2><div class="content">
<p><b>{result}</b> 最后接受帧 {final["time"]:.3f} s，水中参考长度 {wet["payout_deployed_length"]:.5f} m，已释放 / 回收节点数为 {releases} / {retrieved}。计划是 0–6 s 放缆、6–7 s 停缆、7–13 s 收缆；没有补画停止以后的帧。</p>
<p>0 N/m 基线完成 {zero["final_time"]:g} s，释放 / 回收各 {zero["payout_node_release_count"]} 次，所有保存帧均为 z=0。两组只有湿重不同：水平初始、固定缆口、末端沿 +x 拉 2 N，附加质量开启，水阻系数为零。</p>
<div class="chart-grid"><div><h3>下垂过程 · 侧视图</h3>{profiles(picks)}
<p>横轴为米，纵轴为厘米，两轴独立缩放。初始水平线也表示零湿重组的高度基准。最低点在末帧位于距缆口参考弧长 {low["s"]:.3f} m 处。</p></div>
<div><h3>最后接受帧 · 缆口局部等比例</h3>{corner(line)}
<p>灰虚线为水平线，棕虚线为 AB 的延长线。AB 相对水平的仰角为 {inclination(a,b):.2f}°，BC 为 {inclination(b,c):.2f}°。两段之间的转角是 <b>{angle(line):.3f}°</b>，不是整根缆的倾角。角度来自最后接受帧的节点坐标。</p></div></div>
<h3>实际帧值（z 向上）</h3><table><thead><tr><th>时间 (s)</th><th>末端 z (cm)</th><th>最低 z (cm)</th><th>B 点转角</th></tr></thead><tbody>{"".join(rows)}</tbody></table>
<p><b>终止原因：</b><code>{why}</code>。{reason}</p>
<p><a href="#geometry">查看 1 N/m 组的 3D 播放（{len(frames)} 帧）</a></p></div></section>'''
    target=root/"report.html"
    base.render_report(root/"weighted",target,presentation={"title":title})
    page=target.read_text(encoding="utf-8").replace("<main>","<main>"+panel,1)
    style="""main, main>*{min-width:0}#weight p{line-height:1.65}#weight h3{font-size:15px}#weight svg{height:auto;font:12px 'Segoe UI',sans-serif;fill:#344954}
#weight td,#weight th{width:auto;text-align:right;font-variant-numeric:tabular-nums}#weight code{overflow-wrap:anywhere}
@media(max-width:600px){main{padding:10px}.content{padding:10px}.chart-grid,.grid,.canvas-wrap{grid-template-columns:minmax(0,1fr)}.grid>*{min-width:0}.grid td{overflow-wrap:anywhere}}"""
    target.write_text(page.replace("</style>",style+"</style>",1),encoding="utf-8")
    print(target.resolve())


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root",type=Path,help="Directory containing zero/ and weighted/")
    render(parser.parse_args().root)
