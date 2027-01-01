"""Single-run, page-bound result proposals. No model-controlled run or file paths."""
import math

from dynamics_solver_agent import view_commands as views

from .modeling import Blocked, check
from .workbench_mcp import tool


def choice(values, description=""):
    return dict(type="string", enum=list(values), description=description)


SCOPE = choice(("fairlead", "cable"), "fairlead 缆口；cable 全缆所有单元或二次杆采样点")
READ_SCOPE = choice((*SCOPE["enum"], "frame_and_run"),
                    "frame_and_run 同时查本帧和全程，不带 phase；fairlead 缆口；cable 全缆")
PHASE = choice(("retrieval", "payout"), "指定阶段必须填写：收缆/回收 retrieval，放缆 payout。省略才是全程。")
POSITION = {k: choice(views.ENUMS[k], views.FIELDS[k]) for k in ("frame", "side")}
POSITION["time_s"] = dict(type="number", minimum=0, description="跳至最近保存帧，秒")
SCENE = dict(POSITION, rate=dict(type="number", enum=list(views.RATES)),
             **{k: choice(views.ENUMS[k], views.FIELDS[k]) for k in ("angle", "zoom", "vessel")},
             **{k: dict(type="boolean", description=views.FIELDS[k])
                for k in views.FIELDS if k in views.FLAGS and k not in ("loads", "dark")})
PICK = dict(type="string", description=views.INSPECTION["pick"])
CLOUD = dict(POSITION, cloud=choice(views.CLOUDS, views.INSPECTION["cloud"]), pick=PICK,
             extreme=choice(views.ENUMS["extreme"], views.INSPECTION["extreme"]),
             extreme_kind=choice(("edge","node","sample")),
             scale=dict(description=views.INSPECTION["scale"], anyOf=[choice(("frame","run")),
                        dict(type="array", items=dict(type="number"), minItems=2, maxItems=2)]),
             scale_unit=dict(type="string", description="指定固定色标的单位"))
CURVE = dict(POSITION, trace=choice(views.TRACES, views.CURVES["trace"]),
             profile=choice(views.PROFILE, views.CURVES["profile"]), pick=PICK,
             station_m=dict(type="number", minimum=0, description=views.CURVES["station_m"]))
REPORT = {"trace":CURVE["trace"], "pick":PICK}
READS = frozenset(("result_peak", "result_endpoint"))
DIRECT = dict(type="boolean",description="只查读数、时刻或位置时填 true，工作台直接显示实测值。需解释原因、综合分析或继续操作时填 false。")
COMMANDS = {"view": ("view.scene", SCENE), "cloud": ("view.inspection", CLOUD),
            "curve": ("view.curves", CURVE), "report": ("view.curves", REPORT)}
