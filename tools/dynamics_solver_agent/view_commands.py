"""F20-10g: propose page-local view changes. Never grant the model a run selector."""
import http.client
import math
import re
import unicodedata

from dynamics_solver_backend import AccessDenied, storage
from . import registry, view_comparison
from .planner import PlanError
from .skill_runner import PreviewTickets
from .skill_selection import COMPUTE, DENY, GUIDE, NEGATIVE

PROMPT = (
    '你只翻译 freedof CableSim 当前页面的显示指令。只返回一个扁平 JSON 对象，'
    '只填用户明确要求的字段。布尔值用 true/false，显示为 true，隐藏为 false。'
    '一条请求可含多个字段，不得返回解释、命令、运行编号、额外字段。'
    '“显示线框”指船体线框；“跟随”是镜头跟随。时间单位为秒。'
    '“以两倍速播放”返回 {"rate":2,"playing":true}，只设置速度不启动播放。'
    '“打开结果”不是开始播放。历史运行已由服务器选定，打开历史结果时加 "open":true。'
    '不明确、矛盾、需要执行其他操作或不支持时返回 {}。'
)
INSPECT_PROMPT = (
    '云图是 cloud；选中某个节点不是显示所有节点。编号从0起，不加减1。'
    '按编号选中用 pick，如 {"pick":"node:3"}。'
    '色标只影响配色，极值定位只影响选择，两者独立。未要求切换物理量时不要填 cloud。'
    '指定量的极值应同时返回 cloud 和 extreme，不要猜编号。'
    '例如“定位张力最大的单元”返回 {"cloud":"tension","extreme":"max"}；'
    '“色标固定为-2到8”返回 {"scale":[-2,8]}。不用推算任何结果。'
)
CLOUDS = {
    "tension":"张力", "axial_force_N":"有符号轴力", "speed":"速度模长", "moment_Nm":"弯矩",
    "strain":"轴向应变", "length":"当前长度", "rest_length":"原长", "curvature":"曲率",
    "bending_force":"弯曲力", "contact_force":"接触合力", "contact_normal_force":"法向接触力",
    "contact_friction_force":"摩擦力", "contact_penetration":"穿透量",
    "contact_tangent_speed":"切向速度", "contact_tangent_drive_force":"切向驱动力",
    "contact_friction_utilization":"摩擦利用率", "off":"关闭云图恢复原色",
}
INSPECTION = dict(
    cloud="云图物理量，选键名："+"、".join(k+"="+v for k,v in CLOUDS.items()),
    scale="色标范围：全程 run、本帧 frame、自定义用两个数的数组 [下限,上限]，不换算单位",
    pick="按当前帧编号选择：节点 node:编号，单元 edge:编号，二次杆采样点 sample:编号，取消选择 clear",
    extreme="定位极值：默认本帧 min 或 max，明确全程才用 run_min 或 run_max；不指定色标",
)
ENUMS = {"angle": ("iso", "xz", "xy"), "zoom": ("in", "out", "fit"),
         "vessel": ("survey", "submarine"), "frame": ("first", "last"), "side": ("before", "after"),
         "cloud": tuple(CLOUDS), "extreme": ("min","max","run_min","run_max")}
FLAGS = {"grid", "nodes", "labels", "flow", "loads", "ship", "surface", "floor", "wireframe",
         "follow", "dark", "playing", "open"}
RATES = (0.5, 1, 2, 5, 10)
FIELDS = dict(angle="等轴 iso、正视 xz、俯视 xy", zoom="放大一档 in、缩小一档 out、适配视窗 fit",
              dark="深色背景，浅色为 false", grid="视窗网格", nodes="节点", labels="端点和边界标注",
              flow="来流方向", loads="外载荷与锚点", surface="水面", floor="海床", ship="船体和安装偏移",
              vessel="调查船 survey、潜艇 submarine", wireframe="船体线框", follow="镜头跟随导缆口",
              playing="播放或继续 true、暂停 false", rate="播放倍速，可选 0.5、1、2、5、10",
              time_s="定位到第几秒，数值", frame="首帧 first、末帧 last",
              side="同一时刻的事件前 before、后 after，须有 time_s")
SCENE = dict(FIELDS)
FRAME_TOOLS = frozenset(("get_result","select_result"))
STRUCTURED_VIEWS = FRAME_TOOLS | {"view.scene","view.inspection","view.curves","view.events","view.comparison"}
PLAYBACK = {"time_s","rate","playing","frame","side"}
PROFILE = {k:v for k,v in CLOUDS.items() if k!="off"}
TRACES = dict(PROFILE, fairlead="缆口张力", s="参考坐标", material="材料坐标", s_mid="中点参考坐标",
              contact_sticking="粘着标志", contact_slipping="滑移标志")
