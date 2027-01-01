"""Read-only checks over explicitly pinned, published runs, independent of model output."""
from bisect import bisect_left, bisect_right
from copy import deepcopy
import math

from dynamics_solver_backend import analysis, result_checks as physics, results, storage
from . import experience, tool_policy
from .planner import PlanError
from .registry import fingerprint


def _validate(source):
    if not isinstance(source, dict) or not isinstance(source.get("query"),dict):
        raise PlanError("需要历史计算和核对条件")
    name = source["query"].get("tool","review_tension")
    tool = tool_policy.TOOLS.get(name) if isinstance(name,str) else None
    if not tool or tool.channel!="evidence" or set(source) != set(tool.arguments):
        raise PlanError("需要历史计算和核对条件")
    refs, q = source["runs"], source["query"]
    if (not isinstance(refs, list) or not 1 <= len(refs) <= 3 or
            any(not isinstance(r, dict) or r.get("kind") != "run" for r in refs)):
        raise PlanError("请按顺序选择同工程一至三次已完成的计算")
    if len({storage.checked_id(r.get("run_id")) for r in refs}) != len(refs):
        raise PlanError("不能重复使用同一次运行")
    if name != "review_tension":
        _validate_physics(name,q,len(refs))
        return refs, q
    if q.get("axis") == "overview":
        if (len(refs)!=2 or q.get("sampling")!="saved_frames"
                or set(q)!={"tool","sampling","axis","window_s"}):
            raise PlanError("历史概览仅接受两组保存帧，不用于阈值验收")
        a,b = analysis.interval(q["window_s"],"window_s")
        if a==b:
            raise PlanError("历史对照需要共同时间窗")
        return refs,q
    options = {"material_interval_m", "peak_limit_N", "difference_limit_N","tool"}
    if (not isinstance(q, dict) or set(q)-options != {"window_s","sampling","axis"}
            or q["sampling"] not in ("saved_frames","accepted_steps","steps_and_merges")
            or q["axis"] not in ("same","ds","dt","current")
            or len(refs)==1 and (q["axis"]!="same" or "difference_limit_N" in q)):
        raise PlanError("请核对采样方式和对照变量")
    for k in ("window_s","material_interval_m"):
        if k in q:
            a,b = analysis.interval(q[k], k)
            if a == b:
                raise PlanError("时间窗和材料区间须有正宽度")
    for k in ("peak_limit_N","difference_limit_N"):
        if k in q and (not analysis.numeric(q[k]) or q[k]<0):
            raise PlanError("张力阈值应为非负有限值")
    return refs, q


def _validate_physics(name, q, count):
    fields = {"tool", "axis", "sampling"}
    if (q.get("sampling")!="saved_frames" or q.get("axis") not in ("same","ds","dt","current")
            or count==1 and q["axis"]!="same"):
        raise PlanError("请选择保存帧及有效的对照变量")
    if name in ("review_shape","review_mesh"):
        fields.add("time_s")
        if not analysis.numeric(q.get("time_s")) or q["time_s"]<0:
            raise PlanError("请选择非负的保存时刻")
    else:
        fields.add("window_s")
        a,b = analysis.interval(q.get("window_s"),"window_s")
        if a==b:
            raise PlanError("请选两个不同的保存时刻")
    if name=="review_displacement":
        key = "start_node" if "start_node" in q else "material_from_tip_m"
        fields.add(key)
        if (not analysis.numeric(q.get(key)) or q[key]<0 or key=="start_node" and type(q[key])!=int):
            raise PlanError("起始节点编号应为非负整数，材料位置应为非负数")
    if name=="review_mesh":
        fields.add("quantity")
        if count<2 or q["axis"]!="ds" or q.get("quantity") not in ("tip_z","min_z","fairlead_tension"):
            raise PlanError("网格核对需要从粗到细的两至三次计算与一个指定物理量")
    if name in ("review_mesh","review_energy") and "tolerance" in q:
        fields.add("tolerance")
        if not analysis.numeric(q["tolerance"]) or q["tolerance"]<0:
            raise PlanError("容差须为非负的有限数")
    if set(q)!=fields:
        raise PlanError("请核对分析类型和参数")


