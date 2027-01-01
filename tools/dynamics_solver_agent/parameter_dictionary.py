"""Inspect public contract metadata, never a draft or a saved run."""
import functools
import re

from dynamics_solver_backend import storage
from . import publications, registry
from .planner import PARAMETERS

CONTRACTS = registry.ROOT.parent / "dynamics_solver_contracts"
# A changed contract needs review before its derived metadata can be shared.
REVIEWED = "1c3a031a343c93e78ff14e0f84586a36d0144ea869e876abf43bf4a36a11106d"
SOURCES = ("validate.cjs", "case_schema.js", "case_adapter.js", "case_validator.js", "case_fields.js",
           "case_checks.js", "case_preview.js", "batch_plan.js", "parameter_dictionary.js")
PAYOUT = "topology.payout_retrieval."
INTERVAL = "output.history_interval"
FLOW = "environment.water.current.velocity"
FRICTION = "contact.friction."
ALIASES = {
    "静力平衡": "initialization.mode", "起算方式": "initialization.mode",
    "输出间隔": INTERVAL, "保存间隔": INTERVAL, "历史间隔": INTERVAL,
    "分段材料": "line.sections", "材料表": "line.materials",
    "时间步": "time.dt", "步长": "time.dt", "网格尺寸": "geometry.ds", "缆长": "geometry.line_length",
    "来流速度": FLOW, "水流速度": FLOW, "来流方向": FLOW, "来流矢量": FLOW,
    "摩擦系数": FRICTION+"legacy_coefficient", "摩擦开关": FRICTION+"enabled",
    "收放速度": PAYOUT+"speed", "放缆速度": PAYOUT+"speed", "收缆速度": PAYOUT+"speed",
    "分段速度": PAYOUT+"speed_time_function.points", "速度表": PAYOUT+"speed_time_function.points",
    "海床文件": "environment.seabed.grid_path", "平台位姿": "boundary.tow_point.motion.samples[].rpy_rad",
    "线密度": "line.mass_per_length", "湿重": "line.wet_weight_per_length",
    "水动力直径": "line.diameter", "一致质量": "model.mass_discretization",
    "集中质量": "model.mass_discretization", "点力": "loads.nodal_forces[].force",
    "分布载荷": "loads.distributed_forces[].force_per_length",
    "弹簧原长": "loads.spring_dampers[].rest_length", "弹簧自由长度": "loads.spring_dampers[].rest_length",
    "弹簧阻尼器": "loads.spring_dampers[].stiffness",
}
LINE_MASS = "结构线密度 kg/m 是每米质量，决定结构惯性，不含附加质量，不是材料体密度 kg/m³，也不是湿重除以重力加速度。"
NET_WEIGHT = ("单位长度湿重 N/m 是自重减浮力，正值向下、负值向上。求解器按给定湿重施力，不再用线密度重复施加重力或扣浮力。"
              "中性浮力只表示自重与浮力抵消，不代表无惯性、无运动或材料密度等于水密度。")
EQUIVALENT = ("工程等效参数中线密度和湿重独立输入；线密度取整缆每米实测值或厂家给定值，不从材料密度或外径推算。"
              "中性浮力时也按输入的线密度计算结构惯性。改水密度或水动力直径不会自动重算湿重。")
SOLID = ("仅在均质实心圆的基础材料换算中，线密度才按材料密度乘实心截面积计算；"
         "湿缆按完全浸没扣浮力，保留换算关系时工作台随水密度更新湿重。")
DIAMETER = "水动力直径用于水阻和附加质量。不能把复合缆的外径当作承载直径或排水直径。"
COMPOSITE = "复合缆优先用整缆实测或厂家等效参数，不能无条件按外径或简单相加组分 EA 推算。"
MATERIAL_GUIDE = {
    "工程等效参数": EQUIVALENT + LINE_MASS + NET_WEIGHT + DIAMETER,
    "基础材料": SOLID + "solid.rho 为体密度 kg/m³，solid.diameter_mm 为直径 mm，solid.modulus_gpa 为弹性模量 GPa，"
                "solid.water_density 为水密度 kg/m³。先转为 SI，面积 A=πd²/4，湿重=(材料密度-水密度)×9.81×A。"
}
RELATIVE_FLOW = ("水相对缆的速度取水速减缆速，分解到局部缆轴的法向和切向。"
                 "同速时水阻为零；某方向有相对速度且对应阻力系数非零才有该方向水阻。")
