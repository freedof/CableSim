"""Read-through calculation memory. Workbench versions and published runs remain authoritative."""
import json
import re

from dynamics_solver_backend import AccessDenied, playback, results, storage
from .context_builder import _parameters
from .planner import PARAMETERS, PlanError
from .registry import fingerprint

POINTS = ("node", "sample", "edge")
SCHEMA = "saved-frames-v1"


def _case(service, project, cid):
    service.project_access(storage.checked_id(project))
    row = service.get_case(storage.checked_id(cid))
    if row.get("project_id") != project:
        raise AccessDenied("只能引用当前工程内的工况")
    return row


def listing(service, data):
    if set(data) == {"project"}:
        cases = service.list_cases(storage.checked_id(data["project"]))
        return dict(cases=[{k: r.get(k) for k in ("case_id", "name", "revision_id", "updated")} for r in cases])
    if set(data) != {"project", "case_id"}:
        raise PlanError("需要工程和工况编号")
    cid = data["case_id"]
    _case(service, data["project"], cid)
    revisions = service.list_revisions(cid)
    runs = service.list_runs(cid)
    keys = ("revision_id", "run_id", "created", "status", "input_hash", "solver_build")
    return dict(revisions=[dict(revision_id=r["revision_id"], created=r["created"]) for r in revisions],
                runs=[dict({k: r.get(k) for k in keys}, sampled="shape.csv" in r.get("files", [])) for r in runs])


def _summary(run, idx):
    facts = dict(route=run.kind, frames=len(idx.times), window_s=[idx.times[0], idx.times[-1]],
                 sampling="saved_frames", final_tip_z_m=idx.history[-1][1])
    if run.final:
        facts.update(sampling="final", final_N=idx.history[-1][0])
        return facts
    if not run.history or any(row[0] is None for row in idx.history):
        raise storage.Conflict("缆口张力记录不完整")
    peak = max(range(len(idx.history)), key=lambda i: idx.history[i][0])
    facts.update(peak_N=idx.history[peak][0], peak_s=idx.times[peak], peak_frame_number=peak+1,
                 final_N=idx.history[-1][0], quantity="fairlead_tension")
    return facts


def _point(run, idx, ref):
    kind, frame, i = ref["kind"], ref["frame"], ref["index"]
    if any(type(n) is not int or n < 0 for n in (frame, i)) or frame >= len(idx.times):
        raise PlanError("保存帧或对象编号无效（从 0 开始）")
    if kind != "edge" and kind != run.point_type:
        raise PlanError("二次杆采样点和直线节点不能混用")
    f = next(idx.read(run, frame, 1))
    edge = kind == "edge"
    rows = f["edges" if edge else "points"]
    if i >= len(rows):
        raise PlanError("所选帧没有该编号的节点、采样点或单元")
    fields = run.edge_fields if edge else run.point_fields
    values = {k: v for k, v in rows[i].items() if v is not None}
    if not values:
        raise PlanError("所选对象没有可用物理量")
    fact = dict(frame_number=frame+1, time_s=f["time_s"], index=i, count=len(rows),
                values=values, units={k: fields[k] for k in values})
    if frame+1 < len(idx.times) and idx.times[frame+1] == f["time_s"]:
        fact["side"] = "before"
    elif frame and idx.times[frame-1] == f["time_s"]:
        fact["side"] = "after"
    s = results.stations(f)
    if s:
        fact["reference_distance_from_inlet_m"] = s[i:i+2] if edge else s[i]
    if edge:
        fact["node_indices"] = [i, i+1]
    return fact