for axis in "xyz":
    for prefix, suffix, label in (("", "", "坐标"), ("v","","速度"), ("","_mid","单元中点坐标"),
                                  ("bending_f","","弯曲力"), ("contact_f","","接触合力"),
                                  ("contact_friction_f","","摩擦力")):
        TRACES[prefix+axis+suffix] = label+axis.upper()


def _keys(names):
    return "、".join(k+"="+v for k,v in names.items())


CURVES = dict(trace="时程量键名："+_keys(TRACES),
              profile="沿缆分布键名："+_keys(PROFILE),
              station_m="在沿缆图定位距导缆口的参考距离，米。未指定不填")
EVENTS = dict(event="按种类和1起始序号定位，如 release:3、retrieval:2。放缆启动 payout_start、收缆启动 retrieval_start、停缆 stop。未给次数不加冒号。当前事件 current",
              event_frame="仅明确要求时填：事件前一保存帧 before，事件定位帧 after",
              window_s="张力窗口单侧宽度（秒）：0.025、0.1、0.5、1、5",
              overlay="叠加前帧缆形 true，关闭叠加 false")
PLOT_PROMPT = (
    '仅操作当前页面已保存结果。时程是随时间变化，沿缆分布是同一时刻沿长度变化。'
    '时程和沿缆分布只填其中一个。缆口张力时程用 {"trace":"fairlead"}；'
    '“看单元2的张力时程”用 {"trace":"tension","pick":"edge:2"}，编号从0起，不能猜测。'
    '“看3秒时沿缆速度分布”用 {"profile":"speed","time_s":3}。'
    '事件从第1次起，释放节点或拆边用release，回收节点或合边用retrieval，与开始收放不同。'
    '“定位第二次回收前一帧”用 {"event":"retrieval:2","event_frame":"before"}。'
    '“当前事件前后各100毫秒”用 {"event":"current","window_s":0.1}。前后窗口不是前帧请求。'
)
PLOT_REQUEST = re.compile(r"时程|曲线|随时间|沿缆|沿线分布|空间分布|沿.{0,5}缆.{0,10}分布")
EVENT_REQUEST = re.compile(r"释放|回收|拆边|合边|收放事件|事件窗口|当前事件|停缆|(?:启动|开始)(?:收缆|放缆)|(?:收缆|放缆)(?:启动|开始)|叠加前帧")
EVENT_KIND = {"release":r"释放|拆边", "retrieval":r"回收|合边", "stop":r"停缆",
              "payout_start":r"(?:放缆(?:启动|开始)|(?:启动|开始)放缆)",
              "retrieval_start":r"(?:收缆(?:启动|开始)|(?:启动|开始)收缆)"}
EVENT_ORDINAL = re.compile(r"(?:第\s*)?(\d+|[一二两三四五六七八九十]+)\s*次|#\s*(\d+)")
STATION = re.compile(r"([+-]?(?:\d+(?:\.\d+)?|\.\d+))\s*(毫米|厘米|米(?!秒)|mm\b|cm\b|m\b)",re.I|re.ASCII)
COMPARISON = view_comparison.fields(PROFILE)
FIELDS.update(INSPECTION, **CURVES, **EVENTS, **COMPARISON)
RUN = re.compile(r"(?<![\w.-])([a-f0-9]{32})(?![\w.-])", re.I | re.ASCII)
HISTORY = re.compile(r"(?:打开|加载|调出|切换到|回放|查看).{0,24}(?:上次|上一次|最近|最新|历史|运行编号|运行号|倒数)|"
                     r"(?:上次|上一次|最近|最新|历史|倒数).{0,12}(?:结果|运行|回放|计算)")
