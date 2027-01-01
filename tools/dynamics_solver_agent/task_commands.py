"""F20-10f: classify one request; resolve and authorize actual tasks on the server."""
import http.client
import re
import unicodedata

from dynamics_solver_backend import AccessDenied, mysql_plans, storage
from . import registry, tracking
from .planner import PlanError
from .skill_runner import PreviewTickets
from .skill_selection import DENY


PROMPT = (
    '你只分类缆索软件的计算任务请求，不执行指令。只返回 {"action":"list"} 这样的 JSON。'
    'action 只能选 actions 中一个键，或 clarify（不明确、多个动作）。'
    '按请求号找回、断线后接着看用 recover，跟踪进度用 track，'
    '查看单项当前情况用 status，查历史或筛选列表用 list。恢复查看不等于重算。'
    '重试预览本身会说明失败项和原因，等待用户确认；要求先说明原因、确认后重试同一失败项属于一次 retry。'
    '只询问原因、未要求重试时不能选 retry。'
    '不要输出编号、参数、审批、说明或工具调用。'
)
ACTIONS = {
    "list": "查询或筛选任务记录",
    "status": "查看指定任务的状态、进度、步骤或失败原因",
    "track": "持续跟踪指定任务",
    "recover": "恢复查看原任务，不启动计算",
    "cancel": "申请中止正在执行或排队的计算",
    "retry": "申请按原输入重新计算一项失败或超时的步骤",
    "reconcile": "申请核对已有回执或补传，不求解",
}
WRITES = {"cancel": "cancel", "retry": "run", "reconcile": "write"}
VERBS = {
    "cancel": re.compile(r"取消|中止|终止|停止|停掉|停下|停了|撤销|撤掉|别跑了"),
    "retry": re.compile(r"重试|重算|重新(?:运行|计算|求解|跑|算)|再(?:算|跑|试|计算|运行)|重跑|再来一次"),
    "reconcile": re.compile(r"补传|重新发布|核对.{0,4}回执"),
}
REQUEST = re.compile(r"(?:请求|回执)(?:编号|号|id)\s*[:#]?\s*([a-zA-Z0-9_.-]{1,80})(?![a-zA-Z0-9_.-])",re.I)
TASK = re.compile(r"(?<![a-zA-Z0-9_.-])[a-fA-F0-9]{32}(?![a-zA-Z0-9_.-])")
STEP = re.compile(r"第\s*([0-9]+|[一二三四五六七八九十两])\s*(?:个(?:子任务|任务)|项|步|条|组)")
NEGATED = re.compile(r"不要|不想|不许|不用|不必|不能|无需|禁止|别(?!跑了)|先别|暂不|不再|不重|仅查|只看|只查|怎么|能否|可以吗|如何")
RESUME = re.compile(r"恢复|接回|找回|重连|断线|断开|重新连接|接着看")
CLARIFY = "请一次指定一个任务和一项操作。可先查询任务并选择跟踪，或提供完整任务编号。没有中止或新增计算。"

# These are arguments for the model router only. IDs come from the local page or
# an explicit reference, never from a model-generated argument.
ARGUMENT_HELP = {
    "task.list": '当前工程的历史任务列表，不是批次内各项。参数 {}，可选 mine:true、page:页码、'
                 'kind:single/cases/scan、origin:agent、status:queued/running/completed/partial/failed/cancelled/'
                 'publish_pending/has_failures/retried。含失败或超时子项（包括部分成功）选 has_failures；'
                 '整单失败选 failed；有重试记录（含已成功）选 retried。',
    "task.status": '只读查询一个任务或当前批次：进度、失败诊断、建议、历次尝试与重试结果。'
                   '参数 {} 看全部；明确只看第几项用 {"step":正整数}；只列当前失败和超时项用 {"failed_only":true}。',
    "task.track": '持续关注一项任务的后续进度，参数 {}。',
    "task.recover": '断线后重新接回原任务，仅恢复查看。参数 {}。',
    "task.retry": '请求按原输入重试一个步骤，预览会说明原因。明确序号用 {"step":正整数}，'
                  '未指定序号而要求重试唯一失败项用 {}，不猜序号。',
    "task.cancel": '中止计算的审批预览。单次用 {}，批次指定项用 {"step":正整数}，'
                   '明确整批剩余项才用 {"remaining":true}。退出跟踪不是中止。',
    "task.reconcile": '核对未确认的已有回执或补传，不求解。参数 {}。',
}
TASK_GUIDE = """任务页面已经绑定了一项计算任务，它可能含多个子项。一个批次内列举步骤、问完成情况，都用 task.status；
只有查多条独立的任务记录才用 task.list。只问现状、声明不要重跑时不能提出重试。
要求按原参数重试的对象为当前任务的步骤，原输入不是另一个任务。状态、原输入和重试资格由本地核实。
禁止输出任务编号、权限、批准标记或执行命令。"""


