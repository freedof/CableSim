"""Select from implemented workbench operations, never from model, skill or memory text."""
import re
from dataclasses import dataclass

@dataclass(frozen=True)
class Tool:
    description: str
    returns: str
    arguments: tuple = ()
    permission: str = "read"
    background: bool = False
    result: bool = False
    channel: str = "plan"


# Evidence tools take user-selected, versioned references. They are not model actions.
TOOLS = {
    "get_current_case": Tool("读当前草稿", "draft"),
    "validate_case": Tool("校验输入", "issues", background=True),
    "update_parameters": Tool('合并为第一步 {"changes":{"time.dt":0.001}}，只改 parameters 中的键，按 units 转为 SI',
                              "changes", ("changes",), permission="write", background=True),
    "save_case": Tool("保存版本，在修改后、求解前", "revision", permission="write", background=True),
    "run_solver": Tool("求解一次，草稿或修改需先保存", "run", permission="run", background=True),
    "run_batch": Tool('一次提交批次并自动生成分析报告。仅输出一个步骤。batch.mode=cases 时 arguments 为 {"axes":[]}，'
                      '来源已锁定，不能另选。scan 时 arguments 为 {"axes":[{"key":"time.dt","values":[0.01,0.005]}]}，'
                      '仅按请求列明的参数和值，key 须来自 batch.axis_units，按给定单位换算。来流 X/Y/Z 分量后缀分别为 .0/.1/.2。'
                      '最多三轴全组合、32组，不加入额外基准。方向、取值不清楚或不支持则返回 question。',
                      "batch_report", ("axes",), permission="run"),
    "get_run_status": Tool("查询当前进度", "progress"),
    "cancel_run": Tool("请求中止当前运行，只能单独使用", "status", permission="cancel"),
    "get_result": Tool("读取当前帧与选中对象", "frame", result=True),
    "get_run_input": Tool("读运行输入快照", "snapshot", result=True),
    "get_tension_history": Tool("全程保存帧缆口张力及峰值，不是逐步值或局部窗口",
                                "history", result=True, background=True),
    "set_view": Tool('切视角 {"angle":"iso或xz或xy"}', "view", ("angle",), permission="view"),
    "set_playback_time": Tool('定位回放 {"time_s":秒}', "frame", ("time_s",), permission="view", result=True),
    "set_cloud": Tool('切云图 {"field":"speed或tension或axial_force_N"}', "cloud", ("field",),
                      permission="view", result=True),
    "select_result": Tool('选择 {"kind":"node或edge或sample","index":从0起的整数}，二次杆仅 sample，直线段仅 node/edge',
                          "selection", ("kind","index"), permission="view", result=True),
    "review_tension": Tool("核对历史运行的时间窗、材料区间与张力峰值", "assessment",
                           ("runs","query"), channel="evidence"),
    "review_shape": Tool("同一保存时刻的缆形与材料位置差", "assessment", ("runs","query"), channel="evidence"),
    "review_displacement": Tool("跟踪起始节点或指定材料点的位移", "assessment", ("runs","query"), channel="evidence"),
    "review_energy": Tool("材料能量、累计外功与窗口残差", "assessment", ("runs","query"), channel="evidence"),
    "review_mesh": Tool("同一保存时刻的网格加密趋势和误差估计", "assessment", ("runs","query"), channel="evidence"),
}
PLANNABLE = {k:v for k,v in TOOLS.items() if v.channel=="plan"}
PERMISSION = {k:v.permission for k,v in PLANNABLE.items() if v.permission not in ("read","view")}
READ_ONLY = frozenset(k for k,v in PLANNABLE.items() if v.permission=="read")
BACKGROUND = frozenset(k for k,v in PLANNABLE.items() if v.background)
ALL_CASE_RUN = (r"(?:所有|全部|各个|每个)(?:已保存的?|存好的?)?(?:工况|算例)\s*"
                r"(?:一起|一并|逐一|分别|都|全部)\s*(?:执行)?(?:跑|运行|计算|求解)")
BATCH = re.compile(r"扫描|扫参|批量|批次计算|批处理|" + ALL_CASE_RUN)
EDIT = r"修改|调整|改为|改成|改到|改一下|仅改|只改|设为|设置|调到|调为|调快到|调慢到|改变|降低|提高|减半|加倍|加密|减小|增大|改.{0,10}为"
RUN = (r"(?:运行|求解|计算)(?=一次|一遍|一下|并|当前|本工况|该工况|此工况|新版本|算例|工况|[，,。；;！!\s]|$)"
       r"|重算|复算|开算|启动计算|提交计算|开始计算|执行计算|跑一|跑完|跑算例|算\s*\d|\brun\b")
