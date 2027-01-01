"""Page-scoped engineering actions. Only resolve authorized targets here; never write or run."""
import math
import re
import uuid

from dynamics_solver_contracts.project_actions import ACTIONS, MODELING, VERSION
from .planner import PARAMETERS, PlanError, parameter_value
from . import case_currents, dialogue, model_actions, operation_guard, structured_edits, tool_policy

# A pending preview cannot survive a restart or be transferred to another actor.
EPOCH = uuid.uuid4().hex


START = r"(?:新建|创建|建立|添加|新增|建|开)(?:一下)?(?:一[份个]|个)?(?:新的?)?"
PROJECT = r"(?:工程|项目)"
CASE = r"(?:工况|算例|案例)"
NAME = r"(?:[，,：:\s]*(?:名称|命名|取名|名|叫)?(?:为|是|叫)?[：:\s]*)"
IDENT = r"[a-zA-Z0-9._-]{4,80}"
QUERIES = r"可以吗|可以.{0,20}吗|能否|是否|能不能|怎么|如何|可不可以|有什么方式|支持.*吗|[?？]|吗[。！ ]*$|只(?:是)?问"
OVERVIEW = ("可以新建空工程，无需选模板或填写缆长。工况可以从空白、模板、已有版本或 JSON/ZIP 建立。"
            "我能列出工程和工况、打开、复制、改名、保存、查看版本和恢复草稿。"
            "导入文件由你选择；建稿不等于保存，更不会自动计算。"
            "例如：新建工程「海试」，或在当前工程新建空白工况。")
CHOOSE = "请说明要建空工程，还是建工况。工况可从空白、模板、已有版本或 JSON/ZIP 开始。"


def clean_name(raw):
    text = raw.strip()
    if len(text) > 1 and text[0] + text[-1] in ("「」", "“”", '""', "《》", "‘’"):
        text = text[1:-1].strip()
    if not text or len(text) > 80 or not text.isprintable() or re.search(r"[/\\，,；;。！？<>]|然后|并且|(?:并|再|并立即)(?:运行|计算|保存|创建|新建)|不要",text):
        raise PlanError("请只给出一个明确的名称，不含路径或其他操作。")
    return text


def operation(key, **args):
    spec = ACTIONS[key]
    values = {k: v for k, v in args.items() if v is not None}
    if values.keys() - set(spec["arguments"]):
        raise PlanError("不支持的建模参数")
    return {"id": key, "args": values}


def route(request, blank=False):
    """Recognize a single local command. Unrelated analysis and solver plans keep their own policy."""
    text = re.sub(r"^(?:我(?:想|希望|需要)|请|你|帮我|给我|麻烦|能帮我|一下|先|\s)+", "", request).strip(" 。！!")
    if re.fullmatch(r"(?:列出|查看|显示|介绍)?(?:助手|工作台|工程助手)?(?:的)?(?:建模能力|操作目录|建模操作|工程操作|工程管理功能)",text):
        return {"answer": OVERVIEW + "\n" + model_actions.HELP}
    if re.search(model_actions.TOPICS,text):
        if re.match(r"^(?:不要|别|不许|禁止|不用|无需|不允许|暂不|只问|只告诉我|只想知道)",text):
            return {"answer":"未执行任何建模操作。"}
        if re.search(QUERIES,text):
            if re.search(r"添加|修改|设置|删除|导入|引用|重划|加密",text):
                return {"answer":model_actions.HELP}
        elif not (blank and text.startswith(("固定拖点","填写","填入","设置网格","网格尺寸","网格间距"))):
            parsed = model_actions.parse(text)
            if parsed:
                name, values = parsed
                return operation(name,**values)
    if re.fullmatch(r"(?:列出|查看|显示|查询|看看|看一下)?(?:我的|所有|可用|当前|已有|全部|可见)*(?:工程|项目)(?:列表|清单|和权限|权限|有哪些|有[哪几]个)?[?？]?", text) or re.fullmatch(r"(?:我有|我能访问|有)哪些(?:工程|项目)[?？]?",text):
        return operation("project.list")
    if re.fullmatch(r"(?:列出|显示|查看|打开|浏览|有|有哪些|支持哪些)?(?:所有|可用|全部|工况|算例)*(?:模板)(?:列表|有哪些)?[?？]?",text):
        return operation("template.list")
    if re.fullmatch(r"(?:查看|列出|显示|查询|看看)?(?:当前|这个)?(?:工况|算例)?(?:的)?(?:历史版本|版本列表|输入版本|版本记录|有哪些版本|版本历史)[?？]?",text):
        return operation("revision.list")
    if re.fullmatch(r"(?:查看|读取|显示|检查|看看)(?:一下)?(?:当前|这个)?(?:空白|建模)?草稿(?:参数|内容|缺项)?[?？]?|(?:当前)?(?:草稿|工况)还缺(?:哪些|什么)(?:输入|参数)?[?？]?",text):
        return operation("draft.inspect")
    if re.fullmatch(START + r"(?:空白)?",text):
        return {"question": CHOOSE}
    if re.search(r"^(?:先)?(?:不要|别|不许|禁止|不用|无需|不允许|暂不|只问|只告诉我|只想知道)", text) and re.search(
            r"新建|创建|复制|打开|恢复|另存|保存|重命名|导入|模板|建模", text):
        return {"answer": "未执行任何建模操作。" + OVERVIEW}
    if re.search(QUERIES,text) and re.search(r"(?:新建|建立|创建|复制|导入|打开|恢复|另存|重命名|改名|建个|建一个).{0,16}(?:工程|项目|工况|算例|草稿|模板|版本)|空白工况|工程管理",text):
        return {"answer": OVERVIEW}
    return _parameters(text, blank)