def validate_arguments(tool, args):
    if tool not in ARGUMENT_HELP or not isinstance(args,dict):
        raise PlanError("任务工具或参数无效")
    if tool == "task.list":
        options = {"kind":("single","scan","cases"), "origin":("agent",),
                   "status":("queued","running","completed","partial","failed","cancelled","publish_pending",
                             "has_failures","retried")}
        if (args.keys()-options.keys()-{"mine","page"} or args.get("mine",True) is not True
                or type(args.get("page",1)) is not int or not 1 <= args.get("page",1) <= 999999
                or any(k in args and args[k] not in choices for k,choices in options.items())):
            raise PlanError("请核对任务类型、状态和页码。")
    elif tool=="task.status" and set(args)=={"failed_only"} and args["failed_only"] is True:
        return
    elif tool in ("task.status","task.retry","task.cancel") and set(args)=={"step"}:
        if type(args["step"]) is not int or not 1 <= args["step"] <= 999999:
            raise PlanError("步骤序号应为从 1 开始的整数。")
    elif tool=="task.cancel" and set(args)=={"remaining"} and args["remaining"] is True:
        return
    elif args:
        raise PlanError("任务操作不接受其他参数。")


def _page_filters(args, project):
    filters = dict(limit=8, offset=(args.get("page",1)-1)*8, project_id=project)
    filters.update({k:args[k] for k in ("kind","status","origin") if k in args})
    if args.get("mine"):
        filters["mine"] = 1
    return filters


def _choice(model, outbound):
    if not model.lock.acquire(blocking=False):
        raise PlanError("模型繁忙，未执行任务操作")
    try:
        raw = model._chat(PROMPT, outbound, live=None, timeout=20)
    except (PlanError, OSError, http.client.HTTPException, TypeError, ValueError, LookupError,
            RecursionError, AttributeError):
        return None
    finally:
        model.lock.release()
    if (isinstance(raw, dict) and set(raw) == {"action"} and isinstance(raw["action"], str)
            and raw["action"] in outbound["actions"]):
        return raw["action"]
    return None


def _filters(text, project):
    filters = {"limit": 8}
    if project and not re.search(r"全部工程|所有工程|跨工程|全部可见", text):
        filters["project_id"] = project
    if "我的" in text or "我提交" in text or "我发起" in text or not project and "可见" not in text:
        filters["mine"] = 1
    for name, options in {
        "kind": {"single": "单次|单个计算", "scan": "扫描", "cases": "批量工况|工况批次"},
        "status": {"partial": "部分成功|部分失败", "failed": "失败", "queued": "排队|等待派发",
                   "running": "运行中|进行中|正在(?:算|计算|跑|执行|求解|运行)",
                   "cancelled": "已(?:经)?(?:中止|取消|终止)", "completed": "已完成|成功", "publish_pending": "待发布|待补传"},
    }.items():
        matches = [k for k, pattern in options.items() if re.search(pattern, text)]
        if matches and matches[0] == "partial":
            matches = ["partial"]
        if len(matches) > 1:
            raise PlanError("一次只按一种任务类型和一种状态筛选")
        if matches:
            filters[name] = matches[0]
    if "助手提交" in text:
        filters["origin"] = "agent"
    page = re.search(r"第\s*([1-9]\d{0,5})\s*页", text)
    filters["offset"] = (int(page[1])-1)*filters["limit"] if page else 0
    return filters


