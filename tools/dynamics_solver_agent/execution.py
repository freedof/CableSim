"""Compile a validated model turn into one immutable, bounded workbench operation."""
import base64
import logging
import threading
import time

from dynamics_solver_backend import AccessDenied, WorkbenchService, mysql_plans as plans, storage
from . import context_builder, decision, registry
from .planner import PlanError
from .tool_policy import BACKGROUND as OPERATIONS

RULES = "workbench-plan-v1"


def _preview(service, spec):
    ref = spec.get("reference")
    if ref:
        candidate = registry.preview(ref["id"], ref["digest"], spec["edits"])
        candidate["assets"] = {name: storage.digest(base64.b64decode(value, validate=True))
                               for name, value in candidate["files"].items()}
    else:
        cid, rev = spec["case_id"], spec["revision_id"]
        meta = service.get_case(cid)
        head = spec.get("history_head",rev)
        if "history_head" in spec and (spec["tools"]!=["run_solver"] or spec["save"] or spec["edits"] or spec["runs"]!=1):
            raise PlanError("历史版本只能原样复算一次。")
        if (meta["project_id"], meta.get("revision_id"), meta["name"]) != (spec["project_id"], head, spec["name"]):
            raise storage.Conflict("工况名称或当前版本已变化，请重新规划")
        candidate = service.preview_input(dict(kind="revision", case_id=cid, revision_id=rev),
            [dict(path=k, value=v) for k, v in spec["edits"].items()], target="new_revision")
    if not candidate.get("valid", True) or candidate.get("removed_assets"):
        raise PlanError("输入或附件校验失败，不能执行")
    return candidate


def model_key(model):
    # A process-local version changes at boot. Pin the configured destination
    # and model, not the API key, so a restart does not invalidate a fixed plan.
    return registry.fingerprint([model.model, model.endpoint.geturl() if model.endpoint else None])


def compile_plan(service, turn, data, model):
    snapshot, plan = turn.snapshot, turn.plan
    if turn.state != "completed" or not plan or not plan.get("steps"):
        raise PlanError("仅支持已生成并校验完成的操作计划")
    context_builder.recheck(plan,snapshot.built)
    tools = [step["tool"] for step in plan["steps"]]
    built = snapshot.built
    project = storage.checked_id(data["project_id"])
    if not service.pool or (snapshot.project and project != snapshot.project):
        raise PlanError("请使用规划时的工程及计算池")
    actor = service.identity
    access = actor.require(project)
    run = "run_solver" in tools
    save = built["copy"] or "save_case" in tools or (run and "update_parameters" in tools)
    if (set(tools) - OPERATIONS or not (save or run) or
            ("get_tension_history" in tools and (not run or tools[-1] != "get_tension_history"))
            or (run and tools[tools.index("run_solver")+1:] not in ([], ["get_tension_history"]))):
        raise PlanError("后台仅支持校验、保存、单次计算及提取缆口张力；页面操作请单独提出")
    edits = plan["steps"][0]["arguments"].get("changes", {})
    spec = dict(plan_id=turn.id, workspace_id=actor.workspace_id, creator=actor.actor_id, project_id=project,
        project=service._project(project)["name"], grant=[access["role"],access["revision"],access["granted_at"]],
        requires=(["write"] if save else []) + (["run"] if run else []),
        expires=time.time()+600, rules=RULES, snapshot=snapshot.digest, model_version=snapshot.data["version"],
        model_key=model_key(model),
        scope=built["outbound"]["scope"], skills=[s["title"] for s in built["skills"]],
        permitted_tools=sorted(OPERATIONS.intersection(built["outbound"]["available_tools"])),
        tools=tools, save=save, runs=int(run), edits=edits, run_request="agent-"+turn.id if run else None)
    plans.authorize(access, spec)
    if "pilot" in built:
        spec["pilot"] = built["pilot"]
    if built.get("memories"):
        spec.update(memories=built["memories"], memory_project=snapshot.project)
    if built.get("mentions"):
        if spec["project_id"] != snapshot.project:
            raise storage.Conflict("引用不能跨工程执行")
        spec["mentions"] = built["mentions"]
    expected = {"project_id","turn_id"}
    if built["copy"]:
        row = built["reference"]
        spec.update(reference={k:row[k] for k in ("id","digest","title")}, name=row["title"]+" 对照")
    else:
        expected.update(["case_id","revision_id"])
        if snapshot.data["context"]["dirty"] or snapshot.project != project:
            raise PlanError("请先保存当前工况再生成后台计划")
        cid, rev = storage.checked_id(data["case_id"]), storage.checked_id(data["revision_id"])
        if "pilot" in built and built.get("pilot_base") != dict(case_id=cid, revision_id=rev):
            raise storage.Conflict("审批目标与助手预览时的工况或版本不符")
        if "history_head" in built:
            spec["history_head"] = built["history_head"]
        spec.update(case_id=cid, revision_id=rev, name=service.get_case(cid)["name"])
        # Use the same effective values as the editor, including defaults not written in old JSON.
        base = service.describe_input(dict(kind="revision", case_id=cid, revision_id=rev))
        actual = {f["path"]: f["value"] for f in base["fields"]}
        if any(actual.get(k) != v for k, v in built["outbound"]["parameters"].items()):
            raise storage.Conflict("规划参数与保存版本不符")
    if set(data) != expected:
        raise PlanError("计划只接受目标工程和固定版本，不接受额外指令")
    candidate = _preview(service, spec)
    if "goal" in built["outbound"]:
        goal = built["outbound"]["goal"]
        decision.check_steps(plan, goal)
        if not 1 <= turn.proposals <= goal["model_limit"]:
            raise PlanError("规划次数不符")
        spec["goal"] = dict(goal, model_calls=turn.proposals)
        if "parent" in built:
            parent = built["parent"]
            if (spec.get("case_id") != parent["case_id"] or spec.get("revision_id") != parent["revision_id"]
                    or candidate["candidate_digest"] == parent["candidate_digest"] or not candidate["changes"]):
                raise PlanError("需在上一档的原工况版本上实际修改参数，不允许重复计算")
            spec["parent"] = parent
    if built["copy"] and candidate["candidate_digest"] != plan["candidate_digest"]:
        raise storage.Conflict("参考输入已改变")
    spec.update({k:candidate[k] for k in ("candidate_digest","changes","reviews","assets")})
    return plans.save(actor, spec)


