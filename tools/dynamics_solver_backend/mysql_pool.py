"""Shared MySQL dispatch. A job is one authorized execution, not a solver process."""
from collections import Counter
import json
import math
import time

from . import storage
from .identity import AccessDenied, IdentityUnavailable
from .mysql_events import TaskEvents
from .storage import Conflict, checked_id, uid


TABLES = {
    "wb_pool_policy": """
        workspace_id CHAR(32) PRIMARY KEY, max_total INT NOT NULL, max_user INT NOT NULL,
        max_project INT NOT NULL, max_batch INT NOT NULL, max_worker INT NOT NULL,
        FOREIGN KEY(workspace_id) REFERENCES wb_workspaces(workspace_id)""",
    "wb_pool_workers": """
        workspace_id CHAR(32), worker_id VARCHAR(80), instance_id CHAR(32) NOT NULL,
        build CHAR(64) NOT NULL, slots INT NOT NULL, last_seen DOUBLE NOT NULL, free_bytes BIGINT NOT NULL,
        PRIMARY KEY(workspace_id,worker_id),
        FOREIGN KEY(workspace_id) REFERENCES wb_pool_policy(workspace_id)""",
    "wb_pool_jobs": """
        workspace_id CHAR(32), task_id CHAR(32) NOT NULL, step_id CHAR(32) NOT NULL,
        run_id CHAR(32), attempt_no INT NOT NULL, created_by CHAR(32) NOT NULL,
        request_id VARCHAR(80) NOT NULL, spec JSON NOT NULL, state VARCHAR(24) NOT NULL,
        created DOUBLE NOT NULL, claimed DOUBLE, worker_id VARCHAR(80), instance_id CHAR(32),
        generation INT NOT NULL DEFAULT 0, deadline DOUBLE, cancel_requested BOOL NOT NULL DEFAULT FALSE,
        report_seq BIGINT NOT NULL DEFAULT 0, progress JSON, reason VARCHAR(80),
        PRIMARY KEY(workspace_id,run_id), UNIQUE(workspace_id,created_by,request_id),
        UNIQUE(workspace_id,step_id,attempt_no), INDEX(workspace_id,state,created),
        INDEX(workspace_id,task_id), INDEX(workspace_id,created_by,claimed),
        FOREIGN KEY(workspace_id) REFERENCES wb_pool_policy(workspace_id),
        FOREIGN KEY(workspace_id,task_id) REFERENCES wb_tasks(workspace_id,task_id),
        FOREIGN KEY(workspace_id,step_id) REFERENCES wb_task_steps(workspace_id,step_id)""",
}

LEASE_SECONDS = 20
BUSY = ("claimed", "running", "unconfirmed")
OPEN = ("queued", "blocked", *BUSY)
_JOIN = """ FROM wb_pool_jobs j JOIN wb_tasks t USING(workspace_id,task_id)
            JOIN wb_task_steps s ON s.workspace_id=j.workspace_id AND s.step_id=j.step_id """
_COLUMNS = """SELECT j.*, t.project_id,t.batch_id,s.source_project_id,s.ordinal_no """
_REFS = ("step_id", "attempt_id", "run_id", "case_id", "revision_id")


def _now(cur):
    cur.execute("SELECT UNIX_TIMESTAMP(CURRENT_TIMESTAMP(6)) AS ts")
    return float(cur.fetchone()["ts"])


def _refs(spec):
    return {k: spec[k] for k in _REFS}


def _heads(cur, wid, cid):
    cur.execute("SELECT revision_id FROM wb_case_heads WHERE workspace_id=%s AND case_id=%s FOR UPDATE",
                (wid, cid))
    return (cur.fetchone() or {}).get("revision_id")


def describe_run(service, cid, rev, request):
    root = service._case(cid, action="run")
    service.files.check_revision(root, rev)
    info = storage.revision(root, rev)
    src = storage.local(root, "revisions", rev, "input")
    storage.safe_config(info["config"])
    storage.validate(info["config"], files=storage.resources(src, info))
    key = uid()
    return dict(case_id=cid, revision_id=rev, run_id=key, manifest_id=key,
                request_id=checked_id(request), created=time.time(), pool=True, status="queued",
                route=info["route"], assets=info["assets"], timeout=service.timeout,
                solver_build=storage.digest(service.solver_exe.read_bytes()),
                input_hash=storage.digest((src/"case.json").read_bytes()),
                files=[], error="", return_code=None)


