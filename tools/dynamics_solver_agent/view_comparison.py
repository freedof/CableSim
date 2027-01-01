"""Read-only run binding and vocabulary for the comparison panel."""
import re
import unicodedata

from dynamics_solver_backend import storage
from .planner import PlanError

PROMPT = (
    '只翻译多算例对比面板操作。返回扁平JSON，必须含compare，只填明确要求的字段。'
    '不得生成编号、路径、计算结论。A固定为当前运行。已绑定的[对照来源]只用add，不要指定series。'
    '例如“隐藏对照B”返回{"compare":"hide","series":"B"}。'
    '“对比缆口张力时程”返回{"compare":"plot","mode":"history","quantity":"fairlead"}。'
    '“看距口2米张力时程”返回{"compare":"plot","mode":"station","quantity":"tension","distance_m":2}。'
    '“比较1秒沿缆张力分布”返回{"compare":"plot","mode":"profile","quantity":"tension","at_s":1}。'
    '“比较缆形偏差”只用{"compare":"plot","mode":"shape"}。'
    '“切换为差值”返回{"compare":"settings","display":"delta"}，不猜当前物理量。'
    '只要点名具体曲线或物理量，切换原值或差值也必须用plot，完整填写mode、quantity、display；'
    '例如“看末端X时程的差值”返回{"compare":"plot","mode":"history","quantity":"tipx","display":"delta"}。'
    '“查看峰值和偏差统计”返回{"compare":"stats"}，“定位B最大偏差”返回{"compare":"locate","series":"B"}。'
    '单位米和秒。不明确、矛盾或不支持返回{}。'
)
HISTORY = dict(fairlead="缆口张力", tipx="末端X", tipy="末端Y", tipz="末端Z",
               minZ="最低点Z", speed="末端速度", length="在水参考长度")
ACTIONS = {
    "open": "打开算例对比", "exit": "退出对比", "add": "加入已绑定的对照来源",
    "hide": "隐藏对照", "show": "重新显示对照", "remove": "移除对照",
    "plot": "切换对比曲线", "settings": "只改区间、对齐方式或原值差值",
    "stats": "查看指标、峰值及偏差统计", "inputs": "查看网格、步长、单元等输入差异",
    "locate": "定位指定对照的最大偏差",
}
TITLES = dict(compare="多算例对比与定量分析", series="管理对照与定位最大偏差", mode="选择对比曲线",
              quantity="选择对比物理量", at_s="指定对比时刻", distance_m="设置对比参考距离",
              alignment="对齐不同输出时间", period_s="限定对比时间区间", display="切换原值与差值")
SOURCE = re.compile(r'“([^”]+)”|"([^"]+)"|「([^」]+)」|(?<![a-z0-9])([a-f0-9]{32}|[a-f0-9]{8})(?![a-z0-9])', re.I)
SLOT = re.compile(r"(?<![a-z0-9])([A-D])(?![a-z0-9])",re.I)
INVALID = "请核对对照字母、曲线量、时间与单位，每次指定一种对比操作。"


def fields(profile):
    def keys(mapping):
        return "、".join(k+"="+v for k,v in mapping.items())
    return dict(compare=keys(ACTIONS), series="仅显隐、移除、定位时填 B/C/D",
                mode="history 整体时程、station 定点时程、profile 沿缆分布、shape 缆形三维距离",
                quantity="history："+keys(HISTORY)+"；station/profile："+keys(dict(profile,z="高程"))+"；shape不填",
                at_s="指定帧时刻（秒）", distance_m="距缆口参考距离（米）",
                alignment="仅同刻 exact、最近帧 nearest", period_s="区间 [开始秒,结束秒]，全程 full",
                display="原值 raw、差值 delta，缆形偏差不用填")


def bind(work, project, data, text, pinned, scope):
    roster, additions = [], []
    entries = data["comparison"]
    if not isinstance(entries,list) or len(entries)>3:
        raise PlanError(INVALID)
    used = {storage.checked_id(data["run_id"])}
    slots = set()
    for item in entries:
        if (not isinstance(item,dict) or set(item)!={"id","case_id","run_id","visible"} or
                item["id"] not in ("B","C","D") or item["id"] in slots or type(item["visible"]) is not bool):
            raise PlanError(INVALID)
        cid, rid = storage.checked_id(item["case_id"]), storage.checked_id(item["run_id"])
        scope(work, project, cid)
        if rid in used:
            raise PlanError("重复的对照来源")
        slots.add(item["id"])
        used.add(rid)
        roster.append(dict(item, ref=pinned(work,cid,rid)))
    matches = list(SOURCE.finditer(text))
    if not matches:
        return text, roster, additions
    if not project or len(matches)+len(entries)>3:
        raise PlanError("当前工程最多同时对比四次运行，含基准 A")
    cases = work.list_cases(project)
    runs = [(c,r["run_id"]) for c in cases for r in work.list_runs(c["case_id"])
            if r["status"]=="completed"] if any(m.group(4) for m in matches) else []
    for match in matches:
        name = next(x for x in match.groups() if x)
        prefix = match.group(4)
        if prefix:
            targets = [(c,rid) for c,rid in runs if rid.startswith(prefix.lower())]
        else:
            targets = [(c,None) for c in cases if unicodedata.normalize("NFKC", c["name"])==name]
        if len(targets)!=1:
            raise PlanError("未唯一匹配当前工程的已完成运行，请用完整运行编号或唯一的引号内工况名")
        case,rid = targets[0]
        cid = case["case_id"]
        scope(work,project,cid)
        ref = pinned(work,cid,rid,latest=not rid)
        if ref["run_id"] in used:
            raise PlanError("该运行已在对比中")
        used.add(ref["run_id"])
        additions.append(dict(case_id=cid, name=case["name"], ref=ref, latest=not rid))
    masked = SOURCE.sub("[对照来源]",text)
    if re.search(r"倒数|上一个|第一次|上一次|最早|第\s*\d+\s*次|上一版",masked):
        raise PlanError("按名称只取最新成功运行，请用运行编号选定历史结果")
    return masked, roster, additions


