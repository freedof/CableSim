"""Serial batches of pinned workbench revisions. Runs use the ordinary solver path."""
import json
import threading
import time

from dynamics_solver_backend import AccessDenied, IdentityUnavailable, storage as store
from dynamics_solver_backend.batch_inputs import prepare, registered_batch, save_variant
from dynamics_solver_backend.mysql_tasks import task_status
from dynamics_solver_backend.mysql_pool import describe_run
from dynamics_solver_backend.service import title
from dynamics_solver_backend.solver import CapacityBusy
from dynamics_solver_backend.task_progress import ACTIVE_BATCHES as ACTIVE


def run_one(service, path, batch, row, stop):
    cid = row["case_id"]
    request_id = store.uid()
    while not stop.is_set():
        with store.LOCK:
            if stop.is_set():
                break
            try:
                _, run = service._submit_run(cid, row["revision_id"], request_id, step_id=row.get("step_id"))
            except CapacityBusy:
                pass  # All local solver slots are busy.
            else:
                row.update(status="running", run_id=run["run_id"])
                if service.tasks:
                    row["attempt_id"] = run["attempt_id"]
                store.write(path, batch)
                break
        stop.wait(0.5)
    if row["status"] != "running":
        row["status"] = "skipped"
        return
    while True:
        monitor = service.cancel_run if stop.is_set() else service.get_run_status
        record = monitor(cid, row["run_id"])
        if record["status"] not in ("running", "cancelling"):
            break
        time.sleep(0.15)
    row.update(status=record["status"], error=record.get("error", ""), progress=record.get("progress", {}))
    if row["status"] == "completed":
        try:
            row.update(service.batch_readings(cid, row["run_id"]))
        except (ValueError, OSError):
            row["note"] = "结果已保留，无法读取张力统计"


def worker(service, path, batch, plans, rev, stop):
    try:
        for i, row in enumerate(batch["rows"]):
            if stop.is_set():
                row["status"] = "skipped"
                continue
            try:
                if plans:
                    cid, rid = save_variant(service, batch["project_id"], rev, plans[i])
                    row.update(case_id=cid, revision_id=rid)
                run_one(service, path, batch, row, stop)
            except IdentityUnavailable:
                # Losing the management connection is not a failed solve. Freeze the queue.
                batch["task_error"] = "数据库回执待核对，未继续派发"
                batch["status"] = "unconfirmed"
                return
            except Exception as exc:
                row.update(status="failed", error=str(exc))
            with store.LOCK:
                store.write(path, batch)
        success = all(x["status"] == "completed" for x in batch["rows"])
        batch["status"] = "completed" if success else "cancelled" if stop.is_set() else "failed"
    finally:
        with store.LOCK:
            try:
                if service.tasks and not batch.get("task_error"):
                    try:
                        service.tasks.close_batch(batch)
                    except (OSError, ValueError):
                        batch["task_error"] = "任务回执待核对"
                store.write(path, dict(batch, finished=time.time()))
            finally:
                ACTIVE.pop(path, None)


def snapshot(service, path):
    item = store.read(path)
    for source in item["sources"]:
        service._case(source["case_id"])
    if "project_id" in item:
        service.identity.require(item["project_id"])
    if service.tasks and item.get("task_id") and path not in ACTIVE:
        if item.get("pool"):
            task = service.get_task(item["task_id"])
            item = registered_batch(task, item)
            if item["status"] not in ("queued", "running", "cancelling"):
                for row in item["rows"]:
                    if row["status"] == "completed":
                        try:
                            row.update(service.batch_readings(row["case_id"], row["run_id"]))
                        except (ValueError, OSError):
                            row["note"] = "结果已保留，无法读取张力统计"
            return item
        if (item.get("task_error") or item["status"] == "running"
                or any(r["status"] == "publish_pending" for r in item["rows"])):
            return registered_batch(service.get_task(item["task_id"]), item)
        if item["status"] != "running":
            item["status"] = task_status({row["status"] for row in item["rows"]})
    if item["status"] != "running":
        return item
    stop = ACTIVE.get(path)
    if stop is None:
        item["status"] = "interrupted"
        for row in item["rows"]:
            if row["status"] in ("running", "queued"):
                row["status"] = "interrupted"
    else:
        if stop.is_set():
            item["status"] = "cancelling"
        for row in item["rows"]:
            if row["status"] == "running":
                state = service.get_run_status(row["case_id"], row["run_id"])
                row["progress"] = state.get("progress", {})
    return item