RUN_SAVED = (r"(?:^|[，,。；;！!\s])(?:请|帮我|请帮我|只|仅)?(?:运行|求解|计算|执行)\s*"
             r"(?:(?:当前|这个|该)\s*)?已保存的?(?:工况|版本|算例)(?:[，,。；;！!\s]|$)")
EXPLAIN = (r"为什么|原理|解释|理论|公式|推导|是什么意思|如何理解|怎么理解|讲解|区别|请区分|如何计算|怎么算|是否合理"
           r"|默认(?:值)?(?:是|为|多少|开|关|几|[?？])|(?:参数|系数|速度|时间步|刚度|间隔|[a-z_]\.[a-z_]+).{0,6}(?:单位|含义)"
           r"|支持.{0,22}吗|(?:哪些|有没有|有无).{0,18}参考算例"
           r"|(?:往返|收放|贴床|单元|湿缆|二次杆|der|f\d+).{0,32}(?:验证过|是否通过|已经通过|是否测试|做过验证|通过了?吗)"
           r"|(?:ea|ei|dt|ds|cd_[nt]|ca_[nt])\s*(?:的)?(?:单位|取值|含义|是什么)"
           r"|(?:定长|长度|往返|收放缆)[^。！？?]{0,16}(?:吗|么)[？?]?"
           r"|介绍|什么是|有哪些类型|支持(?:哪些|哪几|哪种|什么|多少|几种)|是否支持|支持吗|适用|适合|如何选|怎么选"
           r"|(?:哪种|几种|列举|有哪些|有哪几类).{0,8}(?:单元|积分器|边界|载荷|模型|工况|算法|功能)"
           r"|哪些(?:载荷|边界条件|积分器|单元类型)|(?:单元|积分器|边界条件|载荷|模型|功能|软件|求解器)(?:有哪些|有哪?几[种类]|是什么|能做什么)"
           r"|(?:二次(?:曲线)?杆|单元|模型|求解器|软件|der).{0,8}(?:能否|能不能|可以|能用|支持).{0,24}(?:吗|么|[?？]|$)")
WINDOW = (r"逐步|每一步|每步|窗口|时间段|最后\s*\d|前\s*\d+\s*(?:秒|ms|s)|第.{1,5}次(?:释放|回收)|"
          r"\d\s*(?:ms|s|秒)?\s*[-~～至到–]\s*\d|节点.{0,6}张力|单元.{0,6}张力|末端张力|距缆口")
IDENTITY = (r"你是谁|你是什么|你(?:能|可以|能够)(?:帮我|为我)?(?:做|干)(?:些)?什么|你有什么功能"
            r"|(?:软件|求解器|工作台)(?:的)?(?:当前)?版本"
            r"|(?:软件|工作台|系统|程序|助手)(?:是|主要|用来|的|能|可以|有什么|有哪些)*(?:做些什么|做什么|干什么|用途|功能|能力)"
            r"|(?:介绍|认识).{0,5}(?:这款软件|这个软件|你自己|工作台)[？?。！! ]*$")
HOW_TO = (r"怎么|怎样|如何|在哪(?:里|儿)?(?:设置|调整|修改|配置|导入|导出)|能否|是否可以|可不可以|能不能"
          r"|(?:可以|允许|能).{0,28}(?:吗|么|[?？])|(?:怎么|如何)?设置方法|用法")
# Asking about the consequences of an edit does not authorize that edit.
CONSEQUENCES = (r"(?:有(?:没有|什么|哪些|多大)|是否有|会有).{0,10}(?:影响|变化|区别|风险|后果)"
                r"|会不会|会(?:变|导致|引起|影响|改变|增大|减小).{0,24}(?:吗|么|[？?])")
CURRENT = (r"(?:当前|现在|这次|这份|本次|这个|我的|刚才|上次|上一次|选中|本)(?:的)?(?:工程|工况|算例|结果|运行|计算|草稿|参数|模型|帧|输出|张力)"
           r"|当前值|现在是|设了多少|设的什么|我这个|输入快照")
ORDINAL = re.compile(r"第\s*([一二三四五六七八九十]|\d{1,2})\s*(?:种|类)")
# “变体算第五种吗” asks about classification, not item 5 of a previous answer.
CLASSIFICATION = re.compile(r"(?:算不算|算作|算是|算|属于|是不是|是否(?:就)?是|归为)\s*(?:另[一1]|新[一1]|第\s*[一二三四五六七八九十\d]+)\s*(?:种|类)")
STANDALONE = frozenset(("identity","guide","ordinal","clarify"))
INTERVAL = r"(?:输出间隔|保存间隔|(?:output\.)?history_interval)"
INTERVAL_CHANGE = re.compile(INTERVAL + r"\s*(?:改为|改成|改到|调为|调到|调整为|设置为|设为|设置成|为|到|[=:：])?\s*(\d{1,9})\s*步")