DRAG = RELATIVE_FLOW + "直线段两项单位长度力分别为 0.5ρCd_n D|u_n|u_n 和 0.5ρCd_t πD|u_t|u_t。"
ADDED = ("Ca_n、Ca_t 分别控制局部法向、切向附加惯性。"
         "附加质量开关控制两个方向，不关闭水阻；水阻取决于水缆相对速度。")
MASS_RULE = ("直线单元中集中质量将质量归到节点（按节点分块对角），一致质量通过质量矩阵耦合相邻节点。"
             "切换不改变结构线密度或附加质量开关，但会影响结构质量和已启用的附加惯性如何分配。"
             "不能据此推断增加转动自由度、转动惯量或必然更精确。")
LOAD_LIMIT = "合力相等不代表载荷分布或张力分布相同，不能据此判定等效。"
LOAD_RULE = ("集中力按节点给定 N；分布力为 N/m，按指定参考区间的覆盖长度积分分配。"
             "均布合力[N]=强度[N/m]×覆盖长度[m]×时间倍率，节点力也乘时间倍率。"
             "先分别计算合力，再比较。" + LOAD_LIMIT)
SPRING = ("弹簧自由长度 rest_length 是弹簧原长（m），可独立设置，非负，省略为 0 m。"
          "弹力沿节点到锚点方向，大小带符号为刚度乘（间距减原长），拉伸时拉、压缩时推；间距等于原长时弹力为零。"
          "非零原长的有效弹簧不能与锚点重合。阻尼反对完整相对速度，anchor_velocity 仅作阻尼参考，不移动锚点。两力相加再乘时间倍率。")
NOTES = {
    "environment.water.rho": "湿重字段为 line.wet_weight_per_length。" + EQUIVALENT + SOLID + "水密度还影响水阻和启用的附加质量。",
    "line.wet_weight_per_length": NET_WEIGHT + EQUIVALENT + SOLID,
    "line.mass_per_length": LINE_MASS + EQUIVALENT + SOLID,
    "line.diameter": DIAMETER + EQUIVALENT + SOLID,
    "line.EA": "E 是弹性模量 Pa，A 是承载截面积 m²，EA 是轴向刚度 N。均质实心圆可按直径换算；拉力曲线不能概括成单个常数 EA。" + COMPOSITE,
    "line.EI": "EI 抵抗弯曲，和轴向拉伸刚度 EA 不同。均质实心圆弯曲截面惯性矩为 πd⁴/64。",
    "line.damping_per_length": ("直线单元的单位长度线性阻尼按缆自身运动速度（绝对速度）反向施力，"
                                "不是积分器的数值阻尼。缆水同速非零时水阻为零，非零线性阻尼仍起作用。"),
    "model.mass_discretization": MASS_RULE,
    "loads.nodal_forces[].force": LOAD_RULE,
    "loads.distributed_forces[].force_per_length": LOAD_RULE,
    "loads.spring_dampers[].stiffness": SPRING,
    "loads.spring_dampers[].rest_length": SPRING,
    "loads.spring_dampers[].damping": SPRING,
    "line.Cd_n": DRAG, "line.Cd_t": DRAG,
    "line.added_mass_enabled": ADDED, "line.Ca_n": ADDED, "line.Ca_t": ADDED,
    INTERVAL: "每隔多少个已接受步输出，不是秒。直线入口优先于 time.history_interval；0 关闭常规输出，不排除事件记录。",
    FLOW: "按 [X,Y,Z] 三个分量填写。非零时用 constant；从静水改流速只给大小时，须先确认方向。" + DRAG,
    FRICTION+"legacy_coefficient": "摩擦默认关闭；显式 0 与省略不同。静、动系数均未填且未指定后备系数时才适用启用默认值。",
    PAYOUT+"speed_time_function.points": "实际速度为基准速度乘倍率，正放负收。分段表需材料输运，与目标张力控制互斥。",
}