def _check(service, spec):
    if not service.pool or spec["rules"] != RULES or time.time() >= spec["expires"]:
        raise storage.Conflict("计划已过期或执行规则变化")
    # Existing immutable v1 receipts predate permitted_tools. Never grant a new operation on resume.
    permitted = OPERATIONS.intersection(spec.get("permitted_tools", OPERATIONS))
    actual = set(spec["tools"])
    if "pilot" in spec:
        from .pilot import verify_recipe
        verify_recipe(service, spec)
    if spec["save"]:
        actual.add("save_case")
    if spec["runs"]:
        actual.add("run_solver")
    if spec["edits"]:
        actual.add("update_parameters")
    if not actual <= permitted or spec["scope"]=="check":
        raise PlanError("执行步骤超出本轮可用工具范围")
    plans.authorize(service.identity.require(spec["project_id"]), spec)
    if service._project(spec["project_id"])["name"] != spec["project"]:
        raise storage.Conflict("工程名称已变化，请重新确认")


def verify(service, spec):
    _check(service, spec)
    if spec.get("mentions"):
        from .experience import resolve
        resolve(service, spec["project_id"], spec["mentions"])
    if spec.get("memories"):
        from .memory_store import materialize
        materialize(service, spec["memory_project"], spec["memories"])
    candidate = _preview(service, spec)
    if any(candidate[k] != spec[k] for k in ("candidate_digest","changes","reviews","assets")):
        raise storage.Conflict("输入、校验结果或附件已变化")
    return candidate


class _UnconfirmedWrite(storage.Conflict):
    pass


def _operation(service, request, action, expected):
    try:
        op = service.get_operation(request)
    except FileNotFoundError:
        return None
    if (op["status"] != "completed" or op["action"] != action or op["request_id"] != request
            or any(op["target"].get(k) != v for k,v in expected.items())):
        raise _UnconfirmedWrite("原写入回执不完整或不匹配，已停止。请核对工况和版本，不会重复写入。")
    return op["result"]


def _resume_saved(service, spec, progress):
    """Only a positive, actor-bound receipt can explain a changed revision head."""
    key = spec["plan_id"]
    cid = spec.get("case_id")
    if spec.get("reference"):
        created = _operation(service, "copy-"+key, "create_case", {"project_id":spec["project_id"]})
        if not created:
            if progress.get("case_id"):
                raise _UnconfirmedWrite("找不到原副本的写入回执，已停止。请核对副本编号。")
            return False
        cid = created["case_id"]
        if (created["name"] != spec["name"] or progress.get("case_id",cid) != cid):
            raise storage.Conflict("原副本不匹配")
        progress.update(case_id=cid, create_request="copy-"+key)
    saved = _operation(service, "save-"+key, "save_revision",
                       dict(case_id=cid,base_revision=spec.get("revision_id")))
    if not saved:
        if progress.get("revision_id"):
            raise _UnconfirmedWrite("找不到原版本的写入回执，已停止。请核对版本编号。")
        return False
    rev = saved["revision_id"]
    meta = service.get_case(cid)
    if (saved["case_id"] != cid or meta["project_id"] != spec["project_id"]
            or meta["name"] != spec["name"] or meta["revision_id"] != rev
            or progress.get("revision_id",rev) != rev):
        raise storage.Conflict("已保存后发生其他修改")
    progress.update(case_id=cid, revision_id=rev, save_request="save-"+key)
    return True


