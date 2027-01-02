"""Typed proposals for the active tab. Only the tab can apply an approved command."""
from collections import Counter
from decimal import Decimal
import re
import unicodedata

from dynamics_solver_agent import modeling_arguments as modeling
from dynamics_solver_agent.edit_quantities import CN_NUMERALS, chinese_decimal

from . import blank_tools, engineering_tools
from .modeling import NAME, NUMBERS, VECTORS, check
from .workbench_mcp import tool


def obj(required, **props):
    return dict(type="object", properties=props, required=required, additionalProperties=False)


NUMBER = dict(type="number")
INDEX = dict(type="integer", minimum=0)
VECTOR = dict(type="array", items=NUMBER, minItems=3, maxItems=3)
STARTUP = "initialization.mode"
START_MODES = ["given", "static", "static-still-water"]
PARAMS = NUMBERS + (STARTUP, "initialization.max_iterations", "initialization.force_tolerance_N",
    "initialization.position_tolerance_m",
    "line.EI", "line.Cd_n", "line.Cd_t", "line.Ca_n", "line.Ca_t") + VECTORS
CHANGE = obj(["path", "value"], path=dict(type="string", enum=list(PARAMS)),
             value=dict(anyOf=[NUMBER, VECTOR, dict(type="string", enum=START_MODES)]))
TARGET = obj(["kind"], kind=dict(enum=["tip", "head", "node", "material"]), node=INDEX, s=NUMBER)
POLICY = obj(["kind"], kind=dict(enum=["uniform", "local", "graded", "curvature"]),
             start=NUMBER, end=NUMBER, fine=NUMBER, threshold=NUMBER, breaks=dict(type="array", items=NUMBER))
LOADS = ("nodal_forces", "distributed_forces", "spring_dampers")
LOAD_OPS = ("point", "adjust", "distributed", "spring", "scale", "remove")
TIME_FUNCTION = obj(["kind"], kind=dict(enum=["constant", "ramp", "sinusoidal"]),
                    scale=NUMBER, t0=NUMBER, t1=NUMBER, start_scale=NUMBER, end_scale=NUMBER,
                    offset=NUMBER, amplitude=NUMBER, frequency_hz=NUMBER, phase=NUMBER)
TOOLS = [
    tool("propose_page_edit", "修改工作台页面草稿参数。只列本轮明确要改的项，不重复提交原值、默认值或建议值。SI 单位，速度和位置用 XYZ 数组。"
         "本轮明确的多个参数应一次完整提议，包括中文数词，按各自单位换算。水动力和求解设置可一起改，时间、步长、步数须有本轮数值和单位。"
         "用户指定修改项数时逐项核对，缺项先追问，不可删项重试或凑数。"
         "仅在用户明确指定起算方式时，先列 initialization.mode：static 按工况来流求静力平衡；static-still-water 先求静水平衡再加载原来流，勿改流速；given 按给定缆形启动。仅改设置，不执行预览。"
         "多参数可同时改均匀网格 geometry.ds。复杂重划和载荷重绑用 propose_page_mesh。不可保存或计算。", ["changes"],
         changes=dict(type="array", minItems=1, maxItems=len(PARAMS), items=CHANGE)),
    tool("propose_page_mesh", "重划当前页面草稿网格并重绑载荷。" + modeling.FORMATS["mesh.remesh"],
         ["ds", "policy"], ds=NUMBER, policy=POLICY, bindings=dict(type="object", additionalProperties=TARGET)),
    tool("propose_page_load", "当前页面草稿配置一项载荷。op 选操作，参数与 op 同级。"
         "新增用 point/distributed/spring；已有集中力改值用 adjust；载荷时间函数用 scale；删除用 remove。index 从0开始。"
         + " ".join(op+"："+modeling.FORMATS["load."+op] for op in LOAD_OPS),
         ["op"], op=dict(enum=list(LOAD_OPS)), target=TARGET, force=VECTOR, factor=NUMBER,
         index=INDEX, type=dict(enum=list(LOADS)), anchor=VECTOR, anchor_velocity=VECTOR,
         stiffness=NUMBER, damping=NUMBER, rest_length=dict(NUMBER, minimum=0), reference=dict(enum=["fairlead", "material"]),
         s0=NUMBER, s1=NUMBER, force_per_length=VECTOR, function=dict(anyOf=[TIME_FUNCTION, dict(type="null")])),
    tool("propose_page_save", "仅保存工作台当前页面草稿到当前工程。沿用页面名称，不提交计算。"),
    tool("propose_page_copy", "仅另存为同工程新工况，原件不变。可同时指定副本均匀流速 velocity，XYZ 分量 m/s。",
         ["name"],name=NAME,velocity=VECTOR),
    tool("propose_page_run", "仅提交当前页面已保存、未修改且尚未运行的版本计算一次，不保存或重试。"),
]
for item in TOOLS:
    item.annotations.readOnlyHint = item.annotations.idempotentHint = False
