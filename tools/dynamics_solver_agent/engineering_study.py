"""Compile a model's bounded experiment design into one approved batch.

The model chooses the variables and observations, never the source revision,
destination, execution rights, solver commands or numerical conclusions.
"""
import re

from . import batch_workflow, operation_guard, structured_edits, tool_policy
from .planner import PlanError


FLOW = batch_workflow.FLOW
FIELDS = {k: operation_guard.FIELDS[k] for k in ("geometry.line_length", "geometry.ds", "time.dt", "time.t_end")}
FIELDS["geometry.line_length"] += r"|米(?:长)?的?缆|m\s*(?:长的?|的)?(?:拖曳)?缆"
METRICS = {"peak":"缆口峰值和峰时", "final":"末帧缆口张力", "tip_z":"末端 Z",
           "edge_peak":"全缆单元峰值和峰时", "tip_xyz":"末端 XYZ"}
HELP = ('【结构化】整批运行工程全部已保存工况用 {"tool":"run_batch","arguments":{"mode":"cases"}}。'
        '只扫描参数不分析用 arguments={"mode":"scan","axes":[{"key":"字段","values":[数值]}]}。'
        '【结构化】若要求基于当前工况改参数、分组新算并分析或出报告，这是一个完整工程任务，'
        '不是独立操作，不用分开提议。用 {"tool":"run_batch","arguments":{"axes":[{"key":"字段","values":[数值]}],"metrics":["peak","tip_z"]}}。'
        '按原文顺序列全固定修改（单值）和扫描量（多值），1至3项，至少一个多值。多轴生成笛卡尔积，不支持按序配对。'
        '未要求的参数沿用基准，不填。'
        '仅支持 geometry.line_length 缆长、geometry.ds 网格(m)，time.dt 步长、time.t_end 时长(s)，'
        'environment.water.current.velocity.0/.1/.2 分别为 X/Y/Z 分量(m/s)，无方向须追问 direction。'
        'metrics 按要求选 peak 缆口张力峰值及峰时、edge_peak 全缆单元最大张力及峰时、'
        'final 最终缆口张力、tip_z 最终末端高度、tip_xyz 最终末端位置。保留所有要求的指标。'
        '不得把全缆最大值当成缆口值。禁止新算、条件缺失或要求其他分析时澄清，不得删减目标或擅自补值。')


def validate_batch(args):
    if args=={"mode":"cases"}:
        return
    if isinstance(args,dict) and set(args)=={"mode","axes"} and args["mode"]=="scan":
        if not batch_workflow.valid_groups(args["axes"]):
            raise PlanError("扫描参数、取值或组数不合规。")
        return
    validate(args)


def validate(args):
    if not isinstance(args, dict) or set(args) != {"axes","metrics"}:
        raise PlanError("对照任务只接受参数分组与分析指标。")
    metrics = args["metrics"]
    if (not isinstance(metrics, list) or not 1 <= len(metrics) <= len(METRICS)
            or any(not isinstance(m,str) or m not in METRICS for m in metrics)
            or len(set(metrics)) != len(metrics)):
        raise PlanError("请明确需要比较的指标："+"、".join(METRICS.values())+"。")
    axes = args["axes"]
    # Direction and units are checked against the actual request below.
    if not batch_workflow.valid_groups(axes) or not any(len(a["values"]) > 1 for a in axes):
        raise PlanError("对照需要 1 至 3 项参数、至少两组不同取值，最多 32 组。")
    for axis in axes:
        if axis["key"] not in FIELDS and not axis["key"].startswith(FLOW+"."):
            raise PlanError("本轮对照仅支持缆长、网格、时间步、时长和均匀来流分量。")


# Check literal SI quantities independently of the model. A shared trailing
# unit applies to the preceding list, not to numbers in another clause.
NUMBER = r"[+-]?(?:\d+(?:\.\d+)?|\.\d+)(?:[eE][+-]?\d+)?"
UNIT = r"(?:m/s|米/秒|米每秒|m|米|s|秒)(?![a-zA-Z/²³])"
SERIES = re.compile(rf"(?<![\d.]){NUMBER}(?:\s*(?:{UNIT})?\s*(?:[,，、;；]|和|与|及)\s*{NUMBER})*\s*{UNIT}", re.I)


