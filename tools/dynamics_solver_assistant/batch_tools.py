"""OpenCode may propose a batch. Only the authenticated host can submit it."""
from dynamics_solver_agent import batch_workflow
from dynamics_solver_backend import batch_inputs

from .local import require
from .modeling import NAME, Blocked, check, digest
from .workbench_mcp import select, tool


AXIS = dict(type="object", additionalProperties=False, required=["key", "values"], properties=dict(
    key=dict(type="string", enum=sorted(batch_workflow.AXES),
             description="网格尺寸 geometry.ds，时间步 time.dt，来流 X/Y/Z 分别用 environment.water.current.velocity.0/1/2"),
    values=dict(type="array", items=dict(type="number"), uniqueItems=True, minItems=1, maxItems=batch_inputs.LIMIT)))
TOOLS = [
    tool("propose_scan", "提议扫描页面当前已保存工况，给出1至3个参数的全部SI取值，笛卡尔积最多32组。"
         "来流必须明确方向。确认后创建独立结果工程并自动分析。", ["axes"],
         axes=dict(type="array", items=AXIS, minItems=1, maxItems=3)),
    tool("propose_batch", "提议批量计算当前工程已保存工况的最新版本。明确要求全部时只传 all_saved=true；"
         "点名时只传 case_names 完整名称列表。不含参数扫描。最多32组，确认后自动分析。",
         all_saved=dict(type="boolean", enum=[True]),
         case_names=dict(type="array",items=NAME,uniqueItems=True,minItems=1,maxItems=batch_inputs.LIMIT)),
    tool("batch_results", "仅查询本对话已批准的扫描或批量计算，终态返回缆口张力峰值和分组对比。"
         "不用于页面关联的任务或持续跟踪，后者用 attached_task。"
         "默认最近批准的批次，可从 current 获取先前批次的 batch_id。",
         batch_id=dict(type="string",pattern="^[0-9a-f]{32}$")),
]
for proposal in TOOLS[:2]:
    proposal.annotations.readOnlyHint = proposal.annotations.idempotentHint = False

PROPOSALS = {t.name for t in TOOLS[:2]}
ACTIVE = ("queued","running","cancelling")


def _sources(page, cases, scan, args):
    if scan:
        check(set(args)=={"axes"} and batch_workflow.valid_groups(args["axes"]),
              "需 1 至 3 个不同参数，各档数值不可重复，最多 32 个组合。")
        check(page.get("revision_id") and page["revision_id"]==page.get("head_revision_id")
              and "display" not in page, "请在建模页打开已保存的最新基准版本。")
        rows = [r for r in cases if r["case_id"]==page["case_id"] and r["revision_id"]==page["revision_id"]]
    elif set(args)=={"all_saved"} and args["all_saved"] is True:
        rows = cases
    else:
        names = args.get("case_names")
        check(set(args)=={"case_names"} and isinstance(names,list) and 1<=len(names)<=batch_inputs.LIMIT
              and all(isinstance(n,str) and n.strip() for n in names) and len(set(names))==len(names),
              "请点名不同工况，或明确是否计算全部已保存工况。")
        rows = []
        for name in names:
            matches = [r for r in cases if r["name"]==name]
            check(len(matches)==1, "当前工程内工况未保存、不存在或重名，请核对。")
            rows.append(matches[0])
    check(1<=len(rows)<=batch_inputs.LIMIT, "请选择当前工程内 1 至 32 个已保存工况。")
    return rows


