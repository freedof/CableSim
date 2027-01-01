"""Read-only recovery from the task ledger, never from a chat or the current draft."""
from collections import Counter

from dynamics_solver_backend import AccessDenied, analysis, mysql_plans, storage
from .planner import PlanError
from .registry import fingerprint
from . import tracking

ACTIVE = {"queued", "running", "cancelling"}
STATES = ACTIVE | {"blocked", "unconfirmed", "publish_pending", "cancelled", "failed",
                   "timed_out", "skipped", "completed"}
PIN = ("attempt_id", "attempt_no", "case_id", "revision_id", "run_id", "input_hash",
       "solver_build", "manifest_id", "status")


def _state(step):
    status = step.get("live_status", step["status"])
    if status in ACTIVE and step.get("dispatch", {}).get("state") == "blocked":
        return "blocked"
    if status == "completed" and not step.get("result"):
        return "unconfirmed"
    if status not in STATES or (step.get("notice") and status not in ("blocked", "publish_pending")):
        return "unconfirmed"
    return status


def _check(service, step, attempt, analysis_due):
    ref = step["result"]
    if (attempt.get("status") != "completed" or not attempt.get("manifest_id")
            or any(not ref.get(k) or ref[k] != attempt.get(k) for k in ("case_id", "revision_id", "run_id"))):
        return "unconfirmed", None
    try:
        revision = service.get_revision(ref["case_id"], ref["revision_id"])
        run, build = service.verified_results(ref["case_id"], ref["run_id"], revision)
        if run.ref["input_hash"] != attempt.get("input_hash") or build != attempt.get("solver_build"):
            return "unconfirmed", None
        if analysis_due:
            return "verified", analysis.analyze(run, dict(quantity="fairlead_tension", operation="max",
                                                           sampling="saved_frames"), metric=True)
        return "verified", None
    except AccessDenied:
        raise
    except (ValueError, OSError, KeyError):
        return "unconfirmed", None


def _approval(plan, attempt, status, metric):
    receipt = plan["receipt"]
    if any(not attempt.get(k) or receipt.get(k) != attempt[k] for k in ("run_id", "case_id", "revision_id")):
        return dict(analysis="other_attempt")
    row = dict(saved=bool(receipt.get("save_request")), submitted=True, analysis="not_requested",
               approved_runs=plan["recipe"]["runs"], used_runs=1)
    if "get_tension_history" not in plan["recipe"]["tools"]:
        return row
    if plan["state"] in ("failed", "cancelled", "blocked"):
        row["analysis"] = "stopped"
    elif status in ACTIVE or (status == "verified" and plan["state"] in ("waiting", "executing")):
        row["analysis"] = "pending"
    elif (plan["state"] == "completed" and metric and metric["value"] is not None
          and (receipt.get("peak_N"), receipt.get("peak_s"), receipt.get("samples"))
          == (metric["value"], metric["at"]["time_s"], metric["valid_count"])):
        row.update(analysis="verified", peak_N=metric["value"], peak_s=metric["at"]["time_s"],
                   samples=metric["valid_count"])
        goal = plan["recipe"].get("goal")
        if goal:
            expected = ("passed" if metric["value"] <= goal["limit_N"] else
                        "exhausted" if goal["attempt"] >= goal["max_runs"] else "needs_approval")
            if not metric["complete"] or receipt.get("review",{}).get("status") != expected:
                row["analysis"] = "unconfirmed"
            else:
                row["review"] = dict(status=expected, limit_N=goal["limit_N"], attempt=goal["attempt"],
                                     max_runs=goal["max_runs"], continued=bool(receipt.get("continuation")))
        if plan["recipe"].get("reference"):
            comparison = receipt.get("comparison", {})
            row["comparison"] = ("unavailable" if comparison.get("reason") else
                                 "recorded" if comparison.get("actual_N") == metric["value"] else "unconfirmed")
    else:
        row["analysis"] = "unconfirmed"
    return row


def read(service, task_id):
    task = service.get_task(storage.checked_id(task_id))
    plan = None
    if (task["origin"] == "agent" and mysql_plans.enabled()
            and len(task["steps"]) == 1):
        plan = mysql_plans.for_task(service.identity, task_id)

    steps, pins, summary = [], [], []
    facts = dict(kind=task["kind"], registered=True)
    # Do not re-read finished siblings' files for every progress event of a long batch.
    active = any(_state(s) in ACTIVE for s in task["steps"])
    for step in task["steps"]:
        attempts = step["attempts"]
        attempt = attempts[-1] if attempts else {}
        pins.append([step["step_id"], step["source_project_id"], step["source_case_id"],
                     step["source_revision_id"], [[a.get(k) for k in PIN] for a in attempts]])
        status, metric = _state(step), None
        if status == "completed" and not active:
            due = (plan and plan["state"] == "completed" and plan["receipt"].get("run_id") == attempt.get("run_id")
                   and "get_tension_history" in plan["recipe"]["tools"])
            status, metric = _check(service, step, attempt, due)
        if plan:
            facts["approval"] = _approval(plan, attempt, status, metric)
        item = dict(number=step["ordinal_no"], status=status, attempts=len(attempts),
                    reason=tracking.reason(step,status))
        summary.append(item)
        steps.append(dict(item, name=step.get("name", ""), step_id=step["step_id"],run_id=attempt.get("run_id"),
                          revision_id=attempt.get("revision_id"), fraction=step.get("progress", {}).get("fraction")))
        # Prior attempts are for the local detail view only. Do not send logs or IDs to the model.
        if len(attempts)>1:
            start = max(0, len(attempts)-6)
            steps[-1]["prior"] = [
                dict(number=a.get("attempt_no",n), status=a["status"], reason=tracking.reason(a,a["status"]))
                for n,a in enumerate(attempts[start:-1], start+1)]
    approval = facts.get("approval", {})
    trace = tracking.describe(service, task, task_id, plan, approval)
    if "budget" in trace:
        facts["tracking"] = {k: trace[k] for k in ("budget","plan_state","stage","retry_choice","review_stop")}
    counts = Counter(s["status"] for s in summary)
    facts.update(total=len(summary), counts=dict(counts),
                 needs_review=bool(task["needs_review"] or {"blocked", "unconfirmed"} & counts.keys()
                                   or approval.get("analysis") == "unconfirmed"
                                   or approval.get("comparison") == "unconfirmed"))
    # The model receives bounded, structured facts only. Neither progress ticks nor display names
    # invalidate a preview. Every attempt and all results, including omitted rows, remain pinned.
    facts["steps"] = sorted(summary, key=lambda s: s["status"] in ("completed", "verified"))[:20]
    facts["omitted"] = len(summary) - len(facts["steps"])
    digest = fingerprint([task_id, task["project_id"], task["client_request_id"], pins, summary, facts])
    return dict(ref=dict(task_id=task_id, digest=digest), project_id=task["project_id"],
                project_name=task["project_name"], name=task["name"], facts=facts, steps=steps, trace=trace,
                stream_id=task.get("stream_id"), cursor=task.get("cursor"), active=active)


def resolve(service, project, ref):
    if not isinstance(ref, dict) or set(ref) != {"task_id", "digest"}:
        raise PlanError("请重新选择任务")
    current = read(service, ref["task_id"])
    if current["ref"] != ref or current["project_id"] != project:
        raise storage.Conflict("任务状态、运行或结果已变化，请刷新任务后重新预览")
    return current["facts"]