def _signature(record, axis):
    revision, run, build, idx = record
    cfg = deepcopy(revision["config"])
    varying = None
    if axis == "dt":
        varying = cfg.get("time",{}).pop("dt", None)
    elif axis == "current":
        flow = cfg.get("environment",{}).get("water",{}).get("current",{})
        varying = flow.pop("velocity", None) if flow.get("kind")=="constant" else None
    elif axis == "ds":
        varying = cfg.get("geometry",{}).pop("ds", None)
        if not analysis.numeric(varying) or varying<=0 or run.rod:
            return None, None
        # Only normalize mesh-scaled inlet rules and loads proven to be at the two ends.
        inlet = cfg.get("topology",{}).get("payout_retrieval",{})
        for k in ("initial_first_edge_length","min_first_edge_length"):
            if k in inlet:
                inlet[k] = inlet[k]/varying
        loads = cfg.get("loads",{})
        if loads.keys()-{"nodal_forces","distributed_forces"}:
            return None, None
        first = next(idx.read(run, 0, 1))
        for load in loads.get("nodal_forces", []):
            if load.get("node") == len(first["points"])-1:
                load["node"] = "tip"
            elif load.get("node") != 0:
                return None, None
    return fingerprint([cfg, revision["assets"], build, run.kind]), varying


def _step_peak(run, lo, hi, merges):
    if not run.has_force or run.rod or (merges and not run.has_events):
        return None, "缺少逐步缆口张力或合边记录"
    previous = best = None
    samples = added = 0
    for i, frame in enumerate(run.timeline()):
        if frame["step"]!=i:
            return None, "没有连续的逐步记录，不能用保存帧替代"
        t = frame["time_s"]
        if merges and previous and previous["time_s"]<=hi and t>=lo:
            a,b = (results.number(f["summary"].get("topology_event_count"),"topology_event_count")
                   for f in (previous,frame))
            if a is None or b is None or b-a not in (0,1):
                return None, "窗口内缺完整的拆合计数"
            change = results.event(previous, frame)
            if change and change["kind"] in ("group","change"):
                return None, "窗口内存在无法分辨的拆合事件"
            if change and change["kind"]=="retrieval" and lo<=change["time_s"]<=hi:
                if change["before"] is None:
                    return None, "缺少合边前张力"
                added += 1
                if best is None or change["before"]>best[0]:
                    best = (change["before"], change["time_s"], "before_merge")
        if lo<=t<=hi:
            if frame["fairlead_tension"] is None:
                return None, "逐步张力有缺值"
            samples += 1
            if best is None or frame["fairlead_tension"]>best[0]:
                best = (frame["fairlead_tension"], t, "step")
        previous = frame
    if previous is None or previous["step"]!=run.summary.get("step_count") or not samples:
        return None, "缺完整步数或窗口内无接受步"
    return (*best, samples, added), None


def _peak(run, idx, q):
    lo,hi = q["window_s"]
    band = q.get("material_interval_m")
    if run.final or idx.times[0]>lo or idx.times[-1]<hi:
        return None, "时程未覆盖指定窗口"
    if q["sampling"]!="saved_frames":
        if band:
            return None, "材料区间只支持已保存单元帧"
        return _step_peak(run, lo, hi, q["sampling"]=="steps_and_merges")
    start, stop = bisect_left(idx.times, lo), bisect_right(idx.times, hi)
    if stop <= start:
        return None, "窗口内没有保存帧"
    if not band:
        i = max(range(start,stop), key=lambda j:idx.history[j][0])
        return (idx.history[i][0],idx.times[i],"frame",stop-start,0), None
    if run.rod or "tension" not in run.edge_fields:
        return None, "该结果没有直线单元张力，不能用节点或采样点代替"
    where = dict(object="edge", material_interval_m=band)
    best = None
    for frame in idx.read(run, start, stop-start):
        value, info = analysis.reading(frame,"tension",where)
        if not analysis.numeric(value):
            return None, info.get("reason","材料区间读数不完整")
        if best is None or value>best[0]:
            best = (value,frame["time_s"],"frame",stop-start,0)
    return best, None


def _reference_length(cfg, end):
    """Only integrate an explicitly prescribed speed over the full recorded interval."""
    length = cfg.get("geometry",{}).get("line_length")
    if not analysis.numeric(length):
        return None
    topology = cfg.get("topology",{})
    if topology.get("kind")=="fixed-length":
        return length
    feed = topology.get("payout_retrieval",{})
    profile = feed.get("speed_time_function",{})
    pts = profile.get("points")
    if (topology.get("kind")!="payout-retrieval" or "tension_control" in feed
            or profile.get("kind")!="piecewise-linear"
            or not analysis.numeric(feed.get("speed")) or not isinstance(pts,list) or len(pts)<2
            or not all(isinstance(p,list) and len(p)==2 and all(map(analysis.numeric,p)) for p in pts)
            or pts[0][0]!=0 or pts[-1][0]!=end or any(a[0]>=b[0] for a,b in zip(pts,pts[1:]))):
        return None
    return length + feed["speed"]*math.fsum((b[0]-a[0])*(a[1]+b[1])/2 for a,b in zip(pts,pts[1:]))