def modeling_context(facts, *, water_density=None, wet_weight=None):
    """Read-only, applied editor state. Do not infer material origin from numeric values."""
    mode = {"equivalent": "工程等效参数", "solid": "基础材料", "sections": "分段材料"}[facts["material"]]
    result = dict(material=mode, axial={"constant": "常数 EA", "curve": "分段线性拉力曲线",
                                      "unset": "未填写", "by_section": "按各段定义"}[facts["axial"]])
    if "mass" in facts:
        result["mass_discretization"] = facts["mass"]
    if facts["route"] == "dry":
        result["rule"] = "无水载二次杆，不使用湿重和水动力。"
    elif mode == "分段材料":
        result["rule"] = "沿缆分段，不能用全局参数代表每一段。没有同步各段材料表。"
    else:
        linked = facts["material"] == "solid"
        result["wet_weight_link"] = ("已核实：实心圆换算已生效，改水密度会联动湿重。" if linked else
                                     "无联动，湿重按独立字段保留。未提供历史换算记录，不推断原水密度或参数来源。")
        if water_density is not None and wet_weight is not None:
            result["current"] = dict(water_density_kg_m3=water_density, wet_weight_N_m=wet_weight)
            if not linked:
                result["wet_weight_link"] += f"仅改变水密度时，表单保留的是本轮湿重 {wet_weight:.9g} N/m，不引用前轮数值。"
        result["rule"] = (SOLID if linked else EQUIVALENT) + LINE_MASS + NET_WEIGHT
        # Contrast the modes without injecting the inactive mode's equation.
        result["other_mode"] = ("工程等效模式的线密度和湿重是独立输入。" if linked else
                                "仅在均质实心圆基础材料换算生效时，水密度才联动湿重。")
    if facts["route"] != "dry":
        result["limits"] = RELATIVE_FLOW + ADDED + LOAD_RULE
        if facts["route"] == "line":
            result["limits"] += MASS_RULE + NOTES["line.damping_per_length"]
        if mode != "基础材料":
            result["limits"] += COMPOSITE
    return result


def mass_scope_warning(context, answer, *, english=False):
    """Check claims in a reply, never route a request or invoke a tool."""
    if not context or context.get("material") != "工程等效参数" or "wet_weight_link" not in context:
        return ""
    for sentence in re.split(r"[。！？\n]|(?<=[.!?])\s+", answer):
        s = sentence.casefold().replace("**", "")
        if not re.search(r"线密度|每米质量|单位长度质量|linear (?:mass )?density|mass per (?:unit length|met(?:er|re))", s):
            continue
        if re.search(r"实心圆|均质实心|基础材料|solid (?:circular|cylinder|rod)|"
                     r"(?:不|未|并非|无需)[^，。；]{0,12}(?:密度|推算|计算|换算)|\b(?:not|cannot|never)\b", s):
            continue
        if re.search(r"(?:密度|density|ρ)\s*(?:乘以?|times|[×*·x])\s*(?:(?:实心)?(?:横截|截|横|承载)?面积|(?:cross.sectional )?area|a\b)"
                     r"|ρ\s*a\b|(?:材料|体|材质)密度(?:和|与|及)(?:横截|截)面积(?:决定|计算|得出|确定|换算)", s):
            return ("Scope check: density times area applies to the homogeneous solid round conversion, "
                    "not this equivalent input. The line mass entered for the whole cable is used."
                    if english else "工作台核对：下文的密度乘面积只适用于均质实心圆换算，不适用于当前工程等效模式。"
                    "当前按整缆输入的每米质量计算惯性，湿重为零也不改变这一点。")
    return ""


