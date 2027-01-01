"""F18 preparatory A/B run: material-band tension and DER moment magnitude in the F09 arc."""
import argparse
import csv
import json
import math
import subprocess
from itertools import groupby, zip_longest
from pathlib import Path


RUNS = {"A": (.015625, 1.5625), "B": (.125, 12.5), "check": (.0078125, .78125)}
BANDS = {"near": (0., .25), "far": (.25, .75)}
QUANTITIES = ("near_T", "far_T", "near_M", "far_M")
LABELS = {"near_T":"近口材料段 · 平均轴向张力", "far_T":"远侧材料段 · 平均轴向张力",
          "near_M":"近口材料段 · 平均弯矩幅值", "far_M":"远侧材料段 · 平均弯矩幅值"}
STYLE = {"A": ("#263f66", ""), "B": ("#b64a18", "8 3"), "check": ("#008274", "2 4")}
STYLE["C"]=("#9d246a","")


def require(condition, msg):
    if not condition:
        raise ValueError(msg)


def csv_rows(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        yield from csv.DictReader(stream)


def frames(path):
    for key, group in groupby(csv_rows(path), key=lambda row: int(row["frame_id"])):
        yield key, list(group)


def average(bounds, values, a, b):
    """Constant value on each material cell; clip every cell to the tracking band."""
    overlap = [max(0., min(b,y)-max(a,x)) for x,y in zip(bounds,bounds[1:])]
    require(len(overlap)==len(values) and abs(sum(overlap)-(b-a)) < 1e-10, "incomplete material band")
    return sum(v*w for v,w in zip(values,overlap))/(b-a)


def read(folder, name):
    cfg = json.loads((folder/"case.json").read_text(encoding="utf-8"))
    outcome, = csv_rows(folder/"outcome.csv")
    event, = csv_rows(folder/"events.csv")
    require(outcome["status"]=="completed" and abs(float(outcome["accepted_until_s"])-.07)<1e-12
            and abs(float(event["time_s"])-.01)<1e-12 and event["split_result"]=="arc", "unexpected outcome/event")
    ds, us = RUNS[name]
    require(cfg["ds"]==ds and abs(cfg["dt"]-us*1e-6)<1e-14 and cfg["line"]["EI"]==1
            and cfg["payout_speed"]==.05 and cfg["fixture_split_scheme"]=="arc", "unexpected fixture")
    result=material_samples(folder,cfg)
    expected={(i*.5,int(i>=0)) for i in range(-20,121)}|{(0.,0)}
    require(result.keys()==expected, "missing 0.5 ms sample or same-time release pair")
    return cfg,result


def material_samples(folder,cfg):
    """Read the accepted DER frames without imposing a particular comparison window."""
    result = {}
    sources = (frames(folder/"nodes_history.csv"),frames(folder/"edges_history.csv"),csv_rows(folder/"summary_history.csv"))
    for ns, es, hist in zip_longest(*sources):
        ni, nodes = ns
        ei, edges = es
        t=float(hist["time"]); count=int(hist["payout_node_release_count"])
        require(ni==ei==int(hist["frame_id"]) and len(nodes)==len(edges)+1
                and t==float(nodes[0]["time"])==float(edges[0]["time"]), "mismatched history")
        key=(round((t-.01)*1000,8),count)
        require(key not in result, "duplicate same-side event frame")
        s=[float(n["s"]) for n in nodes]
        require(abs(s[-1]-cfg["line_length"]-cfg["payout_speed"]*t)<1e-5 and
                all(b>a for a,b in zip(s,s[1:])), "not an ordered material coordinate")
        dual=[s[0]]+[(x+y)*.5 for x,y in zip(s,s[1:])]+[s[-1]]
        moment=[cfg["line"]["EI"]*float(n["curvature"]) for n in nodes]
        tension=[float(e["tension"]) for e in edges]
        row={}
        for band,(a,b) in BANDS.items():
            # Material initially at s now lies at s + paid-out reference length.
            delta=cfg["payout_speed"]*t
            row[band+"_T"]=average(s,tension,a+delta,b+delta)
            row[band+"_M"]=average(dual,moment,a+delta,b+delta)
        require(all(math.isfinite(v) and v>=0 for v in row.values()), "invalid force or curvature")
        result[key]=row
    return result


def metrics(ref,other,q):
    keys=sorted(k for k in ref if k[1]==1)
    error=[other[k][q]-ref[k][q] for k in keys]
    mean2=sum((a*a+b*b)*.5*(v[0]-u[0]) for a,b,u,v in zip(error,error[1:],keys,keys[1:]))/60
    peak=max(keys,key=lambda k:other[k][q]); ref_peak=max(keys,key=lambda k:ref[k][q])
    return dict(rms=math.sqrt(mean2),max_abs=max(map(abs,error)),sample_max=other[peak][q],
                sample_max_ms=peak[0],ref_max=ref[ref_peak][q],ref_max_ms=ref_peak[0])


def save(path,rows):
    with path.open("w",newline="",encoding="utf-8") as f:
        writer=csv.DictWriter(f,fieldnames=rows[0].keys());writer.writeheader();writer.writerows(rows)


def plot(data,q,order=("check","A","B"),styles=None,titles=None):
    left,right,top,bottom=65,976,20,176
    values=[r[q] for trace in data.values() for r in trace.values()]
    ymax=max(values)*1.06 or 1
    X=lambda t:left+(right-left)*(t+10)/70
    Y=lambda v:bottom-(bottom-top)*v/ymax
    unit="N" if q.endswith("_T") else "N·m"
    parts=[f'<h2>{LABELS[q]} ({unit})</h2><div class="scroll"><svg viewBox="0 0 1000 208" role="img" aria-label="{LABELS[q]}">']
    for i in range(5):
        y=ymax*i/4
        parts.append(f'<path d="M{left} {Y(y)}H{right}" stroke="#dae4e4"/><text x="58" y="{Y(y)+4}" text-anchor="end">{y:.3g}</text>')
    for t in range(-10,61,10):
        parts.append(f'<text x="{X(t)}" y="195" text-anchor="middle">{t}</text>')
    parts.append(f'<path d="M{X(0)} {top}V{bottom}" stroke="#65676a" stroke-dasharray="4 3"/><text x="{X(0)}" y="15" text-anchor="middle">释放</text><text x="985" y="207" text-anchor="end">相对释放时间 (ms)</text>')
    for name in order:
        color,dash=(STYLE if styles is None else styles)[name]
        pts=" ".join(f"{X(k[0]):.2f},{Y(data[name][k][q]):.2f}" for k in sorted(data[name]))
        title=titles[name][0] if titles is not None else name
        parts.append(f'<polyline data-series="{name}" fill="none" stroke="{color}" stroke-width="2" stroke-dasharray="{dash}" points="{pts}"><title>{title}</title></polyline>')
    return "".join(parts)+"</svg></div>"


def report(folder,data,stats):
    charts="".join(plot(data,q) for q in QUANTITIES)
    keys=[k for k in data["A"] if k[1]==1]
    worst=max(keys,key=lambda k:abs(data["B"][k]["near_T"]-data["A"][k]["near_T"]))
    examples="".join(f'<tr><td>{name}</td><td>{trace[(0.,0)]["near_M"]:.4f}</td>'
                     f'<td>{trace[(0.,1)]["near_M"]:.4f}</td><td>{trace[worst]["near_T"]:.3f}</td></tr>'
                     for name,trace in data.items())
    table="".join(f'<tr><td>{s["group"]}</td><td>{LABELS[s["quantity"]]}</td><td>{s["rms"]:.5g}</td>'
                  f'<td>{s["max_abs"]:.5g}</td><td>{s["sample_max"]:.5g} / {s["sample_max_ms"]:g}</td>'
                  f'<td>{s["ref_max"]:.5g} / {s["ref_max_ms"]:g}</td></tr>' for s in stats)
    doc=f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>F18 · 旧单元 A/B 材料时程</title><style>*{{box-sizing:border-box}}body{{max-width:1280px;margin:auto;padding:18px;color:#20343c;font:16px/1.5 system-ui,sans-serif}}
h1{{font-size:24px}}h2{{font-size:17px;margin:16px 0 4px}}svg{{display:block;width:100%;min-width:580px}}svg text{{font:13px system-ui;fill:#456}}
.scroll{{overflow-x:auto}}th,td{{padding:6px 10px;border-bottom:1px solid #d7dfe0;text-align:left;white-space:nowrap}}a{{color:#006c65}}</style>
<h1>F18 · 旧单元粗网格与细网格</h1><p>同一初始圆弧，固定缆口、自由末端，EI = 1 N·m²；均以 0.05 m/s 放缆，在计算开始后 10 ms 释放一个节点。三组均为原轴向＋弯曲单元；没有运行二次单元 C。</p>
<p><b style="color:#263f66">A 实线：0.015625 m / 1.5625 µs</b>　<b style="color:#b64a18">B 虚线：0.125 m / 12.5 µs</b>　<b style="color:#008274">复核点线：0.0078125 m / 0.78125 µs</b></p>
<p>材料标签取初始距口 0–0.25 m 和 0.25–0.75 m。张力按边的重叠参考长度加权；弯矩取 EI × 节点曲率大小，按节点代表的材料长度加权（端点半格用记录的零曲率）。是幅值平均，不是截面有符号应力。</p>
<h2>先看近口段的两个时刻</h2><div class="scroll"><table><tr><th>组别</th><th>拆前弯矩 (N·m)</th><th>拆后同刻弯矩 (N·m)</th><th>释放后 {worst[0]:g} ms 的张力 (N)</th></tr>{examples}</table></div>
<p>最后一列选的是粗、细网格近口平均张力相差最大的采样时刻，不是张力本身的峰时。三组同时改变了网格和时间步，本对照不能单独分离二者的影响。</p>{charts}
<h2>释放后 60 ms：相对 A 的同刻差值</h2><div class="scroll"><table><tr><th>对照组</th><th>量</th><th>均方根差</th><th>最大绝对差</th><th>本组最大值 / 时刻 (ms)</th><th>A 最大值 / 时刻 (ms)</th></tr>{table}</table></div>
<p>曲线每 0.5 ms 采一帧；0 ms 同刻保存拆前与拆后，误差窗口从拆后帧开始。0 或 60 ms 达到的最大值不是窗口内部波峰。A 与复核也来自同一离散模型，不是实缆真值。</p>
<a href="material_history.csv">同步材料时程</a> · <a href="metrics.csv">逐量指标</a></html>"""
    (folder/"report.html").write_text(doc,encoding="utf-8")


def main(folder,exe):
    data={};baseline=None
    for name,(ds,us) in RUNS.items():
        if exe:
            subprocess.run([str(exe.resolve()),"--multi-release","arc",str(us),str(folder/name),str(ds),".07","1"],check=True)
        cfg,data[name]=read(folder/name,name)
        physical={k:v for k,v in cfg.items() if k not in ("dt","ds")}
        if baseline is not None:
            require(physical==baseline,"different physical configuration")
        baseline=physical
    save(folder/"material_history.csv",
         [dict(time_ms=k[0],release_count=k[1],**{n+"_"+q:data[n][k][q] for n in data for q in QUANTITIES})
          for k in sorted(data["A"])])
    stats=[dict(group=n,quantity=q,**metrics(data["A"],data[n],q)) for n in ("B","check") for q in QUANTITIES]
    save(folder/"metrics.csv",stats);report(folder,data,stats)


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("folder",type=Path)
    p.add_argument("--run",type=Path,metavar="FIXTURE_EXE",help="rerun the three verification cases first")
    args=p.parse_args();main(args.folder,args.run)