def _project_target(text):
    """Resolve only the explicit target, independently of the requested operation."""
    match = re.match(r"^(?:在|到|向|从)\s*(?:(当前|这个|刚才(?:创建)?的?|新建的|上一个)" + PROJECT +
                     r"|" + PROJECT + r"\s*(「[^」]+」|“[^”]+”|[^\s，,里中下]+?)(?=[里中下，,\s]))[里中下，,\s]*",text)
    if not match:
        return None, text
    target = (None if match[1] in ("当前","这个") else "@last") if match[1] else clean_name(match[2])
    return target, text[match.end():]


def _parameters(text, blank, selected=None, *, guide=False):
    # In model mode only the selected grammar may consume arguments.
    def match_for(key, pattern, flags=0):
        return re.fullmatch(pattern, text, flags) if selected in (None, key) else None

    match = match_for("project.create",START + r"(?:同名|空白|空)?" + PROJECT + NAME + "(.*)")
    if match:
        if not match[1]:
            return {"question":"请提供工程名称，例如：新建工程「海试」。空工程不需要其他参数。"}
        return operation("project.create",name=clean_name(match[1]))
    match = match_for("project.open",r"(?:进入|打开|选择|切换到|切换至)\s*" + PROJECT + NAME + "(.+)")
    if match:
        return operation("project.open",project=clean_name(match[1]))
    match = match_for("case.rename",r"(?:将|把)?(?:当前|这个|该)?" + CASE + r"(?:的名字|名称)?(?:重命名|改名|改名叫|更名|改)(?:为|成|叫)\s*(.+)")
    if match:
        return operation("case.rename",name=clean_name(match[1]))
    if match_for("draft.from_run",r"(?:从|用|基于)(?:本次|当前|这次)(?:运行|计算|结果)(?:的)?(?:输入|结果|快照)*(?:建立|生成|创建|新建|恢复|建)(?:一个|为)?(?:草稿|工况|算例)"):
        return operation("draft.from_run")
    match = match_for("draft.restore",r"(?:恢复|还原|回到)(?:到)?(?:输入)?版本\s*(" + IDENT + r")(?:为草稿)?")
    if match:
        return operation("draft.restore",revision=match[1])
    if blank and match_for("draft.review",r"(?:生成|核对|检查|校验)(?:当前|空白)?(?:工况|算例|建模)(?:输入|配置)?"):
        return operation("draft.review")
    match = match_for("case.save",r"保存(?:一下)?(?:当前|这个|本次)?(?:草稿|工况|算例|版本|工况版本)(?:[，, ]*(?:名称为|命名为|名为|叫|为)(.+))?")
    if match:
        return operation("case.save",name=clean_name(match[1]) if match[1] else None)

    target, text = _project_target(text)
    if match_for("case.list",r"(?:列出|显示|查看|查询|看看|有)?(?:当前|本|该)?(?:工程|项目)?(?:中|下|里)?(?:的)?(?:全部|所有|已有|有哪些)?(?:工况|算例)(?:列表|有哪些|清单)?[?？]?"):
        return operation("case.list",project=target)
    match = match_for("case.open",r"(?:打开|载入|切换到)\s*" + CASE + NAME + "(.+)")
    if match:
        return operation("case.open",project=target,case=clean_name(match[1]))
    match = match_for("case.save_as",r"(?:把|将)?(?:当前|这个)?(?:工况|草稿|算例)?另存为(?:新工况|新算例)?" + NAME + "(.*)")
    if match:
        return operation("case.save_as",project=target,name=clean_name(match[1]))
    if match_for("draft.copy",r"从(?:已有|现有)(?:工况|算例)复制(?:新工况|新算例)?"):
        return {"question":"请指定源工况，例如：复制工况「海试基准」。"}
    match = match_for("draft.copy",r"(?:复制|拷贝)(?:当前|这个)?" + CASE +
                         r"\s*(.*?)(?:\s*(?:的)?版本\s*(" + IDENT + r"))?(?:[，, ]*(?:为|命名为|另存为)(.+))?")
    if match:
        return operation("draft.copy",project=target,case=clean_name(match[1]) if match[1] else None,
                         revision=match[2],name=clean_name(match[3]) if match[3] else None)
    if match_for("draft.import",r"(?:从)?(?:配置文件|配置|JSON|ZIP)?导入(?:一个|新的)?(?:工况|算例|配置文件|配置|JSON|ZIP|case\.json)?",re.I):
        return operation("draft.import",project=target)
    if match_for("template.list",r"从模板(?:新建|创建|建立)(?:一个)?(?:工况|算例)?|新建模板(?:工况|算例)"):
        return operation("template.list")
    match = match_for("draft.template",r"(?:用|使用|从|按|根据)(?:模板)?\s*(.+?)\s*模板(?:新建|创建|建立|生成)?(?:一个)?(?:工况|算例)?(?:[，, ]*(?:叫|命名为|名为)(.+))?")
    template = match_for("draft.template",r"(?:用|使用|从|按|根据)?模板\s*(.+?)(?:新建|创建|建立)(?:一个)?(?:工况|算例)")
    if (match or template) and not re.search(QUERIES,text):
        return operation("draft.template",project=target,template=clean_name((match or template)[1]),
                         name=clean_name(match[2]) if match and match[2] else None)
    match = match_for("draft.blank",START + r"(空白|空的|空)?" + CASE + r"(.*)")
    if match:
        if not match[1] and not guide:
            return {"question": CHOOSE}
        pieces = re.split(r"[,，；;]",match[2].strip())
        name = re.sub("^" + NAME, "", pieces.pop(0))
        return operation("draft.blank",project=target,name=clean_name(name) if name else None,
                         fields=blank_fields(pieces))
    if selected in (None,"draft.fill") and blank and not re.search(QUERIES,text) and text.startswith(("填写","填入","设置","拖点","流速",*QUANTITIES,*CHOICES)):
        fields = blank_fields(re.split(r"[,，；;]",text))
        if fields:
            return operation("draft.fill",fields=fields)
    return None


