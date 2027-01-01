"""Typed edits to a browser-owned blank form. No template or server-side draft."""
from decimal import Decimal
import re
import unicodedata

from dynamics_solver_agent import modeling_arguments as modeling
from dynamics_solver_agent.edit_quantities import CN_NUMERALS, DIVISOR, chinese_decimal

from .engineering_tools import choices
from .modeling import NAME, check
from .workbench_mcp import tool


VECTOR = dict(type="array", minItems=3, maxItems=3, items=dict(type="number"))
POSITIVE = dict(type="number", exclusiveMinimum=0)
NONNEGATIVE = dict(type="number", minimum=0)
FIELDS = {
    "shape": ("geometry.initial.kind", choices("horizontal-x", "vertical-down", "endpoints")),
    "length": ("geometry.line_length", POSITIVE),
    "ds": ("geometry.ds", POSITIVE),
    "tow": ("boundary.tow_point.position", VECTOR),
    "end": ("geometry.end", VECTOR),
    "length_mode": ("geometry.length_mode", choices("auto", "specified")),
    "mass_per_length": ("line.mass_per_length", POSITIVE),
    "wet_weight_per_length": ("line.wet_weight_per_length", dict(type="number")),
    "diameter": ("line.diameter", POSITIVE),
    "EA": ("line.EA", POSITIVE),
    "damping_per_length": ("line.damping_per_length", NONNEGATIVE),
    "element": ("model.element", choices("der-axial")),
    "boundary": ("boundary.kind", choices("fixed")),
    "current": ("environment.water.current.kind", choices("still", "constant")),
    "velocity": ("environment.water.current.velocity", VECTOR),
    "rho": ("environment.water.rho", POSITIVE),
    "added_mass": ("line.added_mass_enabled", dict(type="boolean")),
    **{k: ("line."+k, NONNEGATIVE) for k in ("Cd_n", "Cd_t", "Ca_n", "Ca_t")},
    "dt": ("time.dt", POSITIVE),
    "t_end": ("time.t_end", POSITIVE),
    "history_interval": ("output.history_interval", dict(type="integer", minimum=0)),
}
LABELS = dict(length="标称缆长", ds="目标最大间距", tow="拖点位置", end="末端位置",
              mass_per_length="结构线密度", wet_weight_per_length="单位长度湿重", diameter="直径",
              EA="拉伸刚度", damping_per_length="单位长度线性阻尼", velocity="来流速度",
              rho="水密度", Cd_n="法向阻力系数", Cd_t="切向阻力系数", Ca_n="法向附加质量系数",
              Ca_t="切向附加质量系数", dt="主时间步", t_end="结束时间")
FORM_LIMITS = {
    "element": "空白表单只支持纯轴向 DER。需要其他单元时，请先生成草稿，再到单元设置中选择。",
    "boundary": "空白表单只支持固定拖点。需要运动边界时，请先生成草稿，再配置拖点运动。",
    "shape": "空白表单只支持水平向右、竖直向下或两端坐标。外部缆形请从几何页导入。",
    "current": "当前表单只支持静水或定常均匀来流。",
}
PATHS = {path for path, _ in FIELDS.values()} | {"geometry.file", "geometry.unit", "geometry.frame",
        "geometry.head", "geometry.rest_mode", "geometry.rest_length"}
for path, spec in FIELDS.values():
    if spec is VECTOR:
        PATHS.update(path+"."+str(i) for i in range(3))
SPECS = dict(type="object", additionalProperties=False, minProperties=1,
             properties={k: spec for k, (_, spec) in FIELDS.items()})
HELP = ("仅填用户明确指定的 fields，允许分次填写；SI 单位。shape 初始方向或两端坐标，length 原长 m，"
        "竖直向下用 shape=vertical-down，预设方向禁填 end 或 length_mode，但不限制起点。"
        "用户明确了起点或上端位置时，同步填写 tow（从原点出发即 [0,0,0]）；仅给方向或固定约束不能推断起点。"
        "ds 网格间距 m，tow 拖点和 end 末端为全局 XYZ。仅 shape=endpoints 用 end 和 length_mode。"
        "线密度 kg/m，湿重 N/m，直径 m，EA 牛顿，dt/t_end 秒，history_interval 为步数。"
        "静水 current=still，有流 constant 需要 XYZ velocity。fixed 固定拖点自由末端。"
        "仅用户要求采用建议值时 suggestions=true，限缺少的阻尼、拖点、水参数。"
        "建议必须指定 suggest_for=material/boundary/water，只有明确要求全部建议时用 all 且不带 fields。"
        "水动力建议仅填写已明确的流向流速，其他水参数留给页面，不能同时给求解参数。")
SUGGESTION_FIELDS = {
    "material": {"mass_per_length","wet_weight_per_length","diameter","EA","damping_per_length"},
    "boundary": {"boundary","tow"},
    "water": {"current","velocity"},
    "all": set(),
}
SCOPE = choices(*SUGGESTION_FIELDS)
SOURCES = dict(type="object", additionalProperties=False,
               properties={k: dict(type="string", minLength=1, maxLength=256) for k in (*FIELDS, "suggestions")})
