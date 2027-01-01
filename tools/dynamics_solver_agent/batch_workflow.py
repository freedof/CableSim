"""Batch proposals use saved revisions, not the model's choice of file or destination."""
import re

from dynamics_solver_backend import AccessDenied, storage
from . import experience, tool_policy
from .planner import PARAMETERS, PlanError, number


FLOW = "environment.water.current.velocity"
AXES = {k:v for k,v in PARAMETERS.items() if k.startswith("line.") or k in
        ("time.dt","time.t_end","geometry.ds","geometry.line_length","environment.water.rho")}
AXES.update({FLOW+"."+str(i):"m/s" for i in range(3)})
AXES.update({"line.damping_per_length":"N s/m2","topology.payout_retrieval.speed":"m/s",
             "contact.normal.stiffness":"N/m","contact.normal.damping":"N s/m",
             "contact.normal.stiffness_per_length":"N/m2","contact.normal.damping_per_length":"N s/m2",
             "contact.friction.static_coefficient":"1","contact.friction.dynamic_coefficient":"1"})


def intent(text):
    if not isinstance(text,str) or len(text)>2000:
        return None
    if not tool_policy.BATCH.search(text):
        return None
    if (tool_policy.read_only(text) or tool_policy.intent(text)
            or re.search(r"导出|下载|另存|打包|只出|仅出|已有结果|已完成|(?:计算|求解|运行|跑)(?:过|结果|记录|历史)|无需|不需要|别再|不跑",text)
            or re.search(r"如何|怎么|是否|什么|能否|[?？]|不要|禁止|不用|暂不|只看|只需|只生成|仅生成|别跑|取消|中止|停止|重试|查看|查询|分析已有|"
                         r"不(?:再|要|用|做)?(?:执行|计算|运行|提交|求解|扫描)|已有批次|批次记录|批量计算结果",text)):
        return None
    if not re.search(r"计算|跑|求解|运行|执行|提交|扫描|扫参",text):
        return None
    return "scan" if re.search("扫描|扫参",text) else "cases"


def build(data, access, *, study=None, selected_kind=None):
    request = data.get("request")
    kind = "scan" if study else selected_kind or intent(request)
    project = data.get("project")
    if (set(data)!={"version","mode","request","stream","project","batch"} or data["mode"]!="plan"
            or type(data["stream"]) is not bool or not kind or not project or project=="legacy"):
        raise PlanError("批量规划需要已保存的工程和明确的计算请求")
    permissions = access(project)
    if "run" not in permissions or kind=="scan" and "write" not in permissions:
        raise AccessDenied("当前用户无权提交该批次")
    sources = access(project,batch=(kind,data["batch"],request))
    # IDs, file paths, names and input hashes never enter the model context.
    spec = dict(mode=kind,sources=len(sources),limit=32)
    if kind=="scan":
        spec.update(axis_units=AXES,flow_components=["X","Y","Z"])
    ctx = dict(request=request,scope="normal",phase="批量计算",running=False,dirty=False,
               available_tools=["run_batch"],allowed_actions=["run_batch"],basis=dict(skills=[]),batch=spec)
    built = dict(outbound=ctx,batch=sources,skills=[],reference=None,copy=False)
    if study:
        built["engineering_study"] = study
    return built


def resolve(work, project, kind, options, request):
    if not isinstance(options,dict) or set(options)-{"base","mentions"}:
        raise PlanError("批量来源格式不正确")
    if options.get("mentions") is not None:
        refs = options["mentions"]
        experience.resolve(work,project,refs)
        if any(r["kind"]!="case" for r in refs):
            raise PlanError("请选择已保存工况，不要引用运行或节点")
        if kind=="scan" and len(refs)!=1:
            raise PlanError("参数扫描只能使用一个基准工况")
    elif kind=="scan":
        base = options.get("base")
        if not isinstance(base,dict) or set(base)!={"case_id","revision_id"}:
            raise PlanError("请先保存当前工况，或引用一个已保存的工况版本")
        refs = [base]
    else:
        if not re.search("所有|全部|每个|各个|全选",request):
            raise PlanError("请用 @ 选择要计算的工况，或明确指定当前工程全部已保存工况")
        # The first row is the report's delta baseline. Match the workbench's
        # "select all" order, not the random identifier of each saved case.
        refs = [r for r in work.list_cases(project) if r.get("revision_id")]
    if not 1<=len(refs)<=32 or len({r["case_id"] for r in refs})!=len(refs):
        raise PlanError("批量计算需 1 至 32 个不同的已保存工况")
    rows = []
    for ref in refs:
        cid,rid = storage.checked_id(ref["case_id"]),storage.checked_id(ref["revision_id"])
        meta = work.get_case(cid)
        if meta.get("project_id")!=project:
            raise AccessDenied("工况不在指定工程")
        if not options.get("mentions") and meta.get("revision_id")!=rid:
            raise PlanError("工况版本已改变，请重新打开并确认")
        saved = experience.inspect(work,dict(project=project,source=dict(kind="case",case_id=cid,revision_id=rid)))
        rows.append(dict(case_id=cid,revision_id=rid,name=meta["name"],digest=saved["ref"]["digest"]))
    return rows


def validate_axes(ctx, axes):
    spec = ctx.get("batch",{})
    if spec.get("mode")=="cases":
        return axes==[]
    if spec.get("mode")!="scan" or not valid_groups(axes):
        return False
    if any(a["key"].startswith(FLOW+".") for a in axes) and not re.search(r"[xyzXYZ]|方向|分量",ctx["request"]):
        raise PlanError("请明确指定要扫描的来流分量（X、Y 或 Z）")
    return True


def valid_groups(axes):
    if not isinstance(axes,list) or not 1<=len(axes)<=3:
        return False
    count,seen = 1,set()
    for axis in axes:
        if not isinstance(axis,dict) or set(axis)!={"key","values"}:
            return False
        key, values = axis["key"],axis["values"]
        if (not isinstance(key,str) or key not in AXES or key in seen or not isinstance(values,list)
                or not values or len(values)*count>32 or not all(map(number,values))
                or len(set(values))!=len(values)):
            return False
        seen.add(key)
        count *= len(values)
    return True