TOOLS = [
    tool("propose_result_open", "从建模页打开当前工况已保存版本的计算结果，切换到结果视图。"
         "只读回放，不保存草稿、不提交计算。由工作台匹配唯一的已完成运行，无需填写编号。"),
    tool("result_peak", "只读张力峰值。收放阶段由 phase 按运行时速度表自动划分，无需用户给时间。"
         "询问哪里受力最大但未指定时段时用 frame_and_run，同时给出当前帧与全程的位置、时刻和张力，不跳帧。",
         ["scope"], scope=READ_SCOPE, phase=PHASE, direct=DIRECT),
    tool("result_endpoint", "只读当前运行的缆末端 tip 或拖点 tow。一次查询多个时刻的坐标、相对首帧位移和沿恒定来流的有符号偏移。"
         "无需节点号。比较缆口峰值和结束时刻用 frames=[fairlead_peak,last]，指定秒数用 times_s。", ["endpoint"],
         endpoint=choice(("tip","tow")), direct=DIRECT,
         frames=dict(type="array", minItems=1, maxItems=5,
                     items=choice(("first","current","last","fairlead_peak","cable_peak"))),
         times_s=dict(type="array", minItems=1, maxItems=8, items=dict(type="number",minimum=0))),
    tool("propose_result_peak", "定位指定阶段或全程的保存帧张力峰值。缆口跳到张力时程，全缆切换张力云图并选中对象。"
         "自动查找，不用填时刻。", ["scope"], scope=SCOPE, phase=PHASE),
    tool("propose_result_view", "当前结果三维视图、图层、回放定位和播放控制。只填要求的项，"
         "要求播慢些或加快播放时按当前 rate 调一档并 playing=true。单独给 rate 默认续播，"
         "只设置速度、暂不播放须显式 playing=false。", **SCENE),
    tool("propose_result_cloud", "切换当前结果云图、色标、选择对象或定位极值。", **CLOUD),
    tool("propose_result_curve", "画当前结果曲线。trace 时程或 profile 沿缆分布二选一。"
         "缆口张力时程用 fairlead；选中对象时程省略 pick。", **CURVE),
    tool("propose_result_report", "生成当前工作台语言的 HTML 分析报告，保留三维画面。未指定时沿用当前曲线。"
         "明确指定时程时填写 trace 和对象 pick（已选对象可省略），不必先切换图表。对比面板不传参数。",
         **REPORT),
]
for item in TOOLS:
    if item.name.startswith("propose_"):
        item.annotations.readOnlyHint = item.annotations.idempotentHint = False


def controls():
    return dict(view="wb_propose_result_view", angle=views.ENUMS["angle"], frame=views.ENUMS["frame"],
                rate=views.RATES, playing="true 播放，false 暂停", endpoint="wb_result_endpoint")


def display(info, data):
    check(isinstance(info, dict) and set(info)-{"trace"} == {"tab", "cloud", "rate"}
          and info["tab"] in ("chart", "profile", "trace", "log", "input", "events", "compare")
          and isinstance(info["cloud"], str) and info["cloud"] in views.CLOUDS
          and type(info["rate"]) in (float, int) and info["rate"] in views.RATES, "无效视图")
    if "trace" in info:
        key = info["trace"]
        check(info["tab"] == "trace" and isinstance(key, str) and
              (key in views.TRACES or key.startswith("adjacent") and key[8:].isdecimal() and len(key)<=18),
              "无效时程量")
    fields = sorted(views.PROFILE.keys() & (data["ranges"]["nodes"].keys() | data["ranges"]["edges"].keys()))
    return dict(info, rod=data["rod"], fields=fields)


def _target(bridge):
    page = bridge.page
    check(page and page.get("display") and page["display"]["tab"] != "compare"
          and page["run"]["status"] == "completed", "请先打开单个已完成的运行结果并退出对比。")
    return page, bridge._access(page["project_id"], "read")


def motion_windows(config):
    """Closed command intervals. Holds do not join separate retrievals."""
    topology = (config or {}).get("topology", {})
    feed = topology.get("payout_retrieval") or {}
    if topology.get("kind") != "payout-retrieval" or (feed.get("tension_control") or {}).get("enabled"):
        return {}
    end = config.get("time", {}).get("t_end")
    speed = feed.get("speed")
    if not end or not speed:
        return {}
    fn = feed.get("speed_time_function") or {}
    kind = fn.get("kind", "constant")
    if kind == "constant":
        scale = fn.get("constant_scale", fn.get("scale", 1))
        points = [(0, scale), (end, scale)]
    elif kind == "piecewise-linear":
        points = fn.get("points")
    elif kind == "ramp":
        points = [(fn.get("t0"),fn.get("start_scale")), (fn.get("t1"),fn.get("end_scale"))]
    else:
        return {}
    if not points or len(points)<2 or not all(
            isinstance(p,(list,tuple)) and len(p)==2 and
            all(type(x) in (float,int) and math.isfinite(x) for x in p) for p in points):
        return {}
    if points[0][0]>0:
        points = [(0,points[0][1]), *points]
    if points[-1][0]<end:
        points = [*points,(end,points[-1][1])]
    windows = {}

    def add(start, stop, scale):
        start, stop = max(0,start), min(end,stop)
        if stop<=start or scale==0:
            return
        spans = windows.setdefault("retrieval" if scale*speed<0 else "payout", [])
        if spans and start==spans[-1][1]:
            spans[-1][1] = stop
        else:
            spans.append([start,stop])

    for (t,a),(u,b) in zip(points,points[1:]):
        if u<=t:
            return {}
        if a*b<0:
            zero = t+(u-t)*abs(a)/(abs(a)+abs(b))
            add(t,zero,a)
            add(zero,u,b)
        else:
            add(t,u,a or b)
    return windows