def validate_command(values,profile):
    """Check comparison parameters without classifying the sentence again."""
    if not isinstance(values,dict) or values.keys()-TITLES.keys():
        raise PlanError(INVALID)
    action=values.get("compare")
    if not isinstance(action,str) or action not in ACTIONS:
        raise PlanError(INVALID)
    keys=values.keys()-{"compare"}
    if action in ("hide","show","remove","locate"):
        if keys!={"series"} or values["series"] not in ("B","C","D"):
            raise PlanError(INVALID)
    elif action in ("plot","stats","settings"):
        mode=values.get("mode")
        if ("series" in keys or action=="plot" and not mode or
                action=="settings" and (not keys or keys-{"period_s","alignment","display"}) or
                "mode" in keys and mode not in ("history","station","profile","shape")):
            raise PlanError(INVALID)
        if mode in ("history","station","profile"):
            quantity=values.get("quantity")
            if not isinstance(quantity,str) or quantity not in (HISTORY if mode=="history" else dict(profile,z="高程")):
                raise PlanError(INVALID)
        elif "quantity" in keys:
            raise PlanError(INVALID)
        if (mode=="station" and "distance_m" not in keys or
                "distance_m" in keys and (mode not in ("station","profile","shape") or not number(values["distance_m"])) or
                "at_s" in keys and ("period_s" in keys or not number(values["at_s"])) or
                "display" in keys and (mode=="shape" or values["display"] not in ("raw","delta")) or
                "alignment" in keys and values["alignment"] not in ("exact","nearest")):
            raise PlanError(INVALID)
        period=values.get("period_s","full")
        if period!="full" and (not isinstance(period,list) or len(period)!=2 or not all(map(number,period)) or period[0]>=period[1]):
            raise PlanError(INVALID)
    elif keys:
        raise PlanError(INVALID)
    return values


def validate(values, ctx, station, seconds, profile):
    action = values.get("compare")
    text = ctx["outbound"]["request"]
    # A named curve plus a display change is a single plot command, regardless of the verb.
    if action=="settings" and "display" in values and re.search("时程|沿缆|分布",text):
        action="plot"
        values=dict(values,compare=action)
        if "时程" in text and re.search("(?:缆口|拖点)张力",text) and not station.search(text):
            values.setdefault("mode","history")
            values.setdefault("quantity","fairlead")
    if not isinstance(action,str) or action not in ACTIONS or (action=="add")!=bool(ctx["additions"]):
        raise PlanError(INVALID)
    if re.search("修改|调整参数|更换单元|重划|重绑|扫描|切换基准|设为基准|更换基准",text):
        raise PlanError("对比不改输入。请先打开要作为基准的已完成结果")
    if action=="open" and not re.search("打开|切到|进入|切换|显示|调出|查看",text):
        raise PlanError(INVALID)
    if action!="add" and re.search("添加|加到|加入|设为对照",text):
        raise PlanError("请用引号标出工况名，或提供运行编号，不能猜测对照来源")
    keys = set(values)-{"compare"}
    if action in ("hide","show","remove","locate"):
        slot = values.get("series")
        if keys!={"series"} or SLOT.findall(text.upper())!=[slot] or not any(
                x["id"]==slot for x in ctx["roster"]):
            raise PlanError("请指定一个现有对照 B、C 或 D，A 是当前基准")
        intent = {"hide":"隐藏|关掉|关闭","show":"显示|恢复|打开","remove":"移除|去掉|移出",
                  "locate":"定位|跳到|找到|找出"}
        if not re.search(intent[action],text):
            raise PlanError(INVALID)
    elif action in ("plot","settings","stats"):
        _validate_plot(values,text,station,seconds,dict(profile,z="高程"))
    elif keys:
        raise PlanError(INVALID)
    if action=="exit" and not re.search("退出|关闭|离开",text):
        raise PlanError(INVALID)
    if action=="inputs" and not re.search("输入|参数|网格|单元类型|步长|时间步",text):
        raise PlanError(INVALID)
    if action=="stats" and not re.search("指标|峰|统计|偏差|误差|差多少|相差|分析|均方根",text):
        raise PlanError(INVALID)
    if action=="add" and not re.search("添加|加入|加到|对比|比较|对照",text):
        raise PlanError(INVALID)
    if action not in ("plot","stats") and re.search("时程|沿缆|缆形偏差|峰值|偏差统计",text):
        raise PlanError(INVALID)
    if action not in ("plot","settings","stats") and (seconds.search(text) or station.search(text)):
        raise PlanError(INVALID)
    return values


