"""Read receipts and controlled operations for the project or task open in this tab."""
from dynamics_solver_agent import task_commands
from dynamics_solver_agent.planner import PlanError

from .modeling import Blocked, check
from .workbench_mcp import select, tool


RETRY = "propose_task_retry"
DIRECT = dict(type="boolean", description="只要查询列表或状态，直接展示结果填 true；还需分析、计算或后续操作填 false。")
TOOLS = [
    tool("workspace_list","列出可见工程及权限、当前工程工况、当前工况版本、工作台模板或页面草稿摘要。"
         "核对多个已保存工况的来流用 flows 并给出工况名称。", ["kind"],
         kind=dict(enum=["projects","cases","versions","templates","draft","flows"]),direct=DIRECT,
         names=dict(type="array",items=dict(type="string",minLength=1,maxLength=160),minItems=1,maxItems=6)),
    tool("attached_task","当前页面关联的任务或批次，含全部子项的状态与失败原因。不会重算或重试。",
         ["mode"],direct=DIRECT,mode=dict(type="string",enum=["status","recover","track"],
                            description="status 仅查询一次；recover 断线后接回原任务；track 持续监视进度并关联到工作台。")),
    tool(RETRY,"仅申请按原输入重试当前关联任务的一个失败项。指定项号从1开始；唯一失败项可省略。",
         step=dict(type="integer",minimum=1)),
]
TOOLS[-1].annotations.readOnlyHint = TOOLS[-1].annotations.idempotentHint = False
READS = {t.name for t in TOOLS[:-1]}


def task(service,pid,tid):
    row = service.get_task(tid)
    check(pid == row["project_id"] or (row["steps"] and all(s["source_project_id"]==pid for s in row["steps"])),
          "当前任务与工程不符。")
    return row


def read(bridge,name,args):
    work, page = bridge.batch_service, bridge.page or {}
    pid, cid = page.get("project_id"),page.get("case_id")
    if name=="attached_task":
        mode = args["mode"]
        tid = page.get("attached_task_id")
        check(tid and mode in ("status","recover","track"),"请先关联目标任务。")
        row = task(work,pid,tid)
        steps = [select(task_commands._pin(s),"number","status","reason") for s in row["steps"]]
        check(len(steps)<=100,"请在任务历史中分组核对。")
        return dict(kind="task",mode=mode,task_id=tid,steps=steps)
    kind = args["kind"]
    check((kind=="flows") == ("names" in args),"仅查询来流时必须提供名称。")
    if kind=="templates":
        rows = [select(r,"name") for r in work.list_templates()]
    elif kind=="projects":
        rows = [dict(**select(r,"name","project_id"),editable="write" in
                     work.project_access(r["project_id"])["permissions"]) for r in work.list_projects()[:50]]
    elif kind=="draft":
        editor = page.get("editor",{})
        check(editor.get("length_m"),"请打开建模草稿。")
        rows = [dict(name=page.get("case_name","当前草稿"),**select(editor,"length_m","elements"))]
    elif kind=="versions":
        check(cid,"请先打开工况。")
        rows = [dict(revision_id=r["revision_id"],latest=r["revision_id"]==page.get("head_revision_id"))
                for r in work.list_revisions(cid)]
        return dict(kind=kind,case_id=cid,items=rows[:50],limit=50,total=len(rows))
    else:
        check(pid and kind in ("cases","flows"),"请先选择工程。")
        cases = work.list_cases(pid)
        if kind=="cases":
            rows = [select(r,"name","case_id","revision_id") for r in cases]
        else:
            rows = []
            for title in args["names"]:
                matches = [c for c in cases if c["name"]==title]
                check(len(matches)==1,"请核对工况名称或同名工况。")
                item = work.get_case(matches[0]["case_id"])
                rev = item.get("revision_id")
                check(rev,"未找到已保存版本。")
                flow = work.get_revision(item["case_id"],rev)["config"]["environment"]["water"]["current"]
                check(flow["kind"] in ("constant","still"),"不是均匀来流，不能简化为单个速度。")
                rows.append(dict(name=title,case_id=item["case_id"],revision_id=rev,velocity=flow["velocity"] if
                                 flow["kind"]=="constant" else [0,0,0]))
    return dict(kind=kind,items=rows[:50],limit=50)


def readout_label(row):
    """Only the workbench renders names, values, task reasons and links."""
    if row.get("kind") == "task":
        if row.get("steps") and row.get("task_id") and row.get("mode") in ("status","track","recover"):
            return "以下是关联任务的逐项状态，未提交新计算。"
        return
    label = dict(projects="可见工程与权限", cases="当前工程的工况", versions="当前工况的保存版本",
                 draft="当前草稿", templates="可用模板", flows="已保存的来流参数").get(row.get("kind"))
    if not label or not isinstance(row.get("items"),list):
        return
    if not row["items"]:
        return f"{label}：暂无记录。"
    if len(row["items"]) == row.get("limit"):
        return f"{label}（最多显示前 {len(row['items'])} 项）："
    return f"{label}："


def prepare(bridge,args):
    page, work = bridge.page or {},bridge.batch_service
    tid = page.get("attached_task_id")
    check(tid and set(args)<={"step"},"请先关联要重试的任务。")
    pid = page["project_id"]
    grant = bridge._access(pid,"run")
    task(work,pid,tid)
    try:
        control = task_commands._control(work,tid,"retry",args.get("step"))
    except PlanError as exc:
        raise Blocked(str(exc)) from exc
    step, = control["steps"]
    preview = dict(project=dict(project_id=pid,name=page["project_name"]),task_id=tid,
                   retry=select(step,"number","status","reason","revision_id","attempt_no","run_id"))
    return dict(action=RETRY,grant=grant,page_binding=bridge.binding,preview=preview,control=control)


def commit(bridge,plan):
    task_commands._apply(bridge.batch_service,plan["control"])
    return dict(retried_task=plan["control"]["task_id"])