def standalone(text):
    return isinstance(text,str) and 1<=len(text.strip())<=2000 and intent(text.strip()) in STANDALONE


def asks_for_example(text):
    return bool(re.search(r"(?:找|推荐|有没有|有无).{0,70}(?:例子|算例)|哪一例|参考算例有哪些|的例子[？?。!]?$", text))


def intent(text):
    """Only classify questions here. An unmatched request still needs normal tool checks."""
    text = text.lower()
    if re.search(r"单元|变体|模型|质量|本构|抗压|bilinear",text) and CLASSIFICATION.search(text):
        return "guide"
    if ORDINAL.search(text):
        return "ordinal"
    if re.search(r"(?:改|调|设置|修改|调整)(?:一下)?(?:那个|这个|该)参数(?:[，。？！?! ]|$)",text):
        return "clarify"
    if re.search(IDENTITY,text):
        return "identity"
    current = re.search(CURRENT,text)
    if current and re.search(INTERVAL,text) and re.search(r"是什么值|什么数值|设了多少|设为几步",text):
        return "inspect"
    # A question about how often frames are saved is not a request to save the case.
    if re.search(INTERVAL,text) and re.search(r"(?:吗|么)[？?。]?\s*$|是.{0,18}还是",text):
        return "explain" if current else "guide"
    if re.search(CONSEQUENCES, text):
        return "explain" if current else "guide"
    if not current and not re.search(EDIT+"|"+RUN+r"|提交|执行|取消|中止|新建", text):
        if (re.search(r"[a-z_]\.[a-z_].*(?:什么|单位|限制|[?？])", text)
                or re.search(r"(?:验证记录|验证报告|可否证明|是否已验证)", text)
                or re.search(r"是否|意味着|能否说明|是不是说", text)
                or re.search(r"还是.{1,40}[?？]\s*$", text)):
            return "guide"
    if re.search(HOW_TO,text) or re.search(EXPLAIN,text) or re.search(INTERVAL+r".{0,6}(?:有什么用|指什么|是什么意思|是什么|在哪|默认|合适)",text):
        return "explain" if current else "guide"
    if not current and not re.search(EDIT+"|"+RUN+r"|保存|复制|提交|运行|求解|执行|新建|导入|取消|中止", text) and (
            asks_for_example(text) or re.search(r"[?？]\s*$",text)
            and re.search(r"为啥|是不是|有什么差别|是什么|用哪个|隔几步|有没有|吗[?？]\s*$",text)):
        return "guide"
    if (current or re.search(INTERVAL,text)) and re.search(r"多少|是什么|什么值|几步|几个|哪种|多大",text):
        return "inspect"
    if re.search(INTERVAL,text) and re.search(EDIT,text):
        if not INTERVAL_CHANGE.search(text) or len(re.findall(r"\d+\s*步",text))!=1:
            return "clarify"
    return None


def _forbidden(text, verbs):
    return re.search(r"(?:不要|不许|禁止|不得|(?<!分)别|无需|不需要|不用|暂不|不再|不)\s*(?:再|自动|直接|进行|执行|启动|重新|实际)*\s*(?:" + verbs + ")", text)


def read_only(text):
    return bool(re.search(r"只读|(?:只|仅)(?:做|进行|需要)?(?:检查|校验|核对|查看|分析|预览|解释)|不要执行"
                          r"|(?:不要|禁止|不许|不用|别)(?:修改|保存|写入)(?:或|和|、)(?:运行|计算|求解)"
                          r"|(?:如何|怎么|能否|是否)(?:取消|停止|中止|终止|运行|求解|保存|修改)",text))


