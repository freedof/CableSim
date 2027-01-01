"""Installed workflow declarations. Discovery never imports or executes a skill package."""
import json
import re

from dynamics_solver_backend import storage
from dynamics_solver_contracts.project_actions import MODELING
from . import registry, tool_policy
from .planner import PlanError

# The adapter, not a package or model, sets the effect, units and call budget.
MESH_FIELDS = {
    "runs": {"type": "run_ref_list", "min_items": 2, "max_items": 3},
    "time_s": {"type": "number", "unit": "s", "min": 0},
    "quantity": {"enum": ["tip_z", "min_z", "fairlead_tension"]},
    "tolerance": {"type": "number", "unit": "quantity_unit", "min": 0, "optional": True},
}
OPERATIONS = {
    "evidence.review_mesh": dict(version=1, tool="review_mesh", inputs=MESH_FIELDS,
                                 outputs=["facts", "digest"], permission="read"),
}


def _unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise PlanError("流程声明有重复字段")
    return obj


def _declaration(skill, name):
    raw = registry._read(registry.ROOT / "skills", skill + "/" + name + ".json")
    return json.loads(raw, object_pairs_hook=_unique)


def releases():
    return json.loads(registry._read(registry.ROOT / "skills", "releases.json"), object_pairs_hook=_unique)


def contract(sid, version, name, step):
    op = OPERATIONS.get(name)
    if not op:
        raise PlanError("流程引用了未登记的操作")
    tool = tool_policy.TOOLS.get(op["tool"])
    if not tool or tool.channel != "evidence" or tool.permission != op["permission"] or tool.background:
        raise PlanError("核对工具不可用或权限不匹配")
    if not isinstance(step, str) or not re.fullmatch("[a-z][a-z0-9_]{0,31}", step) or step == "input":
        raise PlanError("无效的步骤编号")
    header = dict(schema=1, id=sid, workflow_version=version)
    manifest = dict(header, mode="read", inputs=op["inputs"], outputs=op["outputs"],
                    limits=dict(steps=1, model_calls=1, new_runs=0))
    action = dict(id=step, operation=name, operation_version=op["version"],
                  bind={key: "input." + key for key in op["inputs"]})
    bindings = {key: step + "." + key for key in op["outputs"]}
    return manifest, dict(header, steps=[action], **{"return": bindings})


def package_digest(item, *declarations):
    text = registry._read(registry.ROOT / "skills", item["id"]+"/SKILL.md").decode("utf-8")
    return registry.skill_digest(item, text, *declarations)


def _compile(item):
    sid = item["id"]
    if not re.fullmatch("[a-z0-9]+(?:-[a-z0-9]+)*", sid):
        raise PlanError("无效的技能编号")
    version = item["workflow_version"]
    if type(version) is not int or version < 1:
        raise PlanError("不支持此流程版本")
    manifest = _declaration(sid, "manifest")
    workflow = _declaration(sid, "workflow")
    if sid == "mesh-study":
        header = dict(schema=1, id=sid, workflow_version=1)
        inputs = dict(base=dict(type="revision_ref"),
                      sizes_m=dict(type="number_list", unit="m", min_items=2, max_items=3),
                      budget=dict(type="integer", min=2, max=3),
                      tolerance_N=dict(type="number", min=0, unit="N", optional=True))
        expected = dict(header, mode="background", inputs=inputs, outputs=["batch_id", "analysis"],
                        limits=dict(steps=3, new_runs=3, model_calls=0))
        steps = [dict(id=k, operation=op, operation_version=1) for k, op in (
            ("variants", "scan.prepare"), ("solve", "batch.submit"), ("analyze", "batch.mesh_peaks"))]
        flow = dict(header, approval="plan", steps=steps)
        if version != 1 or registry.fingerprint([manifest, workflow]) != registry.fingerprint([expected, flow]):
            raise PlanError("后台网格技能的操作、审批或预算与登记契约不符")
        return dict(manifest=manifest, steps=steps, digest=package_digest(item, manifest, workflow))
    if sid == "remesh-cable":
        # This adapter belongs to the originating editor, never to the evidence runner.
        action = MODELING.get("mesh.remesh", {})
        if not (action.get("version") == 1 and action.get("effect") == "page"
                and action.get("permission") == "write" and action.get("approval") is True):
            raise PlanError("网格重划操作或审批契约已变化")
        header = dict(schema=1, id=sid, workflow_version=1)
        expected = dict(header, mode="draft", inputs={"target": {"one_of": ["segments", "max_ds_m"]}},
                        outputs=["candidate", "bindings"], limits=dict(steps=1, model_calls=0, new_runs=0))
        step = dict(id="remesh", operation="mesh.remesh", operation_version=1, bind={"target": "input.target"})
        flow = dict(header, steps=[step], approval="origin_page")
        if version != 1 or registry.fingerprint([manifest, workflow]) != registry.fingerprint([expected, flow]):
            raise PlanError("重划流程必须在原页面确认，只允许一次网格与载荷联合变更")
        return dict(manifest=manifest, steps=[step], digest=package_digest(item, manifest, workflow))
    # v1 only admits a single registered read adapter, with direct input/output bindings.
    # Match the full typed contract, including optionality, instead of interpreting expressions.
    steps = workflow.get("steps")
    if not isinstance(steps, list) or len(steps) != 1:
        raise PlanError("首版预览只允许一个只读步骤")
    name = steps[0].get("operation")
    op = OPERATIONS.get(name)
    if not op or op["tool"] not in item["suggested_tools"]:
        raise PlanError("流程引用了未登记的操作")
    expected, expected_flow = contract(sid, version, name, steps[0].get("id"))
    if registry.fingerprint([manifest, workflow]) != registry.fingerprint([expected, expected_flow]):
        raise PlanError("流程字段、类型、版本、绑定或预算与登记契约不符")
    return dict(manifest=manifest, steps=steps, digest=package_digest(item, manifest, workflow))


def package(item):
    try:
        return _compile(item) if "workflow_version" in item else dict(digest=package_digest(item))
    except (OSError, ValueError, TypeError, AttributeError, RecursionError) as exc:
        raise PlanError("流程声明缺失或格式无效") from exc


def current_release(item, ledger=None):
    history = (releases() if ledger is None else ledger).get(item["id"], [])
    if not history or history[-1]["version"] != item["version"]:
        raise PlanError("技能版本尚未发布")
    if history[-1]["enabled"] is not True:
        raise PlanError("内置版本已停用")
    return history[-1]


def load(item, ledger=None):
    release = current_release(item, ledger)
    flow = package(item)
    if release["digest"] != flow["digest"]:
        raise PlanError("技能内容与已发布版本不符")
    return flow


def discover():
    ledger = releases()
    items = []
    for skill in registry.skill_index():
        row = {key: skill[key] for key in ("id", "version", "title", "aliases")}
        items.append(row)
        row.update(mode="description", preview=False, source="builtin", releases=ledger.get(skill["id"], []))
        try:
            compiled = load(skill, ledger)
        except PlanError as exc:
            row["reason"] = str(exc)
            continue
        if "workflow_version" not in skill:
            continue
        spec = compiled["manifest"]
        row.update(mode=spec["mode"], preview=True, workflow_version=spec["workflow_version"],
                   inputs=spec["inputs"], limits=spec["limits"], digest=compiled["digest"],
                   operation=compiled["steps"][0]["operation"])
    return dict(items=items, preview_only=True)
