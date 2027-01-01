"""Run the 3D quadratic case via run_case; compare with the saved F09 A/B histories."""
import argparse
import csv
import json
import math
import subprocess
from pathlib import Path

import f18_f09_ab as ab


def make_case(cfg):
    ds=cfg["ds"]
    knots=[0.,1.5*ds-.0005,2.5*ds-.0005]
    i=3
    while (i+.5)*ds<cfg["line_length"]-1e-12:
        knots.append((i+.5)*ds);i+=1
    knots.append(cfg["line_length"])
    tangent=(2/math.sqrt(5),1/math.sqrt(5),0.)
    normal=(-1/3,2/3,2/3)
    positions=[];velocity=[]
    for s in [0.]+[(a+b)*.5 for a,b in zip(knots,knots[1:])]+[knots[-1]]:
        positions.append([1.02/.4*(math.sin(.4*s)*t+(1-math.cos(.4*s))*n) for t,n in zip(tangent,normal)])
        velocity.append([m*s+1.02*cfg["payout_speed"]*t*max(0.,1-s/.7495) for m,t in zip((.08,.03,-.045),tangent)])
    return dict(model={"element":"quadratic-rod"},line={k:cfg["line"][k] for k in ("EA","EI","mass_per_length")},
                time={"dt":cfg["dt"],"t_end":cfg["t_end"]},topology={"kind":"payout-retrieval","payout_retrieval":{
                    "speed":cfg["payout_speed"],"min_first_edge_length":.5*ds}},
                geometry={"material_knots":knots,"initial":{"kind":"greville-samples","positions":positions,
                                                           "material_velocities":velocity}},
                output={"history_interval":round(.0005/cfg["dt"]),"material_bands":list(ab.BANDS.values())})


def read_c(folder):
    result={}
    for r in ab.csv_rows(folder/"bands.csv"):
        key=round((float(r["time_s"])-.01)*1000,8),int(r["release_count"])
        limits=float(r["material_start"]),float(r["material_end"])
        name=next(n for n,band in ab.BANDS.items() if band==limits)
        row=result.setdefault(key,{})
        for j,col in (("_T","tension_N"),("_M","moment_Nm")):
            val=float(r[col]);ab.require(math.isfinite(val) and name+j not in row,"bad C sample")
            row[name+j]=val
    return result