TOOLS = [
    tool("propose_page_blank", "从零新建页面空白工况，不套模板。选中工程用 target=page，"
         "本会话刚创建的工程用 target=created。名称仅是标签，不代表物理条件。只命名时仅给 name 和 target。"
         "同时设置参数时，sources 必须逐项引用本轮名称之外的原文，如 fields={length:10}、"
         "sources={length:'缆长十米'}；建议值另给 sources.suggestions。不能引用创建、命名或模板要求作为参数依据。"
         +HELP, ["name"], name=NAME, target=choices("page","created"), fields=SPECS,
         sources=SOURCES, suggestions=dict(type="boolean"), suggest_for=SCOPE),
    tool("propose_page_fill", "续填当前空白表单，不重新创建。"+HELP,
         fields=SPECS, suggestions=dict(type="boolean"), suggest_for=SCOPE),
    tool("propose_page_build", "核对已填齐的空白表单，生成可编辑的定长纯轴向 DER 草稿。"
         "不会保存、计算或变更其他模型。"),
]
for item in TOOLS:
    item.annotations.readOnlyHint = item.annotations.idempotentHint = False


def form_info(info):
    modeling.keys(info, "blank", "missing ready defaults suggested_dt")
    modeling.require(info["blank"] is True)
    if "defaults" in info:
        defaults = info["defaults"]
        modeling.require(isinstance(defaults, list) and len(defaults) <= len(PATHS)
                         and all(isinstance(k,str) and k in PATHS for k in defaults))
    if "suggested_dt" in info:
        modeling.require(modeling.positive(info["suggested_dt"]))
    if "missing" in info or "ready" in info:
        missing = info.get("missing")
        modeling.require(type(info.get("ready")) is bool and isinstance(missing, list)
                         and len(missing) <= len(PATHS) and all(isinstance(k, str) and k in PATHS for k in missing)
                         and not (missing and info["ready"]))
    return info


def edits(args, previous=None):
    fields = args.get("fields", {})
    check(isinstance(fields, dict) and fields.keys() <= FIELDS.keys()
          and ("fields" not in args or fields) and type(args.get("suggestions", False)) is bool,
          "请只填写空白表单允许的字段。")
    fields = fields.copy()
    shape = fields.get("shape", (previous or {}).get("geometry.initial.kind"))
    if shape != "endpoints":
        check("end" not in fields, "指定末端需要两端坐标模式；使用预设方向请去掉 end，不要改动方向。")
        if fields.get("length_mode") == "specified" and "length" in fields and shape in ("vertical-down","horizontal-x"):
            del fields["length_mode"]  # A preset already uses the specified length.
        check("length_mode" not in fields, "只有两端坐标需要 length_mode。预设方向只填 length。")
    else:
        check(fields.get("length_mode") != "auto" or "length" not in fields, "自动端距与指定原长不能同时设置。")
    scope = args.get("suggest_for")
    if "suggest_for" in args:
        check(args.get("suggestions") and scope in SCOPE["enum"], "建议值分组无效。")
    if args.get("suggestions"):
        check(not {"dt","t_end","history_interval"}.intersection(fields), "建议值不包括求解和输出参数，请分开确认。")
        if not scope and fields:
            scope = next((k for k, allowed in SUGGESTION_FIELDS.items() if fields.keys() <= allowed), None)
        check(scope and fields.keys() <= SUGGESTION_FIELDS[scope],
              "请指定建议值分组。水动力建议只可附带来流方向和速度，其他分组或显式修改请分开确认。")
    out = {}
    for key, (path, spec) in FIELDS.items():
        if key not in fields:
            continue
        v = fields[key]
        if spec is VECTOR:
            check(isinstance(v, list) and len(v)==3 and all(map(modeling.scalar, v)),
                  f"参数校验未通过：{LABELS[key]}需要 X、Y、Z 三个有效数值。")
            out.update({path+"."+str(i): x for i,x in enumerate(v)})
            continue
        if "enum" in spec:
            if key in FORM_LIMITS:
                check(v in spec["enum"], "此处不支持该选项："+FORM_LIMITS[key])
            else:
                check(v in spec["enum"], "参数校验未通过：请指定按端距自动计算，或手动填写原长。")
        elif spec["type"] == "boolean":
            check(type(v) is bool, "参数校验未通过：请选择是否开启附加质量。")
        elif spec["type"] == "integer":
            check(type(v) is int and 0 <= v < 2**53, "参数校验未通过：历史输出间隔须为有效的非负整数。")
        else:
            check(modeling.scalar(v), f"参数校验未通过：{LABELS[key]}须为有效数字。")
            if spec is POSITIVE:
                check(v > 0, f"参数校验未通过：{LABELS[key]}必须大于 0。")
            elif spec is NONNEGATIVE:
                check(v >= 0, f"参数校验未通过：{LABELS[key]}不能为负数。")
        out[path] = v
    return dict(fields=out, suggestions=args.get("suggestions", False), **({"suggest_for":scope} if scope else {}))