def _metadata(record, q, alias):
    revision, run, _, idx = record
    cfg = revision["config"]
    row = dict(alias=alias, final_s=idx.times[-1])
    for field, group, key in (("dt_s","time","dt"), ("ds_m","geometry","ds"),
                              ("history_interval","output","history_interval")):
        value = cfg.get(group,{}).get(key)
        if analysis.numeric(value):
            row[field] = value
    if q["axis"]=="current":
        velocity = cfg.get("environment",{}).get("water",{}).get("current",{}).get("velocity")
        if isinstance(velocity,list) and len(velocity)==3 and all(map(analysis.numeric,velocity)):
            row["velocity_m_s"] = velocity
    if q["axis"]=="overview":
        length = cfg.get("geometry",{}).get("line_length")
        if analysis.numeric(length):
            row["line_length_m"] = length
        current = cfg.get("environment",{}).get("water",{}).get("current",{})
        if current.get("kind")=="still":
            row["velocity_m_s"] = [0,0,0]
        elif current.get("kind")=="constant":
            v = current.get("velocity")
            if isinstance(v,list) and len(v)==3 and all(map(analysis.numeric,v)):
                row["velocity_m_s"] = v
    target = cfg.get("time",{}).get("t_end")
    final = run.summary.get("final_time")
    if (run.summary.get("completed") is not True or not analysis.numeric(target) or not analysis.numeric(final)
            or not all(math.isclose(v,target,rel_tol=5e-6,abs_tol=1e-10) for v in (final,idx.times[-1]))):
        return dict(row, missing="无法确认已计算并输出到指定终止时刻")
    if not run.final:
        length = idx.history[-1][-1]
        if length is not None:
            row["final_reference_m"] = length
            expected = _reference_length(cfg,target)
            if analysis.numeric(expected):
                row["expected_reference_m"] = expected
                row["length_delta_m"] = length-expected
        bounds = idx.ranges["edges"].get("length")
        if bounds and bounds["low"] is not None:
            row["min_edge_m"] = bounds["low"]
            if bounds["low"]<=0:
                return dict(row, missing="保存帧存在非正单元长度")
    return row


def _reading(record, q, alias):
    _, run, _, idx = record
    row = _metadata(record,q,alias)
    if "missing" in row:
        return row
    peak, reason = _peak(run, idx, q)
    if not peak:
        return dict(row, missing=reason)
    value, at, kind, count, added = peak
    first, last = bisect_left(idx.times,q["window_s"][0]),bisect_right(idx.times,q["window_s"][1])-1
    row.update(peak_N=value, at_s=at, source=kind, samples=count, extra_merges=added,
               boundary=at<=idx.times[first] or at>=idx.times[last])
    if "peak_limit_N" in q:
        row["within_limit"] = value <= q["peak_limit_N"]
    return row


def _comparable(records, rows, q):
    if len(rows)==1:
        return "不适用", "只选择了一次运行"
    if any("missing" in row for row in rows):
        return "证据不足", "有运行缺少同口径读数"
    if not all(r[2] for r in records):
        return "证据不足", "缺少求解器版本"
    signatures, values = zip(*(_signature(r,q["axis"]) for r in records))
    if not signatures[0] or len(set(signatures))!=1:
        return "证据不足", "非目标输入、载荷绑定、附件或求解器版本不一致"
    if q["axis"]=="current" and not all("velocity_m_s" in r for r in rows):
        return "证据不足", "均匀来流缺少速度向量"
    if q["axis"] in ("ds","dt") and not all(map(analysis.numeric,values)):
        return "证据不足", "缺少网格或时间步"
    if q["axis"]!="same" and (None in values or len(set(map(fingerprint,values)))!=len(values)):
        return "证据不足", "指定的对照变量缺失或没有逐档变化"
    if q["axis"] in ("ds","dt") and not all(a>b>0 for a,b in zip(values,values[1:])):
        return "证据不足", "请按网格或时间步从粗到细选择"
    return "通过", "运行版本、附件、非目标参数和绑定一致"


