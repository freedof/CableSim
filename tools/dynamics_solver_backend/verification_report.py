"""Read-only, evidence-bound report for a chain of approved verification jobs."""
from copy import deepcopy
from html import escape

from . import batch_inputs, batch_report, mysql_plans, storage
from . import verification_assessment as assessment, verification_rounds as rounds


def verified_round(service, plan):
    """Re-read the registered attempts and published files, not the cached readings."""
    receipt = plan["receipt"]
    if plan["state"] != "completed" or plan["decision"] != "approve":
        raise storage.Conflict("只能核对已批准且完成的验证轮次")
    batch = batch_inputs.registered_batch(service.get_task(plan["task_id"]), deepcopy(receipt["batch"]))
    report = batch_report.analyze(service, batch)
    if (batch["status"] != "completed" or report["verification"]["plan_id"] != plan["plan_id"]
            or assessment.signature(report) != receipt["report_digest"]
            or not report.get("next_round") or report["next_round"] != receipt["next_round"]
            or report["assessment"] != receipt["analysis"]["items"]
            or any("peak" not in row for row in report["rows"])):
        raise storage.Conflict("验证任务、已发布结果或判据发生变化，无法复用该轮证据")
    return report


def _chain(identity, pid):
    # A history page can be opened at any round. Do not rely on its sort order or page size.
    seen = set()

    def fetch(key):
        if key in seen or len(seen) >= rounds.MAX_ROUNDS:
            raise storage.Conflict("验证轮次循环或超出上限")
        seen.add(key)
        return mysql_plans.read_verification(identity, key)

    plans = [fetch(pid)]
    if plans[0]["state"] != "completed":
        raise storage.Conflict("请从已完成的验证计划导出综合报告")
    while "chain" in plans[0]["recipe"]:
        plans.insert(0, fetch(plans[0]["recipe"]["chain"]["plan_id"]))
    while plans[-1]["receipt"].get("next_plan_id"):
        plans.append(fetch(plans[-1]["receipt"]["next_plan_id"]))
    for parent, child in zip(plans, plans[1:]):
        if parent["receipt"].get("next_plan_id") != child["plan_id"] or "chain" not in child["recipe"]:
            raise storage.Conflict("计划之间缺少双向关联")
        rounds.check_parent(parent, child["recipe"])
    return plans


def _reading(row):
    return {k: row[k] for k in ("frames", "start", "end", "peak", "peak_s", "boundary", "tip_z", "dt", "ds")}


def _compile(service, plans):
    root = plans[0]["recipe"]
    source = root["source"]
    base = batch_report.read_run(service, source)
    if "peak" not in base:
        raise storage.Conflict("基准运行缺少可核对的张力时程")
    baseline = dict(_reading(base), ref=source, length=base["length"], flow=base["flow"])
    history, prior, latest = [], [], {}
    run_ids = {source["run_id"]}
    incomplete = None
    for number, plan in enumerate(plans, 1):
        spec, receipt = plan["recipe"], plan["receipt"]
        chain = spec.get("chain", {})
        if (chain.get("round", 1) != number or chain.get("prior", []) != prior
                or spec["topics"] != root["topics"] or spec["runs"] != len(spec["variants"])):
            raise storage.Conflict("轮次或已复用的对照记录不一致")
        if plan["state"] != "completed":
            incomplete = dict(round=number, state=plan["state"], plan_id=plan["plan_id"])
            break
        report = verified_round(service, plan)
        step = report["next_round"]
        if (step["round"] != number or step["spent"] != len(prior) + len(report["rows"])
                or step["spent"] > rounds.MAX_RUNS or len(report["rows"]) != spec["runs"]):
            raise storage.Conflict("验证轮次与实际计算组数不一致")
        rows = []
        for variant, row in zip(spec["variants"], report["rows"]):
            ref = dict(project=receipt["project_id"], case_id=row["case_id"],
                       revision_id=row["revision_id"], run_id=row["run_id"])
            if ref["run_id"] in run_ids:
                raise storage.Conflict("同一次运行不能重复计入验证")
            run_ids.add(ref["run_id"])
            if number < len(plans):
                meta = service.run_input_metadata(ref["project"], ref["case_id"], ref["revision_id"], ref["run_id"])
                prior.append(dict(ref=ref, variant=variant, signature=assessment.signature(meta)))
            rows.append(dict(_reading(row), ref=ref, variant=variant, code=f'{number}.{row["number"]}'))
        history.append(dict(round=number, plan_id=plan["plan_id"], task_id=plan["task_id"],
                            batch_id=report["batch_id"], digest=plan["digest"], rows=rows,
                            assessment=report["assessment"], next_round=step))
        for item in report["assessment"]:
            topic = item["topic"]
            if topic not in root["topics"] or topic not in assessment.TITLES:
                raise storage.Conflict("判读主题与原验证方案不符")
            # A skipped repeat is not new evidence. Preserve the actual observation window.
            if item["status"] != "omitted" or topic not in latest:
                used = [r for r in rows if item["title"] in r["variant"]["targets"]]
                latest[topic] = dict(item, round=number, groups=[r["code"] for r in used],
                                     end_s=used[0]["end"] if used else None)
    findings = [latest[t] for t in root["topics"]]
    unresolved = [f["topic"] for f in findings if f["status"] != "within"]
    return dict(project=root["project"], name=root["name"], solver_build=root["solver_build"],
                baseline=baseline, rounds=history, findings=findings, unresolved=unresolved,
                progress=history[-1]["next_round"], incomplete=incomplete)


