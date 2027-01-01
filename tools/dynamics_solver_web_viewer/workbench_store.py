"""Compatibility adapter for the workbench v2 routes. No business state lives here."""
from pathlib import Path
import sys

# Existing scripts also import this adapter without going through server.py.
_TOOLS = str(Path(__file__).resolve().parents[1])
if _TOOLS not in sys.path:
    sys.path.insert(0, _TOOLS)
from dynamics_solver_backend import AccessDenied, Conflict, IdentityUnavailable, WorkbenchService, WorkbenchTools
# Preserve the original imports used by the legacy HTTP handlers and store tests.
from dynamics_solver_backend.solver import RUNS, RUN_TIMEOUT
from dynamics_solver_backend.storage import (check_asset, child_environment, digest, writer,
                                             read, resource_paths, safe_config)


def dispatch(workspace, exe, method, parts, body, *, identity=None):
    try:
        service = WorkbenchService(workspace, exe, timeout=RUN_TIMEOUT, origin="api",identity=identity)
        status, result = _route(service, method, parts, body)
        if identity and status == 403:
            from workbench_login import denied
            denied(identity,parts)
        return status, result
    except IdentityUnavailable as exc:
        return 503, {"error": str(exc)}
    except AccessDenied as exc:
        if identity:
            from workbench_login import denied
            denied(identity,parts)
        return 403, {"error": str(exc)}
    except Conflict as exc:
        return 409, {"error": str(exc)}


def _draft_route(service, project_id, method, path, body):
    from dynamics_solver_backend import drafts, personal_drafts, draft_workspace
    if path == ["preview"] and method == "POST":
        return 200, drafts.preview(service, project_id, body)
    catalog = service.personal_drafts(project_id)
    from dynamics_solver_backend import draft_history
    try:
        if path == ["capacity"] and method == "GET" and not body:
            return 200, draft_history.capacity(catalog.db)
        if len(path)==2 and path[1]=="history" and method=="GET":
            return 200, draft_history.page(catalog.db,path[0],body)
        if path == ["workspace"] and method == "PATCH":
            return 200, draft_workspace.remember(catalog, body)
        if not path and method == "GET":
            return 200, catalog.list(body)
        if not path and method == "POST":
            return 201, catalog.write("create", body)
        if len(path) in (2,3) and path[1] == "buffers":
            from dynamics_solver_backend import draft_buffers
            return draft_buffers.route(catalog, path[0], path[2:], method, body)
        if len(path) == 2 and path[0] == "operations" and method == "GET" and not body:
            return 200, catalog.operation(path[1])
        if len(path) == 2 and path[1] == "events" and method == "GET":
            return 200, catalog.events(path[0], body)
        if len(path) == 1 and method == "GET":
            return 200, catalog.get(path[0], body)
        if len(path) == 1 and method == "PATCH":
            return 200, catalog.write("edit", body, path[0])
        if len(path) == 2 and method == "POST":
            did, action = path
            if action=="checkpoint":
                return 200, draft_history.checkpoint(catalog.db,did,body)
            if action=="restore-preview":
                return 200, catalog.restore_preview(did,body)
            if action=="restore":
                return 200, catalog.write(action,body,did)
            if action == "publish":
                return 200, draft_workspace.publish(catalog, did, body)
            if action == "validate":
                return 200, catalog.validate(did, body)
            if action == "preview":
                return 200, catalog.preview(did, body)
            if action in ("trash", "recover"):
                return 200, catalog.write(action, body, did)
    except personal_drafts.TooLarge as exc:
        return 413, {"error": str(exc)}
    except personal_drafts.DraftConflict as exc:
        return 409, {"error": str(exc), **exc.details}
    raise KeyError("unknown API")


