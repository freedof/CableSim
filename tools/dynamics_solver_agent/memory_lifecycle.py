"""Private indexes over explicitly selected tasks and pairs. No solver or model calls."""
import time

from dynamics_solver_backend import AccessDenied, analysis, mysql_memory as db, storage
from . import experience, task_context
from .planner import PlanError
from .registry import fingerprint

DAY = 24 * 3600
LIMIT = 20


def _peak(run, sampling, window):
    if run.final:
        return dict(missing="仅有末帧")
    clock = run.clock()
    if sampling == "accepted_steps" and not (run.has_force and clock["all_steps"]):
        return dict(missing="没有完整逐步记录")
    if window[0] < clock["range_s"][0] or window[1] > clock["range_s"][1]:
        return dict(missing="没有覆盖指定时间窗")
    metric = analysis.analyze(run, dict(quantity="fairlead_tension", operation="max",
                                        sampling=sampling, window_s=window), metric=True)
    if not metric["complete"]:
        return dict(missing="窗口内读数不完整")
    return dict(peak_N=metric["value"], at_s=metric["at"]["time_s"], samples=metric["valid_count"])


def comparison(service, project, source):
    refs, sampling = source["runs"], source["sampling"]
    if (not project or not isinstance(refs, list) or len(refs) != 2
            or any(not isinstance(r, dict) or r.get("kind") != "run" for r in refs)
            or refs[0].get("run_id") == refs[1].get("run_id")
            or sampling not in ("accepted_steps", "saved_frames")):
        raise PlanError("请指定同工程两个不同运行和采样方式")
    window = analysis.interval(source["window_s"], "window_s")
    runs = []
    facts = experience.resolve(service, project, refs, runs=runs)
    # A full-history saved-frame maximum is not a substitute for a windowed step maximum.
    entries = [dict(alias=alias, parameters=f["parameters"], units=f["units"],
                    **_peak(run, sampling, window)) for alias, f, run in zip("AB", facts, runs)]
    complete = all("peak_N" in r for r in entries)
    return dict(quantity="fairlead_tension", sampling=sampling, window_s=window, runs=entries,
                status="已比较" if complete else "比较待完成",
                delta_B_minus_A_N=entries[1]["peak_N"] - entries[0]["peak_N"] if complete else None)


def _derive(service, project, source):
    if "task_id" in source:
        item = task_context.read(service, source["task_id"])
        if item["project_id"] != project:
            raise AccessDenied("任务不属于当前工程")
        facts = item["facts"]
        approval = facts.get("approval", {})
        waiting = item["active"] or approval.get("analysis") == "pending"
        review = (facts["needs_review"] or {"publish_pending", "blocked", "unconfirmed"} & facts["counts"].keys()
                  or approval.get("comparison") in ("unavailable", "unconfirmed"))
        state = "review" if review else "active" if waiting else "archived"
        return dict(source=source, state=state, digest=item["ref"]["digest"],
                    counts=facts["counts"], analysis=approval.get("analysis"))
    facts = comparison(service, project, source)
    return dict(source=source, state="archived" if facts["delta_B_minus_A_N"] is not None else "pending",
                readings=[{k: v for k,v in row.items() if k not in ("parameters", "units")} for row in facts["runs"]],
                digest=fingerprint(facts))


def materialize(service, project, value):
    facts = comparison(service, project, value["source"])
    if fingerprint(facts) != value.get("digest"):
        raise storage.Conflict("对照依据已变化，请重新核对")
    return facts


def _refresh(service, project, source):
    try:
        return _derive(service, project, source)
    except AccessDenied:
        # Losing access to a batch source must not lock the user out of all other notes.
        if project:
            service.identity.require(project)
        return dict(source=source, state="invalid")
    except (ValueError, FileNotFoundError, KeyError, PlanError):
        # Keep the locators, never the previously observed result.
        return dict(source=source, state="invalid")


