"""OpenCode comparison tools: pin the displayed runs and reuse the workbench's numerical projections."""
from dynamics_solver_agent import view_commands as views, view_comparison as comparison
from dynamics_solver_backend import results
from dynamics_solver_backend.storage import checked_id

from .focus import parameters
from .modeling import Blocked, check, digest
from .result_tools import choice
from .workbench_mcp import select, tool


IDS = ("case_id", "run_id", "revision_id")
SLOTS = ("B", "C", "D")
NONNEGATIVE = dict(type="number", minimum=0)
FIELDS = views.COMPARISON
QUESTIONS = {
    "need_time": "请指定要比较的时刻（第几秒）。确定后再核对各档读数，不默认取末帧或整个区间。",
    "need_quantity": "请指定要比较的物理量，例如缆口张力、末端高度或整缆最低点高度。",
    "need_scope": "请问要比较某个时刻的读数，还是统计当前对比图区间？如果是单个时刻，请给出秒数。",
}
LIMITS = ("这些差值不足以判断网格是否收敛，也不是真值误差。"
          "应固定其他输入，在相同物理量、位置和时间范围下比较相邻加密档的变化，并给出容差。")
SCOPES = (*QUESTIONS, "limits", "window", "spatial")
SOURCE = dict(type="object", additionalProperties=False, required=["case_name"], properties=dict(
    case_name=dict(type="string", minLength=1, maxLength=160, description="本工程工况的完整名称，不含引号"),
    run_id=dict(type="string", pattern="^[a-f0-9]{32}$", description="历史运行完整编号，省略则唯一同名工况最新成功运行")))
TOOLS = [
    tool("analyze_comparison", "区分对比范围。未定时刻或尚在选帧只能 need_time，缺物理量 need_quantity，"
         "范围不明 need_scope。只问现有差值能否证明收敛选 limits。以上不读数。"
         "明确要求分析当前图区间、全程或区间指标才用 window；当前沿缆图统计用 spatial。"
         "指定时刻逐档读数另用 propose_mesh_review。", ["scope"],
         scope=choice(SCOPES, "先选请求范围，不用当前显示范围替代未给出的时刻。"),
         requested_by=dict(type="string",minLength=1,maxLength=160,
                           description="仅 window/spatial 必填，逐字摘录本轮要求做区间或空间统计的短语。")),
    tool("propose_comparison", "操作工作台算例对比，A 为当前运行。add 可直接打开并加入1至3个工况；"
         "每次只做一项。显示指标表用 stats，输入差异表用 inputs。仅改变图表，不提供网格单时刻读数。"
         "时间秒、距离米。只填写用户指定的字段。", ["compare"],
         compare=choice(comparison.ACTIONS, FIELDS["compare"]),
         sources=dict(type="array", items=SOURCE, minItems=1, maxItems=3, description="仅 add，按顺序加入"),
         series=choice(SLOTS, FIELDS["series"]),
         mode=choice(("history", "profile", "station", "shape"), FIELDS["mode"]),
         quantity=choice(sorted(set(comparison.HISTORY) | set(views.PROFILE) | {"z"}), FIELDS["quantity"]),
         at_s=NONNEGATIVE, distance_m=NONNEGATIVE,
         alignment=choice(("exact", "nearest"), FIELDS["alignment"]),
         display=choice(("raw", "delta"), FIELDS["display"]),
         period_s=dict(anyOf=[choice(["full"]), dict(type="array", minItems=2, maxItems=2, items=NONNEGATIVE)],
                       description=FIELDS["period_s"])),
]
TOOLS[1].annotations.readOnlyHint = TOOLS[1].annotations.idempotentHint = False


def _validate_query(raw, frame):
    check(isinstance(raw, dict) and type(raw.get("exact")) is bool, "无效的时间对齐方式。")
    mode = raw.get("mode")
    keys = {"mode", "exact"}
    plot = dict(compare="plot", mode=mode)
    if mode != "shape":
        keys.add("quantity")
        plot["quantity"] = raw.get("quantity")
    if mode in ("profile", "shape"):
        keys.add("frame")
        check(type(raw.get("frame")) is int and raw["frame"] == frame, "请核对基准帧。")
    if mode == "station":
        keys.add("distance_m")
        plot["distance_m"] = raw.get("distance_m")
    if "window_s" in raw:
        keys.add("window_s")
        check(isinstance(raw["window_s"], list), "区间无效。")
        plot["period_s"] = raw["window_s"]
    check(set(raw) == keys, "不支持的对比条件。")
    views.validate_arguments("view.comparison", plot)


