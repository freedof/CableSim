"""Preflight the whole user request. Alternatives are prose, never substitute plans."""
import math
import re
import unicodedata

from . import capabilities, edit_quantities, knowledge_queries, tool_policy
from .planner import CONTROL, FORM_FIELDS, PAYOUT, PlanError

VERSION = 1
ALTERNATIVES = {
    "solver.torsion": "若必须求扭转，请使用有截面转动自由度的模型；当前只能另行研究轴向或弯曲响应。",
    "solver.platform_feedback": "若已有平台运动时程，可另行指定运动并求缆响应；这不是双向耦合。",
    "solver.waves": "需要真实波浪载荷时请使用波浪模型；另做定常流对照须单独指定。",
    "solver.nonuniform": "如只需对照，可另行指定均匀来流；不能用平均流速替代原流场。",
    "solver.body": "如已有独立求出的拖体载荷时程，可另评估给定端力；不能据此反求拖体运动。",
    "solver.self_contact": "需要接触力时请使用支持自接触的模型；不能将缆段穿越当作接触。",
    "solver.multiple": "若各缆互不影响，可另建单缆对照；有相互作用时需要多缆模型。",
    "solver.cuda": "如接受 CPU 计算，请单独提出运行请求。本次没有启动 CPU 计算。",
    "solver.full_rod": "请先明确需要的截面自由度；只分析轴向或弯曲时可以另做 DER 对照。",
    "solver.clamp": "可另行指定端点位置或在适用单元上给定端弯矩，二者都不等于夹持。",
}
# Do not turn titles, educational questions, or explicitly excluded tasks into commands.
NAME = re.compile(r'(?:工程|项目|工况|算例|命名为|改名为)\s*[「“"]([^」”"]*)[」”"]')
NEGATIVE = re.compile(r"^(?:请|先|并且|并|且|也|但|这次|本次|暂时)*(?:不要|不必|不需要|不考虑|不使用|不用|无需|不做|禁止|别|暂不|不含扭转|不含波浪|不计波浪|不启用|不加波浪)")
EXPLAIN = re.compile(r"^(?:请|先|帮我|只|仅|给我|我想)*(?:讲解|说明|分析原因|解释|介绍|讨论|了解|咨询|告诉我|查一下资料|查询资料)")
ACTION = re.compile(r"放出|放缆|收缆|收回|收放|往返|建模|建个|建立|新建|创建|运行|计算|求解|模拟|执行|重算|复算|设置|改|调|加|施加|启用|开启|导出|下载|生成|另存|保存|显示|绘制|画出|扫描|求出|算出|帮我算|算一下|算一遍|切换|重划|旋转|平移|加载|使用|采用|做|跑")
FLOW = edit_quantities.FLOW
KIND = edit_quantities.KIND
# Mentioning one input is not permission to change a different physical field.
FIELDS = {
    **{path: re.escape(label) for path,(label,_) in FORM_FIELDS.items()},
    "initialization.mode": r"起算方式|静力平衡|静水平衡|静水初始化|按给定缆形启动",
    CONTROL+"max_speed": r"(?<!加)速度上限",
    "model.bending_coordinates": r"切线计算|弯曲坐标",
    PAYOUT+"min_first_edge_length": r"首边最小长度|最小首边长度",
    PAYOUT+"initial_first_edge_length": r"首边初长|初始首边长度",
    PAYOUT+"fairlead_mesh.near_ds": r"缆口(?:加密)?间距",
    PAYOUT+"fairlead_mesh.radius": r"加密范围|缆口加密半径",
    "geometry.line_length": r"缆长|线长|(?<!单元)长度|总长",
    "geometry.ds": r"网格|间距|单元长度|空间步长|加密|ds",
    "geometry.initial.kind": r"初始(?:形状|缆形|姿态|状态|几何|方向)|水平|竖直|垂直",
    "line.EI": r"弯曲刚度|抗弯|ei",
    "line.EA": r"轴向刚度|抗拉刚度|拉伸刚度|ea",
    "line.wet_weight_per_length": r"湿重|水中重量",
    "line.mass_per_length": r"质量|线密度",
    "line.diameter": r"直径|缆径|外径",
    "line.Cd_n": r"法向阻力|法向拖曳|cd_?n",
    "line.Cd_t": r"切向阻力|切向拖曳|cd_?t",
    "line.Ca_n": r"法向附加质量|ca_?n",
    "line.Ca_t": r"切向附加质量|ca_?t",
    "environment.water.rho": r"水密度|流体密度|rho",
    "time.dt": r"时间步|步长|dt",
    "time.t_end": r"时长|结束时间|总时间|算到|算至|跑到|运行时间|仿真时间|求解时间|计算时间",
    "output.history_interval": tool_policy.INTERVAL,
}


def _active(text):
    text = NAME.sub("", unicodedata.normalize("NFKC", text)).lower()
    clauses = re.split(r"[,;。！!\n]|(?:然后|接着|并且|再)(?=修改|导出|运行|计算|执行|新建|设置|启用)", text)
    return "，".join(part.strip() for part in clauses if part.strip() and not NEGATIVE.search(part.strip()))


