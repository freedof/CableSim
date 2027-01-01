"""Bound project actions for a current variant or a comparison of named saved cases."""
import math
import re
import unicodedata

from . import edit_quantities as units, operation_guard
from .planner import PlanError

# Expose both choices without sharing project identifiers or other case contents.
PROMPT = """你是缆索工况规划器。按请求选择 tools 中的一个工具，输出唯一 JSON 对象
{"tool":"工具名","command":按工具要求填写的对象}，不能把 command 编码为字符串。
draft.velocity 是当前打开版本的均匀来流向量（XYZ，m/s）。另存参数副本是一项待审提议，
相对变化以该向量为基准，不修改原件。读取已保存工况时不得猜测数值。
不执行、批准或添加额外步骤。意图不明确或含独立操作时只返回 {"question":"澄清问题"}。"""
TOOLS = {
    "case.save_as": '调整均匀来流并另存一份，command 是对象 {"name":"新工况名称","velocity":[X,Y,Z]}，单位 m/s，按当前值计算倍率。',
    "case.list": '核对两个已保存工况的来流，command 是对象 {"names":["第一个名称","第二个名称"]}，按用户顺序。'
}
NAME = r'[「“"]?([^「」“”，,；;、。?？/\\|"<>\n]{1,80}?)[」”"]?'
READ = re.compile(r"(?:请|查看|查询|比较|核对|告诉我|请问)*\s*(?:工况|算例)?"+NAME+
                  r"\s*(?:和|与|、)\s*(?:工况|算例)?"+NAME+r"\s*的(?:来流速度|来流|流速)(?:分别|各自)?(?:为|是)?(?:多少|多大)?[？?。]?")
COPY = re.compile(r"(.+?)[,，;；]\s*(?:并)?另存为(?:新工况|新算例)?\s*"+NAME+r"[。！!]?")
EDIT = re.compile(r"(?:请|把|将|刚才的|当前的|原来的|这个工况的|\s)*(?:来流速度|来流|水流|流速)\s*"
                  r"(?:(?:改成|改为|设为|调整为|设置为|调为)?\s*(?:沿|朝)?\s*"
                  r"(?:[+-]\s*[xyz]|[xyz]\s*轴?[正负](?:方向|向)?)\s*(?:方向)?\s*的?\s*(?:"+units.SPEED.pattern+r")"
                  r"|翻倍|加倍|减半)")


def intent(request, *, selected=None):
    text = request.strip()
    match = READ.fullmatch(text) if selected in (None,"case.list") else None
    if match:
        return "case.list", [s.strip() for s in match.groups()]
    if selected and selected!="case.save_as":
        return None
    match = COPY.fullmatch(text)
    if not match and re.search(r"[,，;；]\s*(?:并)?另存为",text) and re.search(units.WATER,text):
        raise PlanError("请一次只给一个副本名称，不附带其他操作。")
    if match and re.search(units.WATER, match[1]):
        change = unicodedata.normalize("NFKC", match[1]).lower()
        if not EDIT.fullmatch(change) or re.search(r"然后|计算|运行|求解|覆盖|删除|另存|不要|跳过", match[2]):
            raise PlanError("请只指定一项来流调整及新工况名称，不会保存部分变更。")
        return "case.save_as", match[2].strip()


def target(request, previous, route):
    if not isinstance(previous, list) or len(previous)!=3 or not all(
            type(v) in (int,float) and math.isfinite(v) for v in previous):
        raise PlanError("需要已保存的均匀来流速度。")
    clause = COPY.fullmatch(request.strip())[1]
    ctx = dict(request=clause, parameters={units.FLOW:previous, units.KIND:"constant"}, route=route, scope="normal")
    vector = operation_guard.edit_targets(ctx).get(units.FLOW)
    if vector is None and clause.strip().endswith(("翻倍","加倍","减半")) and any(previous):
        factor = .5 if clause.strip().endswith("减半") else 2
        vector = [factor*v for v in previous]
    if not vector or not all(math.isfinite(v) for v in vector):
        raise PlanError("需要明确的流速和方向；静水没有可沿用的非零流速。")
    operation_guard.check_plan(ctx, {units.FLOW:vector}, {"update_parameters"})
    return vector


def verify(tool, command, ctx):
    key, value = intent(ctx["request"])
    if key != tool or not isinstance(command, dict):
        raise PlanError("工况操作与请求不符")
    if key == "case.list":
        if command != {"names":value}:
            raise PlanError("核对名称与请求不符")
    else:
        facts = ctx["basis"]["draft"]
        vector = target(ctx["request"], facts["velocity"], facts.get("route"))
        actual = command.get("velocity")
        if (set(command)!={"name","velocity"} or command["name"]!=value or not isinstance(actual,list)
                or len(actual)!=3 or not all(type(v) in (float,int) and math.isclose(v,w,rel_tol=1e-12)
                                            for v,w in zip(actual,vector))):
            raise PlanError("副本名称、方向或来流速度与原请求不符，未保存。")
    return {"steps":[{"tool":key,"arguments":{"command":command}}]}
