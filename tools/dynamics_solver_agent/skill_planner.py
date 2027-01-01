"""Read-only workflow preflight. No model, result reader, execution or plan store."""
import re
import unicodedata

from dynamics_solver_backend import analysis, skill_store, storage
from . import assessment, personal_skills, registry, skill_catalog
from .planner import PlanError

QUANTITIES = {"fairlead_tension": ("缆口张力", "N"), "tip_z": ("末端 Z", "m"), "min_z": ("最低点 Z", "m")}
NUMBER = r"([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)"
UNITS = {"秒": ("s", 1), "s": ("s", 1), "ms": ("s", .001), "毫秒": ("s", .001),
         "n": ("N", 1), "牛": ("N", 1), "牛顿": ("N", 1), "kn": ("N", 1000),
         "m": ("m", 1), "米": ("m", 1), "mm": ("m", .001), "毫米": ("m", .001),
         "cm": ("m", .01), "厘米": ("m", .01)}


def _number(raw, expected):
    factor = 1
    if isinstance(raw, dict) and set(raw) == {"value", "unit"} and isinstance(raw["unit"], str):
        unit, factor = UNITS.get(raw["unit"].strip().lower(), (None, None))
        if unit != expected:
            raise PlanError("单位不匹配，需要 " + expected)
        raw = raw["value"]
    if not analysis.numeric(raw) or raw < 0 or not analysis.numeric(raw * factor):
        raise PlanError("保存时刻和容差必须是非负有限数")
    return float(raw * factor)


def has_observation(text):
    """A single timestamp plus a specific observable, not just a topic or a question mark."""
    return bool(_quantity_matches(text) and re.search(NUMBER + r"\s*(ms|毫秒|秒|s)(?![a-z/])", text))


def _quantity_matches(text):
    return [key for key, pattern in (
        ("fairlead_tension", r"(?:导?缆口|拖点|首端).{0,3}张力|fairlead_tension"),
        ("tip_z", r"(?:末端|尾端).{0,2}(?:高度|z)|tip_z"),
        ("min_z", r"最低点|最低高度|min_z")) if re.search(pattern, text)]


def _intent(text, selected):
    """Recognize a narrow comparison request, never fall back to the first catalog entry."""
    if not isinstance(text, str) or not text.strip() or len(text) > 2000:
        raise PlanError("请提供明确的预览请求")
    text = unicodedata.normalize("NFKC", text).lower()
    if (re.search(r"不要|取消|别做|不需要", text) or
            re.search(r"是什么|什么是|什么意思|如何|怎么|解释|介绍|原理", text) and not has_observation(text)):
        return None
    if not selected and not re.search(r"网格.{0,8}(?:收敛|加密|对比|比较)|加密趋势|最细两档|观测阶|review-mesh|(?:对比|比较|核对).{0,12}网格", text):
        return None
    if re.search(r"重算|补算|重跑|重划|重新划|启动|求解|修改|保存工况|全程|峰值|最大值|时间步收敛|参数扫描", text):
        raise PlanError("本技能仅预览已有运行在一个保存时刻的网格对照")
    return observation_fields(text)


def observation_fields(text):
    """Extract measurement evidence without deciding which workflow to run."""
    fields = {}
    quantities = _quantity_matches(text)
    if len(quantities) > 1:
        raise PlanError("一次预览只比较一个物理量")
    if quantities:
        fields["quantity"] = quantities[0]
    times = re.findall(NUMBER + r"\s*(ms|毫秒|秒|s)(?![a-z/])", text)
    if len(times) > 1 or re.search(r"\d\s*(?:至|到|~|、|[-–])\s*\d", text):
        raise PlanError("请选择一个保存时刻，不是时间区间")
    if times:
        value, unit = times[0]
        fields["time_s"] = _number(dict(value=float(value), unit=unit), "s")
    limit = r"(?:容差|不超过|不大于|小于等于|差值上限|上限|≤|<=)\s*(?:为|是|:|=|≤|<=)?\s*"
    matches = re.findall(limit + NUMBER + r"\s*([a-z/%]+|牛顿|牛|毫米|厘米|米|秒)?", text)
    if len(matches) > 1 or (not matches and re.search(limit, text)):
        raise PlanError("请指定一个带单位的绝对差上限")
    if matches:
        value, unit = matches[0]
        if not unit or unit not in UNITS:
            raise PlanError("请明确容差单位，张力用 N，高度用 m")
        fields["tolerance"] = dict(value=float(value), unit=unit)
    return fields


