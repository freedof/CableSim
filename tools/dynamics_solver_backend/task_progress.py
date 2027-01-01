"""Join an authorized task snapshot to local progress without advancing the task."""
from collections import Counter

from . import solver
from .mysql_pool import public_status
from .storage import checked_id, local, read

# Handles belong to this process alone. Their absence is not evidence of a crash.
ACTIVE_BATCHES = {}


def matched_run(workspace, task_id, step_id, attempt):
    # The SQL receipt pins the exact run. Never fall back to a case's latest output.
    try:
        folder = local(workspace, checked_id(attempt["case_id"]), "runs", checked_id(attempt["run_id"]))
        run = solver.run_record(folder)
    except (OSError, ValueError, TypeError, AttributeError):
        return None
    if run.get("task_id") != task_id or run.get("step_id") != step_id:
        return None
    if any(run.get(key) != attempt[key] for key in ("case_id", "run_id", "revision_id", "attempt_id", "input_hash")):
        return None
    return run


def _names(workspace, task):
    if not task["batch_id"]:
        return {}
    try:
        batch = read(local(workspace, "batches", checked_id(task["batch_id"]) + ".json"))
        if batch.get("task_id") == task["task_id"]:
            return {row["step_id"]: row["name"] for row in batch["rows"]}
    except (OSError, ValueError, TypeError, AttributeError, KeyError):
        pass  # Old or unavailable labels must not hide the registered attempts.
    return {}


def snapshot(workspace, task, *, detail):
    steps = task["steps"] if detail else task.pop("steps")
    names = _names(workspace, task) if detail else {}
    counts = Counter(step["status"] for step in steps)
    failed = counts["failed"] + counts["timed_out"]
    task["counts"] = dict(total=len(steps), completed=counts["completed"], failed=failed,
                          cancelled=counts["cancelled"], skipped=counts["skipped"],
                          running=counts["running"], queued=counts["queued"], publish_pending=counts["publish_pending"],
                          finished=counts["completed"] + failed + counts["cancelled"] + counts["skipped"])
    task["active"] = []
    unknown_batch = (counts["queued"] and task["batch_id"] and not any("dispatch" in s for s in steps) and
                     local(workspace, "batches", checked_id(task["batch_id"]) + ".json") not in ACTIVE_BATCHES)
    task["needs_review"] = bool(unknown_batch or counts["publish_pending"])
    for step in steps:
        running = step["status"] == "running"
        dispatch = step.get("dispatch")
        if dispatch and step["status"] in ("queued", "running"):
            if detail:
                step["name"] = names.get(step["step_id"], task["name"])
            step.update(live_status=public_status(dispatch), progress=dispatch["progress"])
            if dispatch["state"] in ("unconfirmed", "blocked"):
                task["needs_review"] = True
                step["notice"] = ("排队后版本或授权变化，暂停派发" if dispatch["state"] == "blocked"
                                  else "执行机失联，未自动重算")
            if running:
                task["active"].append(dict(ordinal_no=step["ordinal_no"], status=step["live_status"],
                                           progress=step["progress"]))
            continue
        if (dispatch and step["status"] == "cancelled"
                and (not detail or not step["attempts"][-1]["manifest_id"])):
            if detail:
                step["name"] = names.get(step["step_id"], task["name"])
            continue
        if detail:
            step["name"] = names.get(step["step_id"], task["name"] if not task["batch_id"] else step["source_case_id"])
            if not step["attempts"]:
                if unknown_batch and step["status"] == "queued":
                    step["live_status"] = "unconfirmed"
                    step["notice"] = "本服务未接管该批次，未重新派发"
                continue
            attempt = step["attempts"][-1]
        elif running:
            attempt = step
        else:
            continue
        run = matched_run(workspace, task["task_id"], step["step_id"], attempt)
        if running:
            # A lost process handle, or a file/SQL transition between reads, is not a failure.
            live = run and run["status"] in ("running", "cancelling")
            step["live_status"] = run["status"] if live else "unconfirmed"
            if not live:
                task["needs_review"] = True
            task["active"].append(dict(ordinal_no=step["ordinal_no"], status=step["live_status"],
                                       progress=run.get("progress", {}) if live else {}))
        elif not run or run["status"] != step["status"]:
            task["needs_review"] = True
            step["notice"] = "运行记录与任务回执尚未核对"
            continue
        if detail and run and (not running or step["live_status"] != "unconfirmed"):
            step["progress"] = run.get("progress", {})
            attempt["return_code"] = run.get("return_code")
            if step["status"] == "completed":
                if (attempt["status"] == "completed" and attempt["manifest_id"]
                        and run.get("manifest_id") == attempt["manifest_id"]):
                    step["result"] = {k: attempt[k] for k in ("case_id", "revision_id", "run_id")}
                else:
                    task["needs_review"] = True
                    step["notice"] = "结果清单尚未核对"
    return task
