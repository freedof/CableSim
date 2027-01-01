"""F20-17a: derive non-executable comparisons from one published result."""
from copy import deepcopy
import math

from dynamics_solver_backend import AccessDenied, playback, storage
from dynamics_solver_backend.verification_assessment import TITLES
from . import mesh_study
from .planner import PlanError


HELP = ('只读诊断当前运行和设计验证方案。普通异常诊断、失张、判断波峰是否完整或列优先复核项仅返回 '
        '{"tool":"review_tension"}。要求设计、安排对照或给出验证方案（不执行）时返回 '
        '{"tool":"review_tension","arguments":{"verify":["peak","steady","mesh"]}}，'
        '只列明确要求的主题：peak 缆口张力峰值可信度，steady 是否稳定或需要算多久，mesh 网格收敛性。'
        '仅支持基于当前结果推荐默认方案，要求指定新参数、预算、容差或其他主题时先澄清。'
        '仅查询张力数值用 get_tension_history，当前帧用 get_result。')


def topics(args):
    requested = args.get("verify") if isinstance(args,dict) else None
    if (not isinstance(requested,list) or set(args)!={"verify"} or not 1<=len(requested)<=len(TITLES)
            or not all(isinstance(k,str) and k in TITLES for k in requested)
            or len(set(requested))!=len(requested)):
        raise PlanError("只接受张力峰值、稳态判断和网格收敛性的验证主题")
    return requested


def _tail(idx):
    """Two adjacent windows, sharing the boundary frame. Do not interpolate events."""
    t = idx.times
    span = t[-1]-t[0]
    cuts = [min(range(len(t)), key=lambda i:abs(t[i]-(t[-1]-span*q))) for q in (.4,.2)]
    windows = []
    for start,end in zip(cuts,[cuts[1],len(t)-1]):
        if end-start<2 or any(t[i]<=t[i-1] for i in range(start+1,end+1)):
            return []
        rows = idx.history[start:end+1]
        values = [row[0] for row in rows]
        drift = math.dist(rows[0][1:4],rows[-1][1:4])
        speeds = [row[5] for row in rows]
        windows.append(dict(start_s=t[start],end_s=t[end],frames=len(rows),tip_drift_m=drift,
                            tension_range_N=max(values)-min(values),
                            tip_speed_max_m_s=max(speeds) if None not in speeds else None))
    return windows


def _extension_allowed(cfg):
    # Never assume what a winch, moving platform or time series does past the original end.
    boundary = cfg.get("boundary",{})
    motion = boundary.get("tow_point",{}).get("motion",{})
    loads = cfg.get("loads",{})
    return (cfg.get("topology",{}).get("kind")=="fixed-length"
            and boundary.get("kind","fixed")=="fixed" and motion.get("kind","fixed")=="fixed"
            and all(load.get("time_function",{}).get("kind","constant")=="constant"
                    for kind in ("nodal_forces","distributed_forces","spring_dampers")
                    for load in loads.get(kind,[])))


def mesh_variants(revision,idx,targets):
    cfg = revision["config"]
    ds = cfg["geometry"].get("ds")
    if not ds:
        raise PlanError("没有可用的均匀网格尺寸。")
    sizes = [ds,*targets]
    variants = storage.validate(dict(config=cfg,axes=[dict(key="geometry.ds",values=sizes)],
        remesh=revision.get("editor",{}).get("remesh"),meshStudy=True),scan=True)
    grids = mesh_study.verified_grids(revision,variants)
    if len(grids)!=len(sizes) or any(r[4]!=grids[0]["segments"]+1 for r in idx.rows):
        raise PlanError("原运行的节点数与基准网格不符。")
    for variant,g in zip(variants,grids):
        for kind in ("nodal_forces","spring_dampers"):
            old = cfg.get("loads",{}).get(kind,[])
            new = variant["config"].get("loads",{}).get(kind,[])
            if len(old)!=len(new) or any(a["node"]*g["segments"]!=b["node"]*grids[0]["segments"]
                                         for a,b in zip(old,new)):
                raise PlanError("重划会移动载荷或弹簧，请核对材料位置。")
    return variants


def _mesh(revision,idx):
    ds = revision["config"]["geometry"].get("ds")
    if not ds:
        raise PlanError("没有可用的均匀网格尺寸。")
    variants = mesh_variants(revision,idx,[ds/2,ds/4])
    return [{k:v["grid"][k] for k in ("ds_m","actual_m","segments")} for v in variants]


def time_variant(cfg,field,value):
    candidate = deepcopy(cfg)
    block,key = field.split(".")
    candidate[block][key] = value
    storage.validate(candidate)
    return candidate


def _time_change(cfg,field,value):
    time_variant(cfg,field,value)
    block,key = field.split(".")
    return dict(field=field,old=cfg[block][key],value=value)