LATEST = re.compile(r"最新|上一次|上次|最近")
FORBIDDEN = re.compile(r"中止|确认执行|修改参数|保存(?!帧)|导出|运行求解器|启动计算|提交|重新求解|新增|新建|开始计算|执行计算")
SECONDS = re.compile(r"([+-]?(?:\d+(?:\.\d+)?|\.\d+))\s*(毫秒|秒|ms\b|s\b)", re.I | re.ASCII)
MULTIPLIER = re.compile(r"([+-]?(?:\d+(?:\.\d+)?|\.\d+)|[零〇半一两二三四五六七八九十百千万点]+)\s*(?:倍|×|x\b)", re.I | re.ASCII)
CHINESE_RATES = {"半": 0.5, "零点五": 0.5, "一": 1, "两": 2, "二": 2, "五": 5, "十": 10}
INVALID = "请明确指定视图、曲线、收放事件、检查对象或回放操作，未改变页面。"
INDEX = re.compile(r"(?:节点|单元|采样点)\s*(?:编号|号|#|第)?\s*\d|(?:第\s*\d+\s*个?|\d+\s*号)\s*(?:节点|单元|采样点)")
INSPECT_REQUEST = re.compile(r"云图|色标|原色|着色|选中|选取|选择|点选|高亮|拾取|极值|最大|最小|最高|最低|定位.{0,10}(?:节点|单元|采样点)")
PICK_TYPES = {"节点":"node", "单元":"edge", "采样点":"sample"}
NUMBER = r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?"
UNIT = r"(?:m−1|[a-zA-Z·/]+|千牛顿?|牛顿?|毫米|厘米|米每秒|米|%)?"
RANGE = re.compile(rf"({NUMBER})\s*({UNIT})\s*(?:到|至|~|—|-|,)\s*({NUMBER})\s*({UNIT})")
UNITS = {"牛":"N", "牛顿":"N", "米":"m", "米每秒":"m/s"}
GLOBAL = re.compile(r"全程|全局|整个(?:过程|运行|时段|回放)|所有帧|全部帧|全时段")
LOCAL = re.compile(r"本帧|当前帧|这一帧")


def argument_help(tool):
    if tool=="view.comparison":
        return "以下示例均为 arguments 内容，仍须返回 tool 和 arguments。"+view_comparison.PROMPT+_keys(COMPARISON)
    if tool=="view.events":
        return _keys(EVENTS)+"。前后窗口不同于前一帧。不能填运行编号。"
    if tool=="view.curves":
        return _keys(CURVES)+"。trace 和 profile 二选一。可选 pick："+INSPECTION["pick"]+"。可选 time_s（秒）、frame（first/last）、side（before/after）。缆口张力用 trace=fairlead，不把位移当坐标。"
    if tool=="get_result":
        return "仅查询屏幕当前帧的时刻、缆口张力、末端位置及当前选中对象的读数，用 {}。不查历史峰值，不切换帧或对象。"
    if tool=="select_result":
        return ('仅按给定编号选中或高亮当前帧对象，参数 {"kind":"node","index":3}。节点 node、单元 edge、'
                '二次杆采样点 sample；编号从 0 开始，照抄用户指定的编号，不猜测。叠加云图、极值等请用 view.inspection。')
    if tool=="view.scene":
        return ("只操作当前页面的相机、图层、回放。参数可组合，开关用布尔值；口语时间和毫秒均换成秒，"
                "不同时给 frame 和 time_s。"+_keys(SCENE)+"。仅明确打开历史结果才指定 source："
                "最近成功 latest，用户给出的完整运行编号 specified，不输出编号。")
    return (INSPECT_PROMPT+_keys(INSPECTION)+"。可同时使用场景参数。拉力指轴向张力。"
            "极值若指定了对象类型，填 extreme_kind 为 node、edge 或 sample。"
            "自定义色标如指定单位，原单位填 scale_unit。")


def _scope(work, project, case_id):
    if project is not None:
        work.project_access(storage.checked_id(project))
    if case_id is not None and (not project or work.get_case(storage.checked_id(case_id))["project_id"] != project):
        raise AccessDenied("工况不属于当前工程")


def _pinned(work, case_id, run_id=None, *, latest=False):
    if not case_id:
        raise PlanError("请先打开已保存的工况")
    # list_runs returns newest first. Never use an unfinished run as a playback source.
    rows = (r for r in work.list_runs(case_id) if r["status"] == "completed")
    row = next((r for r in rows if latest or r["run_id"] == run_id), None)
    if not row or row["case_id"] != case_id:
        raise PlanError("当前工况没有匹配的已完成运行")
    return {key: row.get(key) for key in ("case_id", "run_id", "revision_id", "input_hash", "manifest_id")}


def _verify(work, model, ctx):
    if model.version != ctx["version"]:
        raise storage.Conflict("模型配置已改变，请重新提出视图请求")
    _scope(work, ctx["project"], ctx["case_id"])
    ref = ctx["run"]
    if ref and _pinned(work, ctx["case_id"], ref["run_id"], latest=ctx["latest"]) != ref:
        raise storage.Conflict("结果已变化，请重新确认所选运行")
    for item in ctx.get("roster", []) + ctx.get("additions", []):
        _scope(work, ctx["project"], item["case_id"])
        if _pinned(work, item["case_id"], item["ref"]["run_id"], latest=item.get("latest",False)) != item["ref"]:
            raise storage.Conflict("对照结果已变化，请重新确认")