def _list(work, text, project, *, arguments=None):
    filters = _filters(text, project) if arguments is None else _page_filters(arguments, project)
    page = work.list_tasks(filters)
    items = [dict(task_id=t["task_id"], name=t["name"], project_name=t["project_name"],
                  kind=t["kind"], status=t["status"], counts=t["counts"], created=t["created"],
                  needs_review=t["needs_review"]) for t in page["items"]]
    return dict(action="list", total=page["total"], offset=page["offset"], items=items,
                filters={k:v for k,v in filters.items() if k not in ("limit","offset","project_id")})


def _ordinal(text):
    indices = STEP.findall(text)
    if not indices:
        if re.search(r"第|子任务\s*[0-9]|#\d",text):
            raise PlanError("请按“第 2 项”指定一个步骤")
        return None
    if len(indices)!=1 or re.search(r"、|以及|第[^项步组]{1,10}(?:到|至|和|与|[-~])",text):
        raise PlanError("一次只能指定一个步骤")
    value = indices[0].replace("两","二")
    if value.isdigit():
        if len(value)>6 or int(value)<1:
            raise PlanError("步骤序号从 1 开始")
        return int(value)
    return "一二三四五六七八九十".index(value)+1


def _grants(work, task):
    projects = {s["source_project_id"] for s in task["steps"]} | {task["project_id"]}
    return {p: work.project_access(p)["revision"] for p in sorted(projects)}


def _pin(step):
    attempt = step["attempts"][-1] if step["attempts"] else {}
    dispatch = step.get("dispatch", {})
    return dict(number=step["ordinal_no"], name=step.get("name",""), step_id=step["step_id"],
                reason=tracking.reason(step, step["status"]),
                status=step.get("live_status", step["status"]), dispatch=dispatch.get("state"),
                attempt_id=attempt.get("attempt_id"), attempt_no=attempt.get("attempt_no",1),
                run_id=attempt.get("run_id"), input_hash=attempt.get("input_hash"),
                case_id=attempt.get("case_id",step["source_case_id"]),
                revision_id=attempt.get("revision_id",step["source_revision_id"]))


def _plan_retry(work, task):
    if task["origin"] != "agent":
        return None
    if task["kind"] != "single":
        if task["client_request_id"].startswith("mesh-"):
            raise PlanError("该网格技能不允许追加计算，请单独审批新计划")
        return None
    plan = mysql_plans.for_task(work.identity,task["task_id"]) if mysql_plans.enabled() else None
    offer = tracking.retry_offer(work,task,plan) if plan else None
    if not offer:
        raise PlanError("原计划没有可批准的额外尝试，请核对任务记录")
    return offer


def _control(work, tid, action, number):
    work.tasks.get(tid, action=WRITES[action])
    task = work.get_task(tid)
    group = task["kind"] != "single"
    steps = [s for s in task["steps"] if number is None or s["ordinal_no"] == number]
    if not steps:
        raise PlanError("找不到指定步骤")
    offer = None
    if action == "cancel":
        if work.pool:
            steps = [s for s in steps if s.get("dispatch",{}).get("state") in ("queued","claimed","running","blocked")
                     and not s["dispatch"]["cancel_requested"]]
        else:
            steps = [s for s in steps if s.get("live_status") == "running" and not group]
        if not steps:
            raise PlanError("没有可安全中止的活动步骤。请核对实际状态，未发出中止请求。")
    elif action == "retry":
        if task["created_by"] != work.identity.actor_id:
            raise AccessDenied("只有原提交人可以批准重试")
        if number is not None and steps[0]["status"] == "completed":
            raise PlanError(f"第 {number} 项已完成，不能按失败项重试。已保留原结果，未发起新计算。")
        failures = [s for s in steps if s["status"] in ("failed","timed_out")]
        if len(failures)>1:
            raise PlanError("有多项失败或超时，请明确指定第几项。未发起新计算。")
        steps = [s for s in failures if not s.get("notice") and s.get("live_status",s["status"])==s["status"]
                 and s["attempts"] and s["attempts"][-1]["status"] == s["status"]
                 and s.get("dispatch",{}).get("state") == s["status"]]
        if not work.pool or task["needs_review"] or len(steps)!=1:
            raise PlanError("不满足重试条件：请指定一个已核实的失败或超时步骤，并检查计算池与回执。")
        offer = _plan_retry(work,task)
    elif number is not None or not task["needs_review"]:
        raise PlanError("仅能按原任务核对未确认回执或补传结果，不重新计算")
    return dict(task_id=tid, name=task["name"], project_name=task["project_name"], kind=task["kind"],
                action=action, number=number, grants=_grants(work,task), pool=bool(work.pool),
                steps=[_pin(s) for s in steps], offer=offer)