TOOLS.extend([engineering_tools.LIST, engineering_tools.CONVERT, engineering_tools.DRAFT_RESOURCE,
              *engineering_tools.TOOLS, *blank_tools.TOOLS])
PROPOSALS = {item.name for item in TOOLS if item.name.startswith("propose_page_")}
BLANK_ACTIONS = {"propose_page_geometry","propose_page_resource","propose_page_curve",
                 "propose_page_solid","propose_page_publish","propose_page_archive","propose_page_upload",
                 "propose_page_fill","propose_page_build","propose_page_history"}
BLANK_ONLY = {"propose_page_fill","propose_page_build"}


def editor_info(info):
    if isinstance(info, dict) and "physics" in info:
        core = dict(info)
        facts = core.pop("physics")
        modeling.keys(facts, "material axial route", "mass")
        modeling.require(facts["material"] in ("solid", "equivalent", "sections")
                         and facts["axial"] in ("curve", "constant", "unset", "by_section")
                         and facts["route"] in ("line", "wet", "dry")
                         and ("mass" not in facts or facts["mass"] in ("consistent", "lumped"))
                         and (facts["material"] == "sections") == (facts["axial"] == "by_section")
                         and (facts["material"] != "solid" or facts["axial"] == "constant"))
        return dict(editor_info(core), physics=facts)
    if isinstance(info,dict) and "blank" in info:
        return blank_tools.form_info(info)
    modeling.keys(info, "length_m elements counts")
    modeling.require(modeling.positive(info["length_m"]) and type(info["elements"]) is int
                     and info["elements"] > 0)
    modeling.keys(info["counts"], " ".join(LOADS))
    modeling.require(all(type(n) is int and 0 <= n <= 10000 for n in info["counts"].values()))
    return info