def _compare(records, rows, q):
    status, reason = _comparable(records, rows, q)
    if status != "通过":
        return status, reason
    for a,b in zip(rows,rows[1:]):
        b.update(delta_N=b["peak_N"]-a["peak_N"], lag_s=b["at_s"]-a["at_s"])
    if "difference_limit_N" not in q:
        return "未检查", "未设相邻峰差上限，仅报告差异"
    ok = all(abs(r["delta_N"])<=q["difference_limit_N"] for r in rows[1:])
    return ("通过" if ok else "未通过"), "仅检查相邻两档峰值绝对差，不代表工程精度"


def _tension(records, query):
    rows = [_reading(record,query,"@"+str(i)) for i,record in enumerate(records,1)]
    complete = not any("missing" in row for row in rows)
    overview = query["axis"]=="overview"
    if not overview:
        status, reason = _compare(records,rows,query)
    warnings = []
    if complete and query["sampling"]=="saved_frames" and len(rows)>1:
        lo,hi = query["window_s"]
        times = [idx.times[bisect_left(idx.times,lo):bisect_right(idx.times,hi)] for *_,idx in records]
        if any(t!=times[0] for t in times[1:]):
            warnings.append("保存时刻不同，峰差包含采样影响")
    if any(r.get("boundary") for r in rows):
        warnings.append("最大值位于窗口首尾样本，不一定是局部峰")
    checks = [dict(item="窗口读数", status="通过" if complete else "证据不足",
                   reason="；".join(warnings) or ("按指定位置与采样取数" if complete else "不替换缺失的读数"))]
    if overview:
        # Descriptive differences only. Never use them for tolerance or convergence checks.
        a,b = rows
        if complete:
            b.update(delta_N=b["peak_N"]-a["peak_N"], lag_s=b["at_s"]-a["at_s"])
            end = query["window_s"][1]
            indices = [record[-1] for record in records]
            ends = [bisect_left(idx.times,end) for idx in indices]
            if all(j<len(idx.times) and idx.times[j]==end for idx,j in zip(indices,ends)):
                for row,idx,j in zip(rows,indices,ends):
                    row["end_tip_z_m"] = idx.history[j][1]
        checks.append(dict(item="历史概览",status="未检查",
                           reason="@1 为历史，@2 为当前；仅作数值对照，不作单因素归因、收敛或工程验收"))
        return dict(query=query,runs=rows,checks=checks)
    within = ("证据不足" if not complete else "未检查" if "peak_limit_N" not in query else
              "通过" if all(r["within_limit"] for r in rows) else "未通过")
    checks.append(dict(item="张力上限",status=within,reason="指定窗口最大值" if "peak_limit_N" in query else "未设上限"))
    checks.append(dict(item="相邻峰差",status=status,reason=reason))
    lengths = all("length_delta_m" in row for row in rows)
    checks.append(dict(item="末帧缆长",status="未检查" if lengths else "证据不足",
                       reason="已对照指令与参考长度，未设长度容差" if lengths else "缺可核对的规定行程或材料坐标"))
    decreasing = (len(rows)==3 and query["axis"] in ("ds","dt") and "delta_N" in rows[-1])
    trend = ("减小" if abs(rows[2]["delta_N"])<abs(rows[1]["delta_N"]) else "未减小") if decreasing else None
    checks.append(dict(item="收敛性",status="证据不足",
                       reason="相邻峰差"+trend+"，不单凭三档峰差判定收敛" if trend else "没有三档可比的加密结果"))
    checks.append(dict(item="能量守恒", status="证据不足", reason="未核齐外功、耗散及出入缆能量通量"))
    return dict(query=query, runs=rows, checks=checks)


def _mesh(rows, q, facts):
    checks = facts["checks"]
    for a,b in zip(rows,rows[1:]):
        b["delta"] = b["value"]-a["value"]
    try:
        facts["refinement"] = physics.refinement(rows)
        checks.append(dict(item="加密趋势",status="通过",reason="等比加密，差值同向且减小。外推仅为该时刻该量的估计"))
    except physics.Unavailable as e:
        checks.append(dict(item="加密趋势",status="证据不足",reason=str(e)))
    if "tolerance" in q:
        ok = abs(rows[-1]["delta"]) <= q["tolerance"]
        checks.append(dict(item="相邻差容差",status="通过" if ok else "未通过",
                           reason="只核对最细两档的绝对差，不代表与真值的误差"))
    else:
        checks.append(dict(item="相邻差容差",status="未检查",reason="未设容差，不据此判定工程收敛"))


