"""Validate an untrusted edit proposal against the current draft, never execute it."""
import math
import re

from . import edit_quantities as units, operation_guard, planner, tool_policy
from .planner import PlanError

FLOW = units.FLOW
KIND = units.KIND
SAVE = "case.save_as"
EDIT = "update_parameters"
MISSING = {
    "length": "目标缆长或增减比例", "spacing": "网格间距", "speed": "流速大小",
    "direction": "来流方向或 XYZ 速度分量", "name": "副本名称", "time": "时间和单位",
}
HELP = {
    EDIT: '设置一个或多个草稿参数，不保存。普通均匀网格间距用 geometry.ds，不是局部重划。'
          '参数 {"changes":{"字段路径":数值或枚举}}。绝对值换算到所列单位。'
          '追问中未重新点名字段而沿用刚才的参数时，字段路径仅填 last，例如 {"changes":{"last":{"scale":2}}}。'
          '只改当前表单已开放字段，不启用控制器、摩擦或其他模式。收放基准速度不是来流速度。'
          '起算方式仅在用户明确要求时更改。static 按工况来流求静力平衡；static-still-water 先求静水平衡再加载原来流，不修改流速；given 按给定缆形启动。切换后再调静力容差。这不会运行求解器。'
          '字段：' + "，".join((planner.FORM_FIELDS[k][0]+"=" if k in planner.FORM_FIELDS else "")+
                              k+" ("+str(v)+")" for k,v in planner.PARAMETERS.items()),
    SAVE: '仅在要求保留原件并新增一份工况时使用。改变当前工况的名字用 case.rename。仅需新名称 name，不含引号，原稿其它参数自动沿用。'
          '例如“另存为基线”用 {"name":"基线"}；“另存一份”未指定名字，才追问 name。'
          '若同时调整均匀来流，必须再带 changes，且只能改 environment.water.current.velocity。'
          '其他修改与另存组合先澄清。不要把保留原件理解为禁止建副本。',
}
GUIDE = """update_parameters 和 case.save_as 的 changes 只写要改的字段，不写保持不变的字段。
保持原条件不是切换设置。例如保留静水时不要重填流速或切换来流类型；明确改为静水时才设置零流速。
相对变化不用猜原值，字段值用 {"scale":倍率}，按本地当前值乘倍率。例：降低10%用 {"scale":0.9}。
来流直接给 environment.water.current.velocity 的 [X,Y,Z] 数组，单位 m/s，沿指定轴则其余为零；
从正方向往负方向流取负值，指定多个分量时一起填写。流速整体按倍数变动用 scale 保留方向。
追问前逐项复核：只核对此操作必需的参数。中文数字、可换算的单位、明确的倍率、带方向的分量都算已给出。
只问仍缺失或相互矛盾的项，不重复问已给出的部分，不替用户补单位、方向或名称。
例如已给流速大小但没有方向时，只返回 {"tool":"update_parameters","clarify":true,"missing":["direction"]}。可用缺项：""" + "、".join(
    k+"="+v for k,v in MISSING.items())


def validate(tool, args):
    if not isinstance(args, dict):
        raise PlanError("需要结构化修改参数")
    if tool == SAVE:
        if (set(args) not in ({"name"}, {"name", "changes"}) or not isinstance(args["name"], str)
                or not args["name"].strip()):
            raise PlanError("请指定一个新工况名称，不要附加其他操作。")
        if "changes" not in args:
            return
    elif tool != EDIT or set(args) != {"changes"}:
        raise PlanError("仅接受草稿修改")
    changes = args["changes"]
    if not isinstance(changes, dict) or not changes or (tool == SAVE and set(changes) != {FLOW}):
        raise PlanError("修改内容为空，或另存时含来流以外的修改。")
    for field, value in changes.items():
        if field not in planner.PARAMETERS:
            raise PlanError("参数不在允许修改的范围内。")
        if isinstance(value, dict):
            if (set(value) != {"scale"} or not planner.number(value["scale"]) or value["scale"] <= 0
                    or isinstance(planner.PARAMETERS[field], tuple)):
                raise PlanError("相对修改需要有效的正倍率。")
        elif not planner.parameter_value(field, value):
            raise PlanError("参数类型不符，请核对单位和向量维数。")


def _scales(text):
    for token, factor in units.RELATIVE.items():
        for match in re.finditer(token, text):
            yield match.start(), factor
    for match in re.finditer(r"(增加|减少|降低|提高|缩短|延长|增大|减小)\s*("+units.NUMBER+r")\s*(%|成)", text):
        op, number, suffix = match.groups()
        ratio = units._value(number, "") / (100 if suffix == "%" else 10)
        yield match.start(), 1 - ratio if op in ("减少","降低","缩短","减小") else 1 + ratio
    for match in re.finditer(r"(?:调整为|调整到|改为|改成|变为|调为|调到|设为|设置为|乘以|乘)\s*(?:原来?的?)?\s*("+units.NUMBER+r")\s*倍", text):
        yield match.start(), units._value(match[1], "")
    # Increasing by one original amount doubles it; setting it to one times does not.
    for match in re.finditer(r"(?:增加|增大|加大|提高)\s*("+units.NUMBER+r")\s*倍", text):
        yield match.start(), 1 + units._value(match[1], "")


