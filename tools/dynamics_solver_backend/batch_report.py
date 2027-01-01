"""Read-only batch report from pinned runs. The renderer never executes model output."""
from html import escape
from itertools import zip_longest
import hashlib
import json
import math

from . import analysis, playback, result_diagnostics, verification_assessment
from .identity import AccessDenied


STATUS = {"completed":"已完成","failed":"失败","skipped":"跳过","cancelled":"已中止",
          "interrupted":"中断","timed_out":"超时","unconfirmed":"未确认","publish_pending":"等待发布",
          "running":"运行中","queued":"排队中","cancelling":"中止中"}


def read_run(service, row, records=None):
    cid = row["case_id"]
    revision = service.get_revision(cid,row["revision_id"])
    run, build = service.verified_results(cid,row["run_id"],revision)
    result = readings(revision,run,build)
    if records is not None and "peak" in result:
        records[row["run_id"]] = (playback.indexed(run),run,build)
    return result


def readings(revision,run,build):
    cfg = revision["config"]
    geometry = cfg.get("geometry",{})
    clock = cfg.get("time",{})
    flow = cfg.get("environment",{}).get("water",{}).get("current",{})
    details = dict(length=geometry.get("line_length"),ds=geometry.get("ds"),dt=clock.get("dt"),
                   flow=[0,0,0] if flow.get("kind")=="still" else flow.get("velocity") if flow.get("kind")=="constant" else None)
    def unavailable(reason):
        return dict(details,issue=reason,diagnostics=result_diagnostics.insufficient(reason))

    if run.final or not run.history:
        return unavailable("只有末帧或缺少时程，不统计峰值")
    idx = playback.indexed(run)
    if (run.summary.get("completed") is not True or not analysis.numeric(clock.get("t_end"))
            or not idx.times or not math.isclose(idx.times[-1],clock["t_end"],rel_tol=5e-6,abs_tol=1e-10)):
        return unavailable("未核实到指定终止时刻")
    details.update(frames=len(idx.times),start=idx.times[0],end=idx.times[-1])
    # Playback may fall back to the first edge when the fairlead field is missing.
    # Reports need a native reading at every saved time, including both event sides.
    if (not run.has_force or len(idx.times)<2 or len(idx.history)!=len(idx.times)
            or any(not f or t!=f["time_s"] or not analysis.numeric(f["fairlead_tension"])
                   or not p or p[0]!=f["fairlead_tension"]
                   for t,p,f in zip_longest(idx.times,idx.history,run.timeline()))):
        return unavailable("缆口张力保存帧不足或缺失")
    i = max(range(len(idx.times)),key=lambda j:idx.history[j][0])
    details["diagnostics"] = result_diagnostics.inspect(idx,i)
    details.update(peak=idx.history[i][0],peak_s=idx.times[i],final=idx.history[-1][0],
                   tip_z=idx.history[-1][1],tip_x=idx.history[-1][2],tip_y=idx.history[-1][3],
                   boundary=i in (0,len(idx.times)-1))
    tension = idx.ranges["edges"].get("tension")
    if tension and tension["missing"]==0:
        j = idx.extrema["edges"]["tension"]["high"]
        details.update(edge_peak=tension["high"],edge_peak_s=idx.times[j])
    details["sampling"] = hashlib.sha256(json.dumps([build,idx.times]).encode()).hexdigest()
    return details


def _contrasts(axes, rows):
    """Only compare complete slices of a Cartesian scan, in the approved order."""
    if not axes or not all(isinstance(r["values"],list) and len(r["values"])==len(axes) for r in rows):
        return []
    result = []
    for j,axis in enumerate(axes):
        if len(axis["values"])<2:
            continue
        groups = {}
        for row in rows:
            fixed = tuple(v for i,v in enumerate(row["values"]) if i!=j)
            groups.setdefault(fixed,[]).append(row)
        for group in groups.values():
            if ([r["values"][j] for r in group]!=axis["values"] or any("peak" not in r for r in group)
                    or len({r["sampling"] for r in group})!=1):
                continue
            first,last = group[0],group[-1]
            result.append(dict(axis=axis["key"],groups=[r["number"] for r in group],
                               peaks=[r["peak"] for r in group],delta=last["peak"]-first["peak"]))
    return result


