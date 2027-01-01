"""Read-only engineering tools. The model never chooses project, run or approval IDs."""
import math

from dynamics_solver_backend import mysql_plans, storage, tension_evidence, verification_report
from dynamics_solver_backend.verification_assessment import TITLES, signature
from .planner import PlanError


HELP = {
    "study.trace": '【结构化】分析当前运行张力突变的原因、与速度、外载、能量或拆合节点的关系。'
                   '比较绝对变化最大的相邻保存帧。全程用 {}，用户明确给定区间才填 {"window_s":[起始秒,结束秒]}。'
                   '普通复核和设计新验证方案仍用 review_tension。',
    "study.report": '【结构化】查询、解释、准备下载当前运行已有的多轮综合验证报告、历轮结论、为何未达标。'
                    '全部用 {}，只问某一项填 {"topic":"peak"}（峰值）、steady（稳态）或 mesh（网格）。'
                    '不用于创建验证方案。',
    "study.plan": '【结构化】根据当前结果自主排查、决定优先验证什么、拆解步骤，或接着已有验证规划下一轮，'
                  '只读，不重启计算。参数 {}。用户明确列出想验证的主题并要求新方案时用 review_tension。',
    "study.history": '【结构化】列出本次运行已有的后台验证计划、各自的首轮状态，供用户选择打开。参数 {}。'
                     '不是求解任务列表，不生成新方案，不批准任何计划。',
}


def validate(tool, args):
    if tool not in HELP or not isinstance(args, dict):
        raise PlanError("需要结构化的分析参数")
    if not args:
        return
    if tool == "study.report" and set(args)=={"topic"} and args["topic"] in tuple(TITLES):
        return
    if tool == "study.trace" and set(args)=={"window_s"}:
        win = args["window_s"]
        if (isinstance(win, list) and len(win)==2 and all(type(v) in (int,float) and
                0 <= v < 1e100 and math.isfinite(v) for v in win) and win[0]<win[1]):
            return
    raise PlanError("参数不符合要求，请核对主题或起止时间（秒）")


def explain_trace(run, args):
    info = tension_evidence.trace(run, args.get("window_s"))
    a, b, peak = info["before"], info["after"], info["peak"]
    start, end = info["window_s"]
    lines = [f'{start:.7g}–{end:.7g} s 共 {info["frames"]} 帧，缆口保存帧最大值 '
             f'{peak["tension_N"]:.7g} N（{peak["time_s"]:.7g} s）。',
             f'相邻帧变化绝对值最大处：{a["time_s"]:.7g} → {b["time_s"]:.7g} s，'
             f'{a["tension_N"]:.7g} → {b["tension_N"]:.7g} N，变化 {info["change_N"]:+.7g} N。',
             *info["clues"], "同期变化仅是线索，不能证明因果。建议对照：", *info["checks"]]
    return dict(text="\n".join(lines), evidence=info)


def describe(report, topic=None):
    progress = report["progress"]
    lines = [f'综合验证 · {progress["round"]} 轮，已计算 {progress["spent"]} 组。'
             + verification_report.stop_reason(report)]
    selected = [f for f in report["findings"] if topic is None or f["topic"]==topic]
    if not selected and topic is not None:
        lines.append("该方案没有验证"+TITLES[topic]+"，不能从其他主题推断。")
    elif not selected:
        lines.append("没有可供判断的验证读数。")
    for f in selected:
        span = f'，0–{f["end_s"]:.7g} s' if f["end_s"] is not None else ""
        lines.append(f'{f["title"]}（第 {f["round"]} 轮{span}）· {f["label"]}：{f["message"]}')
        if f.get("next_check"):
            lines.append("建议："+f["next_check"])
    return "\n".join(lines)