def prepare(bridge, name, args):
    page = bridge.page
    check(page and isinstance(args,dict), "请先选择工程。")
    check("unsaved_parameters" not in page and not bridge.dirty, "草稿尚未保存，请先保存或放弃修改。")
    pid = page["project_id"]
    grant = bridge._access(pid,"run")
    service = bridge.batch_service
    scan = name=="propose_scan"
    cases = [r for r in service.list_cases(pid) if r.get("revision_id")]
    rows = _sources(page,cases,scan,args)
    refs = [select(r,"case_id","revision_id") for r in rows]
    body = dict(mode="scan" if scan else "cases", sources=refs)
    if scan:
        body["axes"] = args["axes"]
    try:
        # Use the same mesh/load rebinding and solver validation as a manual batch.
        groups, plans, revision, pinned = batch_inputs.prepare(service,body)
    except ValueError as exc:
        raise Blocked("批次未通过工作台校验，请核对参数范围、组合和载荷绑定。") from exc
    check(all(r["project_id"]==pid for r in pinned), "所有来源必须属于当前工程。")
    # get_revision verifies the referenced files. Bind their checksums, not the file payloads.
    versions = [revision] if scan else (service.get_revision(**ref) for ref in refs)
    inputs = [digest(select(v,"config","editor","assets")) for v in versions]
    preview = dict(project=dict(project_id=pid,name=page["project_name"]),
                   mode=body["mode"],sources=[select(r,"case_id","revision_id","name") for r in rows],
                   groups=[select(g,"name","note","values") for g in groups])
    return dict(action=name, preview=preview, body=body, grant=grant, page_binding=bridge.binding,
                inputs_digest=digest([inputs,plans]))


def commit(bridge,plan,request):
    body = plan["body"]
    scan = body["mode"]=="scan"
    name = ("参数扫描" if scan else "批量计算")+" · OpenCode "+digest(request)[:8]
    batch = bridge._api("batches",dict(body,name=name,request_id=request),202)
    require(batch["sources"]==body["sources"] and batch["mode"]==body["mode"] and
            batch.get("axes")==body.get("axes") and batch.get("task_id") and
            len(batch["rows"])==len(plan["preview"]["groups"]), "批次回执不匹配")
    pid = plan["preview"]["project"]["project_id"]
    if scan:
        # This new results project is the sole permitted change in the chat's authorization scope.
        tag, previous = bridge._initial
        created = batch["project_id"]
        expected = (tag, previous | {created})
        require(created not in previous and bridge._scope()==expected and
                bridge._api("projects/"+created+"/access")["role"]=="owner", "扫描结果工程不符")
        bridge._initial = expected
    receipt = dict(select(batch,"batch_id","task_id","name","mode","project_id"),
                   source_project_id=pid, groups=len(batch["rows"]))
    bridge.batches[receipt["batch_id"]] = receipt
    return receipt.copy()


def results(bridge,args):
    try:
        check(not bridge.stopped and bridge.active() and
              isinstance(args,dict) and not args.keys()-{"batch_id"}, "请核对会话授权与批次参数。")
        check(bridge.batches, "本对话暂无已批准批次。" +
              ("页面已有任务，查询该任务请用 attached_task。" if (bridge.page or {}).get("attached_task_id") else ""))
        bid = args.get("batch_id",next(reversed(bridge.batches)))
        check(isinstance(bid,str) and bid in bridge.batches, "仅可查询本对话已提交的批次。")
        ref = bridge.batches[bid]
        check(bridge.page.get("project_id") in (ref["source_project_id"],ref.get("project_id","")),
              "请回到批次来源或结果工程。")
        bridge._access(ref["source_project_id"],"read")
        path = "batches/"+bid
        batch = bridge._api(path)
        check(batch["batch_id"]==bid and batch["task_id"]==ref["task_id"] and len(batch["rows"])==ref["groups"],
              "批次身份不匹配。")
        out = dict(ref,status=batch["status"],completed=sum(r["status"]=="completed" for r in batch["rows"]))
        if batch["status"] in ACTIVE:
            return dict(out,rows=[dict(select(r,"name","status"),fraction=(r.get("progress") or {}).get("fraction"))
                                  for r in batch["rows"]])
        report = bridge._api(path+"/report")
        check(report["batch_id"]==bid, "报告批次不匹配。")
        fields = ("number","name","status","values","peak","peak_s","boundary","final","tip_z","frames","delta")
        return dict(out,summary=report["summary"],axes=report["axes"],contrasts=report["contrasts"],
                    rows=[select(r,*fields) for r in report["rows"]], sampling="saved_frames")
    except Blocked as exc:
        return dict(state="blocked",reason=str(exc))