def revision():
    return registry.fingerprint({name: storage.digest(publications.source_text(CONTRACTS, name).encode())
                                 for name in SOURCES})


@functools.lru_cache(maxsize=2)
def dictionary(digest):
    if digest != REVIEWED:
        raise ValueError("参数契约待复核")
    data = storage.run_rules({}, "--dictionary")
    rows = data["rows"]
    if (revision() != digest or len({r["key"] for r in rows}) != data["declared"]
            or len({r["path"] for r in rows}) != len(rows)
            or not all(r["routes"] and r["location"] and r["rule"] for r in rows)):
        raise ValueError("字段清单不完整或已更新")
    return data


def normalize(text):
    return re.sub(r"\[\d+\]|\.\d+(?=\.)", "[]", text.strip().lower())


def _score(text, field, exact):
    path, label = field["path"], field["label"]
    if text == path.lower():
        return 10000
    if "." in text:
        return 0
    if text == label:
        return 9000
    if exact == path:
        return 8000
    if text == path.rsplit(".", 1)[-1].lower():
        return 7000
    if len(text) >= 2 and text in label:
        return 100 + len(text)
    return 0


def search(query, route, digest):
    data = dictionary(digest)
    text = normalize(query)
    ranked = sorted(((score, f) for f in data["rows"]
                     if (score := _score(text, f, ALIASES.get(text)))),
                    key=lambda pair: (-pair[0], pair[1]["path"]))
    if ranked and ranked[0][0] >= 8000:
        ranked = [ranked[0]]
    hits = [f for _, f in ranked if not route or route in f["routes"]]
    results = []
    for field in (hits or [f for _, f in ranked])[:3]:
        path = field["path"]
        eligible = path in PARAMETERS and field["editor"] == "field" and bool(hits)
        limits = " ".join(filter(None, [field["rule"], NOTES.get(path)]))
        if path in (FRICTION+"static_coefficient", FRICTION+"dynamic_coefficient"):
            limits += " " + NOTES[FRICTION+"legacy_coefficient"] + "启用时该后备值为 0.3。"
        results.append(dict(
            path=path, title=field["label"], type=field["type"], unit=field["unit"] or "无量纲",
            conditions={key:data["routes"][key] for key in field["routes"]},
            choices=field["choices"], location=field["location"], editor=field["editor"],
            agent_field=eligible, source="工作台输入契约与条件表单",
            summary=" → ".join(field["location"]), limits=limits,
            default_source="按契约说明区分直线、湿缆二次杆与无水载二次杆；未列明不推断，不代表当前值。"))
    if ranked and not hits:
        return results, [], ["指定路线不接受该字段"]
    return results, (["请限定完整参数路径"] if len(hits)>1 else []), []


def topic(question, digest):
    """Prefer exact field paths. Only explain parameters, never propose an edit."""
    text = normalize(question)
    # An explicit field is more specific than the prose around it. Never use a
    # partial path or mistake a dotted example name for a configuration field.
    paths = re.findall(r"[a-z_][a-z0-9_]*(?:\[\])?(?:\.[a-z_][a-z0-9_]*(?:\[\])?)+", text)
    if paths and paths[0] in {f["path"].lower() for f in dictionary(digest)["rows"]}:
        return paths[0]
    if not re.search(r"参数|怎么|怎样|如何|多少|默认|单位|路径|含义|填|设置|配置|分段|在哪|什么|意思|取值", text):
        return None
    if re.search(r"行列|格式|中止|导出|单元类型|选型|为什么|几种|区别", text):
        return None
    short = re.findall(r"(?<![a-z_])(?:ea|ei|dt|ds|cd_[nt]|ca_[nt])(?![a-z_])",text)
    if len(short)==1:
        return short[0]
    terms = set(ALIASES)
    terms.update(r["label"] for r in dictionary(digest)["rows"] if len(r["label"]) >= 3)
    if "收放速度" in text and "分段" in text:
        return "分段速度"
    return next((k for k in sorted(terms, key=lambda k: (-len(k), k)) if k in text), None)