def _references(service, project, runs):
    if not isinstance(runs, list) or len(runs) > 3:
        raise PlanError("请选择两至三次已完成的计算")
    if runs and not project:
        raise PlanError("引用运行前请选择工程")
    rows, seen = [], set()
    keys = {"case_id", "revision_id", "run_id"}
    for ref in runs:
        if not isinstance(ref, dict) or set(ref) != keys | {"kind"} or ref.get("kind") != "run":
            raise PlanError("只接受绑定工况和版本的运行引用")
        ids = {key: storage.checked_id(ref[key]) for key in keys}
        if ids["run_id"] in seen:
            raise PlanError("不能重复使用同一次运行")
        seen.add(ref["run_id"])
        info = service.run_input_metadata(project, **ids)
        config = info.pop("config")
        ds = config.get("geometry", {}).get("ds")
        if not analysis.numeric(ds) or ds <= 0 or "quadratic" in str(config.get("model", {}).get("element", "")):
            raise PlanError("请选择有明确网格间距的直线单元运行")
        publication = info.pop("publication")
        rows.append(dict(ref=ref, ds_m=ds, input_digest=registry.fingerprint(info),
                         publication_digest=registry.fingerprint(publication)))
    rows.sort(key=lambda row: -row["ds_m"])
    if len({r["ds_m"] for r in rows}) != len(rows):
        raise PlanError("各档网格间距须不同")
    return rows


def preview(service, data):
    if not isinstance(data, dict) or set(data) - {"project", "id", "version", "workflow_version", "digest", "inputs", "request"}:
        raise PlanError("只接受技能、版本、请求和预览输入")
    fields = data.get("inputs", {})
    if not isinstance(fields, dict) or set(fields) - skill_catalog.MESH_FIELDS.keys():
        raise PlanError("存在未登记的技能参数")
    fields = fields.copy()
    sid = data.get("id")
    if "request" in data:
        if set(fields) - {"runs"}:
            raise PlanError("请使用文字请求或表单参数之一")
        parsed = _intent(data["request"], sid == "review-mesh" or skill_store.personal(sid))
        if parsed is None:
            return dict(status="unmatched", preview_only=True, message="仅询问方法或未识别网格对照，不生成计划")
        fields.update(parsed)
        if sid is None:
            sid = "review-mesh"
    if skill_store.personal(sid):
        item, flow = personal_skills.resolve(service.identity, sid)
        source = "personal"
        defaults = item["definition"]["defaults"].copy()
        if "quantity" in fields and fields["quantity"] != defaults.get("quantity"):
            defaults.pop("tolerance", None)
        fields = {**defaults, **fields}
        if "tolerance" in fields and fields["tolerance"] is None:
            fields.pop("tolerance")
    else:
        item = next((row for row in registry.skill_index() if row["id"] == sid), None)
        if not item or "workflow_version" not in item:
            raise PlanError("技能未登记预览流程")
        flow = skill_catalog.load(item)
        source = "builtin"
    release = data.get("version", item["version"])
    spec = flow["manifest"]
    if spec["mode"] != "read":
        raise PlanError("建模技能须在原页面预览与确认")
    version = data.get("workflow_version", spec["workflow_version"])
    if (type(release) is not int or release != item["version"]
            or type(version) is not int or version != spec["workflow_version"]
            or data.get("digest", flow["digest"]) != flow["digest"]):
        raise storage.Conflict("技能版本已变化，请重新打开目录")
    project = data.get("project")
    grant = service.project_access(storage.checked_id(project)) if project is not None else None
    rows = _references(service, project, fields.pop("runs", []))
    missing = []
    if not project:
        missing.append("project")
    if len(rows) < spec["inputs"]["runs"]["min_items"]:
        missing.append("runs")
    if "time_s" in fields:
        fields["time_s"] = _number(fields["time_s"], "s")
    else:
        missing.append("time_s")
    if "quantity" not in fields:
        missing.append("quantity")
    elif fields["quantity"] not in spec["inputs"]["quantity"]["enum"]:
        raise PlanError("请选择缆口张力、末端 Z 或最低点 Z")
    elif "tolerance" in fields:
        fields["tolerance"] = _number(fields["tolerance"], QUANTITIES[fields["quantity"]][1])
    if "quantity" not in fields and "tolerance" in fields:
        raise PlanError("请先明确比较物理量，再指定对应单位的容差")
    response = dict(preview_only=True, id=sid, source=source, version=release,
                    workflow_version=version, digest=flow["digest"],
                    inputs=fields, runs=rows, missing=missing)
    if missing:
        return dict(response, status="needs_input")
    query = dict(tool="review_mesh", axis="ds", sampling="saved_frames", **fields)
    # Validate against the analysis interface, but do not resolve evidence or read a single frame.
    assessment._validate(dict(runs=[r["ref"] for r in rows], query=query))
    label, unit = QUANTITIES[fields["quantity"]]
    plan = dict(project=project, skill=sid, source=source, version=release, workflow_version=version, digest=flow["digest"],
                runs=rows, query=query, quantity_label=label, unit=unit, steps=flow["steps"],
                mode="read", limits=spec["limits"], effects=dict(writes=0, new_runs=0, model_calls=0))
    scope = {k: grant.get(k) for k in ("workspace_id", "user_id", "revision", "permissions")}
    return dict(response, status="preview", plan=plan, plan_digest=registry.fingerprint([scope, plan]))