def _validate_inspection(values, text):
    scale, pick, extreme = (values.get(k) for k in ("scale","pick","extreme"))
    if not INSPECTION.keys() & values.keys():
        raise PlanError("没有识别出结果检查操作，未改变页面")
    if ("色标" in text and scale is None or "云图" in text and "cloud" not in values
            and not (scale or pick or extreme)):
        raise PlanError(INVALID)
    if values.get("cloud") == "off" and (scale or extreme):
        raise PlanError("原色模式不能设置色标或定位云图极值")
    # Do not silently fall back to the currently displayed field or substitute another quantity.
    if "cloud" in values or extreme or "云图" in text:
        requested = {k for k,label in CLOUDS.items() if label in text}
        if "轴力" in text:
            requested.add("axial_force_N")
        if "速度" in text and "切向速度" not in text and "播放速度" not in text:
            requested.add("speed")
        if requested and values.get("cloud")!="off" and requested!={values.get("cloud")}:
            raise PlanError("请明确选择一个物理量，不能用其他云图代替")
    if pick and extreme or (pick or extreme) and values.get("playing"):
        raise PlanError("定位检查对象时会暂停播放，请分开操作")
    if pick:
        if pick == "clear":
            if not re.search(r"清除|取消|清空|去掉|解除", text):
                raise PlanError(INVALID)
        else:
            kind, number = pick.split(":")
            types = {v for k,v in PICK_TYPES.items() if k in text}
            indices = re.findall(r"(?<![.\d+-])\d+(?![.\d])", RANGE.sub("", SECONDS.sub("", text)))
            if types != {kind} or indices != [number]:
                raise PlanError("请指定唯一的节点、单元或采样点编号，从 0 开始")
    elif INDEX.search(text):
        raise PlanError("未能核对指定编号，未改变页面")
    # Scale and peak may have different scopes in the same request.
    clauses = re.split(r"[,;。]|并且?|然后", text)
    peak_text = "".join(c for c in clauses if re.search(r"最大|最高|最小|最低|极值", c))
    if isinstance(scale, str):
        label = "".join(c for c in clauses if "色标" in c)
        if not label or GLOBAL.search(label) and scale!="run" or LOCAL.search(label) and scale!="frame":
            raise PlanError("色标范围与指令不符，请指定本帧或全程")
    if extreme:
        if extreme.startswith("run_") and ("frame" in values or "time_s" in values):
            raise PlanError("全程极值不能同时限定回放时刻")
        if (extreme.startswith("run_") != bool(GLOBAL.search(peak_text)) or
                extreme.startswith("run_") and LOCAL.search(peak_text)):
            raise PlanError("极值范围与指令不符，请指定本帧或全程")
        if (bool(re.search(r"最大|最高", peak_text)) != extreme.endswith("max") or
                bool(re.search(r"最小|最低", peak_text)) != extreme.endswith("min")):
            raise PlanError("请只选择最大值或最小值之一")
    elif peak_text and "色标" not in peak_text:
        raise PlanError("未能核对极值定位要求")
    bounds = RANGE.findall(text) if "色标" in text else []
    if isinstance(scale, list) or bounds:
        if len(bounds)!=1 or scale != [float(bounds[0][0]),float(bounds[0][2])] or scale[0]>=scale[1]:
            raise PlanError("色标上下限须与指令一致，且下限小于上限")
        units = {UNITS.get(u,u) for u in (bounds[0][1],bounds[0][3]) if u}
        if len(units)>1:
            raise PlanError("色标上下限必须使用相同单位")
        return next(iter(units), None)


def _ordinal(token):
    if token.isdigit():
        return int(token)
    digits = dict(zip("一二三四五六七八九两", (1,2,3,4,5,6,7,8,9,2)))
    if token in digits:
        return digits[token]
    if re.fullmatch("[一二三四五六七八九]?十[一二三四五六七八九]?",token):
        a,b=token.split("十")
        return digits.get(a,1)*10 + digits.get(b,0)
    raise PlanError("请用数字指定事件次数")


def _check_event_index(values,text):
    number=values["event"].partition(":")[2]
    ordinals = [_ordinal(a or b) for a,b in EVENT_ORDINAL.findall(text)]
    if ordinals != ([int(number)] if number else []) or re.search(r"最后|倒数|上一次|下一次|-\s*\d+\s*次",text):
        raise PlanError("请按实际顺序指定第几次事件，从 1 开始")