def plan_first(revision, run, diagnostics):
    """Choose the next bounded experiment, not a chain of pre-approved writes."""
    from . import verification_study
    flags = {row["code"] for row in diagnostics["findings"]}
    metrics = diagnostics.get("metrics")
    blocked = flags & {"coverage", "loss", "penetration", "same_time"}
    if not metrics or blocked or metrics["peak_N"]<=0:
        why = [f["evidence"]+f["check"] for f in diagnostics["findings"] if f["code"] in blocked]
        return dict(stage="manual",text="\n".join([diagnostics["summary"], *why,
                    "先核实原始记录或物理条件，暂不安排补算。"]))
    if "sparse" in flags:
        topics = ["steady"]
        why = "保存时刻不足，先验证采样密度。"
    elif "terminal_max" in flags:
        topics = ["peak","steady"]
        why = "末帧仍在上升，先检查后续回落和尾段运动，共用一次延长计算。"
    elif "initial_max" in flags:
        return dict(stage="manual",text=diagnostics["summary"]+"\n首帧最大，先核对初始加载与预张力，不自动改动。")
    else:
        topics = ["peak","mesh"]
        why = "先核对时间采样，再用相同时间窗的独立网格对照，分开判断时间和空间影响。"
    args = dict(verify=topics)
    study = verification_study.generate(revision, run, diagnostics, args)
    result = dict(stage="propose" if study["comparisons"] else "manual",
                  topics=topics, text="1. 核对原运行："+why+"\n2. "+study["text"])
    if study["comparisons"]:
        result["text"] += "\n3. 核对批准后的结果，未通过的项目再单独评估；不得直接追加计算。"
        result["proposal"] = study
    else:
        result["text"] += "\n没有可安全执行的对照，请先核实上述限制。"
    return result


def plan_next(report):
    step, pending = report["progress"], report["incomplete"]
    result = dict(text=describe(report),stage="stop")
    if pending:
        if pending["state"] in ("pending","approved","executing","waiting","blocked"):
            result.update(stage="resume", existing=pending["plan_id"])
            result["text"] += "\n已有后续计划，请查看原计划，不重复创建。"
        return result
    if not step["options"]:
        result["text"] += "\n本次规划到此停止。"+("仍有待核对项，不能据此判定全部达标。" if report["unresolved"] else "")
        return result
    parent = report["rounds"][-1]
    result.update(stage="followup", followup=dict(plan_id=parent["plan_id"],digest=parent["digest"]))
    result["text"] += f'\n下一轮可用 {step["remaining"]} 组。仅建议以下独立对照，仍需审核：'
    for item in step["options"]:
        result["text"] += (f'\n{"、".join(item["targets"])}：{item["label"]} '
                           f'{item["previous"]:.7g} → {item["value"]:.7g} {item["unit"]}')
    return result


def history(roots):
    states = dict(pending="待审批", approved="已批准", executing="执行中", waiting="等待计算结果",
                  rejected="已拒绝", expired="已过期", blocked="已暂停", cancelled="已中止",
                  failed="失败", completed="已完成")
    choices = [dict(plan_id=p["plan_id"],digest=p["digest"],
                    label="、".join(TITLES[t] for t in p["recipe"]["topics"])+" · "+
                          states.get(p["state"],"未知状态")) for p in roots]
    text = [f"当前运行共 {len(choices)} 份独立验证计划（按创建时间倒序，显示首轮状态）。"]
    text.extend(f'{i}. {p["label"]}' for i,p in enumerate(choices,1))
    return dict(stage="choose",text="\n".join(text),choices=choices)


def inspect(service, source, tool, args):
    from . import result_review
    validate(tool, args)
    revision, run, diagnostics = result_review.bound_run(service, source)
    if tool == "study.trace":
        return explain_trace(run, args)
    roots = mysql_plans.verification_roots(service.identity, source)
    if tool == "study.history":
        return history(roots)
    if tool == "study.plan" and not roots:
        return plan_first(revision, run, diagnostics)
    if tool == "study.plan" and len(roots)>1:
        return history(roots)
    complete = [p for p in roots if p["state"]=="completed"]
    if len(complete)>1:
        return history(complete)
    if not complete:
        if tool == "study.plan":
            root = roots[0]
            return dict(stage="resume",existing=root["plan_id"],
                        text="已有验证计划尚未成功完成。请查看原计划及状态，不重新创建或派发。")
        return dict(text="当前运行还没有已完成的多轮验证报告，不能从其他运行借用结论。")
    report = verification_report.analyze(service, complete[0]["plan_id"])
    if report["baseline"]["ref"] != source:
        raise storage.Conflict("综合报告对应的原运行已变化")
    if tool == "study.plan":
        return plan_next(report)
    return dict(text=describe(report, args.get("topic")), download=dict(plan_id=complete[0]["plan_id"],
                digest=complete[0]["digest"],signature=signature(report)),
                findings=report["findings"], progress=report["progress"])