def _apply(work, control):
    tid, action = control["task_id"], control["action"]
    current = _control(work,tid,action,control["number"])
    if current != control:
        raise storage.Conflict("任务、尝试或权限已变化，未执行，请重新核对")
    step = control["steps"][0]
    if action == "retry":
        if control["offer"]:
            plan_id = control["offer"]["plan_id"]
            plan = mysql_plans.read(work.identity,plan_id)
            decision = {k:v for k,v in control["offer"].items() if k!="plan_id"}
            tracking.decide_retry(work,plan,dict(decision,choice="approve",confirmed=True))
        else:
            work.retry_task(tid,dict(step_id=step["step_id"], attempt_id=step["attempt_id"],
                                     request_id="retry-"+step["attempt_id"],confirmed=True))
    elif action == "cancel":
        if work.pool:
            jobs = {s["step_id"]:(s["attempt_no"],s["dispatch"]) for s in control["steps"]}
            work.cancel_task(tid,approved_jobs=jobs)
        else:
            work.cancel_run(step["case_id"],step["run_id"])
    elif action == "reconcile":
        work.reconcile_task(tid)
    return dict(action=action,task_id=tid,confirmed=True)


class TaskCommands:
    def __init__(self):
        self.prompts = PreviewTickets()
        self.approvals = PreviewTickets()
        self.prompts.lifetime = self.approvals.lifetime = 120

    def preview(self, owner, work, model, data, *, selected=None, arguments=None, working=None):
        if selected is not None or arguments is not None:
            validate_arguments(selected,arguments)
        pilot = None
        if data.get("pilot") is True:
            from .pilot import binding
            data = dict(data)
            del data["pilot"]
            pilot = binding(work, storage.checked_id(data["project"]))
            if pilot["mode"] != "pilot-approved" or not model.endpoint:
                raise PlanError("本轮不允许任务操作")
        if set(data)!={"project","request","task_id","mode"} or data["mode"] not in ("answer","plan"):
            raise PlanError("请指定任务查询范围")
        project, text, current = data["project"], data["request"], data["task_id"]
        if not isinstance(text,str) or not 0<len(text.strip())<=500:
            raise PlanError("需要简短的任务请求")
        if project:
            work.project_access(storage.checked_id(project))
        text = unicodedata.normalize("NFKC",text).strip()
        requests = REQUEST.findall(text)
        text = REQUEST.sub("请求编号[编号]",text)
        ids = TASK.findall(text)
        text = TASK.sub("[编号]",text)
        if (len(requests)+len(ids)>1 or DENY.search(text) or
                re.search(r"自动批准|直接执行|无需确认|全部中止|全都|顺便|然后|并且|再提交",text)):
            return dict(action="clarify",message=CLARIFY)
        if re.search(r"(?:请求号|任务号)(?!\s*[:#]?\s*\[编号\])|[a-fA-F0-9]{8,}", text) or not (requests or ids) and "编号" in text:
            raise PlanError("请输入完整任务编号或请求号，不按前缀猜测")
        if selected=="task.list" and arguments is not None:
            if requests or ids or not project:
                raise PlanError("单个任务请查询任务状态，不使用任务列表。")
            return _list(work,text,project,arguments=arguments)
        if working and selected=="task.status" and not (requests or ids or current):
            from . import working_context
            plan = working_context.resolve(work,project,working)
            current = plan["task_id"]
            if not current:
                return dict(action="clarify",message=working_context.pending(plan))
        target = work.find_task(requests[0]) if requests else None
        if not requests and (ids or current):
            target = work.get_task(storage.checked_id(ids[0].lower() if ids else current))
        if selected and target and target["project_id"]!=project:
            raise PlanError("任务与当前授权工程不一致，请重新选择。")
        if re.search(r"(?:停止|取消|中止|退出).{0,3}(?:跟踪|监控|关注|跟进|查看|问答|重试)",text):
            return dict(action="clarify",message="退出跟踪请关闭原任务面板，不会中止计算。")
        if arguments is not None:
            return self._structured(owner,work,model,data,target,text,selected,arguments,bool(requests or ids))
        intent = re.sub(r"(?:不要|不用|不必|无需|不)(?:再跑|重算|重新计算|重试|再算)", "", text)
        # A terminal status in "查看已经取消的任务" is a filter, not a command.
        intent = re.sub(r"已(?:经)?(?:取消|中止|终止|重试|重算)", "", intent)
        verbs = [name for name, pattern in VERBS.items() if pattern.search(intent)]
        if len(verbs)>1 or verbs and (NEGATED.search(text) or RESUME.search(text)):
            return dict(action="clarify",message=CLARIFY)
        if verbs and data["mode"]!="plan":
            return dict(action="clarify",message="当前仅问答，未执行操作。请进入任务操作模式后单独申请。")
        if verbs and (not target or re.search(r"所有任务|全部任务|全体任务|所有批次", text)):
            return dict(action="clarify",message=CLARIFY)
        if verbs and not ids and not requests and re.search(r"最新|最近|上次|上一|所有|全体|其他|另一",text):
            return dict(action="clarify",message=CLARIFY)
        if verbs:
            work.tasks.get(target["task_id"], action=WRITES[verbs[0]])
        actions = {k:v for k,v in ACTIONS.items() if k not in WRITES or k in verbs}
        outbound = dict(request=text,actions=actions)
        context = dict(project=project,task_id=target["task_id"] if target else None,
                       mode=data["mode"],verbs=verbs,version=model.version,outbound=outbound)
        if pilot:
            if not target or target["project_id"] != project or verbs not in (["cancel"],["retry"]):
                raise PlanError("任务管理需单独指定本工程的中止或重试目标")
            context["pilot"] = pilot
        if not model.endpoint:
            local = verbs[0] if verbs else "recover" if RESUME.search(text) else (
                "track" if re.search(r"跟踪|监控|盯",text) else "status" if target else "list")
            return self._resolve(owner,work,context,local)
        digest = registry.fingerprint(context)
        return dict(action="classify",preview_id=self.prompts.issue(owner,digest,context),
                    plan_digest=digest,project=project,outbound=outbound)

    def _structured(self, owner, work, model, data, target, text, selected, args, explicit):
        action = selected.split(".",1)[1]
        if not target:
            return dict(action="clarify",message="请先关联一项任务，或提供完整任务编号或请求号。未执行操作。")
        if action=="status":
            if "step" in args and not any(s["ordinal_no"]==args["step"] for s in target["steps"]):
                raise PlanError("找不到指定步骤")
            return dict(action=action,task_id=target["task_id"],**args)
        if action not in WRITES:
            return dict(action=action,task_id=target["task_id"])

        # Reject unsafe or contradictory proposals; never use a safety check to
        # select a different action, task, step, or a wider cancellation scope.
        if (data["mode"]!="plan" or NEGATED.search(text) or RESUME.search(text)
                or any(pattern.search(text) for name,pattern in VERBS.items() if name!=action)
                or re.search(r"所有任务|全部任务|全体任务|所有批次",text)):
            raise PlanError("没有明确授权单项任务操作，未中止或重新计算。")
        if not explicit and re.search(r"最新|最近|上一|所有|全体|其他|另一|上次(?!的?(?:输入|参数|配置|一样|一致|相同|完全一致))",text):
            raise PlanError("请明确选中目标任务，不从历史记录推测。")
        number = args.get("step")
        if _ordinal(text) != number:
            raise PlanError("步骤编号与原请求不符，请明确指定一项。")
        if action=="retry" and re.search(r"改为|改成|调到|调整为|设为|设置为|更换|换成|新参数|新版本|新配置|当前草稿|[=:]\s*[+-]?\d",text):
            raise PlanError("重试只能使用原输入。要更改参数，请另建版本并单独确认计算。")
        if action=="cancel":
            remaining = bool(re.search(r"整批|剩余|余下|未完成|整个批次",text))
            if remaining != args.get("remaining",False) or (target["kind"]!="single" and not remaining and number is None):
                raise PlanError("请指定要中止的步骤，或明确中止整批剩余项。")
        from . import pilot
        pin = pilot.binding(work, data["project"])
        if pin["mode"]!="pilot-approved" or not model.endpoint:
            raise PlanError("任务操作范围已变化，请重新预览。")
        context = dict(project=data["project"],version=model.version,pilot=pin)
        return self._approval(owner,work,context,target["task_id"],action,number)

    def interpret(self, owner, work, model, data):
        if set(data)!={"preview_id","plan_digest","project"}:
            raise PlanError("只能提交已确认发送的问句")
        _, ctx = self.prompts.take(owner,data)
        if ctx["version"]!=model.version:
            raise storage.Conflict("模型已更换，请重新提问")
        if ctx["project"]:
            work.project_access(ctx["project"])
        if ctx["task_id"]:
            if ctx["verbs"]:
                work.tasks.get(ctx["task_id"], action=WRITES[ctx["verbs"][0]])
            else:
                work.get_task(ctx["task_id"])
        if "pilot" in ctx:
            from . import pilot, tool_protocol
            if pilot.binding(work, ctx["project"]) != ctx["pilot"]:
                raise PlanError("任务操作范围已变更")
            names = ["task.status","task.recover","task."+ctx["verbs"][0]]
            selected = tool_protocol.propose(model, work, ctx["project"], ctx["outbound"]["request"],
                names, protocol="native", context={"bound_task":True})["decision"]
            if selected.get("tool") != names[-1] or pilot.binding(work,ctx["project"]) != ctx["pilot"]:
                raise PlanError("未确认唯一任务动作，不生成审批")
            return self._resolve(owner,work,ctx,ctx["verbs"][0])
        return self._resolve(owner,work,ctx,_choice(model,ctx["outbound"]))

    def _resolve(self, owner, work, ctx, action):
        tid, text = ctx["task_id"],ctx["outbound"]["request"]
        if not action or ctx["verbs"] and action not in ctx["verbs"]:
            return dict(action="clarify",message=CLARIFY)
        if action=="list":
            return _list(work,text,ctx["project"])
        if not tid:
            return dict(action="clarify",message=CLARIFY,choices=_list(work,text,ctx["project"]))
        if action not in WRITES:
            work.get_task(tid)
            return dict(action=action,task_id=tid)
        if ctx["mode"]!="plan" or ctx["verbs"]!=[action]:
            raise PlanError("未明确请求此项操作")
        number = _ordinal(text)
        task = work.get_task(tid)
        if (action=="cancel" and task["kind"]!="single" and number is None
                and not re.search(r"整批|剩余|余下|未完成|整个批次",text)):
            raise PlanError("请明确要中止第几项，或明确中止整批剩余项")
        return self._approval(owner,work,ctx,tid,action,number)

    def _approval(self, owner, work, ctx, tid, action, number):
        control = _control(work,tid,action,number)
        binding = dict(project=ctx["project"],version=ctx["version"],control=control)
        if "pilot" in ctx:
            binding["pilot"] = ctx["pilot"]
        digest = registry.fingerprint(binding)
        return dict(action=action,task_id=tid,project=ctx["project"],version=ctx["version"],name=control["name"],
                    project_name=control["project_name"],steps=control["steps"],plan_digest=digest,
                    preview_id=self.approvals.issue(owner,digest,binding))

    def discard(self, owner, work, model, data):
        if set(data)!={"preview_id","plan_digest","project"}:
            raise PlanError("只能放弃原任务提议")
        self.approvals.take(owner,data)
        return dict(discarded=True)

    def confirm(self, owner, work, model, data):
        if set(data)!={"preview_id","plan_digest","project","confirmed"} or data["confirmed"] is not True:
            raise PlanError("必须明确确认本次任务操作")
        _, binding = self.approvals.take(owner,data)
        if "pilot" in binding:
            from . import pilot
            if pilot.binding(work, binding["project"]) != binding["pilot"]:
                raise PlanError("任务审批已失效")
        if binding["project"]:
            work.project_access(binding["project"])
        if binding["version"]!=model.version:
            raise storage.Conflict("模型已更换，请重新核对")
        return _apply(work,binding["control"])