def _command(name, args, page):
    info = page["editor"]
    if name == "propose_page_copy":
        modeling.keys(args,"name","velocity")
        title = args["name"]
        modeling.require(isinstance(title,str) and 0<len(title.strip())<=80 and title.isprintable())
        if "velocity" in args:
            modeling.vector(args["velocity"])
        return dict(id="copy",args=dict(args,name=title.strip()))
    if name == "propose_page_fill":
        modeling.keys(args, "", "fields suggestions suggest_for")
        changes = blank_tools.edits(args, page.get("unsaved_parameters"))
        modeling.require(any(changes.values()))
        return dict(id="blank.fill", args=changes)
    if name == "propose_page_build":
        modeling.keys(args)
        check(info.get("ready"), "空白表单还未通过校验，请先补齐或修正所列参数。")
        return dict(id="blank.build",args={})
    if name == "propose_page_edit":
        modeling.keys(args, "changes")
        rows = args["changes"]
        modeling.require(isinstance(rows, list) and 0 < len(rows) <= len(PARAMS))
        seen = set()
        for row in rows:
            modeling.keys(row, "path value")
            key, value = row["path"], row["value"]
            modeling.require(key in PARAMS and key not in seen)
            seen.add(key)
            if key in VECTORS:
                modeling.vector(value)
            elif key == STARTUP:
                modeling.require(value in START_MODES)
            elif key == "initialization.max_iterations":
                modeling.require(type(value) is int and 1 <= value <= 10000)
            elif key in ("time.max_steps", "output.history_interval"):
                modeling.require(type(value) is int and value > 0)
            elif key == "line.wet_weight_per_length":
                modeling.require(modeling.scalar(value))
            elif key in ("line.damping_per_length", "line.EI", "line.Cd_n", "line.Cd_t", "line.Ca_n", "line.Ca_t"):
                modeling.require(modeling.scalar(value) and value >= 0)
            else:
                modeling.require(modeling.positive(value))
        return dict(id="parameters", args=args)
    if name in ("propose_page_mesh", "propose_page_load"):
        if name == "propose_page_load":
            op = args.get("op")
            modeling.require(op in LOAD_OPS)
            args = {k: v for k, v in args.items() if k != "op"}
            key = "load."+op
        else:
            key = "mesh.remesh"
        # The shared mesh validator only needs the number of each kind for explicit rebindings.
        facts = info
        if key == "mesh.remesh" and args.get("bindings"):
            facts = dict(info, loads=[{"type": k} for k, n in info["counts"].items() for _ in range(min(n, 100))])
        values = modeling.checked(key, args, facts, "")
        if "index" in values:
            modeling.require(values["index"] < info["counts"][values.get("type", "nodal_forces")])
        return dict(id=key, args=values)
    modeling.keys(args)
    if name == "propose_page_save":
        check("unsaved_parameters" in page, "页面没有待保存的改动。")
        return dict(id="save", args={})
    check(name == "propose_page_run" and page.get("revision_id") and "unsaved_parameters" not in page,
          "请先单独确认保存当前页面草稿，再申请计算。")
    return dict(id="run", args={})


_WATER = {"line.Cd_n","line.Cd_t","line.Ca_n","line.Ca_t","line.added_mass_enabled"}
_TIME_UNITS = {"s":1,"秒":1,"ms":1000,"毫秒":1000,"μs":1000000,"us":1000000,"微秒":1000000}
# Check typed quantities only after tool selection. A flow (m/s) is not a duration.
_QUANTITY = re.compile(rf"(?<![\d.+/负之\-{CN_NUMERALS}])"
                       rf"([+]?(?:\d+(?:\.\d*)?|\.\d+)(?:e[+-]?\d{{1,3}})?|[{CN_NUMERALS}]+)"
                       r"\s*(毫秒|微秒|秒|ms|μs|us|s|步|steps?)(?![a-z0-9/半])")
_CHANGE_COUNT = re.compile(rf"(?:共|合计|只改|就改|仅改|修改)\s*(?:这|以上)?\s*"
                           rf"(\d{{1,3}}|[{CN_NUMERALS}]+)\s*(?:项|个参数)(?!中|里|中的)")


def check_change_count(text, changes):
    """Check an explicit batch size after tool selection; never infer or add a field."""
    for raw in _CHANGE_COUNT.findall(unicodedata.normalize("NFKC",text)):
        count = raw if raw.isdecimal() else chinese_decimal(raw)
        if count and count.isdecimal():
            check(int(count)==len(changes),
                  f"本轮指定修改 {count} 项，提议了 {len(changes)} 项。请核对原请求，完整提议；"
                  "有歧义或某项已经相同时请先说明，不可漏项或补入未指定的参数。")


def check_water_scope(text, fields):
    if not any(p in _WATER or p.startswith("environment.water.") for p in fields):
        return
    targets = {p:v for p,v in fields.items() if p.startswith(("time.","output."))}
    if not targets:
        return
    evidence = Counter()
    for raw,unit in _QUANTITY.findall(unicodedata.normalize("NFKC",text).lower()):
        if len(raw)>32:
            continue
        if raw[0] in CN_NUMERALS:
            raw = chinese_decimal(raw)
            if raw is None:
                continue
        if unit in _TIME_UNITS:
            evidence["s",Decimal(raw)/_TIME_UNITS[unit]] += 1
        else:
            evidence["steps",Decimal(raw)] += 1
    for path,value in targets.items():
        unit = "s" if path in ("time.dt","time.t_end") else "steps"
        key = unit,Decimal(str(value))
        check(evidence[key]>0, "水动力修改中包含无法独立核对的求解或输出值："+path+
              "。本次未执行，请仅提交指定字段，或另行核对时间与步数。")
        evidence[key] -= 1