def resolve(service, page, raw):
    """Never trust client-provided case labels, input values or statistics."""
    check(page.get("display") and page["run"]["status"] == "completed"
          and isinstance(raw, dict) and set(raw) == {"items", "query", "difference"}
          and type(raw["difference"]) is bool and isinstance(raw["items"], list)
          and 1 <= len(raw["items"]) <= 4, "对比范围无效。")
    _validate_query(raw["query"], page["frame"]["frame_number"]-1)
    pid = page["project_id"]
    names = {c["case_id"]: c["name"] for c in service.list_cases(pid)}
    slots, used, items, stamps = set(), set(), [], []
    for row in raw["items"]:
        check(isinstance(row, dict) and set(row) == {"id", "visible", *IDS}
              and type(row["visible"]) is bool, "对照来源无效。")
        ref = {k: checked_id(row[k]) for k in IDS}
        if not items:
            check(row["id"] == "A" and row["visible"] and ref == select(page["run"], *IDS), "基准运行不符。")
        else:
            check(row["id"] in SLOTS and row["id"] not in slots, "对照编号重复。")
        check(ref["case_id"] in names and ref["run_id"] not in used, "对照须为当前工程内不同的运行。")
        meta = service.run_input_metadata(pid, **ref)
        slots.add(row["id"])
        used.add(ref["run_id"])
        stamps.append(digest([meta["revision_digest"], meta["publication"]]))
        items.append(dict(row, name=names[ref["case_id"]], parameters=parameters(meta["config"])))
    page["comparison"] = dict(raw, items=items)
    return stamps


def _additions(bridge, page, roster, sources):
    available = [s for s in SLOTS if all(item["id"] != s for item in roster)]
    check(isinstance(sources, list) and 1 <= len(sources) <= len(available), "最多三个对照，请核对剩余位置。")
    cases = bridge._api("projects/"+page["project_id"]+"/cases")["items"]
    used = {item["run_id"] for item in roster}
    additions = []
    for slot, source in zip(available, sources):
        check(isinstance(source, dict) and set(source) in ({"case_name"}, {"case_name", "run_id"})
              and isinstance(source["case_name"], str) and source["case_name"].strip(), "请给出完整工况名称。")
        matches = [c for c in cases if c["name"] == source["case_name"]]
        latest = "run_id" not in source
        check(matches and (not latest or len(matches) == 1), "工况不存在或重名，请核对当前工程并指定完整运行编号。")
        found = []
        for case in matches:
            rows = bridge._api("cases/"+case["case_id"]+"/runs")["items"]
            row = next((r for r in rows if r["status"] == "completed" and
                        (latest or r["run_id"] == source["run_id"])), None)
            if row:
                check(row["case_id"] == case["case_id"] and row.get("revision_id"), "对照版本无效。")
                found.append(row)
        check(len(found) == 1, "未找到唯一的已完成运行，不替换为其他版本。")
        row = found[0]
        check(row["run_id"] not in used, "同一运行不能重复加入。")
        used.add(row["run_id"])
        additions.append(dict(id=slot, name=source["case_name"], latest=latest, ref=select(row, *IDS)))
    return additions


