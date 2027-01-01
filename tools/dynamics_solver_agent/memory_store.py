"""Only confirmed summaries, presentation preferences and pinned input versions."""
import json
import re

from dynamics_solver_backend import AccessDenied, mysql_memory, mysql_plans, storage
from . import memory_lifecycle
from .context_builder import _parameters
from .planner import PlanError
from .registry import fingerprint

STYLES = {"plain": "通俗解释", "brief": "简洁结论", "detail": "详细推导"}
METRICS = {"peak": "全程保存帧缆口张力峰值", "final": "末帧缆口张力"}


def project_id(value):
    return storage.checked_id(value) if value is not None else None


def _source(service, project, cid, rev):
    if not project or service.get_case(storage.checked_id(cid))["project_id"] != project:
        raise AccessDenied("引用不属于本工程")
    source = service.get_revision(cid, storage.checked_id(rev))
    return source, fingerprint([source["config"], source["assets"]])


def _summary(service, project, data, recent):
    note = data["note"]
    if (not isinstance(note, str) or not 1 <= len(note.strip()) <= 160
            or re.search(r"[\x00-\x1f\\]|://|[/]{2}|(?:^|\s)/|[a-z0-9_-]{24,}|"
                         r"password|token|api.?key|bearer|密钥|密码|口令|凭据", note, re.I)):
        raise PlanError("请填写 1 至 160 字的单行要点，不含路径、凭据或长编号")
    ids = data["turns"]
    if not isinstance(ids, list) or len(ids) > 4 or any(not isinstance(i, str) for i in ids) or len(set(ids)) != len(ids):
        raise PlanError("最多关联最近四轮")
    history = []
    for tid in ids:
        turn = recent(storage.checked_id(tid))
        snap = turn.snapshot
        if turn.state != "completed" or snap.project != project:
            raise PlanError("只能保存本工程已完成的回复")
        # Never store original prompts, model text, pending edits, logs or the raw snapshot.
        row = dict(topic=[s["title"] for s in snap.built["skills"]],
                   mode="答疑" if snap.data["mode"] == "answer" else "规划" if turn.plan else "澄清")
        if snap.built["reference"]:
            row["reference"] = snap.built["reference"]["title"]
        if project and turn.plan and mysql_plans.enabled():
            try:
                plan = mysql_plans.read(service.identity, tid)
            except FileNotFoundError:
                plan = None  # Local UI commands do not create approved background plans.
            if plan and plan["state"] == "completed" and plan["project_id"] == project:
                record, spec = plan["receipt"], plan["recipe"]
                source, digest = _source(service, project, record["case_id"], record["revision_id"])
                if spec["candidate_digest"] != digest:
                    raise storage.Conflict("保存版本已变化，不能记录差异")
                params = _parameters(source["config"])
                row["saved_values"] = {k: params[k] for k in spec["edits"] if k in params}
        history.append(row)
    return dict(note=note.strip(), history=history)


def change(service, data, forget, recent):
    if not mysql_memory.enabled():
        raise AccessDenied("记忆已停用")
    required = {"project", "key", "revision", "confirmed"}
    if set(data) != (required if forget else required | {"value"}) or data["confirmed"] is not True:
        raise PlanError("请明确确认本次记忆操作")
    project, key, revision = project_id(data["project"]), data["key"], data["revision"]
    category = "session" if key == "session" else mysql_memory.kind(key)
    if project:
        service.identity.require(project, "write" if category == "baseline" else "read")
    if forget:
        value = None
    else:
        value = data["value"]
        if not isinstance(value, dict):
            raise PlanError("记忆内容应为对象")
        if (category == "preference" and set(value) == {"style"}
                and isinstance(value["style"], str) and value["style"] in STYLES):
            value = dict(style=value["style"])
        elif (category == "baseline" and set(value) == {"case_id", "revision_id", "metric"}
              and isinstance(value["metric"], str) and value["metric"] in METRICS):
            _, digest = _source(service, project, value["case_id"], value["revision_id"])
            value = dict(value, digest=digest)
        elif category == "session" and set(value) == {"note", "turns"}:
            value = _summary(service, project, value, recent)
        else:
            raise PlanError("不支持该记忆内容")
    return mysql_memory.change(service.identity, project, key, revision, value)


def materialize(service, project, refs):
    entries = mysql_memory.selected(service.identity, project, refs)
    result = {}
    if "preference" in entries:
        result["response_style"] = STYLES[entries["preference"]["style"]]
    if "session" in entries:
        result["session"] = entries["session"]
    if "pair" in entries:
        result["comparison"] = memory_lifecycle.materialize(service, project, entries["pair"])
    if "baseline" in entries:
        row = entries["baseline"]
        source, digest = _source(service, project, row["case_id"], row["revision_id"])
        if digest != row["digest"]:
            raise storage.Conflict("工程基准已失效，请重新选择")
        result["project_baseline"] = dict(metric=METRICS[row["metric"]], parameters=_parameters(source["config"]))
    return result


def listing(service, project):
    data = mysql_memory.listing(service.identity, project)
    data["invalid"] = []
    for row in data["items"]:
        if row["key"] != "baseline":
            continue
        try:
            materialize(service, project, [dict(key=row["key"], revision=row["revision"])])
        except AccessDenied:
            raise
        except (ValueError, FileNotFoundError, KeyError):
            data["invalid"].append(row["key"])
    return data


def page_summary(notes):
    """Untrusted, user-selected context. Never persisted or treated as a receipt."""
    if (not mysql_memory.enabled() or not isinstance(notes, list) or not 1 <= len(notes) <= 50
            or len(json.dumps(notes, ensure_ascii=False, separators=(",", ":")).encode()) > 8192):
        raise PlanError("本页摘要过长或不可用，请缩小范围")
    seen = set()
    for note in notes:
        if (not isinstance(note, dict) or set(note) != {"kind", "text"}
                or note["kind"] not in ("目标", "决定", "待办", "待澄清")
                or not isinstance(note["text"], str) or not 1 <= len(note["text"].strip()) <= 2600
                or (note["kind"], note["text"]) in seen):
            raise PlanError("本页摘要格式无效或重复")
        seen.add((note["kind"], note["text"]))
    return notes
