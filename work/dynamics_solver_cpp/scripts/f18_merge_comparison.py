"""Run the F18-2 straight-segment comparison; --output also retains data and an offline report."""
import argparse
import csv
import math
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory


CASES = [(25, "trace_25us.csv"), (12.5, "trace_12p5us.csv")]
GROUPS = {"A": "不合边", "B": "普通合边", "C": "二次合边"}
BANDS = {"near": "近段", "far": "远段"}
STYLE = {"A": ("#253956", ""), "B": ("#ad5216", "7 4"), "C": ("#00786c", "3 2")}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def measure(rows, us):
    n = len(rows) - 1
    dt = us * 1e-6
    require(n == round(.1 / dt), "incomplete 100 ms history")
    for i, row in enumerate(rows):
        require(all(map(math.isfinite, row.values())) and abs(row["time_s"] - i * dt) < 1e-12,
                "bad sample or time")
    # Independent one-linear-edge oscillator, left fixed and right under constant traction.
    phase = 2 * math.atan(dt * math.sqrt(3 * 1000 / .5) / (.1875 * 2))
    traction = 19.7760868498855
    mean = (19.8111293897136 + 2 * traction) / 3
    require(max(abs(r["B_near_N"] - (traction + (mean-traction)*math.cos(i*phase)))
                for i, r in enumerate(rows)) < 1e-9, "linear single-edge oracle")
    stats = []
    for group in GROUPS:
        E, W = group+"_energy_J", group+"_work_J"
        jump = rows[0][E] - rows[0]["A_energy_J"]
        drift = max(abs(r[E]-rows[0][E]-r[W]) for r in rows)
        require(jump <= 1e-14 and drift < 1e-12, "energy or external-work budget")
        for band in BANDS:
            k = group+"_"+band+"_N"
            y = [r[k] for r in rows]
            err = [v-r["A_"+band+"_N"] for v, r in zip(y, rows)]
            rms = math.sqrt((sum(e*e for e in err) - .5*(err[0]**2+err[-1]**2))/n)
            j = next(i for i in range(1,n) if y[i-1] < y[i] > y[i+1])
            stats.append(dict(dt_us=us, group=group, band=band, rms_N=rms, max_abs_N=max(map(abs,err)),
                              peak_N=y[j], peak_ms=rows[j]["time_s"]*1000, initial_N=y[0],
                              merge_energy_jump_J=jump, max_work_residual_J=drift))
    return stats


def plot(rows, band, ms):
    left, right, top, bottom = 62, 970, 22, 178
    samples = [r for r in rows if r["time_s"]*1000 <= ms+1e-9]
    lo = min(r[g+"_"+s+"_N"] for r in rows for s in BANDS for g in GROUPS)
    hi = max(r[g+"_"+s+"_N"] for r in rows for s in BANDS for g in GROUPS)
    lo, hi = math.floor(lo*100)/100, math.ceil(hi*100)/100
    Y = lambda v: bottom - (v-lo)/(hi-lo)*(bottom-top)
    X = lambda t: left + t/ms*(right-left)
    items = [f'<svg viewBox="0 0 1000 212" role="img" aria-label="{BANDS[band]}平均张力"><text x="10" y="15">N</text>']
    for i in range(5):
        v = lo+(hi-lo)*i/4
        items.append(f'<path d="M{left} {Y(v)}H{right}" class="grid"/><text x="54" y="{Y(v)+4}" text-anchor="end">{v:.2f}</text>')
    for i in range(11):
        t = ms*i/10
        items.append(f'<text x="{X(t)}" y="197" text-anchor="middle">{t:g}</text>')
    items.append('<text x="988" y="211" text-anchor="end">合边后时间 (ms)</text>')
    for g, (color, dash) in STYLE.items():
        points = " ".join(f'{X(r["time_s"]*1000):.2f},{Y(r[g+"_"+band+"_N"]):.2f}' for r in samples)
        items.append(f'<polyline points="{points}" fill="none" stroke="{color}" stroke-width="2" stroke-dasharray="{dash}"/>')
    return "".join(items)+"</svg>"