_QUANTITY = re.compile(
    r"(?P<number>[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:e[+-]?\d+)?|[" + CN_NUMERALS + r"]+)"
    r"(?P<unit>kg/m3|n[·*]?s/m2|kg/m|n/m|m/s|mm|cm|ms|kn|mn|m|s|n|毫米|厘米|毫秒|米|秒|步|千牛|牛顿|牛)?")
_UNITS = {
    "length": "m mm cm 米 毫米 厘米", "ds": "m mm cm 米 毫米 厘米", "diameter": "m mm cm 米 毫米 厘米",
    "dt": "s ms 秒 毫秒", "t_end": "s ms 秒 毫秒", "history_interval": "步",
    "EA": "n kn mn 牛 牛顿 千牛", "mass_per_length": "kg/m", "wet_weight_per_length": "n/m",
    "damping_per_length": "n·s/m2 n*s/m2 ns/m2", "rho": "kg/m3",
}


def _matches_quantity(key, value, excerpt):
    # One quoted magnitude per field. Never borrow an unrelated number from the case name.
    matches = [m for m in _QUANTITY.finditer(excerpt)
               if not excerpt.startswith(("根","个","条"),m.end())]
    if len(matches) != 1:
        return False
    number, unit = matches[0].groups()
    if unit and unit not in _UNITS.get(key, "").split():
        return False
    if number[0] in CN_NUMERALS:
        number = chinese_decimal(number)
    if not number or len(number) > 24 or re.search(r"e[+-]?\d{4}",number):
        return False
    scale = {"kn":1000, "千牛":1000, "mn":1000000}.get(unit,1)
    return Decimal(number)*scale == Decimal(str(value))*DIVISOR.get(unit,1)


def check_sources(text, name, args):
    """A case label is metadata, never evidence for the values of a new blank form."""
    required = set(args.get("fields", {}))
    if args.get("suggestions"):
        required.add("suggestions")
    sources = args.get("sources", {})
    check(isinstance(sources, dict) and set(sources) == required,
          "新建时每项参数都须在 sources 中单独引用用户原话。若仅命名，请只传名称和工程。")
    if not required:
        return

    def normal(value):
        return "".join(unicodedata.normalize("NFKC", value).casefold().split())

    request, label = normal(text), normal(name)
    # Remove exactly one occurrence: the user may repeat the same value as an explicit setting.
    before, found, after = request.partition(label)
    check(found, "无法区分工况名与设置依据，请按原名创建，或先仅创建空白工况再填写。")
    for key, quote in sources.items():
        check(isinstance(quote, str) and 0 < len(quote) <= 256, "请逐项提供有效的参数原文。")
        excerpt = normal(quote)
        check(any(c.isalnum() for c in excerpt) and (excerpt in before or excerpt in after),
              f"{key} 缺少工况名之外的独立原文。不要从名称推断参数；未指定时请去掉该项。")
        # Validate the cited value, not the intent of the sentence or the name.
        if key in FIELDS and FIELDS[key][1]["type"] in ("number","integer"):
            check(_matches_quantity(key,args["fields"][key],excerpt),
                  f"{key} 的数值或单位与依据不符，请单独引用对应的数值及单位。")
        if key == "current" and args["fields"][key] == "still":
            check(excerpt in ("流速为0","来流为0","0m/s","0米每秒","流速为零","来流为零") or any(value in excerpt for value in (
                "静水","静止水","水静止","无来流","无水流","无流","没有来流","没有水流",
                "零流速","零来流",
                "still","nocurrent","noflow","zerocurrent","quiescent")),
                "静水需要独立的水环境说明，不能引用创建指令或工况名。")


def start(bridge, args):
    check(isinstance(args, dict) and args.keys() <= {"name","fields","sources","suggestions","suggest_for","target"},
          "只能指定空白工况名称、工程来源和表单参数。")
    name = args.get("name")
    check(isinstance(name,str) and 0 < len(name) <= 80 and name.strip()==name
          and not any(unicodedata.category(c).startswith("C") for c in name), "请提供有效的工况名。")
    page = bridge.page or {}
    created = bridge.project if not bridge.case else None
    target = args.get("target")
    check(target in (None, "page", "created") and not bridge.dirty, "请先处理独立建模草稿。")
    if not target and created and page and page["project_id"] != created["project_id"]:
        check(False, "请选择当前页面工程或刚创建的工程。")
    pid = (created or {}).get("project_id") if target=="created" or (not target and not page) else page.get("project_id")
    check(pid and "frame" not in page, "请先新建或打开目标工程，回到建模视图。")
    grant = bridge._access(pid, "write")
    project = next(p for p in bridge._api("projects")["items"] if p["project_id"]==pid)
    check(all(c["name"] != name for c in bridge._api(f"projects/{pid}/cases")["items"]), "该工程已有同名工况。")
    cmd = dict(id="blank.start", args=dict(name=name, **edits(args)))
    check_sources(bridge.request_text, name, args)
    return dict(action="propose_page_blank", grant=grant, page_binding=bridge.binding,
                preview=dict(project=dict(project_id=pid,name=project["name"]), name=name, page_command=cmd))