def mesh_peaks(study, rows, contrasts):
    """Compare the same set of saved frames, not interpolated histories or integrator substeps."""
    grids = study["grids"]
    result = dict(status="insufficient", tolerance_N=study["tolerance_N"],
                  message="各档未全部完成或保存时刻、求解器、网格不一致，证据不足。")
    if (len(contrasts) != 1 or contrasts[0]["axis"] != "geometry.ds"
            or not 2 <= len(grids) == len(rows) <= 3
            or any(r.get("ds") != g["ds_m"] for r,g in zip(rows,grids))
            or any(a["segments"] >= b["segments"] for a,b in zip(grids,grids[1:]))):
        return result
    diffs = [abs(b["peak"]-a["peak"]) for a,b in zip(rows, rows[1:])]
    limit = study["tolerance_N"]
    status = "measured" if limit is None else "passed" if diffs[-1] <= limit else "exceeded"
    message = (f"最细两档缆口张力保存帧峰值绝对差 {diffs[-1]:.7g} N。" +
               ("未设容差。" if limit is None else
                ("满足" if status == "passed" else "超出") + f"指定上限 {limit:.7g} N。"))
    if len(diffs) == 2:
        message += f"前两档差值 {diffs[0]:.7g} N。"
    return dict(result, status=status, message=message, differences_N=diffs, finest_abs_delta_N=diffs[-1])


def analyze(service, batch):
    rows = []
    records = {} if "verification" in batch else None
    for i,src in enumerate(batch["rows"],1):
        # Do not trust old manifest metrics after a file has changed or disappeared.
        row = {k:src.get(k) for k in ("name","case_id","revision_id","run_id","status","values","note")}
        row["number"] = i
        if src["status"]!="completed":
            row["issue"] = src.get("error") or STATUS.get(src["status"],src["status"])
        else:
            try:
                row.update(read_run(service,row,records))
            except AccessDenied:
                raise
            except (FileNotFoundError,ValueError,KeyError,IndexError,TypeError):
                row["issue"] = "输入版本或输出文件未通过核对"
        row.setdefault("diagnostics",result_diagnostics.insufficient())
        rows.append(row)
    valid = [r for r in rows if "peak" in r]
    summary = [f'共 {len(rows)} 组，完成 {sum(r["status"]=="completed" for r in rows)} 组，'
               f'有完整张力时程 {len(valid)} 组。']
    if len(valid)!=len(rows):
        summary.append("存在失败、未确认或缺项，不能对全部组合给出结论。")
    if len(valid)>1 and len({r["sampling"] for r in valid})==1:
        low = min(valid,key=lambda r:r["peak"])
        high = max(valid,key=lambda r:r["peak"])
        scope = "仅在可核对组中" if len(valid)<len(rows) else "本批次中"
        summary.append(f'{scope}，保存帧峰值从第 {low["number"]} 组的 {low["peak"]:.7g} N 到'
                       f'第 {high["number"]} 组的 {high["peak"]:.7g} N，极差 {high["peak"]-low["peak"]:.7g} N。')
        if rows[0] in valid:
            for row in valid:
                row["delta"] = row["peak"]-rows[0]["peak"]
    elif len(valid)>1:
        summary.append("保存时刻或求解器版本不一致，仅列各自读数，不作统一排名和差值。")
    if any(r.get("boundary") for r in valid):
        summary.append("部分最大值位于首帧或末帧，未必是局部波峰。")
    axes = batch.get("axes",[])
    result = dict(batch_id=batch["batch_id"], name=batch["name"], mode=batch["mode"], sources=batch["sources"],
                  axes=axes, status=batch["status"], rows=rows, contrasts=_contrasts(axes,rows))
    if "mesh_study" in batch:
        study = batch["mesh_study"]
        result["mesh"] = mesh_peaks(study, rows, result["contrasts"])
        summary.append(result["mesh"]["message"])
        summary.append("实际间距（粗到细）："+"、".join(f'{g["actual_m"]:.8g} m' for g in study["grids"])+"。")
    if "verification" in batch:
        result["verification"] = batch["verification"]
        summary.append("各组相对原运行只改一项，原运行不在本批次内。")
        step = {}
        result["assessment"] = verification_assessment.review(service,batch,records,read_run,step)
        if step:
            result["next_round"] = step
        result["contrasts"] = []
    notes = [f"第 {r['number']} 组："+result_diagnostics.describe(r["diagnostics"])
             for r in rows if r["diagnostics"]["status"]!="observed"]
    return dict(result, summary="".join(summary), diagnosis="\n".join(notes))