def main(baselines,out,exe):
    out.mkdir(parents=True,exist_ok=True)
    data={}
    for name in ab.RUNS:
        cfg,data[name]=ab.read(baselines/name,name)
        if name=="B":case=make_case(cfg)
    input_file=out/"quadratic_input.json"
    input_file.write_text(json.dumps(case,ensure_ascii=False,indent=2)+"\n",encoding="utf8")
    subprocess.run([exe,"--case-config",input_file,"--output",out/"C"],check=True)
    data["C"]=read_c(out/"C")
    keys=sorted(data["A"])
    ab.require(data["C"].keys()==data["A"].keys() and all(len(row)==4 for row in data["C"].values()),"mismatched C samples")
    cframes=list(ab.csv_rows(out/"C"/"rod_history.csv"))
    pre,post=[r for r in cframes if abs(float(r["time_s"])-.01)<1e-12]
    ab.require(int(post["spans"])==int(pre["spans"])+1 and len(cframes)==len(keys),"incorrect release")
    diffs={k:float(post[k])-float(pre[k]) for k in ("geom_length_m","px","py","pz","kinetic_J","axial_J","bending_J")}
    ab.require(abs(diffs["geom_length_m"])<1e-9 and math.hypot(diffs["px"],diffs["py"],diffs["pz"])<1e-10
               and abs(diffs["kinetic_J"])<1e-10 and abs(diffs["bending_J"])<1e-9,"C frozen split budget failed")
    ab.save(out/"split_budget.csv",[diffs])
    ab.save(out/"material_history.csv",[dict(time_ms=k[0],release_count=k[1],**{n+"_"+q:data[n][k][q] for n in data for q in ab.QUANTITIES}) for k in keys])
    stats=[dict(group=n,quantity=q,**ab.metrics(data["A"],data[n],q)) for n in ("B","C","check") for q in ab.QUANTITIES]
    ab.save(out/"metrics.csv",stats)
    table=""
    for q in ab.QUANTITIES:
        vals=[s["rms"] for s in stats if s["quantity"]==q]
        table+=f'<tr><th>{ab.LABELS[q]} ({"N" if q.endswith("T") else "N·m"})</th>'+''.join(f'<td>{x:.5g}</td>' for x in vals)+f'<td>{100*(1-vals[1]/vals[0]):+.1f}%</td></tr>'
    examples=""
    for n in ("A","B","C","check"):
        r=data[n]
        examples+=f'<tr><th>{n}</th><td>{r[(0.,0)]["near_M"]:.5f} → {r[(0.,1)]["near_M"]:.5f}</td><td>{r[(53.5,1)]["near_T"]:.4f}</td></tr>'
    charts=''.join(ab.plot(data,q,("check","A","B","C")) for q in ab.QUANTITIES)
    html=f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>F18 · 二次单元放缆时程对照</title><style>*{{box-sizing:border-box}}body{{max-width:1200px;margin:auto;padding:18px;font:16px/1.55 system-ui;color:#20323a}}
h1{{font-size:25px}}h2{{font-size:18px}}svg{{width:100%;min-width:650px;display:block}}svg text{{font:13px system-ui;fill:#374851}}.scroll{{overflow:auto}}
th,td{{padding:5px 10px;text-align:left;border-bottom:1px solid #ddd;white-space:nowrap}}a{{color:#11665a}}</style>
<h1>自由端弯缆：二次单元与原单元</h1><p>初始 3.25 m，2% 预伸长，固定导缆口、自由末端，无水动力与湿重，EA = 1000 N，EI = 1 N·m²。以 0.05 m/s 放缆；计算到 70 ms，在 10 ms 释放一个节点。</p>
<p><b style="color:#263f66">A 蓝实线：原单元细网格</b>　<b style="color:#b64a18">B 橙虚线：原单元粗网格</b>　<b style="color:#9d246a">C 品红实线：二次单元粗网格</b>　<b style="color:#008274">绿色点线：原单元再加密</b></p>
<p>粗网格 0.125 m / 12.5 µs；A 为 0.015625 m / 1.5625 µs；再加密为 0.0078125 m / 0.78125 µs。比较同一批材料，不按节点号对齐。近段初始距口 0–0.25 m，远段 0.25–0.75 m。</p>
<h2>释放后的 60 ms：相对 A 的均方根差</h2><div class="scroll"><table><tr><th>材料区间与测量量</th><th>B 对 A</th><th>C 对 A</th><th>再加密对 A</th><th>C 相比 B 的误差降幅</th></tr>{table}</table></div>
<h2>近口材料段的两个时刻</h2><div class="scroll"><table><tr><th>组别</th><th>拆前 → 拆后平均弯矩 (N·m)</th><th>释放后 53.5 ms 平均张力 (N)</th></tr>{examples}</table></div>{charts}
<p>弯矩为 EI 乘材料曲率的幅值，不是径向力或截面应力。旧单元按节点代表长度、端点半格零曲率积分；C 对单元内曲率直接积分。A 不是实缆真值。本次改变了单元表示及相应的释放映射，没有单独隔离两者的贡献。</p>
<p>C 按原二次曲线插结点。几何长度差 {diffs['geom_length_m']:.3g} m；材料动量跳量 {math.hypot(diffs['px'],diffs['py'],diffs['pz']):.3g} kg·m/s；
动能、轴向能、弯曲能差分别为 {diffs['kinetic_J']:.3g}、{diffs['axial_J']:.3g}、{diffs['bending_J']:.3g} J。轴向应变在两点重建，拆后不强制两段继承父段同一张力。</p>
<a href="quadratic_input.json">C 输入</a> · <a href="material_history.csv">同步时程</a> · <a href="metrics.csv">全部误差指标</a> · <a href="C/shape.csv">C 缆形</a> · <a href="split_budget.csv">拆边收支</a></html>"""
    (out/"report.html").write_text(html,encoding="utf8")


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    for key in ("baselines","out","exe"):p.add_argument(key,type=Path)
    opts=p.parse_args();main(opts.baselines,opts.out,opts.exe.resolve())