# Only the F23-1b fixed-length blank route; don't infer values from adjacent numbers.
QUANTITIES = {
    "缆长": ("geometry.line_length","m"), "长度": ("geometry.line_length","m"),
    "网格": ("geometry.ds","m"), "网格间距": ("geometry.ds","m"), "网格尺寸": ("geometry.ds","m"),
    "线密度": ("line.mass_per_length","kg/m"), "直径": ("line.diameter","m"),
    "湿重": ("line.wet_weight_per_length","N/m"), "EA": ("line.EA","N"),
    "水密度": ("environment.water.rho","kg/m³"), "单位长度阻尼": ("line.damping_per_length","N·s/m²"),
    "Cd_n": ("line.Cd_n",""), "Cd_t": ("line.Cd_t",""),
    "Ca_n": ("line.Ca_n",""), "Ca_t": ("line.Ca_t",""),
    **{"拖点"+axis: ("boundary.tow_point.position."+str(i),"m") for i,axis in enumerate("XYZ")},
    **{"流速"+axis: ("environment.water.current.velocity."+str(i),"m/s") for i,axis in enumerate("XYZ")},
    "时间步": ("time.dt","s"), "总时长": ("time.t_end","s"), "输出间隔": ("output.history_interval","步"),
}
CHOICES = {
    "竖直向下": ("geometry.initial.kind","vertical-down"), "水平向右": ("geometry.initial.kind","horizontal-x"),
    "水平": ("geometry.initial.kind","horizontal-x"), "固定拖点": ("boundary.kind","fixed"),
    "静水": ("environment.water.current.kind","still"), "纯轴向DER": ("model.element","der-axial"),
    "定常来流": ("environment.water.current.kind","constant"),
    "开启附加质量": ("line.added_mass_enabled",True), "关闭附加质量": ("line.added_mass_enabled",False),
    "采用建议值": ("defaults",True),
}
QUANTITY = re.compile("(" + "|".join(map(re.escape, QUANTITIES)) +
                      r")(?:为|是|=|:|：)?(-?(?:\d+(?:\.\d*)?|\.\d+))(.*)")


def blank_fields(parts):
    values = {}
    for part in parts:
        token = re.sub(r"^(?:填写|填入|设置)(?:一下)?", "", re.sub(r"\s+", "", part))
        if token in ("先不算","先别算","先不运行","不运行","先不保存","不保存","暂不运行"):
            continue
        if token in CHOICES:
            key, value = CHOICES[token]
        else:
            match = QUANTITY.fullmatch(token)
            if not match:
                raise PlanError("请分项填写，如“缆长 10 m，网格 0.5 m”，不要混入保存或计算指令。")
            key, unit = QUANTITIES[match[1]]
            if {"米":"m","秒":"s","牛":"N","牛/米":"N/m","千克/米":"kg/m","kg/m3":"kg/m³"}.get(match[3],match[3]) != unit:
                raise PlanError(match[1] + (" 请使用单位 " + unit if unit else " 是无量纲系数"))
            value = float(match[2])
            if not math.isfinite(value):
                raise PlanError("数值超出范围")
        if key in values:
            raise PlanError("同一字段请只填一次")
        values[key] = value
    return values