def add_attempt(cur, wid, spec, number):
    cur.execute("""INSERT INTO wb_task_attempts
                   (workspace_id,step_id,attempt_id,attempt_no,request_id,case_id,revision_id,run_id,
                    input_hash,solver_build,status,created)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'queued',%s)""",
                (wid, spec["step_id"], spec["attempt_id"], number, spec["request_id"], spec["case_id"],
                 spec["revision_id"], spec["run_id"], spec["input_hash"], spec["solver_build"], spec["created"]))


def _job(cur, wid, spec, number, *, reserve):
    if reserve:
        add_attempt(cur, wid, spec, number)
    cur.execute("""INSERT INTO wb_pool_jobs
                   (workspace_id,task_id,step_id,run_id,attempt_no,created_by,request_id,spec,state,created)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,'queued',%s)""",
                (wid, spec["task_id"], spec["step_id"], spec["run_id"], number, spec["created_by"],
                 spec["request_id"], json.dumps(spec, allow_nan=False), spec["created"]))


def _dispatch(row):
    progress = json.loads(row["progress"]) if row["progress"] else {}
    return dict(state=row["state"], worker_id=row["worker_id"], generation=row["generation"],
                cancel_requested=bool(row["cancel_requested"]), reason=row["reason"],
                queued_at=row["created"], claimed_at=row["claimed"], progress=progress)