def _phase_peak(query, page, phase, scope):
    windows = page["run"].get("motion_windows_s",{}).get(phase)
    check(windows, "本次运行没有可核实的指定收放时段，不能用全程峰值代替。")
    offset = span = count = 0
    best = None
    # Read compact scalar pages in file order, including duplicate event times.
    while True:
        data = query("playback", mode="timeline", offset=offset, limit=4096)
        check(data["count"]==page["frame"]["total"] and data["rows"], "保存帧时间轴不完整。")
        if scope=="cable":
            bounds = data["ranges"]["edges"].get("tension")
            check(not data["rod"] and bounds and not bounds["missing"],
                  "当前结果不支持按阶段统计全缆张力。")
        cols = data["columns"]
        clock, field = cols.index("time"), cols.index("fairlead" if scope=="fairlead" else "max")
        for j,row in enumerate(data["rows"]):
            t, value = row[clock], row[field]
            while span<len(windows) and t>windows[span][1]:
                check(count, "指定阶段内缺少保存帧，不能以其他阶段代替。")
                span += 1
                count = 0
            if span==len(windows) or t<windows[span][0]:
                continue
            check(value is not None and math.isfinite(value), "指定阶段内的张力记录不完整。")
            count += 1
            if best is None or value>best["tension_N"]:
                best = dict(frame_number=offset+j+1, time_s=t, tension_N=value)
        offset += len(data["rows"])
        if data["next_offset"] is None:
            break
        check(data["next_offset"]==offset, "保存帧分页不连续。")
    finished = span==len(windows) or (span==len(windows)-1 and count>0)
    check(offset==page["frame"]["total"] and best and finished,
          "指定阶段内缺少保存帧，不能以全程峰值代替。")
    return dict(best, phase=phase, windows_s=windows if len(windows)<=8 else None, interval_count=len(windows),
                peak_interval_s=next(w for w in windows if w[0]<=best["time_s"]<=w[1]))


def _run_query(bridge, page):
    run = page["run"]
    path = "cases/{case_id}/runs/{run_id}/".format(**run)

    def query(route, **body):
        row = bridge._api(path + route, body)
        check(all(row.get(k) == run[k] for k in ("case_id", "revision_id", "run_id")), "运行版本不匹配。")
        return row

    return query