def prepare(bridge, name, args):
    page = bridge.page
    check(page and page.get("display") and page["run"]["status"] == "completed", "请先打开本工程的基准结果 A。")
    pid = page["project_id"]
    grant = bridge._access(pid, "read")
    active = page["display"]["tab"] == "compare"
    roster = page.get("comparison", {}).get("items", [])
    if not roster:
        check(not active, "未核实对照列表，请刷新页面。")
        roster = [dict(id="A", visible=True, name=page["case_name"], **select(page["run"], *IDS))]
    visible = [r for r in roster if r["visible"]]
    if name == "propose_result_report":
        check(active and len(visible) > 1 and args == {}, "请先显示至少两组运行。")
        command = dict(id="result.report", args={})
    else:
        check(isinstance(args, dict), "无效对比操作。")
        values = args.copy()
        sources = values.pop("sources", None)
        try:
            values = views.validate_arguments("view.comparison", values)
        except views.PlanError as exc:
            raise Blocked(str(exc)) from exc
        action = values["compare"]
        if action == "add":
            values["sources"] = _additions(bridge, page, roster, sources)
        else:
            check("sources" not in args and (active or action == "open"), "请先打开算例对比，只有加入对照可指定来源。")
            if "series" in values:
                check(any(r["id"] == values["series"] and (action != "locate" or r["visible"])
                          for r in roster), "指定的对照不存在或不可定位。")
            elif action not in ("open", "exit"):
                check(len(visible) > 1, "请先加入或显示对照。")
        command = dict(id="result.compare", args=values)
    preview = dict(project=dict(project_id=pid, name=page["project_name"]),
                   case=dict(case_id=page["case_id"], name=page["case_name"]),
                   run_id=page["run"]["run_id"], base_revision=page["run"]["revision_id"],
                   roster=[select(item, "id", "name", "visible", *IDS) for item in roster], page_command=command)
    return dict(action=name, grant=grant, preview=preview, page_binding=bridge.binding)


def analyze(bridge, args, message):
    """Summarize server samples, not text from the chart or model-generated numbers."""
    try:
        check(not bridge.stopped and bridge.active() and not bridge.pending, "会话已失效或存在待确认操作。")
        page = bridge.page
        check(page and page.get("comparison") and page["display"]["tab"] == "compare", "请先打开对比视图。")
        bridge._access(page["project_id"], "read")
        check(isinstance(args,dict) and args.get("scope") in SCOPES, QUESTIONS["need_scope"])
        scope = args["scope"]
        if scope in QUESTIONS or scope=="limits":
            check(set(args)=={"scope"}, QUESTIONS["need_scope"])
            return dict(scope=scope, state="clarify" if scope in QUESTIONS else "limits",
                        answer=QUESTIONS.get(scope,LIMITS))
        quote = args.get("requested_by")
        check(set(args)=={"scope","requested_by"} and isinstance(quote,str) and
              0<len(quote.strip())<=160 and quote in message, QUESTIONS["need_scope"])
        items = [r for r in page["comparison"]["items"] if r["visible"]]
        check(len(items) >= 2, "请先显示一个对照。")
        query = page["comparison"]["query"]
        spatial = query["mode"] in ("profile","shape")
        check(scope==("spatial" if spatial else "window"), "所选范围与当前图不一致，请先核对对比图。")
        sources = [select(r, "case_id", "run_id") for r in items]
        rows = bridge._api("comparisons/view", dict(sources=sources, query=query))["items"]
        check(len(rows) == len(items) and all(select(r, *IDS) == select(item, *IDS)
              for r, item in zip(rows, items)), "运行与对比面板不一致。")
        key, mode = query.get("quantity"), query["mode"]
        units = dict(results.POINTS, **results.EDGES, speed="m/s", fairlead="N")
        result = dict(query=query, unit=units.get(key, "m"), sampling="saved_frames", scope=scope,
                      state="measured", interpretation=LIMITS,
                      axis="distance_m" if mode in ("profile", "shape") else "time_s",
                      differences="3D distance" if mode == "shape" else "other minus A", pairs={})
        if mode in ("history", "station"):
            result["series_frames_in_window"] = {
                item["id"]:len(row["series"]["s"]) if row["series"] else None
                for item, row in zip(items, rows)}
            result["peak_note"] = ("各自保存帧的峰时差不等于真实响应时差。"
                                   "仅凭本次对比不能把峰时差归因于输出采样、求解步长或物理参数。")
        else:
            result["reference_time_s"] = page["frame"]["time_s"]
        for item, row in zip(items[1:], rows[1:]):
            delta, stats = row["delta"], row["stats"]
            pair = dict(stats=stats, peaks=row["peaks"])
            if stats:
                pair.update(value_at_max=delta["values"][stats["index"]], max_lag_s=delta.get("maxLag"))
                if mode in ("profile", "shape"):
                    data = bridge._api("cases/{case_id}/runs/{run_id}/playback".format(**item),
                                       dict(mode="timeline", offset=row["frame"], limit=1))
                    t = data["rows"][0][data["columns"].index("time")]
                    pair.update(other_time_s=t, max_lag_s=abs(t-page["frame"]["time_s"]))
            a, b = items[0]["parameters"], item["parameters"]
            pair["changed_whitelist_inputs"] = {k:[a.get(k),b.get(k)] for k in sorted(a.keys() | b.keys())
                                                if a.get(k) != b.get(k)}
            result["pairs"][item["id"]] = pair
        candidates = [k for k, v in result["pairs"].items() if v["stats"]]
        if candidates:
            result["largest_max_abs"] = max(candidates, key=lambda k:result["pairs"][k]["stats"]["max"])
        return result
    except Blocked as exc:
        return dict(state="blocked", reason=str(exc))


