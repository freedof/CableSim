"""Bounded decisions. The model may propose steps; only a verified receipt can pass a goal."""
import re
import time

from dynamics_solver_backend import analysis, storage
from . import context_builder, registry, tool_policy
from .planner import PlanError, number


QUERY = dict(quantity="fairlead_tension", operation="max", sampling="saved_frames")
MODEL_CALLS = 2
REVIEW_SECONDS = 600
REVIEW_ROUNDS = 3


def bind(built, request, previous=None):
    ctx = built["outbound"]
    if (not isinstance(request, dict) or set(request) != {"limit_N", "max_runs", "parent"}
            or not number(request["limit_N"]) or not 0 <= request["limit_N"] <= 1e12
            or type(request["max_runs"]) is not int or request["max_runs"] not in (1, 2)):
        raise PlanError("请指定非负的峰值上限（N）和 1 或 2 档计算")
    if "run_solver" not in ctx["allowed_actions"]:
        raise PlanError("峰值验收需要明确请求运行，以及当前工程的计算权限")
    if re.search(tool_policy.WINDOW, ctx["request"]):
        raise PlanError("这里仅核对全程保存帧的缆口峰值，不能替代逐步、局部或其他位置的读数")
    if not built["copy"] and ctx["dirty"]:
        raise PlanError("请先保存工况，再规划峰值验收")
    goal = dict(**QUERY, limit_N=request["limit_N"], max_runs=request["max_runs"],
                attempt=1, model_limit=MODEL_CALLS, review_seconds=REVIEW_SECONDS)
    if previous is not None:
        base, receipt = previous["recipe"], previous["receipt"]
        prior = base.get("goal", {})
        if (previous["plan_id"] != request["parent"] or previous["state"] != "completed"
                or previous["decision"] != "approve" or receipt.get("continuation")
                or receipt.get("review", {}).get("status") != "needs_approval"
                or prior.get("attempt") != 1 or prior.get("max_runs") != 2
                or request["max_runs"] != 2 or prior["limit_N"] != goal["limit_N"]
                or built["copy"] or "update_parameters" not in ctx["allowed_actions"]):
            raise PlanError("只能接续尚有额度的首档，保持原上限并明确调整参数")
        goal.update(attempt=2)
        # Internal IDs never enter the outbound prompt.
        built["parent"] = dict(plan_id=previous["plan_id"], digest=previous["digest"],
                               case_id=receipt["case_id"], revision_id=receipt["revision_id"],
                               candidate_digest=base["candidate_digest"])
    elif request["parent"] is not None:
        raise PlanError("请核对上一档审批记录")
    ctx["goal"] = goal
    if "get_tension_history" not in ctx["available_tools"]:
        ctx["available_tools"].append("get_tension_history")


def check_steps(plan, goal):
    steps = plan["steps"]
    names = [s["tool"] for s in steps]
    if goal["attempt"] == 2 and names[0] != "update_parameters":
        raise PlanError("第二档必须明确修改参数，不能重复计算第一档")
    if names[-2:] != ["run_solver", "get_tension_history"]:
        raise PlanError("峰值验收需要一次计算并提取全程缆口张力")


def propose(turn, model, verify):
    """One optional repair: append a missing read, never retry or extend a write."""
    built = turn.snapshot.built
    ctx = built["outbound"]
    goal = ctx["goal"]
    prefix = None
    for i in range(goal["model_limit"]):
        turn.check()
        turn.proposals += 1
        raw = model._complete(ctx, live=turn, streaming=turn.snapshot.data["stream"])
        turn.check()
        turn.emit("phase_changed", phase="checking")
        plan = context_builder.check_plan(raw, built)
        if "question" in plan:
            return plan
        steps = plan["steps"]
        if prefix is not None:
            if steps == prefix:
                raise PlanError("计划重复且没有补充峰值读取，已停止。未提交计算")
            if steps[:-1] != prefix:
                raise PlanError("补充读取时改变了原计划，已停止。未提交计算")
        if steps[-1]["tool"] != "run_solver":
            check_steps(plan, goal)
            return plan
        if i+1 < goal["model_limit"]:
            verify()
            prefix = steps
            ctx = dict(ctx, feedback=dict(previous_steps=prefix, missing="get_tension_history"))
            turn.emit("phase_changed", phase="repairing")
    raise PlanError("规划次数已用完，峰值读取仍缺失。未提交计算")


def review(goal, status, read, deadline, *, clock=time.time):
    """Advance only by observations. This loop has no write or submission callback."""
    trace = []
    def finish(state, reason):
        return dict(status=state, reason=reason, trace=trace, used_runs=goal["attempt"],
                    max_runs=goal["max_runs"], limit_N=goal["limit_N"])

    metric = None
    for _ in range(REVIEW_ROUNDS):
        if status != "completed":
            return finish("stopped", "原任务未成功，停止验收，不重试")
        if clock() >= deadline:
            return finish("timeout", "自动核对时限已到，保留原运行，不代表求解已中止")
        if metric is None:
            if "read" in trace:
                return finish("missing", "没有新的峰值证据，停止取数")
            trace.append("read")
            metric = read()
            continue
        if (not metric.get("complete") or not all(metric.get(k) == v for k,v in QUERY.items())
                or metric.get("window_s") is not None or metric.get("unit") != "N"
                or not number(metric.get("value")) or not number((metric.get("at") or {}).get("time_s"))
                or metric.get("valid_count", 0) < 2):
            return finish("missing", "全程保存帧证据不足，不能判定是否达标")
        trace.append("check")
        if metric["value"] <= goal["limit_N"]:
            return finish("passed", "已达标：缆口保存帧峰值未超过上限")
        if goal["attempt"] >= goal["max_runs"]:
            return finish("exhausted", "未达标：计算额度已用完，不再补算")
        return finish("needs_approval", "未达标：请指定下一档参数并另行审批，未提交第二档")
    return finish("stopped", "核对轮数已用完")


def collect(service, row, progress):
    spec = row["recipe"]
    goal = spec["goal"]
    def read():
        cid, rev = progress["case_id"], progress["revision_id"]
        if service.get_case(cid)["revision_id"] != rev:
            raise storage.Conflict("当前版本已改变")
        fixed = service.get_revision(cid, rev)
        if registry.fingerprint([fixed["config"], fixed["assets"]]) != spec["candidate_digest"]:
            raise storage.Conflict("原输入已变化")
        run, _ = service.verified_results(cid, progress["run_id"], fixed)
        if run.final:
            return None
        metric = analysis.analyze(run, QUERY, metric=True)
        if metric.get("complete") and metric["value"] is not None:
            progress.update(peak_N=metric["value"], peak_s=metric["at"]["time_s"],
                            samples=metric["valid_count"])
        if spec.get("reference"):
            ref = spec["reference"]
            source = registry.reference(ref["id"])
            if source["digest"] != ref["digest"]:
                raise PlanError("参考资料已变化")
            progress["comparison"] = registry.compare_peak(source, fixed["config"], metric)
        return metric

    progress["review"] = review(goal, progress["run_status"], read,
                                row["decided"] + goal["review_seconds"])