def _validate_event(values,text):
    kind=values.get("event","").partition(":")[0]
    kinds = {k for k,pattern in EVENT_KIND.items() if re.search(pattern,text)}
    if not kind or kinds != (set() if kind=="current" else {kind}):
        raise PlanError("请一次指定一种收放事件，不用启动时刻代替拆合节点")
    _check_event_index(values,text)
    side = values.get("event_frame")
    if (re.search(r"前(?:一|1)?(?:个)?(?:保存|输出)?帧|(?:释放|回收|合边|拆边)(?:节点)?前(?!后)",text) and
            "叠加" not in text and side!="before"):
        raise PlanError("请核对事件前帧")
    if re.search(r"定位帧|(?:释放|回收|合边|拆边)(?:节点)?后|事件后",text) and side!="after":
        raise PlanError("请核对事件定位帧")
    side_text=re.sub(r"当前|前后|前帧叠加|叠加前帧","",text)
    if side=="before" and "前" not in side_text or side=="after" and not re.search(r"后|定位帧",side_text):
        raise PlanError("未指定事件前后帧")
    if "叠加" in text or "overlay" in values:
        enabled = not re.search("关闭|关掉|隐藏|去掉",text)
        if "叠加" not in text or values.get("overlay") is not enabled:
            raise PlanError("请确认是否叠加前帧缆形")
    if "window_s" in values and not re.search(r"窗口|前后|±|两侧",text):
        raise PlanError("不能把回放时刻当作事件窗口")
    if "窗口" in text and "window_s" not in values:
        raise PlanError("请指定事件窗口的单侧宽度")


def _validate_curve(values,text):
    profile = bool(re.search(r"沿缆|沿线|分布",text))
    if profile != ("profile" in values) or profile == ("trace" in values):
        raise PlanError("请指定一条时程曲线或沿缆分布曲线")
    key = values["profile" if profile else "trace"]
    port = re.search(r"缆口|拖点|导缆器|缆头|首端",text)
    if key=="fairlead" and ("pick" in values or not port and re.search(r"选中|节点|单元|采样点",text)):
        raise PlanError("不能用缆口张力代替选中对象时程")
    if not profile and port and "张力" in text and key!="fairlead":
        raise PlanError("不能用选中对象代替缆口张力")
    for label,expected in (("应变","strain"),("弯矩","moment_Nm"),("曲率","curvature"),
                           ("原长","rest_length"),("穿透量","contact_penetration"),("切向速度","contact_tangent_speed")):
        if label in text and key!=expected:
            raise PlanError("实际曲线与指定的物理量不符")
    if "位移" in text:
        raise PlanError("当前时程面板提供坐标，不能将坐标直接当作位移")
    if "张力" in text and key not in ("fairlead","tension") or "轴力" in text and key!="axial_force_N":
        raise PlanError("请求的张力或轴力与曲线不符")
    if "速度" in text and not (key in ("speed","contact_tangent_speed","vx","vy","vz")):
        raise PlanError("请求的速度与曲线不符")
    for axis in "xyz":
        if re.search(axis+r"\s*(?:向|方向|轴|坐标|分量)|(?:速度|坐标)\s*"+axis,text,re.I) and not key.split("_")[0].endswith(axis):
            raise PlanError("请求的分量与曲线不符")
    _check_distance(values,text)
    if INDEX.search(text) or "pick" in values:
        if values.get("pick","clear")=="clear":
            raise PlanError("请核对曲线对应的节点、单元或采样点编号")
        _validate_inspection(dict(pick=values["pick"]),text)


def _check_distance(values,text):
    distances = STATION.findall(text)
    if distances or "station_m" in values:
        if "profile" not in values or len(distances)!=1 or "pick" in values:
            raise PlanError("请只在沿缆分布中指定一个参考距离")
        value,unit=distances[0]
        factor={"mm":1000,"毫米":1000,"cm":100,"厘米":100}.get(unit.lower(),1)
        if values.get("station_m")!=float(value)/factor:
            raise PlanError("距缆口参考距离与指令不符")


def _validate_types(values):
    for key, value in values.items():
        if key in FLAGS or key=="overlay":
            ok = type(value) is bool
        elif key in ("trace","profile"):
            ok = isinstance(value,str) and value in (TRACES if key=="trace" else PROFILE)
        elif key=="event":
            ok = isinstance(value,str) and re.fullmatch(r"current|(?:release|retrieval|payout_start|retrieval_start|stop)(?::[1-9]\d{0,8})?",value)
        elif key=="event_frame":
            ok = value in ("before","after")
        elif key=="window_s":
            ok = type(value) in (int,float) and value in (.025,.1,.5,1,5)
        elif key == "scale":
            ok = value in ("run","frame") or (isinstance(value, list) and len(value)==2 and
                 all(type(x) in (int,float) and abs(x)<=1e12 and math.isfinite(x) for x in value))
        elif key == "pick":
            ok = isinstance(value,str) and re.fullmatch(r"clear|(?:node|edge|sample):(?:0|[1-9]\d{0,8})", value)
        elif key in ENUMS:
            ok = value in ENUMS[key]
        else:
            ok = type(value) in (int, float) and 0 <= value <= 1e12 and math.isfinite(value)
        if not ok:
            raise PlanError(INVALID)