# Only the legacy parser above recognizes sentences. A selected tool carries
# explicit arguments; its effects and permissions still come from ACTIONS.
TOOL_HELP = {
    "project.open":"进入指定工程，project 为工程原名或唯一编号前缀。",
    "case.open":"打开已保存工况，case 为原名或编号前缀，可选 project。",
    "case.rename":"给当前工况换名字，仍是同一个工况，name 为新名称。未要求额外创建副本时，不另存。仅适用于已保存工况。",
    "draft.copy":"复制指定版本为草稿。可选 project、case、revision、name；省略用当前工况最新版本。",
    "draft.restore":"恢复指定输入版本为草稿，revision 为明确给出的版本前缀。",
    "draft.from_run":"从当前运行输入恢复草稿，用 {}。",
    "draft.template":"按明确给出的 template 模板名建稿，可选 project、name。只说用模板未指名时选 draft.blank 的 template 方式。",
    "draft.review":"核对当前空白工况的建模输入和缺项，用 {}。",
    "geometry.use":"引用本工程缆形库版本，version 为明确给出的版本前缀。",
    "draft.fill":('继续填写已存在的空白工况，不另建。arguments 只含 fields 和/或 choices。fields 用对象，键只用下表中的中文短名或符号，不要单位、字段路径。值为逐字引用的数值及单位字符串。'
                  'choices 为选择项键的数组。只填明确要求的部分，例如 {"fields":{"缆长":"8 m","湿重":"1 N/m","直径":"0.05 m"},"choices":["静水"]}。'
                  'fields：'+"、".join(k+("("+u+")" if u else "") for k,(_,u) in QUANTITIES.items())+
                  '；choices：'+"、".join(CHOICES)+"。不要自行采用建议值。"),
}
REQUIRED = {"project.open":"project","case.open":"case","case.rename":"name",
            "draft.restore":"revision","draft.template":"template","geometry.use":"version"}


def validate_tool(key, args):
    if not isinstance(args,dict) or key not in TOOL_HELP:
        raise PlanError("请提供所选工程操作的结构化参数。")
    if key=="draft.fill":
        fields, choices = args.get("fields",{}), args.get("choices",[])
        if (args.keys()-{"fields","choices"} or not isinstance(fields,dict) or not isinstance(choices,list)
                or not (fields or choices) or len(choices)>len(CHOICES)
                or any(not isinstance(k,str) or k not in CHOICES for k in choices)
                or any(k not in QUANTITIES or not isinstance(v,str) or not 0<len(v)<=64 for k,v in fields.items())):
            raise PlanError("请明确要填写的空白工况字段、数值和单位。")
        return
    if args.keys()-set(ACTIONS[key]["arguments"]) or key in REQUIRED and REQUIRED[key] not in args:
        raise PlanError("所选操作缺少目标或包含无关参数。")
    for field,value in args.items():
        if not isinstance(value,str) or clean_name(value)!=value or value=="@last":
            raise PlanError("请提供原始名称或编号，不接受内部标记。")
        if field in ("revision","version") and not re.fullmatch(IDENT,value):
            raise PlanError("版本编号格式无效。")


def _selected_action(key, args, text, blank):
    validate_tool(key,args)
    if key in ("draft.fill","draft.review") and not blank:
        raise PlanError("请先打开空白草稿。")
    if key=="draft.fill":
        parts = list(args.get("choices",[]))
        if "采用建议值" in parts and ("建议值" not in text or tool_policy._forbidden(text,"采用|使用|接受")):
            raise PlanError("请在表单中确认是否使用建议值。")
        for field,value in args.get("fields",{}).items():
            # Only quoted values are data. Never let them introduce a second
            # field, consume a unit prefix, or change the sign of a number.
            token=re.sub(r"\s+","",value)
            numeric=re.fullmatch(r"(-?(?:\d+(?:\.\d*)?|\.\d+))([^\d].*|)",token)
            if (not numeric or not re.search(r"(?<![\d.+\-])"+re.escape(numeric[1])+r"\s*"+
                    re.escape(numeric[2])+r"(?![A-Za-z0-9_/²³·]|\.\d)",text)):
                raise PlanError("数值和单位必须来自本轮原文。")
            parts.append(field+value.strip())
        values=blank_fields(parts)
        if len(values)!=len(parts):
            raise PlanError("填写字段不完整。")
        return operation(key,fields=values)
    if any(v not in text for v in args.values()):
        raise PlanError("目标名称和版本必须来自原话。")
    return operation(key,**args)


