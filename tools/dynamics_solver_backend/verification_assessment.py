"""Read-only F20-17c assessments. No solver submission, LLM call or assumed tolerances."""
import json
import math

from . import analysis, mysql_plans, storage, verification_rounds
from .identity import AccessDenied


TITLES = {"peak":"张力峰值", "steady":"稳态判断", "mesh":"网格收敛性"}
CRITERIA = {
    "peak":{"difference_N":("峰高差","N"),"shift_s":("峰时差","s")},
    "steady":{"range_N":("张力极差","N"),"drift_m":("末端净位移","m"),"speed_m_s":("全缆最大节点速度","m/s")},
    "mesh":{"difference_N":("最细两档最大值差","N")},
}
LABELS = {"within":"指定指标达标", "exceeded":"超出容差", "measured":"仅实测",
          "insufficient":"证据不足", "omitted":"未纳入计算"}


def applicable(variants):
    return {key for key,title in TITLES.items() if any(title in v["targets"]
            and not (key=="peak" and v["field"]=="time.t_end") for v in variants)}


def validate_limits(variants,limits):
    if not isinstance(limits,dict) or set(limits)-applicable(variants):
        raise ValueError("只能给已选择且可量化对照的主题设置容差")
    for key,group in limits.items():
        if (not isinstance(group,dict) or set(group)!=set(CRITERIA[key])
                or any(not analysis.numeric(v) or not 0<=v<1e100 for v in group.values())):
            raise ValueError(TITLES[key]+"的容差须整组留空或全部填写非负数")


def _item(status,message,next_check,**data):
    return dict(status=status,label=LABELS[status],message=message,next_check=next_check,**data)


def _missing(message,next_check="核对原运行和对照组的输入、时间窗及保存帧。",**data):
    return _item("insufficient",message,next_check,**data)


def _judge(key,metrics,limits,message,suggestion,**data):
    if not limits:
        return _item("measured",message+" 未指定容差。",suggestion,metrics=metrics,**data)
    failed = [k for k in limits if metrics[k]>limits[k]]
    checks = "、".join(f"{title} ≤ {limits[k]:.7g} {unit}" for k,(title,unit) in CRITERIA[key].items())
    message += " 指定上限："+checks+"。"
    if failed:
        message += " 超限："+"、".join(CRITERIA[key][k][0] for k in failed)+"。"
    return _item("exceeded" if failed else "within",message,suggestion if failed else "",
                 metrics=metrics,limits=limits,failed=failed,**data)


def _peak_index(series):
    return max(range(len(series.times)),key=lambda i:series.history[i][0])


def _interior(s,i):
    # Repeated event frames and a flat top do not define a unique resolved peak time.
    return (0<i<len(s.times)-1 and s.history[i][0]>0
            and s.times[i-1]<s.times[i]<s.times[i+1]
            and s.history[i-1][0]<s.history[i][0]>s.history[i+1][0]
            and sum(row[0]==s.history[i][0] for row in s.history)==1
            and s.rows[i-1][5]==s.rows[i][5]==s.rows[i+1][5])


def _same_prefix(base,other):
    n = len(base.times)
    return (len(other.times)>n and other.times[:n]==base.times
            and all(r[0]==s[0] for r,s in zip(base.history,other.history)))


def peak(base,other,field,limits,*,reference="原运行"):
    a,b = _peak_index(base),_peak_index(other)
    p,q = base.history[a][0],other.history[b][0]
    message = (f"保存帧最大值：{reference} {p:.7g} N（{base.times[a]:.7g} s），"
               f"对照 {q:.7g} N（{other.times[b]:.7g} s）。")
    if field=="time.t_end":
        if not _same_prefix(base,other):
            return _missing(message+" 延长段之前的保存时刻或张力未与原运行对齐。")
        if _interior(other,b):
            return _item("measured",message+" 原时段一致，延长后观察到上升再回落。",
                         "用相同时间窗加密输出，复核峰高与峰时。")
    elif base.times[-1]!=other.times[-1]:
        return _missing(message+" 时间窗不同。")
    if b==len(other.times)-1 and q>other.history[b-1][0]:
        return _missing(message+" 末帧仍在上升，尚未观察到完整波峰。",
                        "确认后续边界与加载，再延长时长，直到观察到回落。",
                        continue_axis="extend" if field=="time.t_end" else None)
    if not _interior(other,b) or not _interior(base,a):
        return _missing(message+" 最大值在边界、事件附近或没有唯一峰时。","检查初始加载及事件两侧，局部加密保存帧。")
    height,shift = abs(q-p),abs(other.times[b]-base.times[a])
    return _judge("peak",dict(difference_N=height,shift_s=shift),limits,
                  message+f" 峰高差 {height:.7g} N，峰时差 {shift:.7g} s。",
                  "用相同时间窗进一步减小步长，核对两个最大值是否属于同一波峰。")


