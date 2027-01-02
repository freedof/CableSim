"""Resolve one tab's read-only selection. Never forward a browser case or result blob."""
import math

from dynamics_solver_agent import experience, parameter_dictionary
from dynamics_solver_backend.storage import checked_id

from .modeling import digest
from .page_tools import START_MODES, editor_info
from .workbench_mcp import PARAMETERS, parameter, select, straight_geometry


_ELEMENTS = ("centerline-lumped", "der-axial", "der-axial-bending", "quadratic-rod")
_ENUMS = {
    "initialization.mode": START_MODES,
    "model.element": [e+s for e in _ELEMENTS for s in ("", "-bilinear")],
    "geometry.initial.kind": ["horizontal-x", "vertical-down", "polyline", "greville-samples", "xyz", "endpoints"],
    "model.integrator": ["imex-axial", "semi-implicit-euler"],
    "model.compression": ["tension-only", "linear-compression", "linear"],
    "topology.kind": ["fixed-length", "payout-retrieval"],
    "environment.water.current.kind": ["constant", "still"],
    "boundary.kind": ["fixed", "prescribed-motion"],
    "boundary.tow_point.motion.kind": ["fixed", "constant-velocity", "sinusoidal", "csv", "table", "platform-pose"],
}
FIELDS = {path: _ENUMS.get(path) or (
    "vector" if path in ("environment.water.current.velocity", "boundary.tow_point.position", "geometry.initial.tip_offset")
    else "boolean" if path in ("line.added_mass_enabled", "environment.seabed.enabled")
    else "number") for path in PARAMETERS}
FIELDS.update({"geometry.end": "vector", "geometry.length_mode": ["auto", "specified"]})


def _number(n):
    return type(n) in (int, float) and math.isfinite(n)


def _allowed(key, value):
    field = FIELDS.get(key)
    if field == "number":
        return _number(value)
    if field == "boolean":
        return type(value) is bool
    if field == "vector":
        return isinstance(value, list) and len(value) == 3 and all(map(_number, value))
    return isinstance(field, list) and value in field


def parameters(cfg):
    values = {k: parameter(cfg, k).get("value") for k in PARAMETERS}
    return {k: v for k, v in values.items() if _allowed(k, v)}


def visible_focus(page):
    """Keep raw inputs in the approval digest; expose physical geometry per version."""
    visible = {k:v for k,v in page.items() if k not in ("editor", "personal")}
    editor = page.get("editor", {})
    if "physics" in editor:
        # The latest editor snapshot is authoritative, even if a field is missing.
        values = page.get("unsaved_parameters", page.get("saved_parameters", {}))
        rho = values.get("environment.water.rho")
        wet = values.get("line.wet_weight_per_length")
        visible["modeling_context"] = parameter_dictionary.modeling_context(
            editor["physics"], water_density=rho if _number(rho) else None,
            wet_weight=wet if _number(wet) else None)
    if "counts" in editor:
        visible["applied_load_counts"] = dict(editor["counts"])
    if "run" in page:
        visible["run"] = dict(page["run"])
        windows = page["run"].get("motion_windows_s")
        if windows:
            visible["run"]["motion_windows_s"] = {
                k: spans if len(spans)<=8 else {"count":len(spans)} for k,spans in windows.items()}
    for container, key, label in ((visible, "saved_parameters", "saved_geometry"),
                                  (visible, "unsaved_parameters", "draft_geometry"),
                                  (visible.get("run", {}), "parameters", "initial_geometry")):
        values = container.get(key, {})
        geometry = straight_geometry(values)
        if geometry:
            container[label] = geometry
            if any(values.get("geometry.initial.tip_offset", [])):
                projected = dict(values)
                projected.pop("geometry.initial.tip_offset")
                projected.update({"geometry.initial.kind":"endpoints", "geometry.end":geometry["end_m"]})
                container[key] = projected
    return visible


def _require(ok):
    if not ok:
        raise ValueError("页面上下文无效")


def _playback(service, page, ref, frame, hit, display):
    _require(type(frame) is int and frame >= 0)
    data = service.playback(ref["case_id"], ref["run_id"], dict(mode="timeline", offset=frame, limit=1))
    _require(data["rows"] and data["revision_id"] == ref["revision_id"])
    row = dict(zip(data["columns"], data["rows"][0]))
    initial = service.playback(ref["case_id"], ref["run_id"], dict(mode="window", offset=0, limit=1))
    _require(initial["revision_id"] == ref["revision_id"] and initial["items"])
    first = initial["items"][0]
    points = first["nodes"]
    # Endpoints alone cannot distinguish an initially curved cable from a straight one.
    page["run"]["first_frame"] = dict(time_s=first["time"],
        tow_m=[points[0][k] for k in "xyz"], end_m=[points[-1][k] for k in "xyz"],
        first_edge_N=first["edges"][0].get("tension") if first["edges"] else None,
        z_range_m=[fn(n["z"] for n in points) for fn in (min, max)])
    if len(points)>1 and all(a["x"]==b["x"] and a["y"]==b["y"] and a["z"]>b["z"]
                             for a,b in zip(points,points[1:])):
        page["run"]["first_frame"]["vertical_down"] = True
    if display is not None:
        from . import result_tools
        page["display"] = result_tools.display(display, data)
    page["frame"] = dict(frame_number=frame+1, total=data["count"], time_s=row["time"],
                         fairlead_N=row["fairlead"], tip_z_m=row["tipZ"])
    if hit is not None:
        _require(isinstance(hit, dict) and set(hit) == {"kind", "index"}
                 and hit["kind"] in ("edge", "node", "sample"))
        source = dict(ref, frame=frame, **hit)
        facts = experience.inspect(service, dict(project=page["project_id"], source=source))["facts"]
        page["selection"] = dict(kind=hit["kind"], **facts)


