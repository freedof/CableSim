"""Engineering evidence and separately approved verification, pinned to the open run."""
from dynamics_solver_agent import result_review, study_tools, verification_jobs, verification_study
from dynamics_solver_backend import mysql_plans

from . import result_tools
from .modeling import check
from .workbench_mcp import select, tool


TOPIC = dict(type="string", enum=["peak", "steady", "mesh"])
PROPOSAL = "propose_verification"
TOOLS = [
    tool("diagnose_result", "复核当前结果：异常、失张、保存帧覆盖和峰值完整性。不改变工况。"),
    tool("trace_tension", "询问缆口张力峰值成因、初始缆形、突变或湿重与张力的关系时使用。"
         "分别核对峰值与变化最大的一对相邻帧。frame_number 与界面一致，从1开始。默认全程。",
         window_s=dict(type="array", items=dict(type="number", minimum=0), minItems=2, maxItems=2)),
    tool("verification_status", "查询当前运行：history 历史，report 已完成综合报告，plan 自动判断下一步。"
         "只读；仅 report 可选 topic。", ["mode"],
         mode=dict(enum=["plan","history","report"]), topic=TOPIC),
    tool(PROPOSAL, "为当前结果拟定待审验证。首次填 topics：峰值 peak、稳态 steady、网格 mesh，"
         "只列用户指定主题。沿已有报告继续只填 followup=true。不能批准、计算或指定任意参数。",
         topics=dict(type="array",items=TOPIC,minItems=1,maxItems=3,uniqueItems=True),
         followup=dict(type="boolean")),
]
READS = {item.name for item in TOOLS[:-1]}
TOOLS[-1].annotations.readOnlyHint = TOOLS[-1].annotations.idempotentHint = False


def source(bridge):
    page, _ = result_tools._target(bridge)
    return dict(project=page["project_id"], **select(page["run"], "case_id","revision_id","run_id"))


def evidence_answer(run, name, result):
    """Render run-bound evidence, never a model paraphrase of forces or causes."""
    if name == "diagnose_result":
        return "\n".join([result["summary"],*(f["evidence"]+f["check"] for f in result["findings"]),
                          result["next_check"]])
    info = result["evidence"]
    first = run.get("first_frame", {})
    params = run.get("parameters", {})
    lines = []
    if first:
        def xyz(key):
            return "("+", ".join(f"{n:.7g}" for n in first[key])+") m"
        shape = "各节点竖直向下排列，" if first.get("vertical_down") else ""
        line = f'本次运行首帧（{first["time_s"]:.9g} s）：{shape}拖点 {xyz("tow_m")}，末端 {xyz("end_m")}。'
        if first.get("first_edge_N") is not None:
            line += f'首单元张力 {first["first_edge_N"]:.9g} N。'
        lines.append(line)
    lines.append(result["text"])
    peak = info["peak"]
    if peak["time_s"] in info.get("saved_range_s",info["window_s"]):
        lines.append("最大值在所选时间窗的首帧或末帧，不能确认已捕获完整波峰。")
    if first.get("first_edge_N")==0 and peak["tension_N"]>0 and info["window_s"][0]==first["time_s"]:
        lines.append("首单元由零张力转为受拉，启动过程可能影响峰值。建议对照静力平衡初态，不能据此认定唯一原因。")
    velocity=params.get("environment.water.current.velocity")
    if params.get("environment.water.current.kind")=="constant" and velocity and any(velocity):
        lines.append("本次有来流，整缆湿重不能直接当作静平衡缆口张力，也不能据此忽略水流影响。可保持其余条件不变，另做静水对照。")
    if params.get("boundary.tow_point.motion.kind")=="platform-pose":
        lines.append("已给定平台运动。可固定平台初始位姿做对照，区分平台运动与缆自身启动响应。")
    lines.append("仅据保存帧不能确定帧间峰值、数值收敛或实缆载荷。")
    return "\n".join(lines)


def read(bridge, name, args):
    ref, service = source(bridge), bridge.batch_service
    if name == "diagnose_result":
        check(not args, "仅诊断当前运行。")
        return result_review.local(service,ref)
    if name == "trace_tension":
        result = study_tools.inspect(service,ref,"study.trace",args)
        for position in ("before","after","peak"):
            row = result["evidence"][position]
            row["frame_number"] = row.pop("frame")+1
        return result
    mode = args["mode"]
    check(mode in ("history","report","plan") and set(args) <= {"mode","topic"}, "请核对查询类型。")
    check(mysql_plans.enabled() or mode == "plan", "当前环境未启用后台验证计划。")
    if not mysql_plans.enabled():
        result = study_tools.plan_first(*result_review.bound_run(service,ref))
    else:
        result = study_tools.inspect(service,ref,"study."+mode,select(args,"topic"))
    return select(result,"text","stage","topics","findings","progress")


def prepare(bridge,args):
    ref, service = source(bridge), bridge.batch_service
    pid, cid = ref["project"], ref["case_id"]
    grant = bridge._access(pid,"run")
    bridge._access(pid,"write")
    check(mysql_plans.enabled() and service.pool, "需要启用后台计划与计算池。")
    check(service.get_case(cid)["revision_id"] == ref["revision_id"] and
          "unsaved_parameters" not in bridge.page, "请打开最新已保存版本对应的结果。")
    if args == {"followup": True}:
        result = study_tools.inspect(service,ref,"study.plan",{})
        check(result.get("stage") == "followup", "没有唯一可追加的验证轮次，请先查询验证历史。")
        data = dict(parent=result["followup"])
    else:
        check(set(args) == {"topics"}, "首次验证和追加轮次不能混合。")
        check(not mysql_plans.verification_roots(service.identity,ref),
              "已有验证计划，请查看历史或继续原方案，不重复新建。")
        options = dict(verify=args["topics"])
        result = verification_study.generate(*result_review.bound_run(service,ref),options)
        check(result["comparisons"], result["text"])
        data = dict(options=options,study=result)
    view = dict(project=dict(project_id=pid,name=bridge.page["project_name"]),
                case=dict(case_id=cid,name=bridge.page["case_name"]),base_revision=ref["revision_id"],
                run_id=ref["run_id"],verification=result["text"])
    return dict(action=PROPOSAL,page_binding=bridge.binding,grant=grant,ref=ref,preview=view,**data)


def commit(bridge,plan,owner):
    service = bridge.batch_service
    if "parent" in plan:
        parent = plan["parent"]
        previous = mysql_plans.read(service.identity,parent["plan_id"])
        row = verification_jobs.followup(service,previous,dict(digest=parent["digest"]))
    else:
        ticket = verification_jobs.offer(owner,service,plan["ref"],plan["options"],plan["study"],require_new=True)
        check(ticket, "验证条件或权限已变化。")
        row = verification_jobs.preview(owner,service,ticket)
    return dict(study_id=row["plan_id"])
