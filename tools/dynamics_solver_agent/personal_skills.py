"""Personal skills are typed presets of trusted read operations, never uploaded programs."""
import re

from dynamics_solver_backend import AccessDenied, analysis, skill_store, storage
from . import registry, skill_catalog
from .planner import PlanError


def _ref(value):
    if (not isinstance(value, dict) or set(value) != {"id", "version", "digest"}
            or not isinstance(value["id"], str) or type(value["version"]) is not int
            or not isinstance(value["digest"], str) or not re.fullmatch("[0-9a-f]{64}", value["digest"])):
        raise PlanError("请提供完整的技能版本引用")
    return value


def _check_head(row, ref):
    if any(row[k] != ref[k] for k in ("id", "version", "digest")):
        raise storage.Conflict("技能已有变更，请重新打开目录")


def _definition_flow(sid, definition):
    operation = definition["operation"]
    adapter = skill_catalog.OPERATIONS.get(operation)
    if not adapter or adapter["version"] != definition["operation_version"]:
        raise PlanError("原核对操作版本不可用，请重新核对定义")
    origin = definition.get("origin")
    if origin:
        releases = skill_catalog.releases().get(origin["id"], [])
        if not any(r["version"] == origin["version"] and r["digest"] == origin["digest"]
                   and r["enabled"] is True for r in releases):
            raise PlanError("来源内置版本已停用或不可验证，不自动改用新版")
    spec, flow = skill_catalog.contract(sid, definition["workflow_version"], operation, definition["step"])
    return dict(manifest=spec, steps=flow["steps"])


def resolve(actor, sid):
    row = skill_store.history(actor, sid)[0]
    if row["archived"]:
        raise AccessDenied("个人技能已移除")
    flow = _definition_flow(sid, row["definition"])
    return row, dict(flow, digest=row["digest"])


def catalog(actor):
    result = skill_catalog.discover()
    records = skill_store.current(actor)
    result["personal_enabled"] = records is not None
    for row in records or []:
        definition = row["definition"]
        item = dict(id=row["id"], version=row["version"], digest=row["digest"], source="personal",
                    aliases=[], mode="read", preview=False, **definition)
        try:
            spec = _definition_flow(row["id"], definition)["manifest"]
            item.update(preview=True, inputs=spec["inputs"], limits=spec["limits"])
        except PlanError as exc:
            item["reason"] = str(exc)
        result["items"].append(item)
    return result


def _text(value, limit, required=False):
    if (not isinstance(value, str) or len(value) > limit or not value.isprintable()
            or required and not value.strip()):
        raise PlanError("请核对技能名称和说明的长度与格式")
    return value.strip()


def _defaults(raw):
    if not isinstance(raw, dict) or set(raw) - {"time_s", "quantity", "tolerance"}:
        raise PlanError("技能不能保存运行、文件、脚本或未登记字段")
    fields = {}
    if "quantity" in raw:
        if raw["quantity"] not in skill_catalog.MESH_FIELDS["quantity"]["enum"]:
            raise PlanError("请选择支持的物理量")
        fields["quantity"] = raw["quantity"]
    for key in ("time_s", "tolerance"):
        if key in raw:
            if not analysis.numeric(raw[key]) or raw[key] < 0:
                raise PlanError("保存时刻和容差需要非负有限值")
            fields[key] = float(raw[key])
    if "tolerance" in fields and "quantity" not in fields:
        raise PlanError("设置容差之前需指定物理量")
    return fields


def _prepare(actor, draft):
    if not isinstance(draft, dict) or set(draft) - {
            "title", "description", "operation", "defaults", "copy_from", "edit"}:
        raise PlanError("请只提交个人技能定义及原版本引用")
    if "edit" in draft and "copy_from" in draft:
        raise PlanError("编辑和另存不能同时进行")
    definition = dict(title=_text(draft.get("title"), 60, True),
                      description=_text(draft.get("description", ""), 240),
                      defaults=_defaults(draft.get("defaults", {})))
    op = draft.get("operation")
    if op != "evidence.review_mesh":
        raise PlanError("只能注册已开放的网格核对操作")
    definition.update(operation=op, operation_version=skill_catalog.OPERATIONS[op]["version"],
                      workflow_version=1, step="compare")
    edit = None
    if "edit" in draft or "copy_from" in draft:
        ref = _ref(draft["edit"] if "edit" in draft else draft["copy_from"])
        sid = ref["id"]
        if "edit" in draft:
            if not skill_store.personal(sid):
                raise AccessDenied("内置技能不能修改")
            edit = ref
        if skill_store.personal(sid):
            src, _ = resolve(actor, sid)
            _check_head(src, ref)
            base = src["definition"]
            for key in ("origin", "workflow_version", "operation_version", "step"):
                if key in base:
                    definition[key] = base[key]
        else:
            item = next((r for r in registry.skill_index() if r["id"] == sid), None)
            if not item or "workflow_version" not in item:
                raise PlanError("只可另存已登记流程的技能")
            source = skill_catalog.load(item)
            _check_head(dict(item, digest=source["digest"]), ref)
            step = source["steps"][0]
            if step["operation"] != op:
                raise PlanError("另存时不能更换操作")
            definition.update(origin=ref, workflow_version=item["workflow_version"], step=step["id"])
    flow = _definition_flow("candidate", definition)
    user = actor.me()
    proof = registry.fingerprint([user["workspace_id"], user["user_id"], definition, draft.get("copy_from"), edit, flow])
    return dict(definition=definition, edit=edit, preview_digest=proof, steps=flow["steps"],
                version=edit["version"] + 1 if edit else 1, source="personal", preview_only=True)


def change(actor, action, data):
    if action == "archive":
        if set(data) != {"skill", "confirmed"} or data["confirmed"] is not True:
            raise PlanError("移除个人技能需要确认")
        return skill_store.publish(actor, None, _ref(data["skill"]), archive=True)
    if action == "preview" and set(data) == {"draft"}:
        return _prepare(actor, data["draft"])
    if (action != "register" or set(data) != {"draft", "preview_digest", "confirmed"}
            or data["confirmed"] is not True):
        raise PlanError("注册前请先预览并确认")
    candidate = _prepare(actor, data["draft"])
    if data["preview_digest"] != candidate["preview_digest"]:
        raise storage.Conflict("个人技能参数或来源已变更，请重新预览")
    return skill_store.publish(actor, candidate["definition"], candidate["edit"])