def analyze(service, pid):
    try:
        plans = _chain(service.identity, pid)
        data = _compile(service, plans)
        # A grant, an approval, or the next link may have changed during file reads.
        for old in plans:
            now = mysql_plans.read_verification(service.identity, old["plan_id"])
            if any(now[k] != old[k] for k in ("state", "digest", "receipt", "task_id", "updated")):
                raise storage.Conflict("导出时计划已变化，请刷新后重试")
        return data
    except (KeyError, IndexError, TypeError) as exc:
        raise storage.Conflict("验证记录不完整，无法生成综合报告") from exc


def _num(value):
    return "未记录" if value is None else f"{value:.7g}"


def stop_reason(data):
    pending = data["incomplete"]
    if pending:
        states = dict(pending="待审批", approved="已批准", executing="执行中", waiting="等待计算结果",
                      rejected="已拒绝", expired="已过期", blocked="已暂停", cancelled="已中止", failed="失败")
        return f'第 {pending["round"]} 轮{states.get(pending["state"], "未完成")}，未计入下列读数。'
    return data["progress"].get("reason") or "已有后续验证建议，尚未创建下一轮计划。"


def _finding(item):
    label, topic = item["label"], item["topic"]
    scope = "、".join(item["groups"])
    if scope:
        scope = f' · 对照 {scope} · 0–{_num(item["end_s"])} s'
    status = item["status"]
    if topic == "steady" and item.get("metrics"):
        if status == "exceeded":
            failures = "、".join(assessment.CRITERIA[topic][k][0] for k in item["failed"])
            message = f"未达到稳态判据。{failures}超限，详见下方连续尾窗。"
        elif status == "within":
            message = "连续两个尾窗的三项指标均在指定上限内。"
        else:
            message = "已记录连续尾窗，但没有指定稳态上限。"
    else:
        message = item["message"]
    return (f'<article class="{escape(status)}"><h3>{escape(item["title"])}'
            f'<b>{escape(label)}</b></h3><small>第 {item["round"]} 轮{escape(scope)}</small>'
            f'<p>{escape(message)}</p></article>')


def _table(columns, rows):
    header = "".join(f"<th>{escape(c)}</th>" for c in columns)
    body = "".join("<tr>" + "".join(f'<td data-label="{escape(label)}">{v}</td>'
                                    for label, v in zip(columns, row)) + "</tr>" for row in rows)
    return f'<div class="scroll"><table><thead><tr>{header}</tr></thead><tbody>{body}</tbody></table></div>'