def check_batch_source(request,args):
    if (tool_policy.read_only(request) or tool_policy._forbidden(request,
            r"批量|跑|算|计算|重算|求解|运行|提交|扫描|执行")
            or re.search(r"只(?:做|要)?(?:方案|规划|计划)|已有结果|不新增|不要新算|不做计算", request)):
        raise PlanError("请求限制了新计算，不生成可执行批次。")
    if args.get("mode")=="cases":
        return
    if args.get("mode")=="scan":
        # Match values against distinct source tokens. Do not infer the axis from wording.
        values=[float(n) for n in re.findall(r"(?<![\d.+\-])"+NUMBER,request)]
        for axis in args["axes"]:
            for value in axis["values"]:
                if value not in values:
                    raise PlanError("扫描取值必须来自本轮原文。")
                values.remove(value)
    elif "edge_peak" not in args["metrics"] and re.search(r"全(?:缆|线).*?(?:峰|最大)|(?:峰|最大).*?全(?:缆|线)",request):
        raise PlanError("本轮计划未包括全缆单元峰值，不能用缆口读数替代。")
    if sum(len(a["values"])>1 for a in args["axes"])>1 and re.search(r"配对|一一对应|分别对应|按序匹配",request):
        raise PlanError("本轮仅支持多参数全组合，不能将配对要求展开为额外的计算。")


def plan(request, args):
    validate(args)
    check_batch_source(request,args)
    groups = list(SERIES.finditer(request))
    if len(groups) != len(args["axes"]):
        raise PlanError("请逐项写清参数和各档数值，使用 m、s、m/s；不要遗漏或合并不同参数。")
    end = 0
    for axis, group in zip(args["axes"],groups):
        key, values = axis["key"], axis["values"]
        label = request[end:group.start()]
        end = group.end()
        if re.search(r"(?:禁止|不要|(?<!分)别|不应|不得|排除|不含|无需|不改|不选|不使用)[^，。；]*$",label):
            raise PlanError("取值前含排除条件，请只列出要实际计算的参数。")
        unit = batch_workflow.AXES[key]
        units = [u.lower().replace("米每秒","m/s").replace("米","m").replace("秒","s")
                 for u in re.findall(UNIT,group[0],re.I)]
        if any(u!=unit for u in units) or list(map(float,re.findall(NUMBER,group[0]))) != values:
            raise PlanError("计划与原文的取值、顺序或单位不一致，未启动计算。")
        if key.startswith(FLOW+"."):
            direction = "XYZ"[int(key[-1])]
            directions = re.findall(r"(?<![a-zA-Z])[XYZ](?![a-zA-Z])", label.upper())
            if (directions != [direction] or not re.search(r"来流|水流|流速|流场|流分量|current",label,re.I)
                    or re.search(r"[-负]\s*"+direction+"|"+direction+r"\s*(?:轴)?负",label,re.I)
                    or (min(values)<0 and re.search(r"[+正]\s*"+direction+"|"+direction+r"\s*(?:轴)?正",label,re.I))):
                raise PlanError("请指定来流的 X、Y 或 Z 分量，在各档数值前写明正负号。")
        elif (min(values)<=0 or not re.search(FIELDS[key],label if key!="geometry.line_length" else
                                             label+request[group.start():end+5],re.I)):
            raise PlanError("请核对缆长、网格、步长和时长的名称、正值及单位。")
    return dict(axes=args["axes"], metrics=args["metrics"])


def _fields(config):
    fields = {}
    for key in FIELDS:
        section, field = key.split(".")
        fields[key] = config.get(section,{}).get(field)
    current = config.get("environment",{}).get("water",{}).get("current",{})
    fields.update({FLOW:current.get("velocity"), structured_edits.KIND:current.get("kind")})
    return fields


def preview(study, plans, source, request):
    """Describe only validated configurations, not the model's promises."""
    configs = [p["config"] for p in plans]
    before = _fields(source)
    components = {int(a["key"][-1]) for a in study["axes"] if a["key"].startswith(FLOW+".")}
    if components and before[structured_edits.KIND]=="still" and any(
            v and i not in components for i,v in enumerate(before[FLOW] or [])):
        raise PlanError("静水基准另有未启用的非零分量，请先明确实际来流向量。")
    for c in configs:
        structured_edits.check_constraints(request.lower(),before,_fields(c))
    if any(c.get("output",{}).get("history_interval", c["time"].get("history_interval",0)) <= 0 for c in configs):
        raise PlanError("请先设置正的历史输出间隔并保存，只有末帧不能复核缆口峰值。")
    goals = "、".join(METRICS[m] for m in study["metrics"])
    shape = " × ".join(str(len(a["values"])) for a in study["axes"] if len(a["values"])>1)
    shape = shape+" = " if " × " in shape else ""
    unchanged = []
    for field, label in (("geometry.ds","网格"),("time.dt","时间步"),("time.t_end","总时长")):
        if before[field] is not None and not any(a["key"]==field for a in study["axes"]):
            unchanged.append(f"{label} {before[field]} {batch_workflow.AXES[field]}")
    phases = ["锁定基准，沿用"+("、".join(unchanged) or "未指定参数"),
              f"已校验 {shape}{len(configs)} 组输入，原件不改",
              f"批准后另建扫描工程，提交 {len(configs)} 次计算",
              "核对运行版本、终止时刻和保存帧，缺失结果不补零",
              f"比较{goals}，生成中文报告"]
    return dict(metrics=study["metrics"], phases=phases)