def _choose(rows, field, text, label):
    named = [r for r in rows if r.get("name") == text]
    matches = named or [r for r in rows if len(text) >= 4 and r[field].startswith(text)]
    if len(matches) != 1:
        choices = "、".join(f"{r.get('name','')} {r[field][:8]}" for r in matches[:8])
        raise PlanError(f"有多个同名{label}，请指定编号：{choices}" if matches else f"未找到可用的{label}，请先查看列表。")
    return matches[0]


STRUCTURED_READS = frozenset(("project.list","template.list","revision.list","draft.inspect",
                              "geometry.list","case.list"))
INSPECT_SECTIONS = ("geometry","material","model","boundary","water","seabed","payout","loads","time","output")
INSPECT_HELP = ("【结构化】只读查询本工况的参数、单位、未设置项或配置差异，不是查询软件知识、曲线或修改参数。"
                "查参数用 source=draft 当前草稿、saved 草稿的已存基版、result 当前回放的运行输入；"
                "sections 是要查看的分组数组，可选 " + "、".join(INSPECT_SECTIONS) +
                "。time 含迭代、步长和重试，output 含历史间隔和事件窗口。"
                "查未保存修改或对比基版和草稿只填 source=saved_diff；对比运行输入和草稿只填 source=result_diff。"
                "仅问草稿概况使用 {}。不要填任何编号或路径。")


def validate_query(tool, args):
    if tool in STRUCTURED_READS and args=={}:
        return
    if tool=="draft.inspect" and isinstance(args,dict):
        if set(args)=={"field"} and isinstance(args["field"],str) and args["field"] in PARAMETERS:
            return
        if set(args)=={"section"} and type(args["section"]) is int and 1<=args["section"]<=10000:
            return
        source = args.get("source","draft")
        sections = args.get("sections",[])
        if (set(args)=={"source"} and source in ("saved_diff","result_diff")):
            return
        if (set(args)<={"source","sections"} and source in ("draft","saved","result")
                and isinstance(sections,list) and len(sections)<=len(INSPECT_SECTIONS)
                and all(k in INSPECT_SECTIONS for k in sections) and len(set(sections))==len(sections)):
            return
    if tool=="case.list" and isinstance(args,dict):
        if args=={"pair":"source_copy"}:
            return
        names=args.get("names")
        if (set(args)=={"names"} and isinstance(names,list) and len(names)==2 and names[0]!=names[1]
                and all(isinstance(s,str) and 0<len(s)<=80 and s.strip()==s and s.isprintable() for s in names)):
            return
    raise PlanError("工程查询参数不完整或超出范围，请核对查询对象。")


def _copy_refs(rows,data):
    link=data.get("copy_source")
    if not isinstance(link,dict) or set(link)!={"case_id","revision_id","copy_id","copy_revision"}:
        raise PlanError("没有可核实的另存记录，请指定两个工况名称。")
    pairs=[(link["case_id"],link["revision_id"]),(link["copy_id"],link["copy_revision"])]
    if pairs[1]!=(data.get("case_id"),data.get("revision_id")) or pairs[0][0]==pairs[1][0]:
        raise PlanError("当前工况不是刚才另存的副本，请指定两个工况名称。")
    refs=[]
    for cid,rev in pairs:
        row=next((s for s in rows if s["case_id"]==cid),None)
        if not row or not rev or row.get("revision_id")!=rev:
            raise PlanError("原件或副本不在当前工程，或版本已改变，请重新指定。")
        refs.append({k:row[k] for k in ("name","case_id","revision_id")})
    return refs


def _bound(selected, request, blank, *, guide=False):
    text = re.sub(r"^(?:我(?:想|希望|需要)|请|你|帮我|给我|麻烦|能帮我|一下|先|\s)+", "", request).strip(" 。！!")
    if selected=="geometry.use":
        version = re.fullmatch(r"(?:引用|使用)(?:工程)?几何版本([a-f0-9]{4,64})",re.sub(r"\s+","",text))
        if version:
            return operation(selected,version=version[1])
    else:
        result = _parameters(text,blank,selected,guide=guide)
        if result and (result.get("id")==selected or "question" in result):
            return result
    raise PlanError("无法核实所选工程操作的名称、对象或参数，请补充说明。")


def case_guide(request):
    """Only carry unambiguous blank input into the local form, never a model-supplied target."""
    try:
        item = _bound("draft.blank", request, False, guide=True)
    except PlanError:
        return {}
    args = item.get("args", {})
    return {"name": args.get("name"), "fields": args.get("fields", {})}