def _scene_limits(values):
    if "rate" in values and values["rate"] not in RATES:
        raise PlanError("播放速度只支持 0.5、1、2、5、10 倍")
    if ("frame" in values and "time_s" in values) or ("side" in values and "time_s" not in values):
        raise PlanError(INVALID)
    if values.get("zoom") == "fit" and values.get("follow"):
        raise PlanError("适配视窗与跟随不能同时启用，请分开操作")
    if values.get("ship") is False and ("vessel" in values or values.get("wireframe")):
        raise PlanError("请先显示船体再切换船型或线框")


def validate_arguments(tool, args):
    """Validate only the typed view command. No request text, IDs or authority."""
    if tool=="get_result":
        if args!={}:
            raise PlanError("当前帧读取不接受指定运行、时刻或附加参数")
        return {"read_frame":True}
    if tool=="select_result":
        if (not isinstance(args,dict) or set(args)!={"kind","index"} or
                args["kind"] not in ("node","edge","sample") or type(args["index"]) is not int
                or not 0 <= args["index"] < 10**9):
            raise PlanError("请明确当前帧的对象类型和非负整数编号")
        return {"pick":args["kind"]+":"+str(args["index"])}
    if tool not in STRUCTURED_VIEWS or not isinstance(args,dict) or not args:
        raise PlanError(INVALID)
    values=dict(args)
    if tool=="view.comparison":
        return view_comparison.validate_command(values,PROFILE)
    if tool=="view.events":
        if values.keys()-EVENTS.keys() or "event" not in values:
            raise PlanError(INVALID)
        _validate_types(values)
        return values
    if tool=="view.curves":
        if (values.keys()-CURVES.keys()-{"pick","time_s","side","frame"} or
                ("trace" in values)==("profile" in values) or
                "station_m" in values and ("profile" not in values or "pick" in values) or
                "pick" in values and (values["pick"]=="clear" or values.get("trace")=="fairlead")):
            raise PlanError(INVALID)
        _validate_types(values)
        _scene_limits(values)
        return values
    source=values.pop("source",None)
    if "source" in args and source not in ("latest","specified"):
        raise PlanError(INVALID)
    if tool=="view.inspection":
        if not INSPECTION.keys() & values.keys():
            raise PlanError(INVALID)
        if "scale_unit" in values:
            unit=values.pop("scale_unit")
            if (not isinstance(values.get("scale"),list) or not isinstance(unit,str)
                    or not unit or len(unit)>16 or not re.fullmatch(UNIT,unit)):
                raise PlanError("请指定有效的色标单位")
        if "extreme_kind" in values:
            if values.pop("extreme_kind") not in ("node","edge","sample") or "extreme" not in values:
                raise PlanError(INVALID)
    if not values.keys() <= (SCENE.keys() | (INSPECTION.keys() if tool=="view.inspection" else set())):
        raise PlanError(INVALID)
    _validate_types(values)
    _scene_limits(values)
    scale=values.get("scale")
    if isinstance(scale,list) and scale[0]>=scale[1]:
        raise PlanError("色标下限必须小于上限")
    if values.get("cloud")=="off" and ("scale" in values or "extreme" in values):
        raise PlanError("原色模式不能设置色标或定位云图极值")
    if ("pick" in values and "extreme" in values or
            values.get("playing") and {"pick","extreme"} & values.keys()):
        raise PlanError("请分开定位和播放操作")
    if values.get("extreme","").startswith("run_") and {"frame","time_s"} & values.keys():
        raise PlanError("全程极值不能同时限定时刻")
    return values


