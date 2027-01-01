"""Opt-in project operations. Decisions become ordinary checked turns, never execution calls."""
import os
import re
import threading
import time
import uuid

from dynamics_solver_backend import AccessDenied, storage
from . import (batch_workflow, context_builder, discovery, engineering_study, experience, operation_guard, planner,
               structured_edits, tool_policy, tool_protocol, tool_registry)
from .registry import fingerprint
from .turns import TTL

VERSION = "F20-12/v1"
CORE = ("update_parameters", "validate_case", "save_case", "run_solver", "run_batch")
PILOT_KEYS = ("CABLE_AGENT_PILOT", "CABLE_AGENT_PILOT_WORKSPACE", "CABLE_AGENT_PILOT_ACTOR")


def default_new():
    # A partial allowlist must never become a deployment-wide opt-in.
    return (os.getenv("CABLE_AGENT_ROUTING") == "default-new"
            and not any(key in os.environ for key in PILOT_KEYS))


def read_protocol():
    if os.getenv("CABLE_AGENT_ROUTING") == "legacy":
        return None
    return os.getenv("CABLE_AGENT_READ_LOOP", "json" if default_new() else None)


def settings(identity):
    """The authenticated service supplies the identity. This is not a project grant."""
    if os.getenv("CABLE_AGENT_ROUTING") == "legacy":
        return None
    if default_new() and identity.workspace_id and identity.actor_id:
        return "pilot-approved"
    mode = os.environ.get("CABLE_AGENT_PILOT")
    if (mode not in ("shadow", "pilot-read", "pilot-approved") or
            os.environ.get("CABLE_AGENT_PILOT_WORKSPACE") != identity.workspace_id or
            os.environ.get("CABLE_AGENT_PILOT_ACTOR") != identity.actor_id):
        return None
    return mode


def binding(service, project):
    mode = settings(service.identity)
    if mode not in ("shadow", "pilot-approved"):
        raise AccessDenied("未启用本账号的助手操作")
    grant = service.project_access(project)
    if "read" not in grant["permissions"]:
        raise AccessDenied("缺少工程权限")
    pin = dict(mode=mode, version=VERSION, grant=fingerprint(grant))
    if default_new():
        pin["entry"] = "default-new"
    return pin


def check_run_save(service, project, base, request):
    """Preflight only. Saving and approving a run are separate user decisions."""
    grants = service.project_access(project)["permissions"]
    if not {"write","run"} <= set(grants) or binding(service,project)["mode"]!="pilot-approved":
        raise AccessDenied("保存草稿后计算需要编辑及计算权限。")
    operation_guard.require(request,operation=True)
    if (tool_policy.read_only(request) or tool_policy.BATCH.search(request)
            or tool_policy._forbidden(request,tool_policy.RUN+"|计算|跑|算|执行|保存|另存|写入|存盘")
            or re.search(tool_policy.RUN_SAVED,request)):
        raise planner.PlanError("本次请求未明确允许保存后计算，请单独确认。")
    if experience._case(service,project,base["case_id"]).get("revision_id") != base["revision_id"]:
        raise storage.Conflict("已存版本已变化，请重新载入。")


def verify_recipe(service, spec):
    # This runs at approval time and again under the background actor before execution.
    pin = spec["pilot"]
    if (pin["mode"] != "pilot-approved" or pin != binding(service, spec["project_id"])
            or spec["runs"] != int("run_solver" in spec["tools"]) or len(spec["tools"]) != 1):
        raise storage.Conflict("助手授权或计算预算已改变，请重新预览")


def budget(built, steps):
    if len(steps) != 1:
        raise planner.PlanError("助手只接受一项独立操作")
    tool = steps[0]["tool"]
    count = int(tool == "run_solver")
    if tool == "run_batch":
        count = len(built["batch"])
        for axis in steps[0]["arguments"]["axes"]:
            count *= len(axis["values"])
    if count > built["run_limit"]:
        raise planner.PlanError("超出本轮计算预算")
    return count