def _peak(bridge, page, args, *, read_only=False):
    allowed = READ_SCOPE if read_only else SCOPE
    check(isinstance(args, dict) and set(args)-{"phase"} == {"scope"} and args["scope"] in allowed["enum"],
          "请明确缆口或全缆。")
    check("phase" not in args or args["phase"] in PHASE["enum"] and args["scope"]!="frame_and_run",
          "按阶段查询请指定收缆或放缆，以及缆口或全缆。")
    query = _run_query(bridge, page)

    if "phase" in args:
        peak = _phase_peak(query, page, args["phase"], args["scope"])
        if args["scope"]=="fairlead":
            return dict(scope="fairlead", **peak)
        group = "edges"
    elif args["scope"] == "fairlead":
        row = query("metrics", quantity="fairlead_tension", sampling="saved_frames", operation="max")
        check(row["complete"] and row["at"] and row["valid_count"] == page["frame"]["total"],
              "缆口时程缺失，无法定位峰值。")
        return dict(scope="fairlead", frame_number=row["at"]["index"]+1,
                    time_s=row["at"]["time_s"], tension_N=row["value"])
    else:
        data = query("playback", mode="timeline", offset=0, limit=1)
        group = "nodes" if data["rod"] else "edges"
        bounds = data["ranges"][group].get("tension")
        check(bounds and not bounds["missing"], "全缆张力数据不完整，无法定位峰值。")
        index = data["extrema"][group]["tension"]["high"]

    def maximum_at(i):
        frames = query("playback", mode="window", offset=i, limit=1)["items"]
        check(len(frames)==1 and frames[0]["index"]==i, "保存帧索引不匹配。")
        frame = frames[0]
        values = [item.get("tension") for item in frame[group]]
        check(values and None not in values, "帧内张力数据不完整。")
        # Keep the first object on ties, as the workbench does.
        obj = max(range(len(values)), key=values.__getitem__)
        return dict(frame_number=i+1, time_s=frame["time"], tension_N=values[obj],
                    kind="sample" if group=="nodes" else "edge", index=obj)

    if "phase" in args:
        actual = maximum_at(peak["frame_number"]-1)
        check(all(peak[k]==actual[k] for k in ("time_s","tension_N")), "阶段峰值与保存帧不一致。")
        return dict(actual, scope="cable", **peak)
    peak = maximum_at(index)
    check(peak["tension_N"] == bounds["high"], "保存帧与全程峰值不匹配。")
    if args["scope"] == "frame_and_run":
        current = page["frame"]["frame_number"] - 1
        now = peak if current == index else maximum_at(current)
        check(now["time_s"] == page["frame"]["time_s"], "当前帧时刻已变化。")
        return dict(scope="frame_and_run", current=now, peak=peak)
    return dict(scope="cable", **peak)


def describe_peaks(result):
    if result["peak"].get("phase"):
        p = result["peak"]
        phase = "收缆" if p["phase"]=="retrieval" else "放缆"
        scope = "缆口" if p["scope"]=="fairlead" else f'全缆（单元 #{p["index"]}）'
        windows = p["windows_s"]
        span = ("、".join(f"{lo:g}–{hi:g} s" for lo,hi in windows) if windows else
                f'共 {p["interval_count"]} 段，峰值所在段 {p["peak_interval_s"][0]:g}–{p["peak_interval_s"][1]:g} s')
        return (f'按本次运行的给定速度，{phase}区间为 {span}（含端点）。'
                f'{scope}张力在保存帧中的最大值为 {p["tension_N"]:.9g} N，首次出现在 {p["time_s"]:.12g} s。')

    def label(item):
        kind = "单元" if item["kind"] == "edge" else "采样点"
        return f'{item["time_s"]} s · {kind} #{item["index"]} · {item["tension_N"]} N'

    now, peak = result["current"], result["peak"]
    note = ("当前就在全程峰值帧。" if now == peak else
            "当前帧也达到峰值，列出的是首次出现的时刻。" if now["tension_N"] == peak["tension_N"] else
            "画面未改变。要跳到全程峰值时刻吗？")
    return f"本帧最大张力：{label(now)}\n全程峰值（保存帧）：{label(peak)}\n{note}"