def write_report(folder, fine, stats, max_change):
    labels = "　".join(f'<span style="color:{STYLE[g][0]}">{g} {name}</span>' for g,name in GROUPS.items())
    lookup = {(s["group"],s["band"]):s for s in stats if s["dt_us"]==12.5}
    gains = [100*(1-lookup["C",band]["rms_N"]/lookup["B",band]["rms_N"]) for band in BANDS]
    charts = "".join(f'<section data-window="{ms}"'+(" hidden" if ms!=100 else "")+">"+
                     "".join(f'<h2>{BANDS[band]}材料平均张力</h2><div class="plot">{plot(fine,band,ms)}</div>' for band in BANDS)
                     +"</section>" for ms in (100,20))
    table = "".join(f'<tr><td>{GROUPS[s["group"]]}</td><td>{BANDS[s["band"]]}</td><td>{s["rms_N"]:.5f}</td>'
                    f'<td>{s["max_abs_N"]:.5f}</td><td>{s["peak_N"]:.5f}</td><td>{s["peak_ms"]:.4f}</td></tr>'
                    for s in stats if s["dt_us"]==12.5)
    doc = f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>F18-2 · 合边后 100 ms 的张力</title><style>*{{box-sizing:border-box}}body{{max-width:1230px;margin:auto;padding:20px;color:#172f35;font:16px/1.55 system-ui,sans-serif}}
h1{{font-size:24px}}h2{{font-size:18px;margin-bottom:3px}}select{{font:inherit}}svg{{display:block;width:100%;min-width:600px}}svg text{{font:13px system-ui;fill:#456}}.grid{{stroke:#dbe4e6}}
.plot,.scroll{{overflow-x:auto}}table{{border-collapse:collapse}}td,th{{text-align:right;white-space:nowrap;padding:5px 10px;border-bottom:1px solid #dbe4e6}}a{{color:#006b62}}</style>
<h1>F18-2 · 合边后 100 ms 的轴向张力</h1><p>左端固定，右端恒拉 {19.7760868498855:.5f} N。近段 0–0.0625 m，远段 0.0625–0.1875 m；零初速、无阻尼、无收放。只移用了 F09 的两段张力，不是 F09 轨迹续算。</p>
<p>{labels}　<label>横轴范围 <select id="span"><option value="100">0–100 ms</option><option value="20">0–20 ms</option></select></label></p>{charts}
<p>相对于普通合边，二次合边的近、远段均方根误差分别下降 {gains[0]:.1f}%、{gains[1]:.1f}%；远段最大偏差却从 {lookup["B","far"]["max_abs_N"]:.5f} N 升至 {lookup["C","far"]["max_abs_N"]:.5f} N。</p>
<h2>与不合边组逐时刻对比 · 12.5 µs</h2><div class="scroll"><table><tr><th>组别</th><th>材料区间</th><th>均方根误差 (N)</th><th>最大绝对误差 (N)</th><th>首个内部峰 (N)</th><th>峰时 (ms)</th></tr>{table}</table></div>
<p>首峰是排除起始帧与末帧后的第一个局部最大值，不一定是全程最高值。A 组是离散对照，不是实缆真值。步长从 25 µs 减半后，三组两段在共同采样时刻的最大变化为 {max_change:.6f} N。</p>
<p><a href="trace_12p5us.csv">12.5 µs 原始时程</a> · <a href="trace_25us.csv">25 µs 原始时程</a> · <a href="metrics.csv">两档误差、峰值和能量表</a></p>
<script>document.querySelector('#span').onchange=e=>document.querySelectorAll('[data-window]').forEach(s=>s.hidden=s.dataset.window!==e.target.value)</script></html>"""
    (folder/"report.html").write_text(doc, encoding="utf-8")


def run(exe, folder, keep):
    subprocess.run([str(exe.resolve()), str(folder)], check=True)
    traces, stats = [], []
    for us, filename in CASES:
        with (folder/filename).open(newline="") as f:
            rows = [{k:float(v) for k,v in r.items()} for r in csv.DictReader(f)]
        stats.extend(measure(rows,us))
        traces.append(rows)
    coarse, fine = traces
    change = max(abs(a[k]-b[k]) for a,b in zip(coarse,fine[::2]) for k in a if k.endswith("_N"))
    require(change < .00015, "time refinement of tension histories")
    for s in stats:
        if s["dt_us"]==12.5:
            other = next(o for o in stats if o["dt_us"]==25 and o["band"]==s["band"] and o["group"]==s["group"])
            require(abs(s["peak_ms"]-other["peak_ms"]) <= .02501 and
                    abs(s["rms_N"]-other["rms_N"]) < 3e-6, "peak time or RMS not repeatable")
    # Archive the observed mixed outcome as a regression, not an engineering tolerance.
    for band in BANDS:
        by_group={s["group"]:s for s in stats if s["dt_us"]==12.5 and s["band"]==band}
        b,c=by_group["B"],by_group["C"]
        require(c["rms_N"]<b["rms_N"] and
                (c["max_abs_N"]<b["max_abs_N"])==(band=="near"), "changed material-window comparison")
    if keep:
        with (folder/"metrics.csv").open("w",newline="",encoding="utf-8") as f:
            w=csv.DictWriter(f,fieldnames=stats[0].keys());w.writeheader();w.writerows(stats)
        write_report(folder,fine,stats,change)


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("executable",type=Path)
    p.add_argument("--output",type=Path);args=p.parse_args()
    if args.output:
        run(args.executable,args.output,True)
    else:
        with TemporaryDirectory() as tmp:
            run(args.executable,Path(tmp),False)