def guide_values(request, arguments, slot=None):
    # A model can quote user inputs, but cannot invent a value, project ID or approval.
    if arguments is None and slot is None:
        return {"method":"ask","fields":{}}
    dialogue.validate(arguments,slot)
    name = arguments.get("name")
    if name is not None:
        name = clean_name(name)
        if name not in request:
            raise PlanError("请原样提供名称，不能推测名称。")
    fields = arguments.get("fields",[])
    # A name like "静水测试" isn't an instruction to set still water. Preserve
    # complete numeric/unit tokens too: "直径 10 m" is a prefix of "直径 10 mm".
    source = request
    if name:
        label = next((left+name+right for left,right in ("「」","“”",'""',"《》","‘’")
                      if left+name+right in request),name)
        source = request.replace(label," ",1)
    if any(not re.search(re.escape(fragment.rstrip())+r"(?![A-Za-z0-9_/²³·]|\.\d)",source)
           or not fragment.strip() for fragment in fields):
        raise PlanError("预填参数必须来自本轮原文，请核对数值与单位。")
    values = blank_fields(fields)
    if "defaults" in values:
        raise PlanError("建议值请在表单中确认。")
    return dict(method=arguments["method"],name=name,fields=values)


def _copy_proposal(data, arguments):
    structured_edits.validate("case.save_as", arguments)
    name = clean_name(arguments["name"])
    text = data["request"]
    if (data["blank"] or data.get("run_id") or data["scope"]!="normal"
            or tool_policy._forbidden(text,r"另存|复制|保存|创建|新建")):
        raise PlanError("当前请求不能另存，请先打开可编辑草稿并明确要求创建副本。")
    # Check the exact name, not a command grammar. Never infer names or a destination project.
    match = re.search(r'(?:[「“"《‘]'+re.escape(name)+r'[」”"》’]|(?<=[\s:：为成叫作])'+re.escape(name)+
                      r'(?=\s*[,，。！!；;]|\s*$))',text)
    if not match:
        raise PlanError("请在原话中给出完整的新工况名称。")
    request = text[:match.start()]+text[match.end():]
    operation_guard.require(request,operation=True)
    active = operation_guard._active(request)
    if re.search(tool_policy.RUN+r"|覆盖|删除|跨工程|批量|跳过|直接批准|重命名|改名",active):
        raise PlanError("请单独确认新工况名称，不要附带运行、覆盖或其他操作。")
    if re.search(r"缆长|间距|时间步|网格|时长|湿重|直径|刚度|载荷",active):
        raise PlanError("另存只支持同时修改均匀来流，其他参数请先在草稿中确认。")
    if "changes" not in arguments and re.search(case_currents.units.WATER+r"|静水|减半|加倍|翻倍",active):
        raise PlanError("副本提议缺少来流参数，请核对后再另存。")
    return operation("case.save_as",name=name), request


def creation_name(args):
    if not isinstance(args, dict) or set(args) != {"name"}:
        raise PlanError("新建空工程只接受工程名称")
    if args["name"] is None:
        return None
    if not isinstance(args["name"], str):
        raise PlanError("工程名称应为文本")
    return clean_name(args["name"])