def _measurements(data):
    base = data["baseline"]
    records = [("基准", "原始运行", base)]
    for entry in data["rounds"]:
        for row in entry["rows"]:
            v = row["variant"]
            change = f'{v["label"]} {_num(v["old"])} → {_num(v["value"])} {v["unit"]}'
            if "segments" in v:
                change += f'（{v["segments"]} 段，实际 {_num(v["actual_m"])} m）'
            records.append((row["code"], change, row))
    rows = []
    for code, change, r in records:
        when = _num(r["peak_s"])
        if r["boundary"]:
            when += " · 首帧" if r["peak_s"] == r["start"] else " · 末帧"
        rows.append((escape(code), escape(change), _num(r["end"]), str(r["frames"]),
                     _num(r["peak"]), when, _num(r["tip_z"])))
    return _table(["组别", "相对基准的唯一改动", "终点 / s", "帧数", "最大张力 / N", "出现时间 / s", "末端终值 z / m"], rows)


def _windows(data):
    rows = []
    for entry in data["rounds"]:
        for item in entry["assessment"]:
            for w in item.get("windows", []):
                cells = []
                for k in assessment.CRITERIA["steady"]:
                    limit = item.get("limits", {}).get(k)
                    value = _num(w[k])
                    if limit is not None and w[k] > limit:
                        value = f'<strong>{value} ↑</strong>'
                    cells.append(value)
                rows.append((f'第 {entry["round"]} 轮', f'{_num(w["start_s"])}–{_num(w["end_s"])}', *cells))
    if not rows:
        return ""
    latest = next(i for i in data["findings"] if i["topic"] == "steady")
    # The final round might lack complete windows. Show the approved limits from measured rounds.
    limits = next((i["limits"] for step in data["rounds"] for i in step["assessment"]
                   if i["topic"] == "steady" and "limits" in i), None)
    if limits:
        rows.insert(0, ("指定上限", "每个尾窗", *(_num(limits[k]) for k in assessment.CRITERIA["steady"])))
    note = "↑ 表示超限。连续两窗均满足全部上限才达标。" if limits else "未设上限，只列实测读数。"
    if not latest.get("windows"):
        note += "最近一次判读缺少完整窗口，不引用前轮读数判定本轮稳态。"
    return ("<h2>稳态检查</h2><p>" + note + "</p>" +
            _table(["轮次", "时间窗 / s", "张力极差 / N", "末端净位移 / m", "全缆最大节点速度 / (m/s)"], rows))


def _trace(data):
    def origin(code, ref):
        return (escape(code), *(escape(str(ref[k])) for k in ("project", "case_id", "revision_id", "run_id")))
    rows = [origin("基准", data["baseline"]["ref"])]
    links = []
    for entry in data["rounds"]:
        rows.extend(origin(row["code"], row["ref"]) for row in entry["rows"])
        checks = "".join(f'<li><b>{escape(i["title"])} · {escape(i["label"])}：</b>{escape(i["message"])}</li>'
                         for i in entry["assessment"])
        links.append(f'<h3>第 {entry["round"]} 轮</h3><ul>{checks}</ul>计划 {escape(entry["plan_id"])} · '
                     f'任务 {escape(entry["task_id"])} · 批次 {escape(entry["batch_id"])}'
                     f'<br>审批摘要 {escape(entry["digest"])}')
    return ('<details><summary>追溯各轮判读、工况版本和批准记录</summary><div class="trace">求解器版本摘要 ' +
            escape(str(data["solver_build"])) + _table(["组别", "工程", "工况", "版本", "运行"], rows) +
            "".join(links) + "</div></details>")


