"""Transport adapter for public references and actor-scoped planning turns."""
import os
import re
from urllib.parse import parse_qs, urlparse

from dynamics_solver_agent import context_builder, experience, knowledge, registry, turns, memory_store, memory_lifecycle, memory_recall, task_context
from dynamics_solver_agent import assessment, batch_workflow, capabilities, card_help, knowledge_queries, operation_guard, retrieval, tool_policy, workflow
from dynamics_solver_agent.planner import PlanError
from dynamics_solver_agent import pilot, tool_routing, result_review, verification_study, verification_jobs, study_tools, editor_tools, working_context
from dynamics_solver_agent import file_commands, task_commands, view_commands, model_diagnostics, project_actions, modeling_intent, personal_skills, skill_runner, draft_skills, skill_selection
from dynamics_solver_backend import skill_store
from dynamics_solver_backend import accounts, AccessDenied, storage, mysql_plans, mysql_memory
from dynamics_solver_backend import WorkbenchTools
import task_sse

CACHE = turns.Store()
ROUTER = tool_routing.Router()
RESULT_REVIEWS = result_review.Reviews()
SKILL_PREVIEWS = skill_runner.Previews()
SKILL_SELECTOR = skill_selection.Selector()
DIAGNOSTICS = model_diagnostics.Diagnostics()
TASK_COMMANDS = task_commands.TaskCommands()
VIEW_COMMANDS = view_commands.ViewCommands()
FILE_COMMANDS = file_commands.FileCommands()
PREVIEW_ACTIONS = {
    "file-commands/preview": FILE_COMMANDS.preview,
    "file-commands/interpret": FILE_COMMANDS.interpret,
    "file-commands/check": FILE_COMMANDS.check,
    "view-commands/preview": VIEW_COMMANDS.preview,
    "view-commands/interpret": VIEW_COMMANDS.interpret,
    "view-commands/check": VIEW_COMMANDS.check,
    "task-commands/preview": TASK_COMMANDS.preview,
    "task-commands/interpret": TASK_COMMANDS.interpret,
    "task-commands/confirm": TASK_COMMANDS.confirm,
    "task-commands/discard": TASK_COMMANDS.discard,
    "diagnostics/preview": DIAGNOSTICS.preview,
    "diagnostics/interpret": DIAGNOSTICS.interpret,
    "diagnostics/check": DIAGNOSTICS.check,
}


def model_status(model, *, managed=False, background=False, memory=False):
    """Use the same capability flags on initial load and after a model change."""
    status = model.status()
    if managed:
        for key in ("url","has_key","host"):
            status.pop(key)
    return dict(status, extensions=True, managed=managed, background=background, card_help=managed,
                memory=memory, mentions=True, software_questions=True, capabilities=capabilities.VERSION,
                operation_guard=operation_guard.VERSION, retrieval=retrieval.enabled(), source_view=1, workflow=True, batch_plans=True,
                project_actions=project_actions.VERSION, modeling=1, skill_preview=1, skill_selection=1, diagnostics=1,
                task_commands=1, view_commands=1, file_commands=1)


def _subscription(handler, turn, access):
    params = parse_qs(urlparse(handler.path).query,strict_parsing=True,max_num_fields=1)
    if set(params)-{"after"}:
        raise ValueError("invalid cursor")
    cursor = int(handler.headers.get("Last-Event-ID",params.get("after",[0])[0]))
    if not 0 <= cursor <= len(turn.events):
        raise ValueError("invalid cursor")
    with task_sse.subscription_slot(turn.snapshot.owner) as granted:
        if not granted:
            return handler.send_json({"error":"订阅名额已满"},429)
        handler.close_connection=True
        handler.connection.settimeout(5)
        handler.send_response(200)
        handler.send_header("Content-Type","text/event-stream; charset=utf-8")
        handler.send_header("X-Accel-Buffering","no")
        handler.send_header("Connection","close")
        handler.end_headers()
        out=handler.wfile
        try:
            out.write(b": connected\n\n")
            while True:
                with turn.condition:
                    if cursor==len(turn.events) and turn.state=="running":
                        turn.condition.wait(1)
                    items = turn.events[cursor:]
                    done = turn.state!="running"
                turn.snapshot.authorize(access)
                out.write(b"".join(task_sse.encode(item) for item in items) or b": keepalive\n\n")
                out.flush()
                cursor += len(items)
                if done:
                    break
        except (AccessDenied,ValueError,FileNotFoundError):
            out.write(b"event: access_revoked\ndata: {}\n\n")
        except OSError:
            return