def _scaled(field, before, factor):
    prior = before[field]
    if field == FLOW:
        if before.get(KIND) == "still" or not any(prior):
            raise PlanError("静水没有可沿用的流向，请明确指定流速和方向。")
        return [x * factor for x in prior]
    return prior * factor


def _components(text, previous):
    """Verify explicit signed XYZ components with a shared velocity unit."""
    pairs = re.findall(r"([xyz])\s*(?:分量|方向|向|轴)?\s*(?:为|是|=|:)?\s*("+units.NUMBER+r")",text)
    if len(pairs) < 2:
        return None
    distance = re.findall("("+units.DIST+r")\s*/\s*(?:s|秒)",text)
    if len(set(distance)) != 1 or len(dict(pairs)) != len(pairs):
        raise PlanError("请为各个速度分量指定相同的单位，且不要重复指定同一方向。")
    vector = list(previous)
    for axis, number in pairs:
        vector["xyz".index(axis)] = units._value(number,distance[0])
    return vector


def _targets(ctx, text, scales):
    # Bind physical quantities independently of word order or the selected tool.
    targets = operation_guard.edit_targets(ctx)
    aliases = {
        "geometry.line_length": r"缆(?:索)?(?=改|调|设)|总长度",
        units.DS: r"每段|间距|单元(?!数)",
        "time.t_end": r"仿真(?:时长|做)|模拟时间",
    }
    for key, label in aliases.items():
        unit = units.SCALARS[key][1]
        tokens = re.findall("(?:"+label+")"+units.ASSIGN+"("+units.NUMBER+r")\s*("+unit+r")(?![a-z/])",text)
        if key == "geometry.line_length":
            tokens += re.findall("("+units.NUMBER+r")\s*("+unit+r")\s*长",text)
        for token, suffix in tokens:
            amount = units._value(token, suffix)
            if key in targets and not math.isclose(targets[key], amount):
                raise PlanError("同一参数存在不同取值，请明确最终数值。")
            targets[key] = amount
    previous = ctx["parameters"].get(FLOW)
    if previous is not None:
        vector = _components(text, previous)
        if vector is not None:
            targets[FLOW] = vector
        elif FLOW not in targets:
            # A flow from +Y towards -Y has the sign of its destination.
            axes = re.findall(r"(正|负)\s*([xyz])",text)
            speeds = units.speeds(text)
            # A reply may repeat the same magnitude while supplying its direction.
            # Never collapse several components or conflicting magnitudes.
            if len(speeds)>1 and "\n" in ctx["request"] and re.search(units.WATER,text):
                turns = [units.speeds(operation_guard._active(part)) for part in ctx["request"].splitlines()]
                if all(len(values)<=1 for values in turns) and len(set(speeds))==1:
                    speeds = speeds[:1]
                    if len(units.AXIS.findall(text))==1:
                        vector = units._flow(text,ctx["parameters"],ctx["scope"],speeds[0])
                        if vector is not None:
                            targets[FLOW] = vector
            if axes and len(speeds)==1 and speeds[0]>=0 and len({axis for _,axis in axes})==1:
                sign, axis = axes[-1]
                vector = [0,0,0]
                vector["xyz".index(axis)] = speeds[0] * (-1 if sign=="负" else 1)
                targets[FLOW] = vector
    # Bind a multiplier to its adjacent quantity even if the model omitted it.
    # A multiplier elsewhere in the request is not evidence that this field changed.
    if scales:
        labels = {k:label+"|"+aliases.get(k, re.escape(k)) for k,(label,_) in units.SCALARS.items()}
        labels[FLOW] = units.WATER
        for offset, factor in scales:
            for key, label in labels.items():
                if not re.search(r"(?:"+label+r")\s*(?:再|也|整体)?\s*$",text[:offset]):
                    continue
                if key not in ctx["parameters"] or not planner.number(factor) or factor <= 0:
                    raise PlanError("无法核对原值或增减比例，请明确目标值。")
                amount = _scaled(key, ctx["parameters"], factor)
                if key in targets and not operation_guard._matches(amount, targets[key]):
                    raise PlanError("同一参数存在不同取值，请明确最终数值。")
                targets[key] = amount
    return targets


WATER = r"(?:来流|流速|水流|水环境|水)"
STILL = r"(?:静水|无来流|零流速)"
KEEP = r"(?:保持|维持|保留|仍然?|还是|依旧|继续)\s*(?:为|是)?\s*"