_STYLE = """
*{box-sizing:border-box}body{margin:0;background:#fff;color:#192d33;font:15px/1.6 'Microsoft YaHei',sans-serif}
main{max-width:1120px;margin:auto;padding:34px 32px;overflow-wrap:anywhere}header{border-top:5px solid #087668;padding:18px 0 16px;border-bottom:1px solid #cddad9}
h1,h2,h3,p{margin:0}h1{font-size:28px;margin:4px 0}h2{font-size:20px;margin:26px 0 6px}h3{font-size:16px}
small,section>p,header p{color:#475f67;font-size:14px}.lead{color:#07665e;font-weight:bold}
.findings{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(265px,100%),1fr));gap:22px;margin-top:14px}
article{border-top:2px solid var(--accent,#536875);padding-top:10px}article b{float:right;color:var(--accent,#536875);font-size:14px}
article p{margin-top:6px}.within{--accent:#06745e}.exceeded{--accent:#b53f20}.insufficient{--accent:#935600}
.scroll{overflow:auto;margin:12px 0}table{border-collapse:collapse;font-variant-numeric:tabular-nums;width:100%;font-size:14px;white-space:nowrap}
td,th{padding:8px 12px;text-align:right;border-bottom:1px solid #dae5e4}td:first-child,th:first-child,td:nth-child(2),th:nth-child(2){text-align:left}
th{color:#38535b;background:#eef5f4}tbody tr:first-child{font-weight:bold}strong{color:#b53f20}
li{margin-bottom:6px}ul{padding-left:22px}details{border-top:1px solid #cddad9;margin-top:26px;padding:12px 0}
summary{cursor:pointer;font-weight:bold;color:#066a61}.trace,.trace table{font-size:12px}.trace{margin-top:14px}.trace table{white-space:normal;table-layout:fixed}.trace th:first-child{width:56px}
.trace td,.trace th{text-align:left;padding:6px}.trace h3{margin:12px 0 2px;font-size:14px}
@media screen and (max-width:960px){
main{padding:18px 16px}.findings{gap:15px}h1{font-size:23px}
table,tbody,tr{display:block}thead{position:absolute;clip-path:inset(50%);width:1px;height:1px;overflow:hidden}
tr{margin-bottom:12px;border-bottom:1px solid #cddad9}
td,.trace td,td:first-child,td:nth-child(2){display:grid;grid-template-columns:42% 1fr;gap:8px;white-space:normal;
padding:4px 6px;border:none;text-align:right;overflow-wrap:anywhere}
td:first-child{background:#eef5f4;font-weight:bold}td:before{content:attr(data-label);text-align:left;color:#475f67}
}
@media print{main{padding:0}article,tr{break-inside:avoid}h2{break-after:avoid}.scroll{overflow:visible}table,body{font-size:10px}td,th{padding:5px 3px}table{white-space:normal}}
"""


def render(data):
    base, progress = data["baseline"], data["progress"]
    context = f'缆长 {_num(base["length"])} m · 基准网格 {_num(base["ds"])} m · 时间步 {_num(base["dt"])} s'
    if base.get("flow") is not None:
        context += ' · 来流 (x, y, z) = (' + ", ".join(map(_num, base["flow"])) + ') m/s'
    cards = "".join(_finding(item) for item in data["findings"])
    open_items = [item for item in data["findings"] if item["topic"] in data["unresolved"]]
    notes = "".join(f'<li><b>{escape(item["title"])}：</b>{escape(item["next_check"])}</li>' for item in open_items)
    follow = ("<h2>未解决问题与建议</h2><ul>" + notes + "</ul>" if notes else
              "<h2>验证范围</h2><p>本次指定的指标均达标，不能据此推断其他工况或整缆工程精度。</p>")
    return f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<title>freedof CableSim · 综合验证报告 · {escape(data["name"])}</title><style>{_STYLE}</style>
<main><header><p class="lead">{escape(data["project"])} · {escape(data["name"])}</p>
<h1>freedof CableSim · 综合验证报告</h1><p>{escape(context)}</p></header>
<section><h2>工程结论</h2><p>已完成 {progress["round"]} / {progress["max_rounds"]} 轮，新增
{progress["spent"]} / {progress["max_runs"]} 组计算（不含基准）。{escape(stop_reason(data))}</p>
<div class="findings">{cards}</div></section>
<section><h2>各轮参数与缆口张力</h2><p>组号表示轮次和组次。各组均从初始状态独立计算。
只列保存帧最大值，首帧或末帧的最大值不一定是完整波峰。网格收敛性只比较相同时间窗。</p>
{_measurements(data)}{_windows(data)}</section>
{follow}{_trace(data)}</main></html>"""