def proposed_batch(service, turn, approval):
    """Reconstruct only from the original turn. The client can confirm but cannot edit rows."""
    built = turn.snapshot.built
    mode = built["outbound"]["batch"]["mode"]
    sources = [dict(case_id=r["case_id"],revision_id=r["revision_id"]) for r in built["batch"]]
    body = dict(name=("参数扫描" if mode=="scan" else "批量计算")+" · "+turn.id[:8],
                mode=mode, sources=sources, request_id="agent-"+turn.id)
    if mode=="scan":
        body["axes"] = turn.plan["steps"][0]["arguments"]["axes"]
    with store.LOCK:
        rows, plans, revision, _ = prepare(service,body)
        if "pilot" in built:
            from dynamics_solver_agent.pilot import budget
            if len(rows) != budget(built, turn.plan["steps"]):
                raise store.Conflict("实际批次规模与提议不符")
        extra = {}
        if "engineering_study" in built:
            from dynamics_solver_agent import engineering_study
            extra["study"] = engineering_study.preview(built["engineering_study"], plans,
                                                       revision["config"],built["outbound"]["request"])
        digest = store.digest(json.dumps([turn.snapshot.digest,body,rows,plans],
                              sort_keys=True,allow_nan=False).encode())
        if not approval:
            return 200, dict(mode=mode, rows=rows, digest=digest, sources=sources, **extra)
        if set(approval)!={"digest","confirmed"} or approval["confirmed"] is not True or approval["digest"]!=digest:
            raise store.Conflict("批次内容或审批摘要不一致，请重新规划")
        return batches(service,"POST",[],body)


def batches(service, method, tail, body):
    workspace = service.workspace
    directory = store.local(workspace, "batches")
    with store.LOCK:
        if not tail and method == "GET":
            items = []
            for path in directory.glob("*.json"):
                try:
                    b = snapshot(service, path)
                except AccessDenied:
                    continue
                done = sum(row["status"] == "completed" for row in b["rows"])
                summary = dict(batch_id=b["batch_id"], name=b["name"], created=b["created"],
                               status=b["status"], count=len(b["rows"]), done=done)
                if "task_id" in b:
                    summary["task_id"] = b["task_id"]
                items.append(summary)
            return 200, {"items": sorted(items, key=lambda r: -r["created"])}
        if tail:
            path = store.local(directory, store.checked_id(tail[0])+".json")
            if method == "POST" and tail[1:] == ["cancel"]:
                item = store.read(path)
                if service.pool and item.get("pool"):
                    service.cancel_task(item["task_id"])
                elif service.tasks:
                    service.tasks.authorize_stop(item["task_id"],item["batch_id"])
                if path in ACTIVE:
                    for source in item["sources"]:
                        service._case(source["case_id"], action="cancel")
                    if "project_id" in item:
                        service.identity.require(item["project_id"], "cancel")
                    ACTIVE[path].set()
            elif method != "GET" or len(tail) != 1:
                raise KeyError("batch")
            return 200, snapshot(service, path)
        if method != "POST":
            raise KeyError("method")
        key = store.checked_id(body["request_id"])
        key = service.get_me()["user_id"] + ":" + key
        bid = store.digest(key.encode())[:32]
        path = store.local(directory, bid+".json")
        fingerprint = store.digest(json.dumps(body, sort_keys=True, allow_nan=False).encode())
        if path.exists():
            item = snapshot(service, path)
            if item["digest"] != fingerprint:
                if service.tasks:
                    raise store.Conflict("同一请求不可更换批次参数")
                raise ValueError("同一请求不可更换批次参数")
            return 200, item
        if service.tasks:
            previous = service.tasks.by_request(body["request_id"])
            if previous:
                if previous["batch_id"] != bid or previous["intent_digest"] != fingerprint:
                    raise store.Conflict("同一请求号不能更换任务或批次参数")
                return 200, registered_batch(service.get_task(previous["task_id"]))
        if any(p.parent == directory for p in ACTIVE):
            return 409, {"error": "已有批次正在执行，请在批次记录中查看"}
        if not service.solver_exe.is_file():
            raise ValueError("未找到 Release 求解器")
        name = title(body.get("name"))
        rows, plans, rev, pinned = prepare(service, body)
        batch = dict(batch_id=bid, digest=fingerprint, name=name, mode=body["mode"], created=time.time(),
                     sources=body["sources"], status="running", rows=rows)
        if plans:
            batch["axes"] = body["axes"]
        if service.pool:
            if plans:
                batch["project_id"] = service.create_project(name, request_id="scan-"+bid)["project_id"]
                for row, plan in zip(rows, plans):
                    cid, rid = save_variant(service, batch["project_id"], rev, plan)
                    row.update(case_id=cid, revision_id=rid)
            specs = [describe_run(service, r["case_id"], r["revision_id"], store.uid()) for r in rows]
            service.pool.submit(body["request_id"], batch["mode"], name, pinned, rows, specs, fingerprint, batch)
            store.write(path, batch)
            return 202, batch
        if service.tasks:
            service.tasks.reserve_batch(batch, body["request_id"], pinned)
        try:
            if plans:
                project = service.create_project(name)
                batch["project_id"] = project["project_id"]
                if service.tasks:
                    service.tasks.scan_project(batch["task_id"], batch["project_id"])
            store.write(path, batch)
            stop = ACTIVE[path] = threading.Event()
            threading.Thread(target=worker, args=(service, path, batch, plans, rev, stop), daemon=True).start()
        except Exception:
            ACTIVE.pop(path, None)
            if service.tasks:
                for row in rows:
                    row.update(status="failed", error="批次准备失败，未启动求解器")
                service.tasks.close_batch(batch)
                store.write(path, dict(batch, status="failed", finished=time.time()))
            raise
        return 202, snapshot(service, path)
