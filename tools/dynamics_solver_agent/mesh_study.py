"""Built-in mesh study: fixed revision, one approval, one F22 batch, no model or retries."""
from copy import deepcopy
import math
import time

from dynamics_solver_backend import AccessDenied, batch_inputs, batch_report, mysql_plans, storage
from dynamics_solver_backend.mysql_pool import describe_run
from . import registry, skill_catalog
from .planner import PlanError


def _number(value):
    return type(value) in (float, int) and abs(value) < 1e100 and math.isfinite(value)


def inputs(data):
    if (not isinstance(data, dict) or set(data) - {"base", "sizes_m", "budget", "tolerance_N"}
            or not isinstance(data.get("base"), dict) or set(data["base"]) != {"case_id", "revision_id"}):
        raise PlanError("须指定基准工况和已保存的版本")
    base = {k: storage.checked_id(v) for k, v in data["base"].items()}
    sizes, budget = data.get("sizes_m"), data.get("budget")
    if (not isinstance(sizes, list) or not 2 <= len(sizes) <= 3
            or not all(_number(d) and d > 0 for d in sizes) or len(set(sizes)) != len(sizes)):
        raise PlanError("请指定 2 至 3 档互不重复的正网格尺寸（m）")
    if type(budget) is not int or not len(sizes) <= budget <= 3:
        raise PlanError("计算预算须覆盖全部网格且最多 3 次，不会部分提交")
    if "tolerance_N" in data and (not _number(data["tolerance_N"]) or data["tolerance_N"] < 0):
        raise PlanError("最细两档峰值的绝对差上限必须是非负数（N）")
    return base, [dict(key="geometry.ds", values=sorted(sizes, reverse=True))]


def _package(spec):
    item = next((s for s in registry.skill_index() if s["id"] == "mesh-study"), None)
    if not item or spec["skill"] != item["id"]:
        raise PlanError("未安装此技能")
    flow = skill_catalog.load(item)
    if (type(spec["version"]) is not int or spec["version"] != item["version"]
            or type(spec["workflow_version"]) is not int or spec["workflow_version"] != item["workflow_version"]
            or flow["digest"] != spec["skill_digest"]):
        raise storage.Conflict("后台技能版本已变化，请重新预览")
    return flow


def _prepare(service, spec):
    if not service.pool or not mysql_plans.enabled():
        raise PlanError("需开启后台计划与 MySQL 计算池")
    flow = _package(spec)
    project, base = spec["project_id"], spec["base"]
    access = service.identity.require(project, "run")
    meta = service.get_case(base["case_id"])
    if meta["project_id"] != project or meta.get("revision_id") != base["revision_id"]:
        raise storage.Conflict("请选择当前工程最新的已保存版本，历史版本请先另存")
    body = dict(mode="scan", sources=[base], axes=spec["axes"])
    try:
        rows, variants, rev, pinned = batch_inputs.prepare(service, body, study=True)
    except (storage.Conflict, AccessDenied):
        raise
    except ValueError as exc:
        raise PlanError(str(exc)) from exc
    grids = verified_grids(rev,variants)
    checks = dict(grant=[access["role"], access["revision"], access["granted_at"]],
                  project=service._project(project)["name"], name=meta["name"],
                  steps=flow["steps"], grids=grids, runs=len(rows), run_limit=mysql_plans.skill_limit(),
                  solver_build=storage.digest(service.solver_exe.read_bytes()),
                  candidate_digest=registry.fingerprint([body, rev["config"], rev["assets"], rev.get("editor"), variants]))
    if len(rows) > checks["run_limit"]:
        raise storage.Conflict("后台技能总配额不足，未提交计算")
    return checks, (rows, variants, rev, pinned)


def preflight(service, data):
    """Build and verify a candidate without persisting a plan or reserving a run."""
    if set(data) != {"project", "id", "version", "workflow_version", "digest", "inputs"}:
        raise PlanError("仅接受技能版本、工程和网格输入")
    base, axes = inputs(data["inputs"])
    actor = service.identity
    key = storage.uid()
    spec = dict(skill=data["id"], version=data["version"], workflow_version=data["workflow_version"],
                skill_digest=data["digest"], rules="mesh-study-v1", project_id=storage.checked_id(data["project"]),
                workspace_id=actor.workspace_id, creator=actor.actor_id, plan_id=key, expires=time.time()+900,
                case_id=base["case_id"], revision_id=base["revision_id"], requires=["read","write","run"],
                base=base, axes=axes, budget=data["inputs"]["budget"], tolerance_N=data["inputs"].get("tolerance_N"),
                model_calls=0, run_request="mesh-"+key, tools=[])
    checks, _ = _prepare(service, spec)
    spec.update(checks)
    with actor.session() as (cur, _):
        mysql_plans.check_skill_budget(cur, spec)
    # Show potential reuse, never mix old runs into an explicitly new scan.
    spec["prior"] = [r["run_id"] for r in service.list_runs(spec["case_id"])
                     if r.get("revision_id") == spec["revision_id"] and r["status"] == "completed"][:3]
    spec["prior_batches"] = [r["receipt"]["batch"]["batch_id"] for r in mysql_plans.read(actor)["items"]
                             if r["state"] == "completed" and r["recipe"].get("skill") == spec["skill"]
                             and r["recipe"]["candidate_digest"] == spec["candidate_digest"]
                             and r["recipe"]["solver_build"] == spec["solver_build"]][:3]
    return spec


def preview(service, data):
    return mysql_plans.save(service.identity, preflight(service, data))