class Pool:
    def __init__(self, catalog):
        self.catalog = catalog
        self.identity = catalog.identity
        self.wid = catalog.wid

    def policy(self, cur):
        cur.execute("SELECT * FROM wb_pool_policy WHERE workspace_id=%s FOR UPDATE", (self.wid,))
        row = cur.fetchone()
        if not row:
            raise IdentityUnavailable("请先为此工作区离线配置计算池")
        return row

    def submit(self, request, kind, name, sources, rows, specs, fingerprint, batch=None):
        with self.identity.session(write=True) as (cur, user):
            self.policy(cur)
            bid = batch["batch_id"] if batch else None
            axes = [a["key"] for a in batch.get("axes", [])] if batch else ()
            tid = self.catalog._create(cur, user, request, fingerprint, kind, name, sources, rows, bid, axes)
            if kind == "scan":
                project = batch["project_id"]
                self.catalog._require(cur, user, project, "run")
                cur.execute("UPDATE wb_tasks SET project_id=%s WHERE workspace_id=%s AND task_id=%s",
                            (project, self.wid, tid))
                TaskEvents(cur, self.wid, tid).append("task_state", dict(status="queued", project_id=project))
            for row, spec in zip(rows, specs):
                spec.update(task_id=tid, step_id=row["step_id"], attempt_id=uid(), created_by=user["user_id"],
                            queued_head=_heads(cur, self.wid, spec["case_id"]))
                if bid:
                    spec["batch_id"] = bid
                _job(cur, self.wid, spec, 1, reserve=not bid)
                if not batch and hasattr(self.identity, "plan_claim"):
                    from .mysql_plans import link_task
                    link_task(cur, self.identity, user, spec)
            if batch:
                batch.update(task_id=tid, pool=True, status="queued")
                if hasattr(self.identity, "plan_claim"):
                    from .mysql_plans import link_batch
                    link_batch(cur, self.identity, user, request, batch, specs)

    def single(self, service, cid, rev, request):
        previous = self.catalog.by_request(request)
        if previous:
            first = previous["steps"][0]["attempts"]
            if (previous["kind"] != "single" or not first or first[0]["case_id"] != cid
                    or first[0]["revision_id"] != rev):
                raise Conflict("请求已绑定其他计算")
            return False, service.get_run_status(cid, first[0]["run_id"])
        spec = describe_run(service, cid, rev, request)
        meta = storage.read(service.workspace/cid/"case.meta.json")
        if (self.catalog.origin == "agent" and meta.get("revision_id") != rev
                and getattr(self.identity, "history_run", None) != (cid, rev, meta.get("revision_id"))):
            raise Conflict("工况已更新，不能提交旧计划")
        self.submit(request, "single", meta["name"], [dict(meta, revision_id=rev)], [{}], [spec],
                    storage.digest(json.dumps(["single", cid, rev]).encode()))
        return True, spec

    def attach(self, cur, tasks):
        if not tasks:
            return
        steps = {s["step_id"]: s for t in tasks for s in t["steps"]}
        cur.execute("""SELECT task_id,step_id,state,created,claimed,worker_id,generation,
                              JSON_UNQUOTE(JSON_EXTRACT(spec,'$.solver_build')) AS build,
                              cancel_requested,reason,progress FROM wb_pool_jobs
                       WHERE workspace_id=%s AND task_id IN %s ORDER BY attempt_no""",
                    (self.wid, tuple(t["task_id"] for t in tasks)))
        rows = cur.fetchall()
        if any(r["state"] == "queued" for r in rows):
            cur.execute("""SELECT DISTINCT build FROM wb_pool_workers WHERE workspace_id=%s
                           AND last_seen>%s AND free_bytes>=67108864""", (self.wid, _now(cur)-LEASE_SECONDS))
            builds = {r["build"] for r in cur}
            for row in rows:
                if row["state"] == "queued":
                    row["reason"] = "waiting_slot" if row["build"] in builds else "waiting_worker"
        for row in rows:
            if row["step_id"] in steps:
                steps[row["step_id"]]["dispatch"] = _dispatch(row)

    def active_runs(self, cid):
        with self.identity.session() as (cur, user):
            cur.execute("""SELECT a.run_id,j.task_id,j.spec,j.state,j.progress,j.worker_id,j.generation,
                                  j.cancel_requested,j.reason,j.created,j.claimed
                           FROM wb_task_attempts a JOIN wb_pool_jobs j USING(workspace_id,run_id)
                           WHERE a.workspace_id=%s AND a.case_id=%s AND j.state IN %s""",
                        (self.wid, cid, (*OPEN, "cancelled")))
            runs = {}
            for row in cur.fetchall():
                try:
                    self.catalog._authorized(cur, user, row["task_id"], "read", detail=False)
                except AccessDenied:
                    continue
                runs[row["run_id"]] = self._record(row)
            return runs

    @staticmethod
    def _record(row):
        status = _dispatch(row)
        return dict(json.loads(row["spec"]), status=public_status(status), progress=status["progress"])

    def record(self, cid, rid):
        with self.identity.session() as (cur, user):
            cur.execute("SELECT * FROM wb_pool_jobs WHERE workspace_id=%s AND run_id=%s",
                        (self.wid, checked_id(rid)))
            row = cur.fetchone()
            if not row:
                return
            spec = json.loads(row["spec"])
            if spec["case_id"] != cid:
                raise FileNotFoundError("运行不属于此工况")
            self.catalog._authorized(cur, user, row["task_id"], "read", detail=False)
            if row["state"] not in OPEN and row["state"] != "cancelled":
                return
            return self._record(row)

    def _allowed(self, cur, job, spec):
        cur.execute("""SELECT status FROM wb_users WHERE workspace_id=%s AND user_id=%s FOR UPDATE""",
                    (self.wid, job["created_by"]))
        if cur.fetchone()["status"] != "active":
            return False
        for pid in {job["project_id"], job["source_project_id"]}:
            cur.execute("""SELECT role,revision,granted_at FROM wb_project_members WHERE workspace_id=%s AND user_id=%s
                           AND project_id=%s FOR UPDATE""", (self.wid, job["created_by"], pid))
            access = cur.fetchone()
            if not access or access["role"] not in ("owner","member"):
                return False
            if "skill_release" in spec and pid == job["source_project_id"]:
                from .mysql_plans import dispatch_allowed
                if not dispatch_allowed(spec["skill_release"], access):
                    return False
        return _heads(cur, self.wid, spec["case_id"]) == spec["queued_head"]

    def _transition(self, cur, job, state, reason=None):
        cur.execute("""UPDATE wb_pool_jobs SET state=%s,reason=%s WHERE workspace_id=%s AND run_id=%s""",
                    (state, reason, self.wid, job["run_id"]))
        TaskEvents(cur, self.wid, job["task_id"]).append(
            "dispatch_state", dict(state=state, reason=reason), step_id=job["step_id"])

    def expire(self):
        with self.identity.session(write=True) as (cur, _):
            self._expire(cur, _now(cur))

    def _expire(self, cur, now):
        cur.execute("""SELECT task_id,step_id,run_id,state FROM wb_pool_jobs WHERE workspace_id=%s
                       AND state IN ('claimed','running') AND deadline<%s FOR UPDATE""", (self.wid, now))
        for job in cur.fetchall():
            if job["state"] == "running":
                self._transition(cur, job, "unconfirmed", "worker_lost")
            else:
                self._transition(cur, job, "queued", "claim_expired")

    def claim(self, worker, instance, build, slots, free_bytes):
        with self.identity.session(write=True) as (cur, _):
            caps = self.policy(cur)
            now = _now(cur)
            self._expire(cur, now)
            cur.execute("""INSERT INTO wb_pool_workers
                           (workspace_id,worker_id,instance_id,build,slots,last_seen,free_bytes)
                           VALUES (%s,%s,%s,%s,%s,%s,%s)
                           ON DUPLICATE KEY UPDATE instance_id=VALUES(instance_id),build=VALUES(build),
                           slots=VALUES(slots),last_seen=VALUES(last_seen),free_bytes=VALUES(free_bytes)""",
                        (self.wid, checked_id(worker), checked_id(instance), build, slots, now, free_bytes))
            cur.execute(_COLUMNS + _JOIN + """WHERE j.workspace_id=%s AND j.state IN %s
                         ORDER BY j.created,s.ordinal_no FOR UPDATE""", (self.wid, OPEN))
            jobs = cur.fetchall()
            busy = [j for j in jobs if j["state"] in BUSY]
            pending = [j for j in jobs if j["state"] == "queued"]
            if not pending:
                return None
            if len(busy) >= caps["max_total"] or sum(j["worker_id"] == worker for j in busy) >= min(slots, caps["max_worker"]):
                return None
            # Prefer less occupied users, then least recently served, then FIFO within that user.
            cur.execute("""SELECT created_by, MAX(claimed) AS last_slot FROM wb_pool_jobs
                           WHERE workspace_id=%s GROUP BY created_by""", (self.wid,))
            last = {r["created_by"]: r["last_slot"] or 0 for r in cur}
            users = Counter(j["created_by"] for j in busy)
            pending.sort(key=lambda j: (users[j["created_by"]], last[j["created_by"]]))
            for job in pending:
                if users[job["created_by"]] >= caps["max_user"]:
                    continue
                if sum(j["project_id"] == job["project_id"] for j in busy) >= caps["max_project"]:
                    continue
                if job["batch_id"] and sum(j["task_id"] == job["task_id"] for j in busy) >= caps["max_batch"]:
                    continue
                spec = json.loads(job["spec"])
                if spec["solver_build"] != build or free_bytes < 64 * 1024**2:
                    continue
                if not self._allowed(cur, job, spec):
                    self._transition(cur, job, "blocked", "access_or_version_changed")
                    continue
                generation = job["generation"] + 1
                cur.execute("""UPDATE wb_pool_jobs SET state='claimed',claimed=%s,worker_id=%s,instance_id=%s,
                           deadline=%s,generation=%s,report_seq=0,reason=NULL WHERE workspace_id=%s AND run_id=%s""",
                            (now, worker, instance, now+LEASE_SECONDS, generation, self.wid, job["run_id"]))
                TaskEvents(cur, self.wid, job["task_id"]).append(
                    "dispatch_state", dict(state="claimed", generation=generation), step_id=job["step_id"])
                return dict(run_id=job["run_id"], generation=generation, instance_id=instance, worker_id=worker)

    def _owned(self, cur, ticket):
        cur.execute(_COLUMNS + _JOIN + "WHERE j.workspace_id=%s AND j.run_id=%s FOR UPDATE",
                    (self.wid, checked_id(ticket["run_id"])))
        job = cur.fetchone()
        if not job or any(job[key] != ticket[key] for key in ("worker_id", "instance_id", "generation")):
            raise Conflict("执行授权已失效")
        return job, json.loads(job["spec"])

    def ticket(self, ticket, allowed):
        with self.identity.session(write=True) as (cur, _):
            job, spec = self._owned(cur, ticket)
            if job["state"] not in allowed:
                raise Conflict("当前执行状态不接受此请求")
            if job["state"] == "claimed":
                now = _now(cur)
                if job["deadline"] < now or not self._allowed(cur, job, spec):
                    raise Conflict("领取授权已过期或输入有变化")
                cur.execute("UPDATE wb_pool_jobs SET deadline=%s WHERE workspace_id=%s AND run_id=%s",
                            (now+LEASE_SECONDS, self.wid, job["run_id"]))
            return job["state"], spec

    def cancel(self, tid, run_id=None, *, emergency=None, approved_jobs=None):
        with self.identity.session(write=True) as (cur, user):
            from .accounts import audit
            if emergency is not None:
                if not user["is_manager"] or not emergency.strip() or not getattr(self.identity, "session_key", None):
                    raise AccessDenied("只有管理员能按原因紧急中止")
                audit(cur,user,"task.emergency",tid,reason=emergency)
            else:
                task, _ = self.catalog._authorized(cur, user, tid, "cancel")
                audit(cur,user,"task.cancel",run_id or tid,project=task["project_id"],reason=tid)
            cur.execute("SELECT * FROM wb_pool_jobs WHERE workspace_id=%s AND task_id=%s FOR UPDATE",
                        (self.wid, tid))
            jobs = list(cur.fetchall())
            if not jobs:
                raise Conflict("此任务未由计算池接管")
            if approved_jobs is not None:
                # Lock before matching: an approval for attempt N must never stop a later retry.
                jobs = [j for j in jobs if j["step_id"] in approved_jobs and
                        j["state"] in OPEN and not j["cancel_requested"]]
                actual = {j["step_id"]: (j["attempt_no"], j["state"]) for j in jobs}
                if not actual or actual != approved_jobs:
                    raise Conflict("待中止的尝试或状态已变化，请重新确认")
            events = TaskEvents(cur, self.wid, tid)
            changed = False
            for job in jobs:
                if run_id and run_id != job["run_id"]:
                    continue
                if job["state"] not in OPEN or job["cancel_requested"]:
                    continue
                spec = json.loads(job["spec"])
                if job["state"] in ("running", "unconfirmed"):
                    cur.execute("UPDATE wb_pool_jobs SET cancel_requested=1 WHERE workspace_id=%s AND run_id=%s",
                                (self.wid, job["run_id"]))
                    events.append("dispatch_state", dict(state="cancel_requested"), **_refs(spec))
                    continue
                cur.execute("UPDATE wb_pool_jobs SET state='cancelled' WHERE workspace_id=%s AND run_id=%s",
                            (self.wid, job["run_id"]))
                cur.execute("""UPDATE wb_task_attempts SET status='cancelled',finished=%s
                               WHERE workspace_id=%s AND attempt_id=%s AND status='queued'""",
                            (time.time(), self.wid, spec["attempt_id"]))
                status = "cancelled" if cur.rowcount else "skipped"
                cur.execute("""UPDATE wb_task_steps SET status=%s WHERE workspace_id=%s AND step_id=%s""",
                            (status, self.wid, job["step_id"]))
                events.step(job["step_id"], status)
                changed = True
            if changed:
                self.catalog._refresh(cur, events)

    def retry(self, tid, body, *, plan_decision=None):
        if set(body) != {"step_id", "attempt_id", "request_id", "confirmed"} or body["confirmed"] is not True:
            raise ValueError("需明确批准指定失败尝试再运行一次")
        request = checked_id(body["request_id"])
        with self.identity.session(write=True) as (cur, user):
            task, _ = self.catalog._authorized(cur, user, tid, "run")
            if task["origin"] == "agent" and task["kind"] == "scan" and task["client_request_id"].startswith("mesh-"):
                raise Conflict("后台网格技能不允许追加尝试，请单独批准新计划")
            if task["created_by"] != user["user_id"]:
                raise AccessDenied("仅提交人可以批准额外计算")
            cur.execute(_COLUMNS + _JOIN + """WHERE j.workspace_id=%s AND j.task_id=%s AND j.step_id=%s
                         ORDER BY j.attempt_no DESC FOR UPDATE""", (self.wid, tid, checked_id(body["step_id"])))
            jobs = list(cur.fetchall())
            if plan_decision is not None:
                from .mysql_plans import record_retry
                if not jobs:
                    raise Conflict("未找到原任务")
                original = json.loads(jobs[-1]["spec"])
                if (jobs[-1]["state"] not in ("failed","timed_out")
                        or body["attempt_id"] != original["attempt_id"]):
                    raise Conflict("只能核对原计划失败的尝试")
                if len(jobs)>1:
                    raise Conflict("已有新的尝试，请核对原记录")
                if plan_decision["choice"] == "decline":
                    return record_retry(cur,user,tid,plan_decision,original,None)
            for prior in jobs:
                old = json.loads(prior["spec"])
                if prior["request_id"] == request:
                    if old.get("retry_of") != body["attempt_id"]:
                        raise Conflict("请求号已绑定其他操作")
                    return old["run_id"]
            if not jobs or jobs[0]["state"] not in ("failed", "timed_out"):
                raise Conflict("只允许重试已核实的失败项")
            last = jobs[0]
            spec = json.loads(last["spec"])
            if spec["attempt_id"] != body["attempt_id"] or not self._allowed(cur, last, spec):
                raise Conflict("尝试、版本或授权已变化")
            cur.execute("""SELECT 1 FROM wb_tasks WHERE workspace_id=%s AND created_by=%s
                           AND client_request_id=%s FOR UPDATE""", (self.wid, user["user_id"], request))
            if cur.fetchone():
                raise Conflict("请求号已使用")
            rid = uid()
            if plan_decision is not None:
                approved = record_retry(cur,user,tid,plan_decision,spec,rid)
                if approved != rid:
                    raise Conflict("已有重试决定，未再次提交")
            spec.update(run_id=rid, manifest_id=rid, created=time.time(), request_id=request,
                        attempt_id=uid(), retry_of=body["attempt_id"])
            _job(cur, self.wid, spec, last["attempt_no"]+1, reserve=True)
            cur.execute("UPDATE wb_task_steps SET status='queued',error=NULL WHERE workspace_id=%s AND step_id=%s",
                        (self.wid, spec["step_id"]))
            events = TaskEvents(cur, self.wid, tid)
            events.step(status="queued", **_refs(spec))
            self.catalog._refresh(cur, events)
            return rid

    def start(self, ticket):
        with self.identity.session(write=True) as (cur, _):
            job, spec = self._owned(cur, ticket)
            now = _now(cur)
            if job["state"] != "claimed" or job["deadline"] < now or job["cancel_requested"]:
                raise Conflict("不允许重复或过期启动")
            if not self._allowed(cur, job, spec):
                self._transition(cur, job, "blocked", "access_or_version_changed")
                return False
            if job["batch_id"] and job["attempt_no"] == 1:
                add_attempt(cur, self.wid, spec, job["attempt_no"])
            cur.execute("""UPDATE wb_pool_jobs SET state='running',deadline=%s
                           WHERE workspace_id=%s AND run_id=%s""", (now+LEASE_SECONDS, self.wid, job["run_id"]))
            cur.execute("""UPDATE wb_task_attempts SET status='running' WHERE workspace_id=%s AND attempt_id=%s""",
                        (self.wid, spec["attempt_id"]))
            cur.execute("""UPDATE wb_task_steps SET status='running',error=NULL WHERE workspace_id=%s AND step_id=%s""",
                        (self.wid, job["step_id"]))
            events = TaskEvents(cur, self.wid, job["task_id"])
            events.step(status="running", **_refs(spec))
            self.catalog._refresh(cur, events)
            return True

    def heartbeat(self, ticket, seq, sample):
        with self.identity.session(write=True) as (cur, _):
            job, spec = self._owned(cur, ticket)
            if job["state"] == "unconfirmed":
                # This holder may still receive a stop request, never a fresh launch grant.
                return bool(job["cancel_requested"])
            if job["state"] != "running":
                raise Conflict("不再接受进度")
            if type(seq) is not int or seq <= job["report_seq"]:
                return bool(job["cancel_requested"])
            now = _now(cur)
            if job["deadline"] < now:
                raise Conflict("租约到期")
            data = {k: v for k, v in sample.items() if k in ("step","time_s","target_s","elapsed_s")
                    and type(v) in (int, float) and 0 <= v < math.inf}
            previous = json.loads(job["progress"] or "{}")
            if data.get("step", -1) < previous.get("step", -1):
                data = previous
            if data.get("target_s"):
                data["fraction"] = min(1., data.get("time_s", 0) / data["target_s"])
            cur.execute("""UPDATE wb_pool_jobs SET deadline=%s,report_seq=%s,progress=%s
                           WHERE workspace_id=%s AND run_id=%s""",
                        (now+LEASE_SECONDS, seq, json.dumps(data), self.wid, job["run_id"]))
            cur.execute("UPDATE wb_pool_workers SET last_seen=%s WHERE workspace_id=%s AND worker_id=%s",
                        (now, self.wid, job["worker_id"]))
            if data and data != previous:
                TaskEvents(cur, self.wid, job["task_id"]).append("task_progress", data, **_refs(spec))
            return bool(job["cancel_requested"])


def public_status(dispatch):
    if dispatch["state"] in ("claimed", "blocked"):
        return "queued"
    if dispatch["cancel_requested"] and dispatch["state"] == "running":
        return "cancelling"
    return dispatch["state"]