def _issue(kind, key, reason, suggestion, source):
    return dict(kind=kind, id=key, reason=reason, suggestion=suggestion, source=source)


def _wet(text, route):
    """Use the same reviewed table as capability Q&A, not a second solver rule set."""
    conditions = knowledge_queries._mentioned(text)
    if conditions is None:
        return None, ""
    current_rod = route == "wet" and not re.search(r"新建|创建|另一|从模板|从基准|对照|批量", text)
    if current_rod and not conditions.get("element"):
        conditions["element"] = "quadratic-rod"
    rod = conditions.get("element") == "quadratic-rod"
    if rod and "water" not in conditions and re.search(edit_quantities.WATER, text):
        values = edit_quantities.speeds(text)
        if len(values) == 1 and values[0] != 0:
            conditions["water"] = "uniform"
    if rod and re.search(r"(?:启用|打开|添加|设置|加上)海床(?:接触|摩擦)?", text) and "bed" not in conditions:
        return _issue("incompatible", "solver.wet", "二次杆正式湿缆入口不接受海床。",
                      "若需接触，请另选有相应接触模型的单元并核对床型；不能直接去掉海床。", "湿缆输入契约"), ""
    if not (rod and (conditions.keys() & {"water", "operation", "bed"}) or
            conditions.get("operation") and conditions.get("bed")):
        return None, ""
    result = knowledge_queries.query("get_capabilities", conditions)
    if result["status"] in ("stale", "unavailable"):
        return _issue("unknown", "solver.wet", "工况组合依据不可用。", "请先核对正式输入契约，再提交原工况。", "湿缆组合核对"), ""
    if result["conflicts"]:
        advice = []
        if rod:
            if conditions.get("water") == "uniform":
                advice.append("保留非零来流可另评估纯轴向 DER；保留二次杆则需静水。")
            if conditions.get("operation") == "round-trip":
                advice.append("保留往返可另评估支持收放的直线单元；二次杆专项试验不是正式入口。")
            if conditions.get("bed") in ("flat", "grid"):
                advice.append("若保留海床，需另选支持该接触模型的单元。")
        if not advice:
            advice.append("请分别核对收放和海床条件；贴床输运有静水平床、纯轴向 DER 等限制。")
        return _issue("incompatible", "solver.wet", " ".join(result["conflicts"]), "".join(advice),
                      result["items"][0]["source"]), ""
    if conditions.keys() >= capabilities.CONDITIONS.keys():
        # Do not borrow a qualification from a different speed or hold time.
        exact = knowledge_queries.query("get_capabilities", {"topic": text}) if len(text) <= 200 else {}
        if not any(row.get("verification") == "verified" for row in exact.get("items", [])):
            return None, "同条件未验证，不等于不兼容。仍需按原输入校验，不能据此保证精度。"
    return None, ""


def assess(request, route=None, *, operation=False, routed=False):
    """Return no authorization, command, substitute config, or execution token."""
    if not isinstance(request, str) or not 1 <= len(request.strip()) <= 2000 or route not in (None, "wet", "line", "dry"):
        raise PlanError("操作核对只接受请求原文和可选的当前求解路线")
    text = _active(request)
    issues, notice = [], ""
    if text and (operation or (not EXPLAIN.search(text) and (routed or not tool_policy.standalone(text)))):
        for row in capabilities.match(text):
            key = row["id"]
            if row["software"] == "unsupported":
                issues.append(_issue("unsupported", key, row["title"]+"：软件尚不支持。"+row["limits"],
                                     ALTERNATIVES.get(key, "请另行明确需要的物理模型。"), row["source"]))
            elif row["agent"] == "not_connected" and ACTION.search(text):
                issues.append(_issue("not_connected", key, row["title"]+"：软件支持，助手尚未接入。",
                                     row["limits"], row["source"]))
        if re.search(r"(?:导出|另存为).{0,24}(?:step|stp|iges|stl|dxf)\b", text):
            issues.append(_issue("unknown", "export.format", "助手目录中没有这项格式转换操作。",
                                 "请核对目标格式；可在工作台手动导出已有数据，不能把数据文件当作几何模型。",
                                 capabilities.PARITY))
        if ACTION.search(text) and not re.search(r"只读|查询资料|查找参考算例", text):
            conflict, notice = _wet(text, route)
            if conflict:
                issues.append(conflict)
    answer = ""
    if issues:
        lines = ["本次请求未执行，其他步骤也没有单独执行。"]
        for issue in issues:
            lines.extend((issue["reason"], "建议："+issue["suggestion"]))
        lines.append("以上仅为建议。若要改变原工况，请另行明确要求并确认。")
        answer = "\n".join(lines)
    return dict(version=VERSION, blocked=bool(issues), issues=issues, answer=answer, notice=notice)


def require(request, route=None, *, operation=False):
    result = assess(request, route, operation=operation)
    if result["blocked"]:
        raise PlanError(result["answer"])
    return result["notice"]


PERMISSION_LABELS = {"write":"编辑", "run":"计算", "cancel":"中止任务"}