def render(data):
    def value(x):
        return "缺项" if x is None else escape(f"{x:.8g}" if analysis.numeric(x) else str(x))

    def origin(row):
        return " / ".join(value(row.get(k)) for k in ("case_id","revision_id","run_id") if k in row)

    cols = ("peak","peak_s","delta","final","edge_peak","edge_peak_s","tip_x","tip_y","tip_z")
    readings, inputs = [], []
    for r in data["rows"]:
        issue = "；".join(str(x) for x in (r.get("issue"),r["note"],"首末帧最大" if r.get("boundary") else "") if x)
        label = value(r["name"]) if data["mode"]=="scan" else f'{r["number"]}. {value(r["name"])}'
        numbers = "".join("<td>"+value(r.get(k))+"</td>" for k in cols)
        readings.append(f'<tr><th>{label}</th><td>{value(STATUS.get(r["status"],r["status"]))}</td>{numbers}'
                        f'<td>{value(issue or "读数已核对")}</td></tr>')
        inputs.append(f'<tr><th>{label}</th><td>{value(r.get("length"))} / {value(r.get("ds"))} / {value(r.get("dt"))}</td>'
                      f'<td>{value(r.get("flow"))}</td><td>{value(r.get("start"))} 至 {value(r.get("end"))} · '
                      f'{value(r.get("frames"))} 帧</td><td><code>{origin(r)}</code></td></tr>')
    axes = "；".join(value(a["key"])+" = "+value(a["values"]) for a in data["axes"])
    sources = "<br>".join(origin(r) for r in data["sources"])
    if data.get("verification"):
        sources += "<br>原运行："+value(data["verification"]["run_id"])+"<br>验证计划："+value(data["verification"]["plan_id"])
    assessment = ""
    if data.get("assessment"):
        assessment = '<h2>验证判读</h2>'
        for item in data["assessment"]:
            assessment += (f'<h3>{value(item["title"])} · {value(item["label"])}</h3>'
                           f'<p>{value(item["message"])}</p>')
            if item["next_check"]:
                assessment += f'<p>建议：{value(item["next_check"])}</p>'
        assessment += '<p>只针对本次保存帧及指定指标。未自动追加计算，新对照需另行审批。</p>'
    if data.get("next_round"):
        step = data["next_round"]
        assessment += (f'<h2>验证进度 · 第 {value(step["round"])} / {value(step["max_rounds"])} 轮</h2>'
                       f'<p>累计新增 {value(step["spent"])} / {value(step["max_runs"])} 次计算。'
                       f'{value(step.get("reason","下一轮建议须单独审批。"))}</p>')
        for change in step["options"]:
            assessment += (f'<p>{value("、".join(change["targets"]))}：{value(change["label"])} '
                           f'{value(change["previous"])} → {value(change["value"])} {value(change["unit"])}。</p>')
        assessment += "".join("<p>"+value(note)+"</p>" for note in step["notes"])
    contrasts = ""
    if data["contrasts"]:
        titles = {"geometry.ds":"网格尺寸","geometry.line_length":"缆长","time.dt":"时间步","time.t_end":"计算时长",
                  **{"environment.water.current.velocity."+str(i):"来流 "+a for i,a in enumerate("XYZ")}}
        items = []
        for c in data["contrasts"]:
            title = value(titles.get(c["axis"],c["axis"]))
            groups = " → ".join(map(str,c["groups"]))
            peaks = " → ".join(map(value,c["peaks"]))
            items.append(f'<tr><th>{title}</th><td>{groups}</td><td>{peaks}</td><td>{c["delta"]:+.7g}</td></tr>')
        contrasts = ('<h2>固定其他扫描参数后的对照</h2><p>按批准的取值顺序排列，只列组别完整、保存时刻相同的对照。'
                     '末组减首组指该行最后一组的峰值减去第一组的峰值。</p><div><table><thead><tr>'
                     '<th>变化参数</th><th>组号</th><th>缆口峰值 N</th><th>末组减首组 N</th></tr></thead>'
                     '<tbody>'+''.join(items)+'</tbody></table></div>')
    return f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<title>freedof CableSim · 批次分析 · {value(data["name"])}</title><style>