def check_edit_source(bridge, rows):
    """An opening request cannot inherit an arbitrary magnitude from an earlier chat."""
    if not bridge.fresh_request or any(c.isnumeric() for c in bridge.request_text):
        return
    current = bridge.page.get("unsaved_parameters", bridge.page.get("saved_parameters", {}))
    for row in rows:
        if row["path"] == STARTUP and row["value"] in START_MODES:
            continue
        value, base = row["value"], current.get(row["path"])
        # Zeroing, reversal and relative half/double need no literal number.
        values = value if isinstance(value, list) else [value]
        bases = base if isinstance(base, list) else [base]
        if all(v == 0 for v in values):
            continue
        if len(values) == len(bases) and all(type(v) in (int, float) for v in bases):
            if any(all(v == scale * old for v, old in zip(values, bases)) for scale in (1, -1, 0.5, 2)):
                continue
        check(False, "本轮没有可核对的目标数值。请先询问用户所需的具体数值、单位和方向，不要猜测或另提操作。")


def prepare(bridge, name, args):
    check(name in PROPOSALS, "没有对应的页面操作。")
    if name == "propose_page_blank":
        plan = blank_tools.start(bridge, args)
        check_water_scope(bridge.request_text, plan["preview"]["page_command"]["args"]["fields"])
        return plan
    page = bridge.page
    check(page and page.get("editor"), "请打开目标工程的草稿，切回建模视图。")
    if page["editor"].get("blank"):
        check(name in BLANK_ACTIONS,
              "空白表单请先填好基础输入并生成建模草稿。")
    else:
        check(name not in BLANK_ONLY, "当前不是空白表单。")
    pid, cid, rev = page["project_id"], page.get("case_id"), page.get("revision_id")
    grant = bridge._access(pid, "run" if name == "propose_page_run" else "write")
    preview = dict(project=dict(project_id=pid, name=page["project_name"]), base_revision=rev)
    if cid:
        meta = bridge._api("cases/"+cid)
        first = (not rev and "unsaved_parameters" in page and not page.get("head_revision_id")
                 and bridge.page_template == (pid,cid))
        check((rev or first) and (meta["project_id"], meta.get("revision_id"), meta["name"]) ==
              (pid, rev, page["case_name"]), "工况版本已变化，请重新打开。")
        preview["case"] = dict(case_id=cid, name=meta["name"])
    try:
        preview["page_command"] = (engineering_tools.command(bridge,name,args)
                                   if name in engineering_tools.NAMES else _command(name,args,page))
    except (modeling.PlanError, ValueError, TypeError, KeyError):
        check(False, "操作参数、载荷序号或单位与页面不符，请核对。")
    if name == "propose_page_edit":
        check_change_count(bridge.request_text,args["changes"])
        check_edit_source(bridge, args["changes"])
        check_water_scope(bridge.request_text, {r["path"]:r["value"] for r in args["changes"]})
    elif name == "propose_page_fill":
        check_water_scope(bridge.request_text, preview["page_command"]["args"]["fields"])
    if name == "propose_page_run":
        check(cid and rev and "unsaved_parameters" not in page, "请先保存当前草稿，再提交计算。")
        runs = bridge._api(f"cases/{cid}/runs")["items"]
        existing = [r for r in runs if r.get("revision_id") == rev]
        completed = [r for r in existing if r.get("status") == "completed"]
        check(len(completed) != 1, "当前版本已计算完成，未重复提交。点击顶部「结果」或让助手打开已有结果，无需修改参数。")
        check(not existing, "该版已有运行，请在「版本与运行记录」中查看，未重复提交。")
    return dict(action=name, grant=grant, preview=preview, page_binding=bridge.binding)