def permission_notice(permission):
    title = PERMISSION_LABELS[permission]
    return "未执行：当前工程缺少"+title+"权限。请向工程负责人申请"+title+"权限，或选择有相应权限的工程。"


def require_permissions(request, permissions, *, routed=False):
    if "write" in permissions and "run" in permissions:
        return
    if tool_policy.read_only(request) or (not routed and tool_policy.intent(request)):
        return
    active = _active(request)
    for permission, pattern in (("write", tool_policy.EDIT + "|保存工况|另存为"),
                                ("run", tool_policy.RUN)):
        if permission not in permissions and re.search(pattern, active):
            raise PlanError(permission_notice(permission))


def edit_targets(ctx):
    return edit_quantities.targets(_active(ctx["request"]), ctx["parameters"], ctx["scope"])


def _matches(value, target):
    if isinstance(target, list):
        return isinstance(value, list) and len(value) == len(target) and all(
            _matches(a,b) for a,b in zip(value,target))
    if isinstance(target, str):
        return value == target
    return value is not None and math.isclose(value, target, rel_tol=1e-10, abs_tol=1e-12)


# A model may emit a well-formed partial plan after dropping a constraint. Check
# the original user text as well as the plan, including when rechecking approval.
def check_plan(ctx, changes, tools, *, targets=None):
    require(ctx["request"], ctx.get("route"), operation=targets is not None or bool(tools))
    text = _active(ctx["request"])
    if not changes and targets is None:
        if (tools & {"save_case", "run_solver"} and "update_parameters" in ctx.get("available_tools", [])
                and re.search(tool_policy.EDIT, text)):
            raise PlanError("计划遗漏了请求中的参数调整，不能直接保存或运行原工况。请先单独确认修改。")
        return
    before = ctx["parameters"]
    structured = targets is not None
    if not structured:
        targets = edit_targets(ctx)
    for field, expected in targets.items():
        if not _matches(changes.get(field, before.get(field)), expected):
            raise PlanError("计划遗漏或改变了指定的 "+field+"，请核对数值、单位和方向。")
    editable = re.sub(r"(?:保留|保持|维持|不变更|不改)[^，。；]*?(?:不变|原样|不动|(?=，|$))", "", text)
    for field, value in changes.items():
        if field in (FLOW, KIND) or field in targets or value == before.get(field):
            continue
        if field.lower() not in editable and not re.search(FIELDS.get(field, r"(?!)"), editable):
            raise PlanError("计划含未指定的修改 "+field+"，请仅提交原请求中的参数。")
    if FLOW in changes or KIND in changes:
        if edit_quantities.HORIZONTAL.search(text) and FLOW not in targets:
            raise PlanError("左右方向不明确，请用全局坐标轴说明流向。")
        if not (structured and FLOW in targets) and not re.search(edit_quantities.WATER + r"|静水|current|无流", editable):
            raise PlanError("未要求修改来流，不能用改变水环境的方式代替原请求。请明确来流条件。")
        # Judge the proposed vector, not the pre-edit still-water flag.
        flow = changes.get(FLOW, before.get(FLOW))
        nonzero = bool(flow and any(flow))
        if changes.get(KIND) == "still":
            if FLOW in changes and nonzero:
                raise PlanError("静水与非零来流矢量矛盾，请核对原请求。")
            nonzero = False
        if ctx.get("route") == "wet" and nonzero:
            raise PlanError("二次杆正式湿缆入口只接受静水，不能提交非零来流。请保留原工况并另行选择模型。")
        if re.search(r"静水|无来流|零流速", text) and nonzero:
            raise PlanError("请求为静水，计划却引入非零来流。请核对原始输入。")
        if FLOW in targets and nonzero != any(targets[FLOW]):
            raise PlanError("计划中的来流状态与指定速度不一致。")
        speeds = edit_quantities.speeds(text)
        if len(speeds) == 1 and FLOW not in targets:
            speed = speeds[0]
            axis = re.search(r"([xyz])\s*(?:轴|向|方向|分量)", text)
            if axis:
                index = "xyz".index(axis[1])
                previous = before.get(FLOW) or [0, 0, 0]
                vector = flow if nonzero else [0, 0, 0]
                if any(previous[i] != vector[i] for i in range(3) if i != index):
                    raise PlanError("计划改变了未指定的来流分量，请保留其他方向的流速。")
                actual = vector[index]
            else:
                actual = math.hypot(*flow) if nonzero else 0
                previous = before.get(FLOW) or [0, 0, 0]
                length = math.hypot(*previous)
                if length and actual and not re.search("方向|分量|流向", text) and any(
                        not math.isclose(a/length, b/actual, abs_tol=1e-10) for a, b in zip(previous, flow)):
                    raise PlanError("仅指定流速大小时不能改变原来流方向，请核对速度向量。")
            if not math.isclose(actual, speed if axis else abs(speed), rel_tol=1e-10, abs_tol=1e-12):
                raise PlanError("计划中的来流与原请求不一致，不能改用静水或其他流速。请明确流速与方向。")