def describe_readout(row):
    if "endpoint" not in row:
        where = "缆口" if row["scope"]=="fairlead" else "全缆"
        location = ""
        if row["scope"]=="cable":
            kind = "单元" if row["kind"]=="edge" else "采样点"
            location = f'，{kind} #{row["index"]}'
        return (f'{where}张力峰值（保存帧）为 {row["tension_N"]:.9g} N，'
                f'首次出现在 {row["time_s"]:.12g} s（第 {row["frame_number"]} 帧{location}）。')
    where = "缆末端" if row["endpoint"]=="tip" else "拖点"
    lines = [f'{where}相对首帧（{row["origin_time_s"]:.12g} s）的位移，按实际保存帧读取：']
    for point in row["samples"]:
        line = f'{point["time_s"]:.12g} s（第 {point["frame_number"]} 帧）：'
        if point["along_current_m"] is not None:
            line += f'沿来流 {point["along_current_m"]:.9g} m，'
        for label, key in (("位移","displacement_m"),("坐标","position_m")):
            line += label+" XYZ ("+", ".join(f"{v:.9g}" for v in point[key])+") m；"
        lines.append(line[:-1]+"。")
    if row["samples"][0]["along_current_m"] is None:
        lines.append("没有可核实的非零恒定来流方向，不给出沿流偏移。")
    return "\n".join(lines)


def _endpoint_frames(bridge, page, query, args):
    frames, times = args.get("frames", []), args.get("times_s", [])
    total = page["frame"]["total"]
    indices = dict(first=0, current=page["frame"]["frame_number"]-1, last=total-1)
    check(isinstance(frames,list) and len(frames)<=5 and isinstance(times,list) and len(times)<=8
          and (frames or times) and all(type(t) in (float,int) and 0<=t<math.inf for t in times),
          "请指定保存帧或最多 8 个非负时刻（秒）。")
    selected = set()
    for key in frames:
        check(isinstance(key,str) and key in (*indices, "fairlead_peak","cable_peak"), "未知的参考帧。")
        if key not in indices:
            peak = _peak(bridge,page,dict(scope=key.removesuffix("_peak")))
            indices[key] = peak["frame_number"]-1
        selected.add(indices[key])
    if times:
        # Keep both sides of a topology event; never silently snap a requested time.
        matched = set()
        offset = 0
        while offset < total:
            data = query("playback", mode="timeline", offset=offset, limit=4096)
            check(data["count"]==total and data["rows"], "时间轴不完整。")
            col = data["columns"].index("time")
            for i,row in enumerate(data["rows"], offset):
                for t in times:
                    if math.isclose(t,row[col],rel_tol=1e-12,abs_tol=1e-12):
                        matched.add(t)
                        selected.add(i)
                        check(len(selected)<=24, "同一时刻保存帧过多，请缩小查询范围。")
            offset += len(data["rows"])
        check(matched==set(times), "所选时刻没有对应保存帧，请核对输出间隔。")
    return sorted(selected)


def read_endpoint(bridge, args):
    try:
        check(not bridge.stopped and bridge.active(), "会话权限已变化。")
        page, _ = _target(bridge)
        check(isinstance(args,dict) and not set(args)-{"endpoint","times_s","frames"}
              and args.get("endpoint") in ("tow","tip"), "请指定拖点或自由端。")
        query = _run_query(bridge,page)
        indices = _endpoint_frames(bridge,page,query,args)
        tip = args["endpoint"]=="tip"
        run = page["run"]
        initial = run["first_frame"]["end_m" if tip else "tow_m"]
        params = run["parameters"]
        flow = params.get("environment.water.current.velocity")
        drift = params.get("environment.water.current.kind")=="constant" and flow and math.hypot(*flow)
        samples = []
        for i in indices:
            items = query("playback",mode="window",offset=i,limit=1)["items"]
            check(len(items)==1 and items[0]["index"]==i and items[0]["nodes"], "保存帧不匹配。")
            frame = items[0]
            # An endpoint follows its physical role, not a fixed node number after remeshing.
            index = len(frame["nodes"])-1 if tip else 0
            xyz = [frame["nodes"][index].get(k) for k in "xyz"]
            check(all(type(x) in (int,float) and math.isfinite(x) for x in xyz+initial), "端点坐标缺失。")
            delta = [x-x0 for x,x0 in zip(xyz,initial)]
            samples.append(dict(frame_number=i+1,time_s=frame["time"],index=index,position_m=xyz,
                                displacement_m=delta,along_current_m=sum(d*v for d,v in zip(delta,flow))/drift if drift else None))
        return dict(endpoint=args["endpoint"], sampling="saved_frames", origin_m=initial,
                    origin_time_s=run["first_frame"]["time_s"], samples=samples)
    except Blocked as exc:
        return dict(state="blocked", reason=str(exc))