def _sampling(cfg):
    block = "output" if "history_interval" in cfg.get("output",{}) else "time"
    stride = cfg.get(block,{}).get("history_interval",0)
    if stride>1:
        return _time_change(cfg,block+".history_interval",stride//2 if stride%2==0 else 1)
    if stride==1:
        return _time_change(cfg,"time.dt",cfg["time"]["dt"]/2)
    raise PlanError("请先核对原工况的时程保存间隔。")


def _design(key,revision,idx,report):
    cfg = revision["config"]
    m = report["metrics"]
    flags = {item["code"] for item in report["findings"]}
    if "coverage" in flags:
        raise PlanError("先补齐起始帧与有效时间范围。")
    if key=="mesh":
        grids = _mesh(revision,idx)
        recipe = " → ".join(f"{g['actual_m']:.7g} m（{g['segments']} 段）" for g in grids)
        return dict(grids=grids,changes=[dict(field="geometry.ds",old=grids[0]["ds_m"],value=g["ds_m"])
                                        for g in grids[1:]],
                    basis="实际间距与单元数："+recipe+"。保持步长、保存时刻和载荷的材料位置不变。",
                    compare="用同一求解器版本、同一时间窗比较三档缆口张力最大值和出现时刻。"
                            "比较粗中、中细两档的绝对差，差值缩小只说明有收敛趋势。"+
                            ("末帧仍在上升，先区分窗口最大值与完整波峰。" if "terminal_max" in flags else ""))
    if key=="peak":
        if m["peak_N"]<=0:
            raise PlanError("未观察到正张力峰，请先核对受拉状态和读数符号。")
        if "terminal_max" not in flags:
            change = _sampling(cfg)
            method = ("保持步长，仅加密保存帧。" if change["field"]!="time.dt" else
                      "当前已经逐步输出，时间步减半，同一时刻另作对照。")
            return dict(changes=[change],basis=("首帧最大，先检查初始预张力和加载。" if "initial_max" in flags else
                        "现有读数不能排除帧间漏峰。")+method,
                        compare="比较相同时间窗内的峰高差、峰时差；同刻事件前后分开，不能把阶跃当成振动。")
        item = dict(basis="末帧仍在上升，尚未观察到回落。",
                    compare="先核对重叠时段，再找首次上升后回落的局部峰，记录峰高和峰时；仍在上涨则证据不足。")
    else:
        windows = _tail(idx)
        if not windows:
            return dict(changes=[_sampling(cfg)],basis="尾段采样不足或存在同刻记录，先加密输出并分开事件两侧。",
                        compare="在事件后选两个连续窗口，比较张力极差、末端净位移和速度。")
        parts = []
        for w in windows:
            speed = w["tip_speed_max_m_s"]
            parts.append(f"{w['start_s']:.7g} 至 {w['end_s']:.7g} s：缆口张力极差 {w['tension_range_N']:.6g} N，"
                         f"末端净位移 {w['tip_drift_m']:.6g} m，"+
                         (f"末端最大速度 {speed:.6g} m/s" if speed is not None else "末端速度缺项"))
        item = dict(windows=windows,basis="；".join(parts)+"。",
                    compare="保持原窗口宽度，在延长段连续对比张力极差、末端净位移和速度，另查全缆最大速度。"
                            "需持续满足指定容差，不能仅凭末端不动认定整缆稳态。")
    if not _extension_allowed(cfg):
        return dict(item,blocked="先确认延长段的运动、载荷与收放计划，不自动外推。",changes=[])
    return dict(item,changes=[_time_change(cfg,"time.t_end",2*cfg["time"]["t_end"])])


def generate(revision,run,report,args):
    requested = topics(args)
    cfg = revision["config"]
    metrics = report.get("metrics")
    idx = playback.indexed(run) if metrics else None
    lines = ["验证方案 · 仅建议，未提交计算",report["summary"]]
    if metrics:
        lines.append(f"原时长 {metrics['end_s']:.7g} s，时间步 {cfg['time']['dt']:.7g} s。")
    proposals,changes = [],[]
    labels = {"geometry.ds":"网格尺寸 (m)","time.t_end":"总时长 (s)","time.dt":"时间步 (s)",
              "output.history_interval":"保存间隔 (步)","time.history_interval":"保存间隔 (步)"}
    for key in requested:
        try:
            item = (_design(key,revision,idx,report) if metrics else
                    dict(changes=[],blocked=report["next_check"]))
        except (AccessDenied,storage.Conflict):
            raise
        except PlanError as exc:
            item = dict(changes=[],blocked=str(exc))
        except ValueError:
            item = dict(changes=[],blocked=("当前网格重划未通过校验，请核对定长均匀网格和材料绑定。"
                          if key=="mesh" else "候选时间配置未通过校验，请检查输入与时间范围。"))
        lines.append("\n"+TITLES[key]+"："+item.get("basis",""))
        if item.get("blocked"):
            lines.append("待核对："+item["blocked"])
        numbers = []
        for change in item.pop("changes"):
            if change not in changes:
                changes.append(change)
            n = changes.index(change)+1
            numbers.append(n)
            lines.append(f"对照 {n} · {labels[change['field']]}：{change['old']:.7g} → {change['value']:.7g}")
        if "compare" in item:
            lines.append(item["compare"])
        proposals.append(dict(item,topic=key,comparisons=numbers))
    lines.append(f"\n复用当前运行，去重后建议新增 {len(changes)} 组独立对照，不交叉组合。"
                 "未设置合格线；实际修改和计算须另行审批。")
    return dict(preview_only=True,proposals=proposals,comparisons=changes,text="\n".join(lines))