def check_constraints(text, before, proposed):
    """A preservation constraint is checked against the snapshot, not a new setpoint."""
    if re.search(rf"{KEEP}{STILL}|{WATER}\s*{KEEP}静(?:止|的)|{STILL}(?:条件)?不变", text):
        if before.get(KIND) != "still" and (FLOW not in before or any(before[FLOW])):
            raise PlanError("当前草稿无法确认是静水。请确认保留现有来流，还是改为静水。")
        # A zero constant current and still water are physically equivalent here,
        # but the original representation (including any inactive vector) must stay intact.
        if FLOW in proposed and any(proposed[FLOW]) and proposed[FLOW] != before.get(FLOW):
            raise PlanError("要求保持静水，不能引入非零流速。")
        proposed.pop(FLOW, None)
        proposed.pop(KIND, None)
    elif re.search(rf"(?:改成|改为|设为|切换到)\s*{STILL}", text):
        if proposed.get(KIND, before.get(KIND)) != "still" and (
                FLOW not in before or any(proposed.get(FLOW, before[FLOW]))):
            raise PlanError("请求改为静水，提议却未落实零流速。")
    for key, value in proposed.items():
        if value == before.get(key):
            continue
        label = WATER if key in (FLOW, KIND) else operation_guard.FIELDS[key]
        field = rf"(?:{label}|{re.escape(key.lower())})"
        if re.search(rf"{field}\s*(?:保持|维持)?(?:不变|原样|不动)|{KEEP}(?:原有|原来|原先|当前)的?{field}(?=，|$)", text):
            raise PlanError("要求保持原值，提议却改变了 "+key+"。请核对输入。")


def resolve(ctx, changes, *, inherited=False):
    """Resolve relative edits locally and bind the complete result to the approval snapshot."""
    before = ctx["parameters"]
    # Join an otherwise standalone unit to a preceding numeric reply for quantity
    # checking. Keep the original lines for permission checks and approval.
    request = re.sub(r"(?<=\d)[ \t]*\n[ \t]*("+units.DIST+r"(?:/(?:s|秒))?|"+units.TIME+
                     r")[ \t]*(?=\n|$)", r" \1", ctx["request"], flags=re.I)
    text = operation_guard._active(request)
    if tool_policy._forbidden(ctx["request"], tool_policy.EDIT):
        raise PlanError("请求中禁止修改参数。")
    scales = list(_scales(text))
    targets = _targets(dict(ctx, request=request), text, scales)
    if inherited:
        # A single resolved reference can supply the missing field, never a value,
        # a second field or a substitute for an explicitly named object.
        if len(changes)!=1:
            raise PlanError("只能沿用一个参数。")
        field, = changes
        if (targets
                or any(re.search(label,text) or path.lower() in text
                       for path,label in operation_guard.FIELDS.items())
                or re.search(units.WATER,text)):
            raise PlanError("请明确要调整的参数和数值，尚未修改。")
        if field not in before:
            raise PlanError("当前草稿已没有该参数，请重新选择。")
        if isinstance(changes[field],dict) and len(scales)==1:
            targets[field] = _scaled(field,before,scales[0][1])
        elif field in units.SCALARS and not scales:
            unit=units.SCALARS[field][1]
            values=re.findall("("+units.NUMBER+r")\s*("+unit+r")(?![a-z/])",text)
            if len(values)!=1 or not planner.number(changes[field]):
                raise PlanError("请指定与刚才参数匹配的唯一数值及单位。")
            targets[field] = units._value(*values[0])
        else:
            raise PlanError("请明确给出一个倍率，或写明参数名称、值及单位。")
    result = {}
    for field, value in changes.items():
        if field not in before:
            raise PlanError("当前草稿没有该参数，请先核对输入。")
        prior = before[field]
        if isinstance(value, dict):
            factor = value["scale"]
            if not any(math.isclose(factor, f, rel_tol=1e-12) for _,f in scales):
                raise PlanError("相对修改倍率与原请求不一致。", issue="scale_mismatch")
            value = _scaled(field, before, factor)
        elif field in units.SCALARS and field not in targets and value != prior:
            unit = units.SCALARS[field][1]
            stated = re.findall("("+units.NUMBER+r")\s*("+unit+r")(?![a-z/])",text)
            if not any(math.isclose(value,units._value(n,u),rel_tol=1e-12) for n,u in stated):
                raise PlanError("请给出准确的参数值及单位，或相对修改比例。", issue="quantity")
        elif field == FLOW and FLOW not in targets and any(value) and value != prior:
            raise PlanError("请明确指定来流方向和速度，或三个速度分量。", issue="flow_direction")
        if not planner.parameter_value(field,value):
            raise PlanError("换算后的参数无效。")
        if field in (*units.SCALARS, "output.history_interval") and value <= 0:
            raise PlanError("缆长、间距、时间和输出间隔必须为正。", issue="nonpositive")
        result[field] = value
    check_constraints(text, before, result)
    if FLOW in result and any(result[FLOW]) and before.get(KIND) == "still" and (
            FLOW in targets or result[FLOW] != before[FLOW]):
        result.setdefault(KIND, "constant")
    # Only exact, typed equality is a no-op. Still check the full requested targets
    # against the resulting draft, even if every proposed value was already present.
    result = {key:value for key,value in result.items() if value != before.get(key)}
    operation_guard.check_plan(ctx, result, {EDIT}, targets=targets)
    return result
