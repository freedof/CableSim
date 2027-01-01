"""Resolve a page-owned draft preview. Never accept a candidate or execute a mutation."""
import math

from dynamics_solver_backend import storage
from . import project_actions, registry, skill_catalog
from .planner import PlanError


def _positive(x):
    return type(x) in (float, int) and 0 < x < math.inf


def preview(service, data):
    keys = {"project", "case_id", "revision_id", "id", "version", "workflow_version", "digest", "target", "length_m"}
    if set(data) != keys or data["id"] != "remesh-cable" or not data["project"]:
        raise PlanError("请在当前工程预览已登记的网格重划技能")
    skill = next((s for s in registry.skill_index() if s["id"] == data["id"]), None)
    if not skill or "workflow_version" not in skill:
        raise PlanError("建模技能未启用")
    package = skill_catalog.load(skill)
    if (any(type(data[k]) is not int or data[k] != skill[k] for k in ("version", "workflow_version"))
            or data["digest"] != package["digest"]):
        raise storage.Conflict("技能版本已变化，请重新打开目录")

    target, length = data["target"], data["length_m"]
    if not isinstance(target, dict) or not _positive(length) or length > 1e100:
        raise PlanError("无效的原长或网格目标")
    if set(target) == {"segments"} and type(target["segments"]) is int and 1 <= target["segments"] <= 100000:
        ds = length / target["segments"]
    elif set(target) == {"max_ds_m"} and _positive(target["max_ds_m"]) and target["max_ds_m"] <= 1e100:
        ds = float(target["max_ds_m"])
    else:
        raise PlanError("请输入 1 至 100000 的整数段数或正的最大间距 (m)")
    if not ds or length / ds > 100000.00001:
        raise PlanError("重划上限为 100000 个单元")

    # Reuse the page action's actor, epoch, project grant and revision checks.
    context = {k: data[k] for k in ("project", "case_id", "revision_id")}
    item = project_actions.preview(service, dict(context, scope="normal", blank=False,
                                               request=f"均匀重划网格 {ds} m"))
    if item.get("id") != "mesh.remesh" or item["args"]["ds"] != ds:
        raise PlanError(item.get("question") or "请确认当前工况及网格间距")
    return dict(action=item, target=target, digest=package["digest"])