def steady(base,other,run,field,limits):
    width = (base.times[-1]-base.times[0])/5
    end = other.times[-1]
    # The adjacent windows share one boundary sample. Never interpolate across a topology event.
    cuts = [min(range(len(other.times)),key=lambda i:abs(other.times[i]-(end-j*width))) for j in (2,1,0)]
    first,middle,last = cuts
    times = other.times
    if (min(middle-first,last-middle)<2 or last!=len(times)-1 or
            any(not math.isclose(times[b]-times[a],width,rel_tol=1e-5,abs_tol=1e-10)
                for a,b in zip(cuts,cuts[1:])) or
            (field=="time.t_end" and times[first]<base.times[-1]-1e-10) or
            any(times[i]<=times[i-1] for i in range(first+1,last+1)) or
            other.rows[first][5]!=other.rows[last][5]):
        return _missing("没有两个完整的等宽连续尾窗，或窗口内有拓扑事件。",
                        f"在最后一次事件后至少保留 {2*width:.7g} s，按窗口边界加密输出。")
    speeds = []
    for i,frame in enumerate(other.read(run,first,last-first+1),first):
        values = [node.get("speed") for node in frame["points"]]
        if (frame["time_s"]!=times[i] or not values or len(values)!=other.rows[i][4]
                or not all(analysis.numeric(v) and v>=0 for v in values)):
            return _missing("缺少完整的全缆节点速度，不能用末端速度代替。","补齐各节点速度时程后复查。")
        speeds.append(max(values))
    if len(speeds)!=last-first+1:
        return _missing("尾窗节点时程不完整。")
    windows,lines = [],[]
    for a,b in zip(cuts,cuts[1:]):
        tension = [r[0] for r in other.history[a:b+1]]
        spread = max(tension)-min(tension)
        drift = math.dist(other.history[a][1:4],other.history[b][1:4])
        speed = max(speeds[a-first:b-first+1])
        windows.append(dict(start_s=times[a],end_s=times[b],range_N=spread,drift_m=drift,speed_m_s=speed))
        lines.append(f"{times[a]:.7g}–{times[b]:.7g} s：张力极差 {spread:.6g} N，"
                     f"末端净位移 {drift:.6g} m，全缆最大节点速度 {speed:.6g} m/s。")
    metrics = {k:max(w[k] for w in windows) for k in CRITERIA["steady"]}
    return _judge("steady",metrics,limits," ".join(lines),
                  "确认三个稳态上限，延长观察，连续两窗均满足才通过。",windows=windows)


def mesh(base,groups,limits):
    indices = [base]+[s for _,s in groups]
    counts = [s.rows[0][4]-1 for s in indices]
    if (any(s.times!=base.times or any(r[4]!=n+1 or r[5]!=s.rows[0][5] for r in s.rows)
            for s,n in zip(indices,counts)) or any(a>=b for a,b in zip(counts,counts[1:]))
            or counts[1:]!=[v["segments"] for v,_ in groups]):
        return _missing("网格段数或保存时刻未对齐，不能比较最大值。")
    maxima = [_peak_index(s) for s in indices]
    peaks = [s.history[i][0] for s,i in zip(indices,maxima)]
    if min(peaks)<=0:
        return _missing("存在没有正张力的网格，不能据此判断受拉峰值收敛。")
    differences = [abs(a-b) for a,b in zip(peaks,peaks[1:])]
    details = dict(segments=counts,peaks_N=peaks,peak_times_s=[s.times[i] for s,i in zip(indices,maxima)],
                   differences_N=differences)
    line = "同窗最大值："+" → ".join(f"{n} 段 {p:.7g} N（{t:.7g} s）"
            for n,p,t in zip(counts,peaks,details["peak_times_s"]))+"。相邻差："+" → ".join(
            f"{d:.7g} N" for d in differences)+"。"
    if any(not _interior(s,i) for s,i in zip(indices,maxima)):
        line += " 仅比较时间窗内最大值，不能推断完整波峰。"
    if len(differences)<2:
        return _missing(line+" 只有两档，无法判断差值趋势。","补充第三档网格，保持时间步和保存时刻不变。",
                        continue_axis="grid",**details)
    decreasing = differences[1]<differences[0] or differences==[0,0]
    if not decreasing:
        if limits and differences[-1]>limits["difference_N"]:
            return _judge("mesh",dict(difference_N=differences[-1]),limits,line+" 相邻差未缩小。",
                          "先核查最大值的位置，再加密网格或单独减小时间步。",**details)
        return _missing(line+" 相邻差没有缩小，未显示收敛趋势。","先核查最大值的位置，再加密网格或单独减小时间步。",**details)
    trend = " 三档读数相同。" if not differences[0] else " 差值缩小，有收敛趋势。"
    return _judge("mesh",dict(difference_N=differences[-1]),limits,line+trend,
                  "确定最细两档的差值上限，必要时补充更细网格。",**details)