def _validate_plot(v,text,station,seconds,local):
    mode, key = v.get("mode"),v.get("quantity")
    if "series" in v or v["compare"]=="plot" and not mode:
        raise PlanError(INVALID)
    if v["compare"]=="settings" and (mode or not set(v)&{"period_s","alignment","display"}):
        raise PlanError(INVALID)
    if "mode" in v and mode not in ("history","station","profile","shape"):
        raise PlanError(INVALID)
    if mode in ("history","station","profile"):
        if not isinstance(key,str) or (key not in HISTORY if mode=="history" else
                key not in local):
            raise PlanError(INVALID)
    elif "quantity" in v:
        raise PlanError(INVALID)
    if (("沿缆" in text or "分布" in text) and mode not in ("profile","shape") or
            "时程" in text and mode not in ("history","station") or
            "定点" in text and mode!="station" or
            "最低点" in text and key!="minZ" or
            "在水参考长度" in text and key!="length" or
            "应变" in text and key!="strain" or
            "缆形" in text and mode!="shape" or mode=="shape" and "缆形" not in text or
            "张力" in text and key!=("fairlead" if mode=="history" else "tension") or
            "轴力" in text and key!="axial_force_N" or "速度" in text and key not in ("speed","contact_tangent_speed") or
            "位移" in text or re.search("末端|最低点",text) and mode!="history"):
        raise PlanError(INVALID)
    if mode=="history" and ("张力" in text and not re.search("缆口|拖点",text) or
            key=="fairlead" and "张力" not in text or key=="minZ" and "最低" not in text or
            key=="length" and "长度" not in text or key=="speed" and not re.search("末端|缆尾",text) or
            "末端" in text and key not in ("tipx","tipy","tipz","speed")):
        raise PlanError("请明确缆口张力或末端位置分量，不能替换对比对象")
    if mode=="history" and key and key.startswith("tip") and key[-1] not in text.lower() and not (
            key=="tipz" and re.search("高程|高度",text)):
        raise PlanError(INVALID)
    for field, label in local.items():
        if field not in ("length","speed","tension","z") and label in text and key!=field:
            raise PlanError(INVALID)
    for field, choices, patterns in (("alignment",("exact","nearest"),("同刻|同一时刻|相同时刻|严格对齐","最近|就近")),
                                      ("display",("delta","raw"),("差值|作差","原值|原始值"))):
        explicit = [kind for kind,p in zip(choices,patterns) if re.search(p,text)]
        if explicit!=([v[field]] if field in v else []) or field=="display" and mode=="shape" and field in v:
            raise PlanError(INVALID)
    check_quantities(v,text,station,seconds)


def check_quantities(v,text,station,seconds,*,structured=False):
    mode=v.get("mode")
    d = station.findall(text)
    if mode=="station" and not d or d and mode not in ("station","profile","shape"):
        raise PlanError("请给定距缆口的参考距离，例如 1.5 米")
    if d or "distance_m" in v:
        if len(d)!=1 or not number(v.get("distance_m")) or v["distance_m"]!=float(d[0][0])/factor(d[0][1]):
            raise PlanError(INVALID)
    period = v.get("period_s")
    interval = re.search(r"(\d*\.?\d+)\s*(毫秒|秒|ms|s)?\s*(?:到|至|~|—|-)\s*(\d*\.?\d+)\s*(毫秒|秒|ms|s)", text,re.I)
    times = seconds.findall(text)
    if interval:
        start,u,end,w = interval.groups()
        if (not isinstance(period,list) or len(period)!=2 or not all(map(number,period)) or
                period!=[float(start)/factor(u or w),float(end)/factor(w)] or period[0]>=period[1] or
                len(times)!=(2 if u else 1) or "at_s" in v or "全程" in text or re.search(r"-\s*$",text[:interval.start()])):
            raise PlanError("请核对对比区间的起止时间")
    elif structured and period=="full" and not times:
        return
    elif period=="full" or not structured and "全程" in text:
        if period!="full" or "全程" not in text or times or "at_s" in v:
            raise PlanError(INVALID)
    elif "period_s" in v or times or "at_s" in v:
        if ("period_s" in v or len(times)!=1 or not number(v.get("at_s")) or
                v["at_s"]!=float(times[0][0])/factor(times[0][1])):
            raise PlanError(INVALID)


def number(value):
    return type(value) in (int,float) and 0 <= value <= 1e12


def factor(unit):
    return {"ms":1000,"毫秒":1000,"mm":1000,"毫米":1000,"cm":100,"厘米":100}.get(unit.lower(),1)