class Proposal:
    knowledge_generation = None

    def __init__(self, owner, data, model, access, *, selected=None, arguments=None):
        self.selected = selected
        self.arguments = arguments
        self.batch_kind = None
        if selected=="run_batch":
            engineering_study.validate_batch(arguments)
            self.batch_kind = arguments.get("mode","scan")
        self.study = bool(self.batch_kind and "metrics" in arguments)
        self.pinned_run = selected=="run_solver" and arguments is not None
        if self.pinned_run:
            if (not isinstance(arguments,dict) or set(arguments)-{"source","saved_from"} or
                    arguments.get("source") not in ("saved","draft","ask","history")):
                raise planner.PlanError("计算输入来源不明确。")
        self.structured_edit = arguments is not None and not self.batch_kind and not self.pinned_run
        inherited = False
        if self.structured_edit:
            if selected != structured_edits.EDIT:
                raise planner.PlanError("所选操作不接受修改参数。")
            if isinstance(arguments,dict) and set(arguments)=={"inherited","changes"} and arguments["inherited"] is True:
                inherited = True
                arguments = {"changes":arguments["changes"]}
            structured_edits.validate(selected, arguments)
        keys = {"project","request","context","version","stream"}
        if not keys <= set(data) <= keys | {"base"} or type(data["stream"]) is not bool:
            raise planner.PlanError("助手需要工程、输入摘要和当前模型，不接受审批或步骤")
        self.project = storage.checked_id(data["project"])
        self.owner, self.data = owner, data
        self.id, self.created = uuid.uuid4().hex, time.monotonic()
        if model.version != data["version"]:
            raise planner.PlanError("模型配置已改变")
        self.built, _, self.catalog = self._build(access)
        if self.structured_edit:
            self.built["structured_changes"] = structured_edits.resolve(
                self.built["outbound"], arguments["changes"], inherited=inherited)
            if not self.built["structured_changes"]:
                raise planner.PlanError("指定参数与当前草稿一致，无需修改。未保存或启动计算。")
        self.digest = fingerprint(self.built)

    def authorize(self, access):
        service = access(self.project, read_protocol="pilot")
        if binding(service, self.project) != self.built["pilot"]:
            raise AccessDenied("助手或工程授权已变化")
        return service

    def _build(self, access):
        data = self.data
        service = access(self.project, read_protocol="pilot")
        pin = binding(service, self.project)
        grants = service.project_access(self.project)["permissions"]
        ctx = planner.context_for(dict(request=data["request"], context=data["context"]))
        request = ctx["request"]
        if not data["context"] or ctx["running"] or ctx["mode"] != "model":
            raise planner.PlanError("请在未计算的建模页面提出操作")
        study = None
        if self.study:
            if pin["mode"] != "pilot-approved" or not {"run","write"} <= set(grants):
                raise AccessDenied("对照任务需要编辑与计算权限。")
            operation_guard.require(request, ctx["route"], operation=True)
            study = engineering_study.plan(request, self.arguments)
        elif self.pinned_run:
            if pin["mode"]!="pilot-approved" or "run" not in grants:
                raise AccessDenied("没有本工程的计算权限。")
            if ctx["dirty"] or not data.get("base"):
                raise planner.PlanError("运行只能绑定到已保存的确定版本。")
            operation_guard.require(request,ctx["route"],operation=True)
        elif self.batch_kind:
            if "run" not in grants or pin["mode"]!="pilot-approved":
                raise AccessDenied("没有本工程的计算权限。")
            operation_guard.require(request,ctx["route"],operation=True)
            engineering_study.check_batch_source(request,self.arguments)
        elif self.arguments is not None:
            if "write" not in grants or pin["mode"] != "pilot-approved":
                raise AccessDenied("需要可编辑工程和已启用的助手账号。")
        elif self.selected:
            operation_guard.require(request, ctx["route"],operation=True)
        else:
            operation_guard.require(request, ctx["route"])
            operation_guard.require_permissions(request, grants)
        if tool_policy.read_only(request) or (not self.selected and tool_policy.intent(request) in tool_policy.STANDALONE):
            raise planner.PlanError("查询请使用只读核对，不生成执行计划")
        snap = tool_registry.for_project(service, self.project, page=True)
        kind = self.batch_kind if self.selected else batch_workflow.intent(request)
        if kind:
            if ctx["dirty"]:
                raise planner.PlanError("先保存草稿，再单独申请批量计算")
            built = batch_workflow.build(dict(project=self.project, mode="plan", request=request,
                version=data["version"], stream=data["stream"], batch={"base":data.get("base")}), access,
                study=study,selected_kind=kind)
            names = ["run_batch"]
            cap = len(built["batch"]) if kind == "cases" else 32
        else:
            if tool_policy.BATCH.search(request):
                raise planner.PlanError("请单独确认计算范围，不使用单次计算替代批次")
            names = [name for name in CORE if name != "run_batch"]
            ctx.pop("history", None)
            ctx.update(scope="normal", phase="助手操作", basis=dict(skills=[]))
            if not self.selected:
                targets = operation_guard.edit_targets(ctx)
                if targets:
                    ctx["quantity_targets"] = targets
            interval = tool_policy.INTERVAL_CHANGE.search(request.lower())
            if interval:
                ctx["requested_changes"] = {"output.history_interval":int(interval[1])}
            built = dict(outbound=ctx, skills=[], reference=None, copy=False)
            if "base" in data:
                base = data["base"]
                historical = self.pinned_run and self.arguments["source"]=="history"
                keys = {"case_id","revision_id"} | ({"head_revision_id"} if historical else set())
                if not isinstance(base, dict) or set(base) != keys:
                    raise planner.PlanError("请绑定唯一的已保存工况和版本")
                head = experience._case(service, self.project, base["case_id"])
                rev = storage.checked_id(base["revision_id"])
                if head.get("revision_id") != storage.checked_id(base.get("head_revision_id",rev)):
                    raise storage.Conflict("原工况已更新，请重新载入")
                if historical:
                    service.get_revision(base["case_id"],rev)
                    built["history_head"] = head["revision_id"]
                if self.pinned_run and "saved_from" in self.arguments:
                    origin = self.arguments["saved_from"]
                    saved = service.get_revision(base["case_id"],rev)
                    if ("write" not in grants or base["case_id"]!=origin["case_id"]
                            or saved.get("base_revision")!=origin["revision_id"]):
                        raise storage.Conflict("保存回执与本次计算的原版本不一致。")
                built["pilot_base"] = dict(case_id=base["case_id"],revision_id=rev)
            cap = 1
        if self.selected:
            if self.selected not in names:
                raise planner.PlanError("所选工具不可用")
            names = [self.selected]
        catalog = discovery.Catalog(snap, grants, names)
        permitted = [r["id"] for r in catalog.rows]
        if "save_case" not in permitted and ctx["dirty"] and "run_solver" in permitted:
            permitted.remove("run_solver")
            catalog = discovery.Catalog(snap, grants, permitted)
        if not permitted:
            raise AccessDenied("没有可用的操作")
        built["outbound"].update(available_tools=permitted, allowed_actions=[
            name for name in permitted if name in tool_policy.PERMISSION])
        if not self.selected and not kind and context_builder._missing_direction(ctx):
            raise planner.PlanError("请明确指定来流方向或三个速度分量")
        built.update(pilot=pin, run_limit=cap, generation=snap["generation"])
        return built, service, catalog

    def verify(self, model, access):
        if model.version != self.data["version"] or time.monotonic()-self.created >= TTL:
            raise planner.PlanError("模型已变更或预览已过期")
        built, service, _ = self._build(access)
        if self.structured_edit:
            # Re-read live grants and revisions, but never reinterpret the approved quantities.
            built["structured_changes"] = self.built["structured_changes"]
        if fingerprint(built) != self.digest:
            raise planner.PlanError("授权、目录或输入已经变化，请重新规划")
        return service

    def _compile(self, decision):
        ctx = self.built["outbound"]
        name = decision["tool"]
        if name not in ctx["available_tools"] or name not in CORE:
            raise planner.PlanError("工具不属于本轮计划")
        # A correct schema is not authorization. Retain explicit negative constraints,
        # save/solve intent, and the existing independent physical quantity verifier.
        if name != "run_batch":
            if name in ("run_solver","save_case"):
                if name == "run_solver" and (ctx["dirty"] or not self.built.get("pilot_base")):
                    raise planner.PlanError("请先保存工况并回读，再单独申请计算")
                if self.selected:
                    verbs = "保存|另存|写入|存盘" if name=="save_case" else tool_policy.RUN+"|计算|跑|算|执行"
                    if tool_policy._forbidden(ctx["request"],verbs):
                        raise planner.PlanError("请求中禁止该操作，未执行。")
                else:
                    _, authorized = tool_policy.select(ctx, ["read","write","run"])
                    if name not in authorized or "update_parameters" in authorized:
                        raise planner.PlanError("请先单独确认修改，再申请保存或求解")
            if self.arguments is None and name == "update_parameters" and tool_policy._forbidden(ctx["request"], tool_policy.EDIT):
                raise planner.PlanError("请求中禁止修改参数")
        plan = context_builder.check_plan(dict(steps=[dict(tool=name, arguments=decision["arguments"])]), self.built)
        context_builder.recheck(plan, self.built)
        return plan, budget(self.built, plan["steps"])

    def run(self, turn, current, access):
        pages = []
        timings = []

        def fail(code, message):
            # Keep only a category, never the model's raw response or the selected inputs.
            with turn.condition:
                if turn.state != "running":
                    return
                turn.pilot_trace = dict(stop=code, candidates=list(pages), calls=len(pages),
                                        timings_ms=[t.copy() for t in timings],
                                        requested_runs=0, executed=False)
                turn.finish("failed", message)

        timer = threading.Timer(90, fail, args=("timeout","助手决策超时，未执行"))
        timer.start()
        try:
            ctx = self.built["outbound"]
            request = ctx["request"]
            context = {k:ctx[k] for k in ("parameters","units","quantity_targets","batch","requested_changes")
                       if k in ctx}
            page = (dict(names=[self.selected], group="selected") if self.selected
                    else self.catalog.search(request))
            # Small domains fit without another round trip. Ranking is not a permission filter.
            if len(self.catalog.rows) <= 5:
                page["names"] += [r["id"] for r in self.catalog.rows if r["id"] not in page["names"]]
            for _ in range(3):
                turn.check()
                service = self.verify(current(), access)
                if self.selected:
                    # The routing call already chose the fields. Do not send the draft out again.
                    if self.batch_kind:
                        args = {"axes":self.built["engineering_study"]["axes"] if self.study else self.arguments.get("axes",[])}
                    elif self.structured_edit:
                        args = {"changes":self.built["structured_changes"]}
                    else:
                        args = {}
                    decision = dict(tool=self.selected, arguments=args)
                    timings.append({})
                    break
                if any(set(p["names"]) == set(page["names"]) for p in pages):
                    raise planner.PlanError("补查没有新候选，请补充具体操作")
                pages.append(page)
                turn.emit("phase_changed", phase="deciding")
                timings.append({})
                response = tool_protocol.propose(current(), service, self.project, request, page["names"],
                    protocol="native", stream=self.data["stream"], page=True, live=turn,
                    context=context, menu=None if self.selected else self.catalog.groups, timing=timings[-1])
                turn.check()
                self.verify(current(), access)
                if response["generation"] != self.catalog.generation:
                    raise planner.PlanError("工具版本已变化")
                decision = response["decision"]
                if decision["kind"] == "search":
                    page = self.catalog.search(**decision["arguments"])
                    continue
                if decision["kind"] not in ("observe", "propose"):
                    return fail("clarify" if decision["kind"]=="clarify" else "no_action",
                                "无法确定唯一操作，请说明对象和参数，分开提交修改与计算")
                break
            else:
                raise planner.PlanError("补查次数已用尽，未生成计划")
            begin = time.monotonic()
            plan, count = self._compile(decision)
            timings[-1]["compile_duration"] = round((time.monotonic()-begin)*1000)
            with turn.condition:
                turn.check()
                turn.pilot_trace = dict(candidates=pages, tool=decision["tool"], calls=len(pages),
                                        timings_ms=timings, requested_runs=count, executed=False)
                if self.built["pilot"]["mode"] == "shadow":
                    turn.delta("影子核对："+decision["tool"]+"，没有生成可执行计划。")
                else:
                    turn.plan = plan
                    turn.emit("plan_ready", plan_id=turn.id, count=1)
                turn.finish("completed")
        except tool_protocol.ProtocolError as exc:
            fail(exc.code, str(exc))
        except planner.PlanError as exc:
            fail("validation", str(exc))
        except (AccessDenied, storage.Conflict):
            fail("stale", "工程权限或版本已变化，请重新预览")
        except Exception:
            fail("unavailable","助手授权、输入或模型失效；未切换到其他执行通道")
        finally:
            timer.cancel()
