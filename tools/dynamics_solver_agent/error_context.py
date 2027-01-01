"""Local explanations. A failure reference is not a command or permission to retry."""
from dynamics_solver_backend import AccessDenied, storage
from . import tracking
from .planner import PlanError


# Use public codes rather than persisting exception text, a request or a model reply.
ISSUES = {
    "scale_mismatch": "参数修改在倍率核对时被拦下。助手提议的倍数与原话里能核实的倍数不一致，"
                      "不是求解器不收敛。草稿未修改。请先查原值，再写明目标值和单位，或明确改为原值的几倍。",
    "quantity": "参数修改未通过数值或单位核对，草稿未修改。请给出参数名、目标数值和单位，避免把毫秒当成秒。",
    "flow_direction": "来流是有方向的速度。未能核实方向和分量，草稿未修改。请指定方向及速度，或分别给出 X、Y、Z 分量。",
    "nonpositive": "长度、网格间距、时间或输出间隔出现非正值，未修改草稿。请核对数值、单位和正负号。",
    "model_timeout": "模型在规定时间内没有完成工具选择。超时的是助手请求，不是缆索求解器。"
                     "这次请求未执行操作。无法仅凭超时区分网络延迟和模型排队，请按原诊断号核查请求耗时。",
    "model_auth": "模型服务拒绝了工具选择请求，未执行操作。请由管理员核对模型授权，这与工程成员权限不同。",
    "model_limit": "模型服务限流，助手未执行操作。请核对模型配额和并发使用情况。",
    "model_service": "助手未能从模型服务取得可用回复，未执行操作。请按诊断号核对连接和服务状态。",
    "model_format": "模型回复不符合工具调用格式，未执行操作。请按诊断号核对模型与协议配置。",
    "selection": "模型没有选出本轮允许的唯一工具，未执行操作。请明确目标对象和一个操作。",
    "permission": "上一步没有通过权限核对。请核对当前账号和工程授权；恢复对话不会授予新权限。",
    "stale": "上一步引用已失效或与当前状态冲突。请重新打开目标工况并核对版本，不能沿用旧确认。",
    "preview": "上一步在生成或核对操作提议时停止，未取得有效提议。请检查上一条提示中的参数、对象和单位。",
    "confirmation": "未能确认上一步的执行结果。可能是回执未返回，不能据此认定没有执行。请先查原计划、任务或工况版本，避免重复提交。",
    "blocked": "上一步被操作范围检查拦截，未执行操作。请核对上条提示中的模型组合与支持范围，不要擅自更换物理条件。",
}

REASONS = {
    "step_limit": "求解器达到最大步数上限时仍未完成目标时段。请核对最大步数、主时间步和结束时间。"
                  "即使按主时间步估算刚好够，跨事件或速度曲线分段也可能把一步分成多步。不能据此认定迭代不收敛。",
    "nonconvergence": "求解器在某一步未达到迭代收敛要求。请检查失败前后的载荷变化、时间步和残差记录；仅凭这条记录不能断定材料有误。",
    "nonfinite": "求解器检测到非有限数值，停止前的数值也可能不可靠。请核对报错位置、网格长度、材料单位和时间步。",
    "service_interrupted": "计算服务中断。请核对执行机和原运行回执，这不是已证实的数值不收敛。",
    "setup_failed": "准备运行输入或启动求解器失败，请核对输入版本与计算环境。",
    "output_invalid": "运行文件未通过校验。请先核对原始输出及存储状态，不能据此认定求解器发散。",
    "timed_out": "计算超过运行时限，和模型请求超时是两件事。请核对最后进度和运行时限。",
    "failed": "已确认失败，但现有证据不足以确定根因。请查看这次运行的原始日志。",
}


def validate(issue):
    if isinstance(issue, str) and issue in ISSUES:
        return
    if isinstance(issue, dict) and set(issue) in ({"task_id","step_id","run_id"},
                                                 {"case_id","revision_id","run_id"}):
        for value in issue.values():
            storage.checked_id(value)
        return
    raise PlanError("请重新选择失败的操作或计算，不接受日志、命令或审批。")


def _failure(service, item, attempt):
    reason = tracking.reason(item, item["status"])
    if reason == "failed" and "non-finite state:" in (item.get("error") or ""):
        reason = "nonfinite"
    if reason == "step_limit" and attempt.get("case_id") and attempt.get("revision_id"):
        # The attempt's pinned input, never the editor or the latest revision.
        config = service.get_revision(attempt["case_id"], attempt["revision_id"])["config"]
        timing = config.get("time", {})
        dt, end, limit = (timing.get(k) for k in ("dt","t_end","max_steps"))
        if all(type(x) in (int,float) and x > 0 for x in (dt,end,limit)):
            return (f"原运行的主时间步为 {dt:g} s，最多 {limit:g} 步，目标结束时间 {end:g} s。"
                    f"即使每步都走满，也只能推进 {limit*dt:g} s。"+REASONS[reason])
    return REASONS.get(reason, REASONS["failed"])


def _task(service, project, task_id, *, issue=None, plan=None):
    task = service.get_task(task_id)
    if task["project_id"] != project:
        raise AccessDenied("任务与当前工程不一致。")
    steps = task["steps"]
    if issue:
        steps = [s for s in steps if s["step_id"] == issue["step_id"]]
    if len(steps) != 1:
        return "请先在任务详情中明确失败的子任务，再查看失败原因。"
    step = steps[0]
    attempt = (step["attempts"] or [{}])[-1]
    if issue and attempt.get("run_id") != issue["run_id"]:
        raise storage.Conflict("任务已产生其他尝试，请重新查询状态。")
    if plan:
        receipt = plan["receipt"]
        if (not receipt.get("run_id") or any(receipt.get(k) != attempt.get(k)
                for k in ("case_id","revision_id","run_id"))):
            return "当前尝试与批准计划的原运行无法对应，请先核对任务详情。"
    if step.get("live_status", step["status"]) not in ("failed","timed_out"):
        return "对应任务目前没有已确认的失败记录，请先查看任务状态。"
    return "任务 "+task_id[:8]+" · 运行 "+attempt["run_id"][:8]+"："+_failure(service, step, attempt)


def explain(service, project, issue, working):
    if issue is not None:
        validate(issue)
        if isinstance(issue, str):
            return ISSUES[issue]
        if "task_id" in issue:
            return _task(service, project, issue["task_id"], issue=issue)
        cid = issue["case_id"]
        if service.get_case(cid)["project_id"] != project:
            raise AccessDenied("工况与当前工程不一致。")
        run = service.get_run_status(cid, issue["run_id"])
        if any(run.get(k) != v for k,v in issue.items()) or run["status"] not in ("failed","timed_out"):
            raise storage.Conflict("无法核对原失败运行，请重新打开运行记录。")
        return "运行 "+issue["run_id"][:8]+"："+_failure(service, run, run)
    from . import working_context
    plan = working_context.resolve(service, project, working)
    if not plan.get("task_id"):
        return working_context.pending(plan)
    return _task(service, project, plan["task_id"], plan=plan)