def handle(handler, action, identity, workspace, current, read_json, service):
    method = handler.command
    model = current()
    identity = accounts.verify_binding(workspace, identity)
    owner = (identity.workspace_id, identity.actor_id)
    background = mysql_plans.enabled()
    memory = mysql_memory.enabled()

    def access(project, refs=None, *, mentions=None, task=None, task_id=None, page_notes=None, recall=None, goal_parent=False, review=None, batch=None, modeling=None, read_protocol=None):
        if project is not None:
            storage.checked_id(project)
        if read_protocol == "pilot":
            accounts.verify_binding(workspace, identity).require(project)
            return service()
        if read_protocol is not None:
            if read_protocol != pilot.read_protocol():
                raise AccessDenied("只读自主查询已关闭或配置已更改")
            accounts.verify_binding(workspace, identity).require(project)
            return service()
        if modeling is not None:
            return modeling_intent.authorize(service(),project,modeling)
        if batch is not None:
            return batch_workflow.resolve(service(),project,*batch)
        if goal_parent is not False:
            if not background:
                raise AccessDenied("峰值验收需启用后台计划")
            actor = accounts.verify_binding(workspace, identity)
            if goal_parent is None:
                return None
            previous = mysql_plans.read(actor, storage.checked_id(goal_parent))
            if previous["project_id"] != project:
                raise AccessDenied("只能接续本工程的计划")
            return previous
        if task is not None or task_id is not None:
            work = service()
            if task_id is not None:
                # Check all source projects, not just the batch destination.
                return work.get_task(task_id)
            return task_context.resolve(work, project, task)
        if review is not None:
            return assessment.resolve(service(),project,review)
        if mentions is not None:
            return experience.resolve(service(), project, mentions)
        if refs is not None or page_notes is not None or recall is not None:
            if not memory:
                raise AccessDenied("记忆未启用")
            accounts.verify_binding(workspace,identity)
            if recall is not None:
                return memory_recall.resolve(service(),project,*recall)
            if page_notes is not None:
                return memory_store.page_summary(page_notes)
            return memory_store.materialize(service(), project, refs)
        actor = accounts.verify_binding(workspace, identity)
        if project:
            return actor.require(project)["permissions"]
        return ["read","write","run"]  # Writes always check the destination.

    if action=="status" and method=="GET":
        status = model_status(model, managed=True, background=background, memory=memory)
        mode = pilot.settings(identity)
        if mode:
            status["model_routing"] = tool_routing.enabled(identity)
            if pilot.default_new():
                status["agent_entry"] = "default-new"
                if memory and status["model_routing"]:
                    status["context_resume"] = 1
            else:
                status["pilot"] = mode
                status["pilot_read"] = pilot.read_protocol() in ("native","json")
        return handler.send_json(status)
    if action in ("test","config","plan"):
        raise AccessDenied("仅使用服务器配置和当前登录会话")
    data = read_json(handler) if method=="POST" else {}
    if not isinstance(data,dict):
        raise PlanError("需要 JSON 对象")
    if method=="POST" and action=="routing/preview":
        work = service()
        if data.get("mode")=="plan" and data.get("project") is not None and isinstance(data.get("request"),str):
            operation_guard.require_permissions(data["request"],work.project_access(storage.checked_id(data.get("project")))["permissions"],routed=True)
        return handler.send_json(ROUTER.preview(owner,work,model,data))
    def check_session():
        accounts.verify_binding(workspace,identity)
        if current() is not model:
            raise storage.Conflict("模型配置已改变，请重新选择")

    if method=="POST" and action=="card-help":
        return handler.send_json(card_help.explain(model,data,check_session))

    if method == "POST" and action in ("context/save", "context/restore"):
        if not (memory and pilot.default_new() and pilot.settings(identity) and tool_routing.enabled(identity)):
            raise AccessDenied("会话恢复未启用")
        operation = working_context.checkpoint if action == "context/save" else working_context.resume
        result = operation(service(), data)
        check_session()
        return handler.send_json(result)

    if method=="POST" and action=="result-check":
        return handler.send_json(result_review.local(service(),data))
    if background and method=="POST" and action=="verification/preview":
        return handler.send_json(verification_jobs.preview(owner,service(),data))
    if method=="POST" and action=="result-review/analyze":
        return handler.send_json(RESULT_REVIEWS.analyze(owner,service(),model,data,check_session))
    if method=="POST" and action=="routing/select":

        return handler.send_json(ROUTER.select(owner,service(),model,data,check_session=check_session))
    selected = recheck = arguments = None
    if method=="POST" and "selection" in data:
        selected, recheck, arguments = ROUTER.consume(owner,service(),model,action,data)
    if method=="POST" and action=="context/linked-result":
        if selected!="study.trace" or not recheck or set(data)!={"project","request","mode"}:
            raise PlanError("请先选定本轮已批准计算。")
        if "previous" in arguments:
            result = working_context.previous_result(service(),data["project"],recheck,
                arguments["previous"],compare=arguments["reference"]=="compare")
        else:
            result = working_context.result(service(),data["project"],recheck,arguments)
        check_session()
        return handler.send_json(result)
    if method=="POST" and action=="case-guide/preview":
        if selected!="case.guide" or set(data)!={"project","request"} or data["project"] is not None:
            raise PlanError("请从未选工程的工作区重新开始新建工况。")
        operation_guard.require(data["request"], None, operation=True)
        return handler.send_json(dict(guide=project_actions.guide_values(data["request"],arguments)))
    if method=="POST" and action=="run-input/save-check":
        if selected!="run_solver" or not recheck or not mysql_plans.enabled() or not service().pool:
            raise PlanError("先核对本次单次计算的输入和后台权限。")
        check_session()
        return handler.send_json(dict(selection=recheck))
    if method=="POST" and action=="editor/preview":
        if (selected not in editor_tools.HELP or set(data)!={"project","request","mode","version"}
                or data["mode"]!="plan" or data["version"]!=model.version):
            raise PlanError("请从当前页面重新选择操作")
        editor_tools.validate(selected,arguments)
        operation_guard.require(data["request"],operation=True)
        check_session()
        return handler.send_json(dict(tool=selected,arguments=arguments,recheck=recheck))
    if method=="POST" and action=="result-review/preview":
        if selected!="review_tension" and selected not in study_tools.HELP:
            raise PlanError("请先选择只读结果诊断")
        if data.get("mode")!="answer":
            operation_guard.require(data["request"],operation=True)
        if arguments is not None:
            if set(data)!=result_review.REF|{"request","mode","version"} or data["version"]!=model.version:
                raise PlanError("只能引用当前运行和已选择的验证主题")
            work = service()
            ref = {k:data[k] for k in result_review.REF}
            grant = pilot.binding(work,ref["project"])
            if selected in study_tools.HELP:
                result = study_tools.inspect(work,ref,selected,arguments)
                proposal = result.pop("proposal", None)
                if data["mode"]=="plan" and proposal:
                    offer = verification_jobs.offer(owner,work,ref,dict(verify=result["topics"]),proposal,
                                                    require_new=True)
                    if offer:
                        result["offer"] = offer
                if data["mode"]=="answer" or not {"write","run"} <= set(work.project_access(ref["project"])["permissions"]):
                    result.pop("existing",None)
                    result.pop("followup",None)
                    result.pop("choices",None)
                check_session()
                if grant!=pilot.binding(work,ref["project"]):
                    raise storage.Conflict("权限已变化，请重新核对")
                return handler.send_json(dict(study=result))
            result = verification_study.generate(*result_review.bound_run(work,ref),arguments)
            check_session()
            if grant!=pilot.binding(work,ref["project"]):
                raise storage.Conflict("权限已变化，请重新生成验证方案")
            response = dict(verification=result)
            if data["mode"]=="plan":
                offer = verification_jobs.offer(owner,work,ref,arguments,result)
                if offer:
                    response["offer"] = offer
            return handler.send_json(response)
        return handler.send_json(RESULT_REVIEWS.preview(owner,service(),model,data))
    if method == "POST" and action == "operations/check":
        compatibility = data.pop("compatibility",False)
        if (set(data) - {"request", "route"} or type(compatibility) is not bool
                or (compatibility and not pilot.default_new())):
            raise PlanError("操作核对不接受执行参数或工程数据")
        routed = not compatibility and bool(tool_routing.enabled(identity))
        decision = operation_guard.assess(data.get("request"), data.get("route"),routed=routed)
        # Legacy deployments still need the old batch hint.
        if not routed:
            decision["batch"] = batch_workflow.intent(data.get("request"))
        return handler.send_json(decision)
    # Check the original text before any specialized handler can extract just one step.
    if (method == "POST" and action in ("actions/preview", "context/preview", "skills/select",
                                      "task-commands/preview", "view-commands/preview", "file-commands/preview", "diagnostics/preview")
            and data.get("mode") != "answer" and isinstance(data.get("request"), str)):
        ctx = data.get("context")
        route = ctx.get("route") if isinstance(ctx, dict) and not data.get("reference") else None
        operation_guard.require(data["request"], route,operation=bool(selected) or "model_turn" in data)
        if (action == "context/preview" and data.get("project") and isinstance(ctx, dict)
                and data.get("scope") == "normal" and not ctx.get("running")):
            operation_guard.require_permissions(data["request"], access(data["project"]),routed=bool(selected))
    if method == "POST" and action in PREVIEW_ACTIONS:
        options = {"selected":selected} if selected else {}
        if selected=="task.status" and recheck:
            options["working"]=recheck
        if arguments is not None:
            options["arguments"]=arguments
        result = PREVIEW_ACTIONS[action](owner, service(), model, data, **options)
        access(data.get("project"))
        return handler.send_json(result)
    if action == "skills" and method == "GET":
        access(None)
        catalog = personal_skills.catalog(service().identity)
        return handler.send_json(dict(catalog, background_enabled=background))
    if action == "skills/select" and method == "POST":
        if selected:
            return handler.send_json(skill_selection._prepare(service(), model, data, background,
                                                               selected=selected, arguments=arguments))
        result = SKILL_SELECTOR.select(owner, service(), model, data, background)
        access(data.get("project"))
        return handler.send_json(result)
    if background and action == "skills/background-preview" and method == "POST":
        from dynamics_solver_agent import mesh_study
        return handler.send_json(mesh_study.preview(service(), data))
    if method == "POST" and action in ("skills/personal/preview", "skills/personal/register", "skills/personal/archive"):
        access(None)
        return handler.send_json(personal_skills.change(service().identity, action.rsplit("/", 1)[1], data))
    history = re.fullmatch(r"skills/personal/(mine-[0-9a-f]{32})/versions", action)
    if method == "GET" and history:
        access(None)
        return handler.send_json(dict(items=skill_store.history(service().identity, history[1])))
    if action == "skills/draft-preview" and method == "POST":
        if "write" not in access(data.get("project")):
            raise AccessDenied("当前工程只读，不能应用网格重划")
        return handler.send_json(draft_skills.preview(service(), data))
    if action == "skills/preview" and method == "POST":
        access(data.get("project"))
        return handler.send_json(SKILL_PREVIEWS.prepare(owner, service(), data))
    if action == "skills/execute" and method == "POST":
        project = storage.checked_id(data.get("project"))
        access(project)
        result = SKILL_PREVIEWS.execute(owner, service(), data)
        access(project)
        return handler.send_json(result)
    if action == "capabilities" and method in ("GET", "POST"):
        access(None)
        return handler.send_json(capabilities.describe() if method == "GET" else
                                 knowledge_queries.capability_check(data))
    if action == "actions" and method == "GET":
        catalog = WorkbenchTools(service()).catalog()
        # Describe capabilities only: runtime grants are resolved against the target at preview and execution.
        for tool in catalog["tools"]:
            tool.pop("enabled", None)
        catalog.update(version=project_actions.VERSION, actions=project_actions.ACTIONS,
                       planner_tools=[dict(name=name, permission=spec.permission, channel=spec.channel)
                                      for name, spec in tool_policy.TOOLS.items()])
        return handler.send_json(catalog)
    if action == "actions/preview" and method == "POST":
        if "model_turn" in data:
            if selected or not isinstance(data["model_turn"],str):
                raise PlanError("不能替换建模提议。")
            turn=CACHE.get(owner,data.pop("model_turn"),access)
            return handler.send_json(modeling_intent.preview_turn(service(),turn,data,model,access))
        if selected:
            item = project_actions.preview(service(),data,selected=selected,arguments=arguments)
            if recheck and item.get("id")==selected:
                item["recheck"]=recheck
            return handler.send_json(item)
        return handler.send_json(modeling_intent.local(service(), data))
    if memory and action=="memories" and method=="GET":
        raw = urlparse(handler.path).query
        query = parse_qs(raw, strict_parsing=True, max_num_fields=1, keep_blank_values=True) if raw else {}
        if set(query) - {"project"}:
            raise PlanError("只能指定当前工程")
        project = memory_store.project_id(query.get("project", [None])[0])
        return handler.send_json(memory_store.listing(service(), project))
    if memory and action in ("memories/set","memories/forget") and method=="POST":
        result = memory_store.change(service(), data, action=="memories/forget",
                                     lambda tid: CACHE.get(owner, tid, access))
        return handler.send_json(result)
    if memory and method=="POST" and action=="memories/search":
        accounts.verify_binding(workspace,identity)
        return handler.send_json(memory_recall.lookup(service(),data))
    if memory and method=="POST" and action.startswith("memories/"):
        accounts.verify_binding(workspace, identity)
        result = memory_lifecycle.manage(service(), action.split("/", 1)[1], data)
        return handler.send_json(result)
    if background and (action == "plans" or action.startswith("plans/")):
        from dynamics_solver_agent import execution
        work = service()
        actor = work.identity
        if action == "plans" and method == "GET":
            return handler.send_json(mysql_plans.read(actor))
        if action == "plans" and method == "POST":
            if not isinstance(data.get("turn_id"), str) or not re.fullmatch("[a-f0-9]{32}", data["turn_id"]):
                raise PlanError("请指定已生成的计划")
            turn = CACHE.get(owner, data["turn_id"], access)
            if "read_loop" in turn.snapshot.built:
                raise PlanError("只读核对不能生成执行计划")
            turn.snapshot.verify(model,access)
            if "pilot" in turn.snapshot.built:
                with turn.condition:
                    record = execution.compile_plan(work,turn,data,model)
                    turn.bound_plan = True
                return handler.send_json(record)
            return handler.send_json(execution.compile_plan(work,turn,data,model))
        report = re.fullmatch(r"plans/([a-f0-9]{32})/verification-report", action)
        if report and method == "GET":
            from dynamics_solver_backend import verification_report, verification_assessment
            summary = verification_report.analyze(work, report.group(1))
            return handler.send_json(dict(summary, signature=verification_assessment.signature(summary),
                                          html=verification_report.render(summary)))
        match = re.fullmatch(r"plans/([a-f0-9]{32})(?:/(approve|reject|cancel|resume|retry|adjust|followup))?",action)
        if match:
            pid, decision = match.groups()
            row = mysql_plans.read(actor,pid)
            if method=="GET" and not decision:
                return handler.send_json(row)
            if method=="POST" and decision:
                if decision=="followup":
                    return handler.send_json(verification_jobs.followup(work,row,data))
                if decision=="adjust":
                    return handler.send_json(verification_jobs.adjust(work,row,data))
                if decision=="retry":
                    from dynamics_solver_agent import tracking
                    return handler.send_json(tracking.decide_retry(work,row,data))
                if decision in ("cancel","resume"):
                    if set(data)!={"digest","confirmed"} or data["confirmed"] is not True:
                        raise AccessDenied("需要明确确认")
                    return handler.send_json(mysql_plans.control(work,pid,data["digest"],decision))
                if set(data)!={"digest"} or data["digest"]!=row["digest"]:
                    raise storage.Conflict("请核对完整的计划摘要")
                if decision=="approve" and row["state"]=="pending":
                    if row["recipe"].get("skill") in ("mesh-study",mysql_plans.VERIFICATION):
                        from dynamics_solver_agent import mesh_study
                        mesh_study.verify(work, row["recipe"])
                    else:
                        if (model.version != row["recipe"]["model_version"]
                                and execution.model_key(model) != row["recipe"].get("model_key")):
                            raise storage.Conflict("模型配置已变更，请重新规划")
                        execution.verify(work,row["recipe"])
                actor = accounts.verify_binding(workspace,identity)
                return handler.send_json(mysql_plans.decide(actor,pid,data["digest"],decision))
    if method=="POST" and action=="experience/review":
        if set(data)!={"project","source"}:
            raise PlanError("只接受当前工程及核对来源")
        access(storage.checked_id(data["project"]))
        return handler.send_json(assessment.review(service(),data["project"],data["source"]))
    if method == "POST" and action in ("experience", "experience/inspect"):
        access(storage.checked_id(data.get("project")))
        operation = experience.listing if action == "experience" else experience.inspect
        return handler.send_json(operation(service(), data))
    if action=="knowledge/query" and method=="POST":
        if set(data)!={"tool","arguments"}:
            raise PlanError("请指定只读查询名称与条件")
        access(None)
        return handler.send_json(knowledge_queries.query(data["tool"],data["arguments"]))
    if action=="lookup" and method=="POST" and set(data)=={"request"}:
        return handler.send_json(dict(registry.lookup(data["request"]),knowledge=knowledge.search(data["request"],browse=True)))
    if method=="GET" and re.fullmatch(r"references/[a-z0-9.-]+",action):
        return handler.send_json(registry.reference(action.split("/")[1]))
    if action=="references/preview-copy" and method=="POST" and set(data)=={"id","digest","changes"}:
        return handler.send_json(registry.preview(data["id"],data["digest"],data["changes"]))
    if action=="references/compare-peak" and method=="POST" and set(data)=={"id","digest","case_id","run_id"}:
        row = registry.reference(data["id"])
        if not row.get("digest") or row["digest"] != data["digest"]:
            raise PlanError("参考来源已变更")
        cid, rid = storage.checked_id(data["case_id"]), storage.checked_id(data["run_id"])
        reader = service()
        run = reader.get_run(cid,rid)
        if run["status"] != "completed":
            raise PlanError("请先完成计算")
        metric = reader.metrics(cid,rid,dict(quantity="fairlead_tension",operation="max",sampling="saved_frames"))
        return handler.send_json(registry.compare_peak(row,run["config"],metric))
    if action=="context/task" and method=="POST" and set(data)=={"task_id"}:
        return handler.send_json(task_context.read(service(), data["task_id"]))
    if action=="pilot/preview" and method=="POST":
        if pilot.default_new() and not selected:
            raise AccessDenied("请先核对当前模型选择的工具。")
        return handler.send_json(CACHE.preview_pilot(owner, data, model, access,selected=selected,arguments=arguments))
    if action=="read-only/preview" and method=="POST":
        protocol = pilot.read_protocol()
        if pilot.default_new() and not selected:
            raise AccessDenied("请先核对当前模型选择的只读工具。")
        if os.environ.get("CABLE_AGENT_PILOT"):
            if pilot.settings(identity) not in ("pilot-approved","pilot-read"):
                raise AccessDenied("当前账号未启用只读查询")
        if protocol not in ("native", "json"):
            raise AccessDenied("只读自主查询未启用")
        return handler.send_json(CACHE.preview_readonly(owner, data, model, access, protocol,
                                 discover=os.environ.get("CABLE_AGENT_DISCOVERY") == "1",selected=selected))
    if action=="context/preview" and method=="POST":
        if selected:
            if selected=="search_knowledge":
                if data.get("mode")!="answer" or "modeling" in data or "batch" in data:
                    raise PlanError("资料问答不能生成操作")
                if set(data)-{"project","request","mode","scope","version","context","stream","retrieval","source_view"}:
                    raise PlanError("独立资料问答不能附带任务、历史或工程引用")
                return handler.send_json(CACHE.preview(owner,data,model,access,selected=selected))
            if "modeling" not in data or selected not in modeling_intent.TOOLS:
                raise PlanError("所选工具不属于建模范围")
            return handler.send_json(CACHE.preview(owner,data,model,access,selected=selected))
        if data.get("context") is None and data.pop("defer_context",False) is True:
            base = data.pop("batch_base",None)
            if data.get("mode")=="plan" and batch_workflow.intent(data.get("request")):
                if data.get("scope")!="normal" or any(data.get(k) for k in
                        ("reference","memories","page_notes","recall","goal","review","task")):
                    raise PlanError("请在普通规划中独立提交批次，仅可附加已保存工况")
                body = {k:data[k] for k in ("request","version","stream","project","mode")}
                body["batch"] = dict(base=base,mentions=data.get("mentions"))
                return handler.send_json(CACHE.preview(owner,body,model,access))
            options = data.pop("workflow",None)
            kind = workflow.intent(data.get("request")) if options is not None else None
            if kind and data.get("scope")=="normal" and not any(data.get(k) for k in
                    ("reference","mentions","memories","page_notes","recall","goal")):
                project = data.get("project")
                access(project)
                suggested = workflow.suggest(service(),project,kind,options)
                if "review" not in suggested and "task" not in suggested:
                    return handler.send_json(suggested)
                labels = suggested.pop("labels")
                # Keep locators in the signed preview and display names in the UI only.
                body = dict(project=project,request=data["request"],mode="answer",
                            stream=data["stream"],version=data["version"],**suggested)
                result = CACHE.preview(owner,body,model,access)
                return handler.send_json(dict(result,linked=dict(kind=kind,labels=labels)))
            if not tool_policy.standalone(data.get("request")):
                return handler.send_json(dict(needs_context=True))
        return handler.send_json(CACHE.preview(owner,data,model,access))
    if action in ("turns","plan-with-context") and method=="POST":
        turn = CACHE.create(owner,data,current,access)
        if action=="plan-with-context":
            with turn.condition:
                turn.condition.wait_for(lambda:turn.state!="running",timeout=52)
            turn.snapshot.authorize(access)
            return handler.send_json(turn.public())
        return handler.send_json(dict(turn_id=turn.id),202)
    match = re.fullmatch(r"turns/([a-f0-9]{32})(?:/(events|stop|check|evidence|batch|discard))?",action)
    if match:
        tid, operation = match.groups()
        turn = CACHE.get(owner,tid,access)
        if not operation and method=="GET":
            return handler.send_json(turn.public())
        if operation=="events" and method=="GET":
            return _subscription(handler,turn,access)
        if operation=="evidence" and method=="POST":
            turn.resume(data,current,access)
            return handler.send_json(turn.public())
        if operation=="batch" and method=="POST":
            from workbench_batch import proposed_batch
            with turn.condition:
                if turn.state!="completed" or not turn.plan or not turn.snapshot.built.get("batch"):
                    raise PlanError("本轮没有有效批量计划")
                turn.snapshot.verify(model,access)
                context_builder.recheck(turn.plan,turn.snapshot.built)
                code, item = proposed_batch(service(),turn,data)
                if turn.pilot_trace and data:
                    turn.pilot_trace["submitted"] = True
            return handler.send_json(item,code)
        if method=="POST" and not data:
            if operation=="discard":
                turn.discard_pilot()
                return handler.send_json(turn.public())
            if operation=="stop":
                turn.finish("stopped","已停止生成")
                return handler.send_json(turn.public())
            if operation=="check":
                with turn.condition:
                    turn.snapshot.verify(model,access)
                    if turn.state!="completed" or not turn.plan:
                        raise PlanError("本轮没有有效计划")
                    context_builder.recheck(turn.plan,turn.snapshot.built)
                    receipt = turn.public()
                return handler.send_json(receipt)
    return handler.send_json({"error":"不存在该助手操作"},404)