def _inspect(service, project, source, cached):
    if not isinstance(source, dict):
        raise PlanError("需要明确选择引用来源")
    kind = source.get("kind")
    keys = {"case_id", "revision_id", "kind"}
    if kind != "case":
        keys.add("run_id")
    if kind in POINTS:
        keys.update(("frame", "index"))
    if kind not in ("case", "run", *POINTS) or set(source) != keys:
        raise PlanError("只接受绑定版本的工况、运行和保存帧对象")
    cid, rev = storage.checked_id(source["case_id"]), storage.checked_id(source["revision_id"])
    if (cid, rev) not in cached:
        _case(service, project, cid)
        row = service.get_revision(cid, rev)
        raw = json.dumps([row["config"], row["assets"], row["editor"]], sort_keys=True, allow_nan=False)
        if storage.digest(raw.encode()) != row["digest"]:
            raise storage.Conflict("输入版本已损坏")
        cached[cid, rev] = row
    revision = cached[cid, rev]
    identity = [SCHEMA, project, source, revision["digest"]]
    params = _parameters(revision["config"])
    facts = dict(parameters=params, units={k: PARAMETERS[k] for k in params})
    if kind != "case":
        rid = storage.checked_id(source["run_id"])
        if (cid, rev, rid) not in cached:
            run, build = service.verified_results(cid, rid, revision)
            idx = playback.indexed(run)
            summary = _summary(run, idx)
            cached[cid, rev, rid] = run, build, idx, summary
        run, build, idx, summary = cached[cid, rev, rid]
        identity.extend([run.ref["input_hash"], build])
        if kind == "run":
            facts.update(summary)
        else:
            facts = _point(run, idx, source)
    return dict(ref=dict(source, digest=fingerprint([identity, facts])), facts=facts)


def inspect(service, data):
    if set(data) != {"project", "source"}:
        raise PlanError("需指定工程及引用来源")
    return _inspect(service, data["project"], data["source"], {})


def run_evidence(service, project, source, requested_event=None):
    """Use the same verified input, playback index and stable reference as an explicit @run."""
    cache = {}
    item = _inspect(service, project, source, cache)
    key = (source["case_id"], source["revision_id"])
    run, _, idx, _ = cache[key + (source["run_id"],)]
    config = cache[key]["config"]
    model = config.get("model", {})
    facts = item["facts"]
    element = model.get("element")
    if isinstance(element, str) and re.sub(r"-bilinear$", "", element) in (
            "centerline-lumped", "der-axial", "der-axial-bending", "quadratic-rod"):
        facts["element"] = element
    if run.rod and model.get("axial_strain") in ("two-point-linear", "pointwise", "linear-projection"):
        facts["axial_strain"] = model["axial_strain"]
    topology = config.get("topology", {}).get("kind")
    if topology in ("payout-retrieval","fixed-length"):
        facts["topology"] = topology
    if config.get("environment",{}).get("seabed",{}).get("enabled") is True:
        facts["seabed_enabled"] = True
    if requested_event:
        facts["event"] = idx.event_at(run, *requested_event)
    return item


def _evidence(cached, ref):
    key = (ref["case_id"], ref["revision_id"])
    run, build, index, _ = cached[key+(ref["run_id"],)]
    return cached[key], run, build, index


def bind_runs(service, project, sources):
    """Attach @run digests and retain the exact same verified reads for a local skill."""
    cached = {}
    refs, records = [], []
    for source in sources:
        if source.get("kind") != "run":
            raise PlanError("技能仅接受已保存的运行")
        refs.append(_inspect(service, project, source, cached)["ref"])
        records.append(_evidence(cached, source))
    return refs, records


def resolve(service, project, refs, *, runs=None, evidence=None):
    if not isinstance(refs, list) or not 1 <= len(refs) <= 4:
        raise PlanError("每轮可引用 1 至 4 项")
    public, cached, seen, origins = [], {}, set(), {}
    for ref in refs:
        if not isinstance(ref, dict):
            raise PlanError("引用格式不正确")
        source = {k: v for k, v in ref.items() if k != "digest"}
        item = _inspect(service, project, source, cached)
        digest = item["ref"]["digest"]
        if digest != ref.get("digest"):
            raise storage.Conflict("引用内容已变化，请重新选择")
        if digest in seen:
            raise PlanError("本轮重复引用了同一来源")
        seen.add(digest)
        # Preserve relationships between aliases without exposing workspace identifiers.
        facts = dict(alias="@"+str(len(public)+1), kind=source["kind"], **item["facts"])
        origin = ()
        for key in ("case", "revision", "run"):
            if key+"_id" not in source:
                break
            origin += (source[key+"_id"],)
            if origin in origins:
                facts["same_"+key+"_as"] = origins[origin]
            else:
                origins[origin] = facts["alias"]
        public.append(facts)
        if runs is not None:
            runs.append(cached[source["case_id"], source["revision_id"], source["run_id"]][0])
        if evidence is not None:
            evidence.append(_evidence(cached, source))
    return public