def verified_grids(rev,variants):
    """Shared read-only checks for a suggestion and the separately approved mesh skill."""
    bindings = rev.get("editor", {}).get("remesh", {}).get("bindings", {})
    for variant in variants:
        after = variant.get("remesh", {}).get("bindings", {})
        for key, attachment in bindings.items():
            if key not in after or not math.isclose(attachment["s"], after[key]["s"], rel_tol=1e-10, abs_tol=1e-12):
                raise PlanError("网格变化会移动点力或弹簧的材料位置，请先核对绑定："+key)
    grids = [p["grid"] for p in variants]
    if any(a["segments"] >= b["segments"] for a,b in zip(grids,grids[1:])):
        raise PlanError("两档尺寸会生成相同的网格，请调整间距")
    cfg = rev["config"]
    if cfg.get("output", {}).get("history_interval", cfg.get("time", {}).get("history_interval", 0)) <= 0:
        raise PlanError("峰值对比需要保存完整时程")
    return grids


def verify(service, spec):
    if spec.get("skill")==mysql_plans.VERIFICATION:
        from . import verification_jobs
        return verification_jobs.verify(service,spec)
    checks, params = _prepare(service, spec)
    if any(value != spec[k] for k, value in checks.items()) or spec["rules"] != "mesh-study-v1":
        raise storage.Conflict("工程、网格、输入或执行条件变化，请重新预览")
    return params


def _publish(service, batch):
    path = storage.local(service.workspace, "batches", batch["batch_id"]+".json")
    if path.exists():
        if storage.read(path) != batch:
            raise storage.Conflict("批次文件与计划回执不一致")
    else:
        storage.write(path, batch)


def _submit(service, spec, progress, persist):
    rows, variants, rev, sources = verify(service, spec)
    request = spec["run_request"]
    verification = spec["skill"]==mysql_plans.VERIFICATION
    name = ("结果验证 · " if verification else "网格收敛性 · ") + spec["plan_id"][:8]
    bid = storage.digest((spec["creator"]+":"+request).encode())[:32]
    progress.update(stage="variants", variants=[])
    project = service.create_project(name, request_id=request+"-project")["project_id"]
    progress["project_id"] = project
    persist()
    jobs = []
    for i, (row, variant) in enumerate(zip(rows, variants)):
        key = request+"-"+str(i)
        cid, rid = batch_inputs.save_variant(service, project, rev, variant, request=key+"-case")
        job = describe_run(service, cid, rid, key)
        saved = service.get_revision(cid, rid)
        if (saved["assets"] != rev["assets"] or saved["config"] != variant["config"]
                or service.get_case(cid)["revision_id"] != rid):
            raise storage.Conflict("回读版本不一致，未派发")
        row.update(case_id=cid, revision_id=rid)
        job["skill_release"] = mysql_plans.dispatch_release(spec)
        jobs.append(job)
        progress["variants"].append([cid, rid, job["input_hash"]])
        persist()
    verify(service, spec)
    batch = dict(batch_id=bid, name=name, mode="scan", created=time.time(), rows=rows, project_id=project,
                 sources=[spec["base"]], axes=spec["axes"], digest=registry.fingerprint([request, spec]))
    if verification:
        batch["verification"] = dict(plan_id=spec["plan_id"],run_id=spec["source"]["run_id"])
    else:
        batch["mesh_study"] = dict(plan_id=spec["plan_id"], version=spec["version"],
                                   tolerance_N=spec["tolerance_N"],grids=spec["grids"])
    # link_batch atomically transfers the claim to waiting. Never checkpoint an old claim after this.
    service.pool.submit(request, "scan", name, sources, rows, jobs, batch["digest"], batch)
    try:
        _publish(service, batch)
    except (OSError, ValueError):
        pass  # The committed receipt is authoritative. Recovery republishes the same manifest.


def advance(service, row, persist):
    spec, receipt = row["recipe"], row["receipt"]
    if not row["task_id"]:
        return _submit(service, spec, receipt, persist)
    batch = receipt["batch"]
    if batch["task_id"] != row["task_id"]:
        raise storage.Conflict("任务编号与计划回执不一致")
    task = service.get_task(row["task_id"])
    _publish(service, batch)
    actual = batch_inputs.registered_batch(task, deepcopy(batch))
    if any(a.get("run_id") != b["run_id"] for a, b in zip(actual["rows"], batch["rows"])):
        raise storage.Conflict("运行编号与批准批次不符")
    receipt.update(stage="analyze", attempts=sum(len(s["attempts"]) for s in task["steps"]),
                   completed=sum(r["status"] == "completed" for r in actual["rows"]))
    if task["status"] == "cancelled":
        receipt.update(stage="solve", ended=time.time())
        return "cancelled"
    if task["status"] != "completed":
        receipt.update(stage="solve", ended=time.time(), error="部分或全部计算失败，已保留完成项，不自动补算")
        return "failed"
    persist()
    if spec["skill"]=="mesh-study":
        _package(spec)
    mysql_plans.authorize(service.identity.require(spec["project_id"]), spec)
    data = batch_report.analyze(service, actual)
    analysis = data.get("mesh") or dict(status="recorded" if all("peak" in r for r in data["rows"]) else "insufficient",
                                        message=data["summary"])
    if data.get("assessment"):
        analysis.update(status="reviewed",items=data["assessment"])
        if data.get("next_round"):
            receipt["next_round"] = data["next_round"]
    receipt.update(analysis=analysis, readings=[{k:r.get(k) for k in ("ds","peak","peak_s","issue")}
                                                    for r in data["rows"]],
                   report_digest=registry.fingerprint(data), ended=time.time())
    return "completed"