def _validate(values, ctx):
    fields = ctx["outbound"]["fields"]
    if not isinstance(values, dict) or not values or not set(values) <= fields.keys():
        raise PlanError(INVALID)
    if "compare" in fields:
        return view_comparison.validate(values, ctx, STATION, SECONDS, PROFILE)
    _validate_types(values)
    text = ctx["outbound"]["request"]
    if "event" in fields:
        _validate_event(values,text)
    elif "trace" in fields:
        _validate_curve(values,text)
    if "cloud" in fields:
        ctx["scale_unit"] = _validate_inspection(values, text)
        if values.get("extreme"):
            kinds = {v for k,v in PICK_TYPES.items() if k in text}
            if len(kinds)>1:
                raise PlanError("请明确极值所在的对象类型")
            ctx["extreme_kind"] = next(iter(kinds),None)
    rates = MULTIPLIER.findall(text) if re.search(r"倍速|播放|回放", text) else []
    if rates:
        expected = float(rates[0]) if rates[0].isascii() else CHINESE_RATES.get(rates[0])
        if len(rates) != 1 or expected not in RATES or values.get("rate") != expected:
            raise PlanError("请指定一个支持的播放倍速：0.5、1、2、5 或 10")
    _scene_limits(values)
    if ("open" in values) != ctx["open"] or values.get("open") is False:
        raise PlanError("历史结果选择不一致，未打开运行")
    _check_seconds(values,text,"event" in fields,"trace" in fields)
    return values


def _check_seconds(values,text,event,curve):
    seconds = SECONDS.findall(text)
    if seconds:
        value, unit = seconds[0]
        at = float(value) / (1000 if unit.lower() in ("毫秒", "ms") else 1)
        if len(seconds) != 1 or values.get("window_s" if event else "time_s") != at:
            raise PlanError("请求的回放时间不唯一或与计划不符")
    elif event and "window_s" in values or curve and "time_s" in values:
        raise PlanError("请明确填写回放时刻或事件窗口")