body{{font:15px/1.65 system-ui,sans-serif;color:#20353b;margin:auto;max-width:1280px;padding:28px}}
h1{{font-size:24px}}h2{{font-size:18px;margin-top:28px}}p{{max-width:86ch}}
section{{border-left:4px solid #087667;padding:12px;background:#eff8f6}}div{{overflow:auto}}
table{{width:100%;border-collapse:collapse;font-size:14px;font-variant-numeric:tabular-nums}}
th,td{{padding:9px;text-align:left;border-bottom:1px solid #d9e4e6;min-width:70px}}
th{{min-width:100px}}thead{{background:#e8eff3}}code{{overflow-wrap:anywhere;font-size:12px}}
body,th{{overflow-wrap:anywhere}}@media print{{body{{padding:0}}td,th{{min-width:0;font-size:10px}}div{{overflow:visible}}}}
</style><h1>freedof CableSim · 批次分析 · {value(data["name"])}</h1>
<p>批次 {value(data["batch_id"])} · {value(STATUS.get(data["status"],data["status"]))}</p>
<section>{value(data["summary"])}</section>{assessment}
<h2>主动复核</h2><p>{value(data.get("diagnosis") or "无额外提示，不代表已收敛或满足强度要求。").replace(chr(10),"<br>")}</p>
<h2>缆口张力与末端位置</h2>
<div><table><thead><tr><th>组别与输入</th><th>状态</th><th>缆口峰值 N</th><th>峰时 s</th>
<th>相对首组 N</th><th>缆口末帧 N</th><th>单元峰值 N</th><th>峰时 s</th>
<th>末端 X (m)</th><th>末端 Y (m)</th><th>末端 Z (m)</th><th>核对与缺项</th></tr></thead>
<tbody>{''.join(readings)}</tbody></table></div>
<p>两类峰值分别取全程保存帧的最大缆口张力、所有单元输出张力的最大值，列首次达到的时刻，不代表积分步峰值。
末端位置取末帧。首组仅为缆口峰值差的参照。
缺项不填零；不推断单一参数的因果关系，不作网格收敛或工程合格判定。</p>
{contrasts}<h2>输入与运行追溯</h2><p>{axes or "已保存工况"}<br>来源工况 / 版本：<br><code>{sources}</code></p>
<div><table><thead><tr><th>组别</th><th>缆长 m / 网格 m / 步长 s</th><th>来流 [X,Y,Z] m/s</th>
<th>窗口 s · 保存帧</th><th>工况 / 版本 / 运行</th></tr></thead><tbody>{''.join(inputs)}</tbody></table></div></html>"""