def read_peak(bridge, args):
    try:
        check(not bridge.stopped and bridge.active(), "会话权限已变化。")
        page, _ = _target(bridge)
        return dict(sampling="saved_frames", **_peak(bridge, page, args, read_only=True))
    except Blocked as exc:
        return dict(state="blocked", reason=str(exc))


def can_open(page):
    return bool(page and page.get("case_id") and page.get("revision_id")
                and not page.get("display") and page.get("editor") and not page["editor"].get("blank"))


def _open_saved(bridge, args):
    page = bridge.page
    check(can_open(page) and args == {}, "请从已保存工况的建模页打开结果，无需指定运行编号。")
    pid, cid, revision = page["project_id"], page["case_id"], page["revision_id"]
    grant = bridge._access(pid, "read")
    # Rebuilt on approval. Never infer the target from the last chat, latest run or a model-supplied ID.
    runs = bridge._api(f"cases/{cid}/runs")["items"]
    candidates = [row for row in runs if row.get("case_id") == cid and
                  row.get("revision_id") == revision and row.get("status") == "completed"]
    check(candidates, "当前保存版本没有已完成的结果。请在「版本与运行记录」查看运行状态或其他版本。")
    check(len(candidates) == 1, "当前版本有多次已完成的运行，请在「版本与运行记录」选择要查看的那一次。")
    rid = candidates[0]["run_id"]
    preview = dict(project=dict(project_id=pid, name=page["project_name"]),
                   case=dict(case_id=cid, name=page["case_name"]), base_revision=revision, run_id=rid,
                   page_command=dict(id="result.open", args=dict(run_id=rid, revision_id=revision)))
    return dict(action="propose_result_open", grant=grant, preview=preview, page_binding=bridge.binding)


def prepare(bridge, name, args):
    if name == "propose_result_open":
        return _open_saved(bridge, args)
    page, grant = _target(bridge)
    run = page["run"]
    key = name.removeprefix("propose_result_")
    if key == "peak":
        values = _peak(bridge, page, args)
    elif key == "report" and args == {}:
        values = {}
    else:
        check(key in COMMANDS and isinstance(args, dict) and args.keys() <= COMMANDS[key][1].keys(),
              "不支持此结果操作或参数。")
        try:
            values = views.validate_arguments(COMMANDS[key][0], args)
        except views.PlanError as exc:
            raise Blocked(str(exc)) from exc
        # Asking the assistant pauses playback to bind the preview to a stable frame.
        if key == "view" and set(values) == {"rate"}:
            values["playing"] = True
        if values.get("playing"):
            check(page["frame"]["total"] > 1, "播放至少需要两个保存帧。")
        for extra in ("scale_unit", "extreme_kind"):
            if extra in args:
                values[extra] = args[extra]
        for field in ("cloud", "profile"):
            if field in values and values[field] != "off":
                check(values[field] in page["display"]["fields"], "当前运行没有此物理量。")
        if values.get("trace") not in (None, "fairlead") and not values.get("pick"):
            check(page.get("selection"), "请先指定节点、单元或采样点。")
    preview = dict(project=dict(project_id=page["project_id"], name=page["project_name"]),
                   case=dict(case_id=page["case_id"], name=page["case_name"]),
                   base_revision=run["revision_id"], run_id=run["run_id"],
                   page_command=dict(id="result."+key, args=values))
    return dict(action=name, grant=grant, preview=preview, page_binding=bridge.binding)