def signature(meta):
    return storage.digest(json.dumps(meta,sort_keys=True,allow_nan=False).encode())


def _approved(service,batch):
    tag = batch["verification"]
    plan = mysql_plans.read(service.identity,tag["plan_id"])
    spec = plan["recipe"]
    linked = plan["receipt"]["batch"]
    if (plan["decision"]!="approve" or spec["skill"]!=mysql_plans.VERIFICATION
            or spec["source"]["run_id"]!=tag["run_id"] or plan["task_id"]!=batch["task_id"]
            or batch["sources"]!=[spec["base"]]
            or any(batch[k]!=linked[k] for k in ("batch_id","digest","verification"))
            or len(batch["rows"])!=len(linked["rows"]) or len(batch["rows"])!=len(spec["variants"])
            or any(row[k]!=saved[k] for row,saved in zip(batch["rows"],linked["rows"])
                   for k in ("case_id","revision_id","run_id","step_id","values"))):
        raise storage.Conflict("批次与批准记录不一致")
    ref = spec["source"]
    meta = service.run_input_metadata(ref["project"],ref["case_id"],ref["revision_id"],ref["run_id"])
    if "source_signature" in spec and spec["source_signature"]!=signature(meta):
        raise storage.Conflict("原始运行发布记录已变更")
    validate_limits(spec["variants"],spec.get("limits",{}))
    return spec


def _assess(key,spec,base,series,earlier):
    selected = [(v,record) for v,record in zip(spec["variants"],series) if TITLES[key] in v["targets"]]
    if not selected:
        return _item("omitted","本次没有该主题的可用对照组。","请核对原建议和批准范围。")
    if not all(record and record[2]==spec["solver_build"] for _,record in selected):
        return _missing("对照组缺失、失败或求解器不一致。")
    limits = spec.get("limits",{}).get(key,{})
    if key=="mesh":
        grids = [(v,r[0]) for v,r in earlier+selected if v["field"]=="geometry.ds"]
        grids.sort(key=lambda pair:pair[0]["segments"])
        return mesh(grids[-3][1] if len(grids)>=3 else base,grids[-2:],limits)
    variant,(other,run,_) = selected[0]
    if len(selected)!=1 or other.times[0]!=base.times[0]:
        return _missing("无法确定同一起点的独立对照。")
    prior = [r[0] for v,r in earlier if v["field"]==variant["field"]]
    previous = prior[-1] if prior else base
    if key=="peak":
        return peak(previous,other,variant["field"],limits,reference="上一轮" if prior else "原运行")
    if variant["field"]=="time.t_end" and not _same_prefix(previous,other):
        return _missing("延长前后的重叠时段不一致，先核对保存时刻与张力。")
    return steady(base,other,run,variant["field"],limits)


def review(service,batch,records,read_source,step=None):
    """Only the submitting account can add an authorized baseline to a batch report."""
    if not mysql_plans.enabled() or not service.identity:
        return []
    try:
        spec = _approved(service,batch)
        source = spec["source"]
        read_source(service,source,records)
        base,_,build = records[source["run_id"]]
        if build!=spec["solver_build"] or base.times[0]!=0:
            raise ValueError("基准版本或起始时刻不一致")
        earlier = []
        for pinned in spec.get("chain",{}).get("prior",[]):
            ref = pinned["ref"]
            meta = service.run_input_metadata(ref["project"],ref["case_id"],ref["revision_id"],ref["run_id"])
            if signature(meta)!=pinned["signature"]:
                raise storage.Conflict("历史对照记录已变更")
            if any(v["field"]==pinned["variant"]["field"] for v in spec["variants"]):
                read_source(service,ref,records)
                record = records[ref["run_id"]]
                if record[2]!=build:
                    raise storage.Conflict("历史对照求解器不一致")
                earlier.append((pinned["variant"],record))
    except (AccessDenied,FileNotFoundError,ValueError,KeyError,TypeError,storage.Conflict):
        return [dict(_missing("无法核实原运行、审批记录或访问权限，不作跨运行判读。"),title="原运行核对",topic="source")]
    series = [records.get(row.get("run_id")) for row in batch["rows"]]
    items = []
    for key in spec["topics"]:
        if "chain" in spec and not any(TITLES[key] in o["targets"] for o in spec["options"]):
            continue
        try:
            result = _assess(key,spec,base,series,earlier)
        except (FileNotFoundError,ValueError,IndexError,KeyError,TypeError,storage.Conflict):
            result = _missing("保存帧或对照参数未通过核对。")
        items.append(dict(result,topic=key,title=TITLES[key]))
    if (step is not None and spec.get("round_policy")==verification_rounds.POLICY
            and batch.get("status")=="completed" and all(series)):
        step.update(verification_rounds.recommend(spec,items))
    return items