def _physics(records, q):
    name = q["tool"]
    rows, checks, profiles = [], [], []
    facts = dict(query=q,runs=rows,checks=checks)
    for i, record in enumerate(records,1):
        _, run, _, idx = record
        row = _metadata(record,q,"@"+str(i))
        rows.append(row)
        if "missing" in row:
            continue
        try:
            if name=="review_energy":
                row.update(physics.energy(run,idx,q))
            elif name=="review_displacement":
                d = q.get("material_from_tip_m")
                if d is None:
                    d = physics.node_station(records[0][1],records[0][3],q)
                row.update(physics.displacement(run,idx,q,d))
            else:
                frame = next(idx.read(run,physics.exact_frame(idx,q["time_s"]),1))
                if name=="review_shape":
                    values, curve = physics.shape(frame)
                    row.update(values)
                    profiles.append(curve)
                else:
                    row.update(value=physics.mesh_scalar(frame,q["quantity"]))
        except physics.Unavailable as exc:
            row["missing"] = str(exc)
    complete = all("missing" not in row for row in rows)
    notes = {
        "review_shape":"已输出位置连成折线；最低点取保存点，缆形差按距末端同一材料位置计算",
        "review_displacement":"相对窗口首帧；按距末端的材料位置跟踪，非累计路程，只在空间作线性插值",
        "review_energy":"储能变化减净外功；含已记录的入口输运，不含水体储能。比例分母为储能变化与净外功绝对值较大者",
        "review_mesh":"同一保存时刻，不替代全程峰值或连续时间解；名义步长相同仍可能有不同事件子步",
    }
    checks.append(dict(item="保存帧",status="通过" if complete else "证据不足",reason=notes[name]))
    status, reason = _comparable(records,rows,q)
    if len(rows)>1:
        checks.append(dict(item="对照条件",status=status,reason=reason))
    if name=="review_energy":
        detail = complete and all(r["detailed"] for r in rows)
        checks.append(dict(item="收支复算",status="通过" if detail else "证据不足",
                           reason="逐帧与记录残差一致，不表示残差为零" if detail else
                           "缺少能量或外功明细，不把缺项视为零"))
        if complete and "tolerance" in q:
            ok = all(row["max_abs_residual_J"]<=q["tolerance"] for row in rows)
            checks.append(dict(item="残差容差",status="通过" if ok else "未通过",reason="逐组核对窗口内最大绝对残差"))
    if status=="通过":
        if name=="review_mesh":
            _mesh(rows,q,facts)
        elif name=="review_shape":
            try:
                gaps = [physics.shape_difference(a,b) for a,b in zip(profiles,profiles[1:])]
                for row,gap in zip(rows[1:],gaps):
                    row.update(gap)
            except physics.Unavailable as e:
                checks.append(dict(item="缆形差",status="证据不足",reason=str(e)))
        else:
            key = "net_m" if name=="review_displacement" else "residual_J"
            for a,b in zip(rows,rows[1:]):
                b["delta_"+key] = b[key]-a[key]
            if name=="review_displacement" and any(r["samples"]!=rows[0]["samples"] for r in rows):
                checks.append(dict(item="采样差异",status="未检查",reason="帧数不同，最大位移可能受采样影响"))
    return facts


def review(service, project, source, *, bind_runs=False):
    refs, query = _validate(source)
    records = []
    if bind_runs:
        pinned, records = experience.bind_runs(service, project, refs)
        source = dict(runs=pinned, query=query)
    else:
        experience.resolve(service, project, refs, evidence=records)
    if query.get("tool","review_tension")=="review_tension":
        facts = _tension(records,query)
    else:
        facts = _physics(records,query)
    result = dict(facts=facts, digest=fingerprint([source,facts]))
    if bind_runs:
        result["source"] = source
        result["windows_s"] = [[idx.times[0],idx.times[-1]] for _,_,_,idx in records]
    return result


def resolve(service, project, ref):
    if not isinstance(ref, dict) or set(ref)!={"source","digest"}:
        raise PlanError("请重新核对结果")
    result = review(service, project, ref["source"])
    if ref["digest"] != result["digest"]:
        raise storage.Conflict("核对条件或读数已变化，请重新核对")
    return result["facts"]
