"""One pinned scan and publication path for manual batches and approved skills."""
from . import storage as store


LIMIT = 32


def prepare(service, body, *, study=False):
    sources, mode = body["sources"], body["mode"]
    if mode not in ("scan", "cases") or not isinstance(sources, list) or not 1 <= len(sources) <= LIMIT:
        raise ValueError("请选择 1 至 32 个已保存的工况")
    if mode == "scan" and len(sources) != 1:
        raise ValueError("扫描只能选择一个基准工况")
    rows, seen, pinned = [], set(), []
    for src in sources:
        if not isinstance(src, dict) or set(src) != {"case_id", "revision_id"}:
            raise ValueError("每项来源只接受工况和版本编号")
        cid, rid = store.checked_id(src["case_id"]), store.checked_id(src["revision_id"])
        if cid in seen:
            raise ValueError("批量工况重复")
        seen.add(cid)
        root = service._case(cid, action="run")
        meta = store.read(root / "case.meta.json")
        pinned.append(dict(src, project_id=meta["project_id"]))
        rev = service.get_revision(cid, rid)
        if rev["case_id"] != cid or rev["revision_id"] != rid:
            raise ValueError("输入版本与工况不符")
        if mode == "scan":
            plans = store.validate({"config": rev["config"], "axes": body["axes"], "meshStudy": study,
                                    "remesh": rev.get("editor", {}).get("remesh")}, scan=True)
            rows = [dict(name=p["name"], values=p["values"], note=p["note"], status="queued") for p in plans]
            return rows, plans, rev, pinned
        rows.append(dict(case_id=cid, revision_id=rid, name=meta["name"], status="queued"))
    return rows, None, None, pinned


def save_variant(service, project, rev, plan, *, request=None):
    # Each generated case has its own resources, revision and history. The
    # source case's current revision can change while the batch is running.
    service.identity.require(project, "write")
    service._case(rev["case_id"], action="run")
    src = store.local(service._case(rev["case_id"]), "revisions", rev["revision_id"], "input")
    cid = service.create_case(project, plan["name"][:80], request_id=request)["case_id"]
    for name, key in rev["assets"].items():
        if service.put_asset(cid, store.local(src, name).read_bytes()) != key:
            raise ValueError("基准工况附件已改变")
    binding = rev.get("editor", {}).get("centerline")
    editor = {"centerline":binding} if binding else {}
    if plan.get("remesh"):
        editor["remesh"] = plan["remesh"]
    saved = service.save_revision(cid, plan["config"], assets=rev["assets"], editor=editor,
                                  request_id=request+"-save" if request else None)
    return cid, saved["revision_id"]


def registered_batch(task, item=None):
    """Rebuild a lost/stale view from SQL, retaining metrics only for the very same run."""
    if item is None:
        sources = [dict(case_id=s["source_case_id"], revision_id=s["source_revision_id"]) for s in task["steps"]]
        item = dict(batch_id=task["batch_id"], task_id=task["task_id"], name=task["name"],
                    created=task["created"], mode=task["kind"], digest=task["intent_digest"],
                    sources=sources[:1] if task["kind"] == "scan" else sources, rows=[])
    if item["batch_id"] != task["batch_id"] or item["digest"] != task["intent_digest"]:
        raise store.Conflict("批次与登记的任务不一致")
    old = {r["step_id"]: r for r in item["rows"]}
    rows = []
    for step in task["steps"]:
        row = old.get(step["step_id"], {})
        a = step["attempts"][-1] if step["attempts"] else None
        if a and row.get("run_id") != a["run_id"]:
            # A queued pool row has no attempt yet. Its scan coordinates describe
            # the step, not a previous run; never drop them when the worker starts.
            row = {k: row[k] for k in ("values", "note") if k in row}
        if a:
            row.update({k: a[k] for k in ("attempt_id", "case_id", "revision_id", "run_id")})
        row.update(step_id=step["step_id"], name=step["name"], progress=step.get("progress", {}),
                   status=step.get("live_status", step["status"]), error=step.get("notice") or step.get("error"))
        if row["status"] == "completed" and not step.get("result"):
            row["status"] = "unconfirmed"
        rows.append(row)
    item.update(rows=rows, status="unconfirmed" if any(r["status"] == "unconfirmed" for r in rows) else task["status"])
    return item