def _prepare(service, spec, progress, persist):
    _check(service, spec)
    if spec["save"] and _resume_saved(service, spec, progress):
        return
    progress["stage"] = "validate"
    persist()
    candidate = verify(service, spec)
    progress["stage"] = "save" if spec["save"] else "verify"
    persist()
    key = spec["plan_id"]
    cid, rev = spec.get("case_id"), spec.get("revision_id")
    if spec.get("reference"):
        _check(service, spec)
        request = "copy-"+key
        cid = service.create_case(spec["project_id"], spec["name"], request_id=request)["case_id"]
        progress.update(case_id=cid, create_request=request)
        persist()
        for name, data in candidate["files"].items():
            _check(service, spec)
            if service.put_asset(cid, base64.b64decode(data, validate=True)) != spec["assets"][name]:
                raise storage.Conflict("附件摘要不符")
    if spec["save"]:
        _check(service, spec)
        request = "save-"+key
        rev = service.save_revision(cid, candidate["config"], base_revision=rev,
                                    assets=spec["assets"], request_id=request)["revision_id"]
        progress["save_request"] = request
    progress.update(case_id=cid, revision_id=rev)


def _submit(service, spec, progress, persist):
    _prepare(service, spec, progress, persist)
    cid, rev = progress["case_id"], progress["revision_id"]
    progress["stage"] = "verify"
    persist()
    fixed = service.get_revision(cid,rev)
    if registry.fingerprint([fixed["config"], fixed["assets"]]) != spec["candidate_digest"]:
        raise storage.Conflict("保存版本与计划不符")
    if not spec["runs"]:
        return "completed"
    progress["stage"] = "submit"
    persist()
    _check(service, spec)
    started, _ = service.submit_run(cid, rev, spec["run_request"])
    if not started:
        raise storage.Conflict("提交编号已使用，请核对任务记录")
    return None  # The F22 enqueue transaction already moved this plan to waiting.


def _collect(service, row, progress, persist):
    spec = row["recipe"]
    cid, rid = progress["case_id"], progress["run_id"]
    result = service.get_run_status(cid, rid)
    progress["run_status"] = result["status"]
    if "goal" in spec:
        if result["status"] == "completed":
            progress["stage"] = "analyze"
            persist()
        decision.collect(service, row, progress)
        if result["status"] == "completed":
            return "completed"
    if result["status"] != "completed":
        if result["status"] == "cancelled":
            return "cancelled"
        progress["error"] = "计算未成功，请查看任务记录"
        return "failed"
    if "get_tension_history" in spec["tools"]:
        progress["stage"] = "analyze"
        persist()
        metric = service.metrics(cid, rid, dict(quantity="fairlead_tension", operation="max", sampling="saved_frames"))
        if metric["value"] is None:
            raise PlanError("没有有效张力")
        progress.update(peak_N=metric["value"], peak_s=metric["at"]["time_s"], samples=metric["valid_count"])
        if spec.get("reference"):
            ref = spec["reference"]
            row = registry.reference(ref["id"])
            if row["digest"] != ref["digest"]:
                raise PlanError("参考数据已改变")
            progress["comparison"] = registry.compare_peak(row, service.get_run(cid,rid)["config"], metric)
    return "completed"


class _Stopped(Exception):
    pass


def advance(workspace, exe, wid, token, row):
    progress, spec = row["receipt"], row["recipe"]

    def persist(state="executing"):
        if plans.checkpoint(wid, token, progress, state) == "cancelled" and state=="executing":
            raise _Stopped

    try:
        service = WorkbenchService(workspace, exe, _plan_claim=token)
        if spec.get("skill") in ("mesh-study",plans.VERIFICATION):
            from . import mesh_study
            state = mesh_study.advance(service, row, persist)
        elif row["task_id"]:
            state = _collect(service, row, progress, persist)
        else:
            state = _submit(service, spec, progress, persist)
    except _Stopped:
        return
    except _UnconfirmedWrite as exc:
        state, progress["error"] = "blocked", str(exc)
    except AccessDenied:
        state, progress["error"] = "blocked", "用户或工程权限已变化"
    except (FileNotFoundError, ValueError, PlanError):
        state, progress["error"] = "blocked", ("计算结束，结果或比较依据不可用" if row["task_id"]
                                               else "输入或授权条件已变化，请核对已完成步骤再重新规划")
    except Exception as exc:
        logging.error("Agent plan %s stopped: %s", row["plan_id"], type(exc).__name__)
        state, progress["error"] = "blocked", ("任务已结束，读取结果失败。重新核对只会读取原运行。"
                                               if row["task_id"] else "操作未确认，请核对工况及任务，不会自动重试")
    if state:
        persist(state)


def start(workspace, exe):
    wid = plans.preflight(workspace)

    def dispatch():
        while True:
            try:
                with plans.take(wid) as job:
                    if job:
                        advance(workspace, exe, wid, *job)
                        continue
            except Exception as exc:
                logging.error("Agent plan queue unavailable: %s", type(exc).__name__)
                time.sleep(2)
            time.sleep(.5)

    threading.Thread(target=dispatch, name="agent-plans", daemon=True).start()