def summary(evidence):
    """Render only what the paired samples establish, not a model-generated verdict."""
    if evidence["state"]=="blocked":
        return evidence["reason"]
    if evidence["state"]!="measured":
        return evidence["answer"]
    q, unit = evidence["query"], evidence["unit"]
    spatial = evidence["axis"]=="distance_m"
    mode, key = q["mode"], q.get("quantity")
    quantity = (comparison.HISTORY if mode=="history" else views.PROFILE).get(key, "Z 坐标")
    if mode=="shape":
        quantity = "缆形空间距离"
    elif mode=="station":
        quantity = f"距口 {q['distance_m']:g} m 的{quantity}"
    if spatial:
        span = f"基准帧 {evidence['reference_time_s']:.8g} s，沿缆分布"
    elif "window_s" in q:
        span = f"{q['window_s'][0]:g} 至 {q['window_s'][1]:g} s"
    else:
        span = "当前图全时段"
    lines = [f"{quantity}（{span}），各组与 A 比较。"]
    if not spatial:
        counts = "、".join(f"{k} {n} 帧" for k,n in evidence["series_frames_in_window"].items())
        policy = "只配对同刻保存帧" if q["exact"] else "在重叠范围内按最近帧配对"
        lines.append(f"{counts}。{policy}，帧数不等于有效配对数。")
    for slot, pair in evidence["pairs"].items():
        stats, peaks = pair["stats"], pair["peaks"]
        if not stats:
            lines.append(f"{slot}：无有效配对，不按零偏差处理。")
            continue
        at = f"距口 {stats['at']:.8g} m" if spatial else f"{stats['at']:.8g} s"
        lines.append(f"{slot}：有效配对 {stats['count']}，最大绝对偏差 {stats['max']:.8g} {unit}（{at}），"
                     f"平均绝对偏差 {stats['mae']:.8g} {unit}，均方根偏差 {stats['rmse']:.8g} {unit}。")
        if pair.get("max_lag_s"):
            lines.append(f"配对最大时差 {pair['max_lag_s']:.8g} s。")
        if peaks:
            a,b = peaks["ref"],peaks["other"]
            lines.append(f"共同区间保存帧最大值：A {a['value']:.8g} {unit}（{a['time']:.8g} s），"
                         f"{slot} {b['value']:.8g} {unit}（{b['time']:.8g} s），"
                         f"两者之差 {peaks['delta']:.8g} {unit}，峰时差 {peaks['lag']:.8g} s。")
            if any(p["time"] in (peaks["start"],peaks["end"]) for p in (a,b)):
                lines.append("有最大值落在区间端点，不能确认捕获完整波峰。")
        changes = pair["changed_whitelist_inputs"]
        if changes:
            lines.append("可核对的输入差异（A → "+slot+"）："+"；".join(
                f"{k}：{x} → {y}" for k,(x,y) in changes.items())+"。")
    if "largest_max_abs" in evidence:
        lines.append(f"有效配对中最大绝对偏差出现在 {evidence['largest_max_abs']} 对 A。")
    lines.append("仅凭对比不能确定差异成因。"+LIMITS)
    return "\n".join(lines)