def preview(work, data, *, selected=None, arguments=None, prepared=None):
    allowed = {"request","scope","project","recent","case_id","revision_id","blank","run_id"}
    if selected=="case.list":
        allowed.add("copy_source")
    if data.keys() - allowed or data.get("scope") not in ("normal","answer","check","flow_x","goal"):
        raise PlanError("建模请求字段或操作范围无效")
    for key in ("project","recent","case_id","revision_id","run_id"):
        if data.get(key) not in (None, "") and (not isinstance(data[key],str) or not re.fullmatch(IDENT,data[key])):
            raise PlanError("工程或工况标识无效")
    text = data.get("request")
    if not isinstance(text,str) or not 1 <= len(text) <= 2000 or type(data.get("blank")) is not bool:
        raise PlanError("请提供有效的建模请求")
    structured_copy = selected=="case.save_as" and arguments is not None
    if prepared is not None:
        if selected not in MODELING or prepared["tool"]!=selected or data["scope"]!="normal":
            raise PlanError("已核对的建模操作与当前工具不一致。")
        item,variant=operation(selected,**prepared["arguments"]),None
    elif selected=="draft.blank":
        if data["scope"]!="normal" or tool_policy.read_only(text):
            return {"answer":OVERVIEW}
        target, payload = _project_target(re.sub(r"^(?:我(?:想|希望|需要)|请|你|帮我|给我|麻烦|能帮我|一下|先|\s)+","",text))
        seed = guide_values(payload,arguments)
        # Existing explicit one-shot drafts still require the original proposal and recheck.
        if seed["method"]=="blank" and (seed.get("name") or seed["fields"]):
            item = operation(selected,project=target,name=seed.get("name"),fields=seed["fields"])
        else:
            item = operation(selected,project=target)
        variant = None
    elif selected in TOOL_HELP:
        item,variant=_selected_action(selected,arguments,text,data["blank"]),None
    elif selected=="project.create":
        name = creation_name(arguments)
        if not name:
            return {"question":"请提供新工程的名称。空工程不需要模板或工况参数。"}
        if name not in text:
            raise PlanError("请原样给出工程名称，不能推测或改写")
        item, variant = operation(selected, name=name), None
    elif structured_copy:
        item, edit_request = _copy_proposal(data, arguments)
        variant = (selected,item["args"]["name"])
    elif selected in STRUCTURED_READS:
        args={} if arguments is None else arguments
        validate_query(selected,args)
        if "names" in args and not all(n in text for n in args["names"]):
            raise PlanError("请给出两个确切的工况名称，不能猜测对象。")
        variant=(selected,args["names"]) if "names" in args else None
        item=operation(selected)
    elif selected:
        raise PlanError("该操作没有可用的结构化参数，未执行。")
    else:
        variant = case_currents.intent(text) if not data["blank"] else None
        if variant:
            key, value = variant
            item = operation(key, name=clean_name(value)) if key=="case.save_as" else operation(key)
        else:
            item = route(text.strip(),data["blank"])
    if not item or "id" not in item:
        return item or {"unmatched": True}
    key, args = item["id"], item["args"]
    spec = ACTIONS[key]
    if spec["approval"] and (data["scope"] != "normal" or tool_policy.read_only(text)
                             or (not selected and re.search(QUERIES,text))
                             or re.search(r"(?:不要|别|不许|禁止|不用|无需|不允许)(?:再)?(?:创建|新建|复制|打开|导入|覆盖|改名)",text)):
        return {"answer": (model_actions.HELP if key in MODELING else OVERVIEW) + " 本轮不执行建模操作。"}
    if key == "template.list":
        return {"answer": "可用模板：" + "、".join(row["name"] for row in work.list_templates())}
    user = work.get_me()
    item.update(label=spec["label"], version=VERSION, epoch=EPOCH, actor=user["user_id"], scope=user["workspace_id"])
    if key == "draft.inspect":
        if selected==key and arguments:
            item["inspection"] = arguments
        return item
    projects = work.list_projects()
    if key == "project.list":
        lines = []
        for p in projects:
            access = work.project_access(p["project_id"])
            lines.append("{} · {} · {}".format(p["name"],p["project_id"][:8],
                         "可编辑" if "write" in access["permissions"] else "只读"))
        return {"answer":"\n".join(lines) or "暂无可见工程。可先新建空工程。"}
    if key == "project.create":
        same = [p["project_id"][:8] for p in projects if p["name"] == args["name"]]
        if same and not re.search(START + "同名" + PROJECT,text):
            return {"question":"已有同名工程 " + "、".join(same) + "。请说“打开工程 编号”或“新建同名工程「名称」”。"}
        return dict(item, duplicates=same)
    target = args.get("project")
    current = data.get("project")
    if target == "@last":
        target = data.get("recent")
        if not target:
            return {"question":"本会话尚未新建工程，请明确工程名称。"}
        current, target = target, None
    if not target and not current:
        return {"question":"请先新建或进入目标工程，或指定“在工程「名称」中新建空白工况”。"}
    if target:
        p = _choose(projects,"project_id",target,"工程")
    elif current == "legacy":
        p = {"project_id":"legacy","name":"旧工作区"}
    else:
        p = next((row for row in projects if row["project_id"]==current),None)
        if not p:
            raise PlanError("当前工程不可用，请重新选择")
    pid = p["project_id"]
    access = work.project_access(pid)
    if spec["permission"] not in access["permissions"]:
        raise PlanError("目标工程只读，不能在这里执行该操作。请向工程负责人申请相应权限，或另选可编辑工程。")
    item.update(project=pid, project_name=p["name"], grant=access["revision"])
    if selected=="draft.blank" and not args.keys()-{"project"}:
        return {"guide":dict(seed,target={"project_id":pid,"name":p["name"]})}
    if key=="case.list" and arguments=={"pair":"source_copy"}:
        return dict(item,read_flows=_copy_refs(work.list_cases(pid),data))
    if variant:
        key,value=variant
        rows = work.list_cases(pid)
        if key=="case.list":
            refs = []
            for name in value:
                match = _choose([r for r in rows if r["name"]==name],"case_id",name,"工况")
                if not match.get("revision_id"):
                    raise PlanError("尚无可读取的工况版本")
                refs.append({k:match[k] for k in ("name","case_id","revision_id")})
            return dict(item, read_flows=refs)
        if any(r["name"]==args["name"] for r in rows):
            raise PlanError("已有同名工况，请为新副本指定另一个名称。")
        plain_copy = structured_copy and "changes" not in arguments
        if plain_copy and not data.get("case_id") and not data.get("revision_id"):
            return item
        if data.get("run_id") or not data.get("case_id") or not data.get("revision_id"):
            raise PlanError("请先打开一个已保存的基准工况。")
        meta = work.get_case(data["case_id"])
        if meta["project_id"]!=pid or data["revision_id"]!=meta.get("revision_id"):
            raise PlanError("基准工况版本已变化，请重新打开。")
        if plain_copy:
            return dict(item,case_id=meta["case_id"],case_name=meta["name"],revision_id=meta["revision_id"])
        rev = work.get_revision(meta["case_id"],meta["revision_id"])
        current = rev["config"].get("environment",{}).get("water",{}).get("current",{})
        if current.get("kind")!="constant":
            raise PlanError("该操作只支持均匀来流，不能改变原来的水环境类型。")
        # A stored revision's "route" is the element ID, not the line/wet/dry page route.
        if rev["config"].get("model",{}).get("element","").startswith("quadratic-rod"):
            raise PlanError("二次杆不支持另存非零均匀来流，请先核对求解路线。")
        if structured_copy:
            velocity = current.get("velocity")
            if not parameter_value(case_currents.units.FLOW,velocity):
                raise PlanError("基准工况缺少完整来流。")
            ctx = dict(request=edit_request, scope="normal", route="line",
                       parameters={case_currents.units.FLOW:velocity, case_currents.units.KIND:"constant"})
            edits = structured_edits.resolve(ctx,arguments["changes"])
            if not edits:
                return dict(item,case_id=meta["case_id"],case_name=meta["name"],revision_id=meta["revision_id"])
            vector = edits[case_currents.units.FLOW]
        else:
            vector = case_currents.target(text, current.get("velocity"), "line")
        return dict(item,case_id=meta["case_id"],case_name=meta["name"],revision_id=meta["revision_id"],
                    current_before=current["velocity"],changes={case_currents.units.FLOW:vector})
    if key in ("geometry.list","geometry.use"):
        rows = work.geometries(pid).list()
        if key == "geometry.list":
            return {"answer":"\n".join(f"{r['name']} · V{r['version']} · {r['version_id'][:8]}" for r in rows)
                    or "本工程尚未保存外部缆形。"}
        matches = [r for r in rows if r["version_id"].startswith(args["version"])]
        if len(matches)!=1:
            raise PlanError("几何版本不存在或编号不唯一，请查看当前工程几何库。")
        args["version"] = matches[0]["version_id"]
        item["sha256"] = matches[0]["sha256"]
    if key in MODELING:
        if data.get("run_id"):
            raise PlanError("结果只读，请先回到建模视图。")
        if not data.get("case_id"):
            return item
    if key == "case.list":
        return {"answer":p["name"] + "：\n" + ("\n".join(
            f"{r['name']} · {r['case_id'][:8]}" for r in work.list_cases(pid)) or "暂无工况")}
    if key == "draft.template":
        options = work.list_templates()
        tpl = next((r for r in options if args["template"] in (r["name"],r["template"])),None)
        if not tpl:
            return {"question":"请选择模板：" + "、".join(r["name"] for r in options)}
        args["template"] = tpl["template"]
        item["template_name"] = tpl["name"]
    if key == "case.save_as" and current and pid != current:
        work.project_access(current)
    if key in ("project.open","draft.template","draft.blank","draft.import","draft.fill","draft.review","case.save_as"):
        return item
    if key == "case.save" and not data.get("case_id"):
        return item
    if args.get("case"):
        meta = _choose(work.list_cases(pid),"case_id",args["case"],"工况")
    else:
        if not data.get("case_id"):
            return {"question":"请先打开已保存的工况，或指定源工况名称。"}
        meta = work.get_case(data["case_id"])
    if meta["project_id"] != pid:
        raise PlanError("工况不属于目标工程")
    cid = meta["case_id"]
    head = meta.get("revision_id")
    item.update(case_id=cid,case_name=meta["name"],head=head)
    if key == "revision.list":
        rows = work.list_revisions(cid)
        return {"answer":"\n".join(r["revision_id"][:8]+" · "+r["route"]+
                (" · 最新" if r["revision_id"] == head else "") for r in rows) or "没有已保存版本"}
    if key not in ("case.open","draft.copy") and data.get("revision_id") != head:
        raise PlanError("版本已更新，请重新打开或另存为新工况。")
    if key == "draft.from_run":
        if not data.get("run_id"):
            raise PlanError("请先查看一次已完成的运行")
        run = work.get_run(cid,data["run_id"])
        if run["status"] != "completed" or not run.get("config") or not run.get("revision_id"):
            raise PlanError("本次运行缺少可复用的输入快照")
        item.update(run_id=run["run_id"],revision_id=run["revision_id"],input_hash=run.get("input_hash"))
    elif args.get("revision"):
        row = _choose(work.list_revisions(cid),"revision_id",args["revision"],"版本")
        item["revision_id"] = row["revision_id"]
    elif key in ("case.open","draft.copy"):
        if not head and not (pid=="legacy" and key=="case.open"):
            raise PlanError("尚无可打开的版本")
        item["revision_id"] = head
    return item