def select(ctx, permissions, *, answer=False, copy=False):
    text = ctx["request"].lower()
    check = ctx["scope"]=="check" or read_only(text)
    kind = intent(text)
    # Batch requests not routed to a pinned proposal must never become single-case edits.
    if answer or kind in STANDALONE or kind=="explain" or BATCH.search(text):
        return "问答", []
    if kind=="inspect":
        if re.search(INTERVAL,text):
            return "问答", []
        check = True
    if ctx["running"]:
        cancel = (not check and "cancel" in permissions and re.search("取消|停止|中止|终止", text)
                  and not _forbidden(text,"取消|停止|中止|终止"))
        return "运行监控", ["get_run_status"] + (["cancel_run"] if cancel else [])

    can_write = not check and "write" in permissions
    edit = bool(can_write and ctx["parameters"] and not _forbidden(text,EDIT) and
                (ctx["scope"] in ("flow","flow_x") or re.search(EDIT,text) or
                 re.search(r"(?:总时长|时间步|网格尺寸|流速)\s*[=:：]?\s*\d",text)))
    save_allowed = can_write and not _forbidden(text,"保存|另存|写入|存盘")
    needs_save = ctx["dirty"] or copy or edit
    saved = bool(re.search(RUN_SAVED,text))
    run = bool(not check and "run" in permissions and (not needs_save or save_allowed)
               and not (saved and needs_save)
               and not (re.search(EDIT,text) and not edit)
               and (saved or re.search(RUN,text)) and not _forbidden(text,RUN+"|计算|跑|算|执行")
               and not re.search(r"(?:[上下本这那第]\d*次|已经?|检查|查看|查询|取消|停止|中止|终止)\s*(?:运行|求解|计算)",text))
    save = save_allowed and (copy or (run and needs_save) or
                             re.search(r"(?<!已)保存(?!帧|的|记录|间隔)|另存",text))
    tools = set()
    if edit:
        tools.add("update_parameters")
    if save:
        tools.add("save_case")
    if run:
        tools.add("run_solver")
    if re.search("进度|状态|排队",text):
        tools.add("get_run_status")
    if not check and re.search("视图|视角|俯视|正视|侧视|等轴",text):
        tools.add("set_view")
    result = ctx["mode"]=="result" and not (edit or save)
    if result or run:
        output = ctx.get("output",{}) if result else {}
        if re.search("输入|快照|参数|配置",text):
            tools.add("get_run_input")
        if re.search("帧|选中|节点|单元|读数|结果|张力|末端|缆形",text):
            tools.add("get_result")
        if (re.search("张力|峰|时程",text) and not re.search(WINDOW,text)
                and (run or output.get("history"))):
            tools.add("get_tension_history")
        if result and not check:
            if output.get("frames",0)>1 and re.search("定位|回放|跳到",text):
                tools.add("set_playback_time")
            if output.get("clouds") and "云图" in text:
                tools.add("set_cloud")
            if output.get("points") and re.search("选中|选择|检查|查看",text):
                tools.add("select_result")
    if edit or save or run or re.search("检查|核对|校验|验证|工况|草稿|参数|输入",text) or not tools:
        tools.update(("get_current_case","validate_case"))
    phase = "求解" if run else "建模" if edit or save else "结果分析" if result else "只读检查" if check else "工作台"
    return phase, [tool for tool in PLANNABLE if tool in tools]


def bind(ctx, permissions, **options):
    phase, tools = select(ctx,permissions,**options)
    kind = intent(ctx["request"])
    if kind:
        ctx["intent"] = kind
    interval = INTERVAL_CHANGE.search(ctx["request"].lower())
    if interval and "update_parameters" in tools:
        ctx["requested_changes"] = {"output.history_interval":int(interval[1])}
    if phase=="问答":
        ctx["scope"] = "check"
        if kind in STANDALONE:
            for key in ("parameters","units","history","mode","route","dirty","running","focus","output"):
                ctx.pop(key,None)
        elif kind=="inspect" and re.search(INTERVAL,ctx["request"],re.I):
            for key in ("parameters","units"):
                ctx[key] = {k:v for k,v in ctx[key].items() if k=="output.history_interval"}
            for key in ("history","focus","output"):
                ctx.pop(key,None)
    ctx.update(phase=phase, available_tools=tools, allowed_actions=[t for t in tools if t in PERMISSION])


def instructions(ctx):
    tools = ctx["available_tools"]
    prompt = "\n本轮只允许下列工具，未说明参数的 arguments 为 {}。不支持时提出澄清问题。\n"
    prompt += "\n".join(t+"："+PLANNABLE[t].description for t in tools)
    if "update_parameters" in tools:
        prompt += ("\nparameters 已是当前草稿。修改参数时 update_parameters 必须排第一，不得先读取或校验。"
                   "只要求修改时仅返回这一项，把所有修改合在一个 arguments.changes 中。"
                   "键必须是 parameters 中的完整路径，不拆成嵌套对象，不加分量后缀。数值不能写成字符串或带单位。"
                   "静水设 environment.water.current.kind 为 still；非零来流用 constant 和三分量数字数组。"
                   "已有 constant 时只写 environment.water.current.velocity，不重复设置 kind。"
                   "scope 为 flow 或 flow_x 时只允许这一条 velocity 键，顺序为 X、Y、Z。"
                   "仅指定大小时保留原来流方向，原来静水且无指定方向时先澄清。不要把时间步和输出间隔混淆。")
        if ctx.get("quantity_targets"):
            prompt += (" quantity_targets 是本轮已核对的目标值（已换算为 SI，减半等也已计算），"
                       "不得再次换算或漏掉其中任何一项。网格间距与流速可同时修改，不要分步。")
    return prompt
