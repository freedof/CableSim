"""Reconstruct a task view from F22 and the creator's private approval, never from chat."""
from datetime import datetime
import re

from dynamics_solver_backend import mysql_plans, storage


def reason(step, state):
    dispatch = step.get("dispatch", {})
    if state == "queued":
        if dispatch.get("state") == "claimed":
            return "claimed"
        if dispatch.get("reason") in ("waiting_slot", "waiting_worker"):
            return dispatch["reason"]
    if state == "unconfirmed" and dispatch.get("reason") == "worker_lost":
        return "worker_lost"
    if state == "failed":
        error = step.get("error") or ""
        if "计算服务中断" in error:
            return "service_interrupted"
        if "运行准备失败" in error:
            return "setup_failed"
        if "运行文件校验失败" in error:
            return "output_invalid"
        if re.search(r"max.?steps|step limit|步数上限", error, re.I):
            return "step_limit"
        if re.search(r"not converge|failed to converge|non.?converg|未收敛", error, re.I):
            return "nonconvergence"
    return state


def _events(service, task, tid):
    # Only display milestones through the cursor of the authorized snapshot.
    # Do not repeatedly load an unbounded history on progress updates.
    end = task.get("cursor", 0)
    if not end or not task.get("stream_id"):
        return [], False
    # Retain the launch even if hundreds of progress samples separate it from the result.
    windows = [(0, end)] if end <= 100 else [(0, 10), (end-90, end)]
    items = []
    for start, stop in windows:
        page = service.task_events(tid, dict(after=start, limit=stop-start))
        if page["reset_required"] or page["cursor"] < stop or page["stream_id"] != task["stream_id"]:
            return [], True
        items.extend(page["items"])
    rows = []
    for event in items:
        tag, data = event["event"], event["payload"]
        if tag == "step_state":
            action = data.get("status")
        elif tag == "dispatch_state":
            action = data.get("state")
        elif tag == "artifact_ready":
            action = "published"
        else:
            continue
        if action not in ("queued","claimed","running","completed","published","blocked","failed",
                          "unconfirmed","cancel_requested","cancelled","timed_out","publish_pending","skipped"):
            continue
        rows.append(dict(action=action, at=datetime.fromisoformat(
            event["occurred_at"].replace("Z","+00:00")).timestamp(), run_id=event.get("run_id"),
            step_id=event.get("step_id"), seq=event["seq"]))
    if len(rows)>20:
        return rows[:4]+rows[-16:], True
    return rows, end>100


def _matches(plan, first):
    receipt = plan["receipt"]
    return plan.get("decision") == "approve" and all(
        first.get(k) and first[k] == receipt.get(k) for k in ("run_id", "case_id", "revision_id"))


def retry_offer(service, task, plan):
    if (not getattr(service, "pool", None) or task["origin"] != "agent" or len(task["steps"]) != 1
            or task["needs_review"] or plan["state"] != "failed" or plan["receipt"].get("retry_decision")):
        return None
    step = task["steps"][0]
    status = step.get("live_status", step["status"])
    if (len(step["attempts"]) != 1 or step.get("notice") or status not in ("failed", "timed_out")
            or status != plan["receipt"].get("run_status") or status != step.get("dispatch", {}).get("state")):
        return None
    first = step["attempts"][0]
    if (_matches(plan, first) and first.get("status") == status
            and "run" in service.identity.require(task["project_id"])["permissions"]):
        return dict(plan_id=plan["plan_id"], digest=plan["digest"],
                    step_id=step["step_id"], attempt_id=first["attempt_id"])
    return None


def describe(service, task, tid, plan, approval):
    rows, partial = _events(service, task, tid)
    info = dict(events=rows, partial=partial)
    if not plan:
        return info
    spec, receipt = plan["recipe"], plan["receipt"]
    original = receipt.get("run_id")
    step = task["steps"][0]
    attempts = step["attempts"]
    first = attempts[0] if attempts else {}
    if not _matches(plan, first):
        return info

    goal = spec.get("goal", {})
    limit, used = goal.get("max_runs", spec["runs"]), goal.get("attempt", 1)
    reserved = 0
    if receipt.get("continuation"):
        if plan.get("continuation_submitted"):
            used += 1
        else:
            reserved = 1
    review = receipt.get("review", {}).get("status")
    can_continue = (approval.get("review", {}).get("status") == "needs_approval"
                    and not task["needs_review"] and approval.get("analysis") == "verified")
    retry = receipt.get("retry_decision")
    remaining = max(0, limit-used-reserved)
    budget = dict(limit=limit, submitted=used, reserved=reserved, remaining=remaining,
                  available=remaining if can_continue else 0,
                  extra_attempts=max(0,len(attempts)-1))
    info.update(budget=budget, plan_state=plan["state"], stage=receipt.get("stage"),
                original=original, retry_choice=retry["choice"] if retry else None)
    info["basis"] = dict(skills=spec.get("skills", []), snapshot=spec.get("snapshot"),
                         revision=receipt["revision_id"], reference=spec.get("reference", {}).get("digest"))
    if goal:
        info["deadline"] = plan["decided"] + goal["review_seconds"]
        info["basis"]["limit_N"] = goal["limit_N"]
        if "model_calls" in goal:
            info["basis"].update(model_calls=goal["model_calls"], model_limit=goal["model_limit"])
    info["review_stop"] = review if review in ("timeout", "missing", "stopped") else None
    for action, at in (("proposed",plan["created"]), ("approved",plan["decided"]),
                       ("retry_"+retry["choice"],retry["at"]) if retry else ("",None)):
        if at:
            rows.append(dict(action=action, at=at))
    if plan["state"] in ("failed","blocked","cancelled","completed"):
        rows.append(dict(action="plan_"+plan["state"], at=receipt.get("plan_ended",plan["updated"]), run_id=original))
    rows.sort(key=lambda row:row["at"])
    offer = retry_offer(service, task, plan)
    if offer:
        info["retry"] = offer
    return info


def decide_retry(service, plan, data):
    if (set(data)!={"choice","confirmed","step_id","attempt_id","digest"} or data["confirmed"] is not True
            or data["choice"] not in ("approve","decline") or data["digest"]!=plan["digest"]
            or not service.pool or not plan["task_id"]):
        raise storage.Conflict("需明确确认原计划的重试决定")
    tid = plan["task_id"]
    decision = dict(data, plan_id=plan["plan_id"])
    previous = plan["receipt"].get("retry_decision")
    if previous:
        if (data["attempt_id"] != previous["attempt_id"] or data["choice"] != previous["choice"]
                or data["step_id"] != previous["step_id"]):
            raise storage.Conflict("已登记另一决定，请刷新任务")
        return previous
    task = service.get_task(tid)
    offered = retry_offer(service, task, plan)
    if not offered or any(decision[k]!=v for k,v in offered.items()):
        raise storage.Conflict("原任务已变化或无法核验，不会提交")
    body = dict(step_id=data["step_id"],attempt_id=data["attempt_id"],confirmed=True,
                request_id="agent-retry-"+plan["plan_id"])
    service.pool.retry(tid, body, plan_decision=decision)
    return mysql_plans.read(service.identity,plan["plan_id"])["receipt"]["retry_decision"]