def _draft_parameters(content):
    values = {}
    for path, field in FIELDS.items():
        if "blank" in content:
            form = content["blank"]
            value = ([form.get(f"{path}.{i}") for i in range(3)] if field == "vector" else form.get(path))
        else:
            value = content["config"]
            for part in path.split("."):
                value = value.get(part) if isinstance(value, dict) else None
        if _allowed(path, value):
            values[path] = value
    return values


def resolve(service, focus):
    """Return the model-visible snapshot and an approval binding (including private grant state)."""
    if focus is None:
        return {}, None
    _require(isinstance(focus, dict) and set(focus) - {"editor", "display", "comparison","attached_task_id","personal"} == {
        "project_id", "case_id", "revision_id", "draft", "run_id", "frame", "selection", "epoch"})
    epoch = focus["epoch"]
    _require(type(epoch) is int and epoch >= 0)
    pid = checked_id(focus["project_id"])
    grant = service.project_access(pid)
    project = next(p for p in service.list_projects() if p["project_id"] == pid)
    page = dict(project_id=pid, project_name=project["name"])
    page["permissions"] = sorted(grant["permissions"])
    if "attached_task_id" in focus:
        from . import workspace_tools
        tid = checked_id(focus["attached_task_id"])
        workspace_tools.task(service,pid,tid)
        page["attached_task_id"] = tid
    cid, rev, rid = (focus[k] for k in ("case_id", "revision_id", "run_id"))
    if cid is not None:
        case = service.get_case(checked_id(cid))
        _require(case["project_id"] == pid and case["case_id"] == cid)
        page.update(case_id=cid, case_name=case["name"], head_revision_id=case.get("revision_id"))
    if rev is not None:
        _require(cid is not None)
        saved = service.get_revision(cid, checked_id(rev))
        page.update(revision_id=rev, saved_parameters=parameters(saved["config"]))
    draft = focus["draft"]
    if draft is not None:
        _require(isinstance(draft, dict) and all(_allowed(k, v) for k, v in draft.items()))
        page["unsaved_parameters"] = draft
    if rid is not None:
        _require(cid is not None)
        run = service.get_run(cid, checked_id(rid))
        _require(run["case_id"] == cid and run["run_id"] == rid)
        ref = dict(case_id=cid, run_id=rid, revision_id=run["revision_id"])
        page["run"] = dict(ref, **select(run, "task_id", "status"), parameters=parameters(run.get("config")))
        if focus["frame"] is not None:
            from .result_tools import motion_windows
            windows = motion_windows(run.get("config"))
            if windows:
                page["run"]["motion_windows_s"] = windows
            _playback(service, page, ref, focus["frame"], focus["selection"], focus.get("display"))
    _require("display" not in focus or "display" in page)
    stamps = None
    if "comparison" in focus:
        from . import compare_tools
        stamps = compare_tools.resolve(service, page, focus["comparison"])
    _require("frame" in page or focus["frame"] is None and focus["selection"] is None)
    if "editor" in focus:
        _require(pid != "legacy" and "frame" not in page and (rev or draft is not None))
        page["editor"] = editor_info(focus["editor"])
    if "personal" in focus:
        ref = focus["personal"]
        _require("editor" in page and isinstance(ref, dict) and set(ref)-{"page_only"} == {"draft_id","seq","digest"}
                 and type(ref["seq"]) is int and ("page_only" not in ref or ref["page_only"] is True))
        row = service.personal_drafts(pid).get(checked_id(ref["draft_id"]), {})
        _require(row["state"] == "active" and not row["publication"] and
                 (row["seq"],row["digest"]) == (ref["seq"],ref["digest"]) and
                 (row["case_id"],row["base_revision"]) == (cid,rev))
        if not ref.get("page_only"):
            content = row["content"]
            _require(("blank" in content) == bool(page["editor"].get("blank")))
            if draft is not None:
                trusted = _draft_parameters(content)
                _require(draft == trusted)
                page["unsaved_parameters"] = trusted
            else:
                _require(rev and content.get("config") == saved["config"])
        page["personal"] = ref
    paths = set(page.get("saved_parameters", {})) | set(draft or {}) | set(page.get("run", {}).get("parameters", {}))
    page["units"] = {k: unit for k, unit in PARAMETERS.items() if unit and k in paths}
    if "geometry.end" in paths:
        page["units"]["geometry.end"] = "m"
    binding = digest([page, epoch, stamps, select(grant, "role", "revision", "granted_at", "user_id")])
    return page, binding