def _route(service, method, parts, body):
    if parts == ["draft-workspace"] and method == "GET" and not body:
        from dynamics_solver_backend import draft_workspace
        return 200, draft_workspace.resume(service)
    if (getattr(service.identity,"session_key",None) and
            (parts[:1] in (["accounts"], ["audit"]) or
             len(parts)==3 and parts[2] in ("members","emergency-stop"))):
        from workbench_login import account_route
        return account_route(service,method,parts,body)
    if method == "GET" and parts == ["tasks"]:
        return 200, service.list_tasks(body)
    if method == "GET" and parts == ["queue"]:
        return 200, service.list_tasks(body, queue=True)
    if parts[:1] == ["tools"]:
        tools = WorkbenchTools(service)
        if parts == ["tools"] and method == "GET":
            return 200, tools.catalog()
        if parts == ["tools", "execute"] and method == "POST":
            result = tools.execute(body)
            if result["ok"]:
                return 200, result
            return {"permission_denied": 403, "not_found": 404, "conflict": 409,
                    "operation_failed": 500}.get(result["error"]["code"], 422), result
        raise KeyError("unknown API")
    if len(parts) == 3 and parts[0] == "tasks" and parts[2] == "retry" and method == "POST":
        return 200, service.retry_task(parts[1], body)
    if len(parts) == 3 and parts[0] == "tasks" and parts[2] == "cancel" and method == "POST":
        if set(body) == {"confirmed"} and body["confirmed"] is True:
            return 200, service.cancel_task(parts[1])
        raise AccessDenied("取消任务需要明确确认")
    if body.keys() & {"actor", "actor_id", "user_id", "owner_id", "workspace_id", "permissions",
                      "project_id", "role", "created_by", "confirmed", "task_id", "step_id", "attempt_id", "origin"}:
        raise AccessDenied("身份、工程归属及权限由服务端确定")
    # Only the original dedicated routes select write operations; never dispatch
    # an arbitrary tool name supplied by a caller with these permissions.
    call = WorkbenchTools(service, permissions=("read", "write", "run", "cancel")).call
    if parts == ["me"]:
        if method == "GET":
            return 200, call("get_me")
        if method == "PATCH" and set(body) == {"display_name"}:
            return 200, service.rename_me(body["display_name"])
        raise ValueError("仅可修改当前账号显示名")
    if len(parts) == 3 and parts[0] == "projects":
        if method == "POST" and parts[2] == "equilibrium":
            if "config" not in body or set(body) - {"config", "files"}:
                raise ValueError("静力预览仅接受当前工况参数和已绑定附件")
            return 200, service.preview_equilibrium(parts[1], body["config"], body.get("files"))
        if method == "GET" and parts[2] == "access":
            return 200, call("project_access", project_id=parts[1])
    if len(parts) >= 3 and parts[0] == "projects" and parts[2] == "drafts":
        return _draft_route(service, parts[1], method, parts[3:], body)
    if len(parts) in (4,5) and parts[0]=="projects" and parts[2]=="attachments":
        from dynamics_solver_backend.geometry_library import AttachmentLibrary
        library=AttachmentLibrary(service,parts[1],parts[3])
        if method=="GET":
            return (200, library.get(parts[4])) if len(parts)==5 else (200, {"items":library.list()})
        if method=="POST" and len(parts)==4:
            return 201, library.publish(body)
        raise KeyError("unknown API")
    if len(parts) in (3, 4) and parts[0] == "projects" and parts[2] == "materials":
        library = service.materials(parts[1])
        if method == "GET":
            return (200, library.get(parts[3])) if len(parts)==4 else (200, {"items":library.list()})
        if method == "POST" and len(parts)==3:
            return 201, library.publish(body)
        if method == "PATCH" and len(parts)==4:
            return 200, library.archive(parts[3],body)
        raise KeyError("unknown API")
    if len(parts) in (3, 4) and parts[0] == "projects" and parts[2] == "geometries":
        library = service.geometries(parts[1])
        if method == "GET":
            return (200, library.get(parts[3])) if len(parts) == 4 else (200, {"items": library.list()})
        if method == "POST" and len(parts) == 3:
            return 201, library.publish(body)
        raise KeyError("unknown API")
    if method == "POST" and parts == ["comparisons", "preview"]:
        return 200, call("preview_comparison", **body)
    if method == "POST" and parts == ["comparisons", "view"]:
        if set(body) != {"sources","query"}:
            raise ValueError("请指定对比运行与查询条件")
        return 200, service.view_comparison(**body)
    if method == "POST" and parts == ["reports"]:
        from dynamics_solver_backend import artifacts
        if set(body) != {"sources","view","kind","snapshot"}:
            raise ValueError("报告需要明确的运行、视图和格式")
        return 200, artifacts.export(service, **body, renderer=Path(__file__).with_name("report_renderer.cjs"))
    if parts == ["templates"] and method == "GET":
        return 200, {"items": call("list_templates")}
    if method == "POST" and parts == ["inputs", "material"]:
        from dynamics_solver_backend.storage import run_rules
        return 200, run_rules(body, "--material")
    if method == "POST" and parts == ["inputs", "material-curve"]:
        from dynamics_solver_backend.material_library import curve_preview
        return 200, curve_preview(body)
    if method == "POST" and parts in (["inputs", "describe"], ["inputs", "preview"]):
        return 200, call("describe_input" if parts[1] == "describe" else "preview_input", **body)
    if len(parts) == 2 and parts[0] == "tasks" and method == "GET":
        return 200, service.get_task(parts[1])
    if len(parts) == 3 and parts[0] == "tasks" and parts[2] == "events" and method == "GET":
        return 200, service.task_events(parts[1], body)
    if len(parts) == 2 and parts[0] == "task-requests" and method == "GET":
        return 200, service.find_task(parts[1])
    if len(parts) == 3 and parts[0] == "tasks" and parts[2] == "reconcile" and method == "POST":
        if body:
            raise ValueError("核对仅使用已登记的任务，不接受新输入")
        return 200, service.reconcile_task(parts[1])
    if len(parts) == 5 and parts[0] == "tasks" and parts[2] == "steps" and parts[4] == "result" and method == "GET":
        return 200, service.task_result(parts[1], parts[3])
    if parts[:1] == ["batches"]:
        from workbench_batch import batches
        if method=="GET" and len(parts)==3 and parts[2]=="report":
            from dynamics_solver_backend import batch_report
            _, batch = batches(service,"GET",[parts[1]],{})
            data = batch_report.analyze(service,batch)
            return 200, dict(data,html=batch_report.render(data))
        return batches(service, method, parts[1:], body)
    request_id = body.get("request_id")
    if len(parts) == 2 and parts[0] == "operations" and method == "GET":
        return 200, call("get_operation", request_id=parts[1])
    if len(parts) == 2 and parts[0] == "files" and method == "GET":
        return 200, service.download_file(parts[1])
    if parts == ["projects"]:
        if method == "GET":
            return 200, {"items": call("list_projects")}
        if method == "POST":
            return 201, call("create_project", name=body.get("name"), request_id=request_id)
    if len(parts) == 3 and parts[0] == "projects" and parts[2] == "cases":
        if method == "GET":
            return 200, {"items": call("list_cases", project_id=parts[1])}
        if method == "POST" and parts[1] != "legacy":
            return 201, call("create_case", project_id=parts[1], name=body.get("name"), request_id=request_id)
    if len(parts) < 2 or parts[0] != "cases":
        raise KeyError("unknown API")
    cid, tail = parts[1], parts[2:]
    if method == "GET" and tail == ["legacy-files"]:
        return 200, {"items": service.legacy_files(cid)}
    if len(tail) == 3 and method == "GET" and tail[2] == "files":
        if tail[0] == "revisions":
            return 200, {"items": service.revision_files(cid, tail[1])}
        if tail[0] == "runs":
            return 200, {"items": service.run_files(cid, tail[1])}
    if len(tail) == 3 and tail[0] == "runs":
        if tail[2] == "playback" and method == "POST":
            return 200, service.playback(cid, tail[1], body)
        if tail[2] == "reports" and method == "GET":
            return 200, {"items": service.list_reports(cid, tail[1])}
        if tail[2] == "reports" and method == "POST" and set(body) == {"html"}:
            return 201, service.save_report(cid, tail[1], body["html"])
        if tail[2] == "publish" and method == "POST" and not body:
            return 200, service.resume_publication(cid, tail[1])
    if tail[:1] == ["runs"] and len(tail) >= 3:
        if method == "GET" and len(tail)==4 and tail[2]=="download":
            return 200, service.read_output(cid,tail[1],tail[3])
        if method == "GET" and tail[2:] == ["outputs", "catalog"]:
            return 200, call("output_catalog", case_id=cid, run_id=tail[1])
        queries = {"frames": "read_frames", "series": "read_series", "metrics": "metrics"}
        if method == "POST" and len(tail) == 3 and tail[2] in queries:
            return 200, call(queries[tail[2]], case_id=cid, run_id=tail[1], query=body)
    if not tail:
        if method == "GET":
            return 200, call("get_case", case_id=cid)
        if method == "PATCH":
            return 200, call("rename_case", case_id=cid, name=body.get("name"), expected=body.get("expected"))
    if method == "POST":
        if tail == ["assets"]:
            return 201, call("put_asset", case_id=cid, data=body["data"])
        if tail == ["revisions"]:
            return 200, call("save_revision", case_id=cid, config=body["config"],
                             base_revision=body.get("base_revision"), assets=body.get("assets"),
                             editor=body.get("editor"), request_id=request_id, draft_source=body.get("draft_source"))
        if tail == ["runs"]:
            result = call("submit_run", case_id=cid, revision_id=body["revision_id"], request_id=body["request_id"])
            return (202 if result["started"] else 200), result["run"]
        if len(tail) == 3 and tail[0] == "runs" and tail[2] == "cancel":
            return 200, call("cancel_run", case_id=cid, run_id=tail[1])
    if method == "GET":
        if tail == ["revisions"]:
            return 200, {"items": call("list_revisions", case_id=cid)}
        if tail == ["runs"]:
            return 200, {"items": call("list_runs", case_id=cid)}
        if len(tail) == 2 and tail[0] == "run-requests":
            run = call("find_run", case_id=cid, request_id=tail[1])
            if run is None:
                raise KeyError("request_id")
            return 200, run
        if len(tail) == 2 and tail[0] == "revisions":
            return 200, call("get_revision", case_id=cid, revision_id=tail[1])
        if len(tail) == 3 and tail[0] == "revisions" and tail[2] == "export":
            return 200, service.export_revision(cid, tail[1])
        if len(tail) == 2 and tail[0] == "runs":
            return 200, call("get_run", case_id=cid, run_id=tail[1])
        if len(tail) == 3 and tail[0] == "runs" and tail[2] == "status":
            return 200, call("get_run_status", case_id=cid, run_id=tail[1])
    raise KeyError("unknown API")