def _last(rows):
    return rows.get("maintenance", {}).get("value", {}).get("at")


def _record(key):
    return key.startswith(("task-", "pair-"))


def _public(rows):
    return dict(last=_last(rows), versions=db.versions(rows),
                records=[r for k, r in rows.items() if _record(k)])


def _compact(rows):
    # Older manual notes may be identical. Never merge histories on matching numbers alone.
    seen, changes = set(), {}
    for key, row in rows.items():
        if key.startswith("session-") and not row["value"]["history"]:
            note = row["value"]["note"]
            if note in seen:
                changes[key] = None
            seen.add(note)
    return changes


def manage(service, action, data):
    if not db.enabled():
        raise AccessDenied("记忆未启用")
    fields = {"idle": (), "review": (), "event": ("task_id",),
              "track": ("task", "confirmed"), "compare": ("runs", "sampling", "window_s", "confirmed"),
              "remove": ("key", "revision", "confirmed"), "clear": ("versions", "shared", "confirmed")}
    if (action not in fields or set(data) != {"project", *fields[action]}
            or data.get("confirmed", True) is not True):
        raise PlanError("请核对整理范围和确认状态")
    project = storage.checked_id(data["project"]) if data["project"] is not None else None
    actor = service.identity
    rows = db.collection(actor, project)
    expected = db.versions(rows)
    now = time.time()
    changes = {}
    if action == "clear":
        if data["versions"] != expected or type(data["shared"]) is not bool:
            raise storage.Conflict("记忆已更新，请重新核对清除范围")
        changes = {k: None for k in rows if k != "baseline" or data["shared"]}
    elif action == "remove":
        key = data["key"]
        if not isinstance(key, str) or not _record(key) or key not in rows or expected[key] != data["revision"]:
            raise storage.Conflict("记录已变化，请刷新")
        changes[key] = None
    elif action in ("track", "compare"):
        if action == "track":
            task = data["task"]
            if not isinstance(task, dict) or set(task) != {"task_id", "digest"}:
                raise PlanError("需要已经核对的任务")
            source = dict(task_id=storage.checked_id(task["task_id"]))
        else:
            source = {k: data[k] for k in ("runs", "sampling", "window_s")}
            source["window_s"] = list(map(float, analysis.interval(source["window_s"], "window_s")))
        value = _derive(service, project, source)
        if action == "track" and value["digest"] != task["digest"]:
            raise storage.Conflict("任务状态已变化，请刷新")
        key = ("task-" if action == "track" else "pair-") + fingerprint(source)[:32]
        if key not in rows and sum(map(_record, rows)) >= LIMIT:
            raise storage.Conflict("已保存 20 项跟踪，请先移除不需要的记录")
        if key not in rows or value != rows[key]["value"]:
            changes[key] = value
    else:
        due = any(k != "maintenance" for k in rows) and (_last(rows) is None or now - _last(rows) >= DAY)
        if action == "idle" and not due:
            return dict(changed=False, last=_last(rows))
        if action == "event":
            storage.checked_id(data["task_id"])
        for key, row in rows.items():
            if not _record(key):
                continue
            source = row["value"]["source"]
            if action == "event" and source.get("task_id") != data["task_id"]:
                continue
            value = _refresh(service, project, source)
            if value != row["value"]:
                changes[key] = value
        if due and action != "event":
            changes.update(_compact(rows))
            changes["maintenance"] = dict(at=now)
    # Do expensive file verification outside the MySQL write lock. Check the original
    # evidence again and then condition the entire transaction on the collection versions.
    for key, value in changes.items():
        if value and _record(key) and _refresh(service, project, value["source"]) != value:
            raise storage.Conflict("整理过程中来源已变化，请重新核对")
    if changes:
        rows = db.revise(actor, project, expected, changes, action=action)
    if action in ("idle", "event"):
        return dict(changed=bool(changes), last=_last(rows))
    return _public(rows)