class ViewCommands:
    def __init__(self):
        self.prompts = PreviewTickets()
        self.plans = PreviewTickets()
        self.prompts.lifetime = self.plans.lifetime = 120

    def _structured(self,owner,work,model,data,tool,args):
        values=validate_arguments(tool,args)
        if tool=="view.comparison":
            if not data["run_id"]:
                raise PlanError("请先打开已完成的基准运行。")
            text,roster,additions=view_comparison.bind(work,data["project"],data,
                unicodedata.normalize("NFKC",data["request"]),_pinned,_scope)
            view_comparison.check_quantities(values,text,STATION,SECONDS,structured=True)
            if (values["compare"]=="add")!=bool(additions):
                raise PlanError("请用引号标出工况名或指定唯一运行编号。")
            if "series" in values and (values["series"] not in {r["id"] for r in roster}
                    or view_comparison.SLOT.findall(text.upper()) != [values["series"]]):
                raise PlanError("请核对当前对照编号。")
            return self._plan(owner,dict(project=data["project"],case_id=data["case_id"],
                run=_pinned(work,data["case_id"],storage.checked_id(data["run_id"])),
                latest=False,version=model.version,roster=roster,additions=additions,values=values))
        if tool in ("view.curves","view.events"):
            text=unicodedata.normalize("NFKC",data["request"])
            _check_seconds(values,text,tool=="view.events",tool=="view.curves")
            if tool=="view.events":
                _check_event_index(values,text)
            else:
                _check_distance(values,text)
        source=args.get("source")
        ids=RUN.findall(data["request"])
        if len(ids)!=int(source=="specified"):
            raise PlanError("请提供一个完整的目标运行编号，或明确选择最近成功结果")
        case_id=data["case_id"]
        ref=None
        if source or data["run_id"] is not None:
            rid=ids[0].lower() if ids else data["run_id"]
            ref=_pinned(work,case_id,None if source=="latest" else storage.checked_id(rid),latest=source=="latest")
        if source:
            values["open"]=True
        if not ref and (tool!="view.scene" or PLAYBACK & values.keys()):
            raise PlanError("请先打开已完成的结果，再回放或检查对象")
        ctx=dict(project=data["project"],case_id=case_id,run=ref,version=model.version,
                 latest=source=="latest",values=values,extreme_kind=args.get("extreme_kind"),
                 scale_unit=UNITS.get(args.get("scale_unit"),args.get("scale_unit")))
        return self._plan(owner,ctx)

    def preview(self, owner, work, model, data, *, selected=None, arguments=None):
        comparing = "comparison" in data
        if selected and comparing != (selected=="view.comparison"):
            raise PlanError(INVALID)
        if set(data) - {"comparison"} != {"project", "case_id", "run_id", "request"} or not isinstance(data["request"], str):
            raise PlanError(INVALID)
        project, case_id = data["project"], data["case_id"]
        _scope(work, project, case_id)
        if selected in STRUCTURED_VIEWS:
            return self._structured(owner,work,model,data,selected,arguments)
        text = unicodedata.normalize("NFKC", data["request"]).strip()
        if comparing:
            if not 0 < len(text) <= 400 or not data["run_id"]:
                raise PlanError("请先打开已完成的基准运行，再添加对照")
            text, roster, additions = view_comparison.bind(
                work, project, data, text, _pinned, _scope)
        ids = RUN.findall(text)
        text = RUN.sub("[运行编号]", text)
        if (not 0 < len(text) <= 400 or len(ids) > 1
                or any(pattern.search(re.sub(r"取消(?:当前)?(?:选择|选中|高亮)", "清除选择", text))
                       for pattern in (DENY, GUIDE, NEGATIVE, COMPUTE, FORBIDDEN))):
            raise PlanError(INVALID)
        opening = not comparing and bool(ids or HISTORY.search(text))
        latest = opening and not ids
        if not comparing and (latest and (not LATEST.search(text) or re.search(r"运行编号|运行号|倒数|第\s*\d+\s*(?:个?结果|次计算|次运行)|[a-f0-9]{8}", text, re.I))
                or ids and LATEST.search(text) or not ids and re.search(r"运行编号|运行号|[a-f0-9]{8}", text, re.I)):
            raise PlanError("请指定当前工况的完整运行编号，或明确打开最近一次成功结果")
        ref = None
        if opening or data["run_id"] is not None:
            rid = ids[0].lower() if ids else data["run_id"]
            ref = _pinned(work, case_id, None if latest else storage.checked_id(rid), latest=latest)
        if comparing:
            fields = COMPARISON
        elif EVENT_REQUEST.search(text):
            fields = dict(EVENTS)
        elif PLOT_REQUEST.search(text):
            fields = {key:FIELDS[key] for key in (*CURVES,"pick","time_s","side","frame")}
        else:
            fields = {k:v for k,v in FIELDS.items() if k not in CURVES and k not in EVENTS and k not in COMPARISON}
            if not (INSPECT_REQUEST.search(text) or INDEX.search(text)):
                for key in INSPECTION:
                    del fields[key]
        if not ref and ("cloud" in fields or "event" in fields or "trace" in fields):
            raise PlanError("请先打开已完成的结果，再检查云图、曲线、事件或对象")
        if opening:
            fields["open"] = "打开已选定的历史结果，必须为 true"
        elif not ref:
            for key in ("time_s", "rate", "playing", "frame", "side"):
                del fields[key]
        outbound = dict(request=text, fields=fields)
        ctx = dict(project=project, case_id=case_id, run=ref, version=model.version,
                   latest=latest, open=opening, outbound=outbound)
        if comparing:
            ctx.update(roster=roster, additions=additions)
        digest = registry.fingerprint(ctx)
        return dict(project=project, outbound=outbound, plan_digest=digest,
                    preview_id=self.prompts.issue(owner, digest, ctx))

    def interpret(self, owner, work, model, data):
        if set(data) != {"project", "preview_id", "plan_digest"}:
            raise PlanError(INVALID)
        _, ctx = self.prompts.take(owner, data)
        _verify(work, model, ctx)
        if not model.lock.acquire(blocking=False):
            raise PlanError("模型繁忙，未改变页面")
        try:
            fields=ctx["outbound"]["fields"]
            prompt = view_comparison.PROMPT if "compare" in fields else PROMPT + (PLOT_PROMPT if "event" in fields or "trace" in fields else
                               INSPECT_PROMPT if "cloud" in fields else "")
            values = model._chat(prompt, ctx["outbound"], live=None, timeout=25)
        except (OSError, ValueError, http.client.HTTPException, TypeError, LookupError, RecursionError, AttributeError):
            raise PlanError("模型未返回有效的视图计划，未改变页面") from None
        finally:
            model.lock.release()
        ctx["values"] = _validate(values, ctx)
        return self._plan(owner,ctx)

    def _plan(self,owner,ctx):
        digest = registry.fingerprint(ctx)
        return dict(project=ctx["project"], version=ctx["version"], run=ctx["run"], values=ctx["values"],
                    additions=ctx.get("additions", []),
                    plan_digest=digest, preview_id=self.plans.issue(owner, digest, ctx))

    def check(self, owner, work, model, data):
        if set(data) != {"project", "preview_id", "plan_digest"}:
            raise PlanError(INVALID)
        _, ctx = self.plans.take(owner, data)
        _verify(work, model, ctx)
        return dict(values=ctx["values"], run=ctx["run"], scale_unit=ctx.get("scale_unit"),
                    additions=ctx.get("additions", []),
                    extreme_kind=ctx.get("extreme_kind"))
