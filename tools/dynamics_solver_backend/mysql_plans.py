"""Durable, actor-scoped approvals. Only an internal one-use claim authorizes dispatch."""
import json
from contextlib import contextmanager
import os
import time

from . import accounts, storage, mysql_events, mysql_memory, verification_rounds
from .identity import AccessDenied
from .mysql_identity import MySQLIdentity, transaction, workspace_id

# Internal, versioned result workflow. It is not a user-installable mesh skill.
VERIFICATION = "result-verification"
VERIFICATION_VERSION = 1
VERIFICATION_DIGEST = storage.digest(b"result-verification/v1:single-axis;approved;1-3")

DDL = """CREATE TABLE IF NOT EXISTS wb_agent_plans (
    workspace_id CHAR(32) NOT NULL, plan_id CHAR(32) NOT NULL, creator CHAR(32) NOT NULL,
    project_id VARCHAR(80) NOT NULL, created DOUBLE NOT NULL, expires DOUBLE NOT NULL,
    recipe MEDIUMTEXT NOT NULL, digest CHAR(64) NOT NULL, state VARCHAR(16) NOT NULL,
    decision VARCHAR(8), decided_by CHAR(32), decided DOUBLE, claim CHAR(32),
    task_id CHAR(32), receipt TEXT NOT NULL, updated DOUBLE NOT NULL,
    PRIMARY KEY(workspace_id,plan_id), UNIQUE(workspace_id,claim), UNIQUE(workspace_id,task_id),
    INDEX(workspace_id,creator,created), INDEX(workspace_id,state,updated),
    FOREIGN KEY(workspace_id,creator) REFERENCES wb_users(workspace_id,user_id),
    FOREIGN KEY(workspace_id,project_id) REFERENCES wb_projects(workspace_id,project_id),
    FOREIGN KEY(workspace_id,task_id) REFERENCES wb_tasks(workspace_id,task_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin"""


def enabled():
    return os.environ.get("WORKBENCH_AGENT_PLANS") == "1"


def _encode(value):
    # Retain the order of parameter edits when reproducing a preview after approval.
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def _public(row):
    fields = ("plan_id", "creator", "project_id", "created", "expires", "updated", "digest",
              "decision", "decided_by", "decided", "state", "task_id")
    result = {k: row[k] for k in fields}
    result.update(recipe=json.loads(row["recipe"]), receipt=json.loads(row["receipt"]))
    if row["state"] == "pending" and row["expires"] <= time.time():
        result["state"] = "expired"
    return result


def authorize(access, recipe):
    if (recipe["grant"] != [access["role"], access["revision"], access["granted_at"]]
            or not set(recipe["requires"]) <= set(access["permissions"])):
        raise AccessDenied("工程权限已变更或不足，请重新规划")


def _validate(cur, row, access):
    spec = json.loads(row["recipe"])
    if (storage.digest(row["recipe"].encode()) != row["digest"]
            or any(spec[k] != row[k] for k in ("plan_id","creator","project_id","expires","workspace_id"))):
        raise storage.Conflict("计划摘要不匹配")
    authorize(access, spec)
    mysql_memory.check_plan(cur, spec)
    if time.time() >= row["expires"]:
        raise storage.Conflict("审批已过期，请重新规划")
    return spec


def _find(cur, user, pid, lock=False):
    cur.execute("""SELECT * FROM wb_agent_plans WHERE workspace_id=%s AND creator=%s AND plan_id=%s"""
                + (" FOR UPDATE" if lock else ""), (user["workspace_id"], user["user_id"], pid))
    return cur.fetchone()


def save(identity, spec, *, require_new_study=False):
    with identity.session(write=True) as (cur, user):
        pid, project = spec["plan_id"], spec["project_id"]
        authorize(identity._access(cur, user, project), spec)
        mysql_memory.check_plan(cur, spec)
        # session(write=True) serializes writes to this workspace. Use a current
        # read here, not the snapshot taken before another tab committed.
        if require_new_study and _verification_ids(cur,user,spec["source"],lock=True):
            raise storage.Conflict("该运行已有验证计划，请查看原计划")
        # Reserve one proposal, not one execution. Even simultaneous previews must
        # converge on the same child, including after rejection or expiry.
        if "chain" in spec:
            previous = _find(cur,user,spec["chain"]["plan_id"],True)
            if not previous or storage.digest(previous["recipe"].encode())!=previous["digest"]:
                raise storage.Conflict("上一轮计划不可用")
            _check_destination(identity,cur,user,previous)
            parent = _public(previous)
            receipt = parent["receipt"]
            if receipt.get("next_plan_id"):
                existing = _find(cur,user,receipt["next_plan_id"],True)
                if not existing:
                    raise storage.Conflict("后续计划记录缺失")
                _check_destination(identity,cur,user,existing)
                return _public(existing)
            verification_rounds.check_parent(parent,spec)
            receipt["next_plan_id"] = pid
            cur.execute("""UPDATE wb_agent_plans SET receipt=%s,updated=%s
                           WHERE workspace_id=%s AND plan_id=%s""",
                        (_encode(receipt),time.time(),identity.workspace_id,previous["plan_id"]))
        row = _find(cur, user, pid, True)
        if row:
            if json.loads(row["recipe"]) != dict(spec, expires=row["expires"]):
                raise storage.Conflict("这次规划已绑定其他目标")
        else:
            now = time.time()
            raw = _encode(spec)
            cur.execute("""INSERT INTO wb_agent_plans
                (workspace_id,plan_id,creator,project_id,created,expires,recipe,digest,state,receipt,updated)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,'pending','{}',%s)""",
                (identity.workspace_id, pid, user["user_id"], project, now, spec["expires"],
                 raw, storage.digest(raw.encode()), now))
            accounts.audit(cur, user, "plan.create", pid, project=project)
            row = _find(cur, user, pid)
        return _public(row)


def revise_verification(identity, spec, previous):
    """Serialize edits with approval. Never revive a rejected, expired or claimed plan."""
    with identity.session(write=True) as (cur,user):
        row = _find(cur,user,spec["plan_id"],True)
        if not row or row["state"]!="pending" or row["digest"]!=previous:
            raise storage.Conflict("原计划已调整、已审批或已失效，请刷新")
        old = _validate(cur,row,identity._access(cur,user,row["project_id"]))
        if (old.get("skill")!=VERIFICATION or any(spec[k]!=old[k] for k in
                ("workspace_id","creator","project_id","skill","source","basis","grant","expires","run_request"))):
            raise storage.Conflict("调整不能更换原运行或授权范围")
        check_skill_budget(cur,spec)
        raw = _encode(spec)
        digest = storage.digest(raw.encode())
        cur.execute("""UPDATE wb_agent_plans SET recipe=%s,digest=%s,updated=%s
                       WHERE workspace_id=%s AND plan_id=%s""",
                    (raw,digest,time.time(),identity.workspace_id,spec["plan_id"]))
        accounts.audit(cur,user,"plan.adjust",spec["plan_id"],project=row["project_id"],reason=digest)
        return _public(_find(cur,user,spec["plan_id"]))


def _check_destination(identity, cur, user, row):
    # A scan owns a separate project. Losing that grant must also hide cached readings.
    destination = json.loads(row["receipt"]).get("project_id")
    if destination and destination != row["project_id"]:
        identity._access(cur, user, destination)
    for project in {r["ref"]["project"] for r in json.loads(row["recipe"]).get("chain",{}).get("prior",[])}:
        identity._access(cur,user,project)


def read(identity, pid=None):
    with identity.session() as (cur, user):
        if pid:
            row = _find(cur, user, pid)
            if not row:
                raise FileNotFoundError("没有此计划")
            identity._access(cur, user, row["project_id"])
            _check_destination(identity, cur, user, row)
            return _view(cur, row)
        cur.execute("""SELECT p.* FROM wb_agent_plans p JOIN wb_project_members m
            ON p.workspace_id=m.workspace_id AND p.project_id=m.project_id AND p.creator=m.user_id
            WHERE p.workspace_id=%s AND p.creator=%s ORDER BY p.created DESC LIMIT 50""",
            (identity.workspace_id, user["user_id"]))
        items = []
        for row in cur.fetchall():
            try:
                _check_destination(identity, cur, user, row)
            except AccessDenied:
                continue
            items.append(_view(cur, row))
        return dict(items=items)


def _verification_ids(cur, user, source, *, lock=False):
    cur.execute("""SELECT plan_id FROM wb_agent_plans
                   WHERE workspace_id=%s AND creator=%s AND project_id=%s
                   AND JSON_UNQUOTE(JSON_EXTRACT(recipe,'$.skill'))=%s
                   AND JSON_EXTRACT(recipe,'$.chain') IS NULL
                   AND JSON_EXTRACT(recipe,'$.round_policy') IS NOT NULL
                   AND JSON_UNQUOTE(JSON_EXTRACT(recipe,'$.source.case_id'))=%s
                   AND JSON_UNQUOTE(JSON_EXTRACT(recipe,'$.source.revision_id'))=%s
                   AND JSON_UNQUOTE(JSON_EXTRACT(recipe,'$.source.run_id'))=%s
                   ORDER BY created DESC, plan_id DESC""" + (" LIMIT 1 FOR UPDATE" if lock else ""),
                (user["workspace_id"], user["user_id"], source["project"], VERIFICATION,
                 source["case_id"], source["revision_id"], source["run_id"]))
    return [r["plan_id"] for r in cur.fetchall()]


def verification_roots(identity, source):
    """Only the submitter can find chains; never guess a run by name or latest project."""
    with identity.session() as (cur, user):
        identity._access(cur, user, source["project"])
        ids = _verification_ids(cur,user,source)
    roots = []
    for pid in ids:
        plan = read_verification(identity, pid)
        if plan["recipe"]["source"] == source:
            roots.append(plan)
    return roots


def read_verification(identity, pid):
    """Check the original approved bytes without requiring an unexpired write grant."""
    if not pid:
        raise storage.Conflict("缺少验证计划编号")
    plan = read(identity, pid)
    spec = plan["recipe"]
    if (spec.get("skill") != VERIFICATION or spec.get("round_policy") != verification_rounds.POLICY
            or storage.digest(_encode(spec).encode()) != plan["digest"]
            or any(spec[k] != plan[k] for k in ("plan_id", "creator", "project_id"))):
        raise storage.Conflict("不是可核对的多轮验证计划")
    return plan


def for_task(identity, task_id):
    """A project reader does not inherit the submitter's personal approval history."""
    with identity.session() as (cur, user):
        cur.execute("""SELECT * FROM wb_agent_plans
            WHERE workspace_id=%s AND creator=%s AND task_id=%s""",
                    (identity.workspace_id, user["user_id"], task_id))
        row = cur.fetchone()
        if row:
            identity._access(cur, user, row["project_id"])
            plan = _public(row)
            child = plan["receipt"].get("continuation")
            if child:
                linked = _find(cur, user, child)
                if (linked and linked["project_id"] == row["project_id"] and linked["decision"] == "approve"
                        and json.loads(linked["recipe"]).get("parent",{}).get("plan_id") == row["plan_id"]):
                    plan["continuation_submitted"] = bool(linked["task_id"])
            return plan


def record_retry(cur, user, task_id, decision, original, new_run):
    """The creator's decision and any extra attempt commit in the same pool transaction."""
    row = _find(cur, user, decision["plan_id"], True)
    if (not row or row["task_id"] != task_id or row["state"] != "failed"
            or row["decision"] != "approve" or row["digest"] != decision["digest"]):
        raise storage.Conflict("只能处理本人已确认失败的原计划")
    receipt = json.loads(row["receipt"])
    if (receipt.get("run_status") not in ("failed","timed_out")
            or receipt.get("run_id") != original["run_id"]
            or original["attempt_id"] != decision["attempt_id"]
            or decision["choice"] not in ("approve","decline")):
        raise storage.Conflict("失败尝试已变化，请刷新任务")
    old = receipt.get("retry_decision")
    if old:
        if old["choice"] == decision["choice"] and old["attempt_id"] == original["attempt_id"]:
            return old.get("run_id")
        raise storage.Conflict("重试决定已登记，不能覆盖")
    now = time.time()
    receipt.setdefault("plan_ended",row["updated"])
    receipt["retry_decision"] = dict(choice=decision["choice"], at=now, step_id=original["step_id"],
                                     attempt_id=original["attempt_id"], run_id=new_run)
    cur.execute("""UPDATE wb_agent_plans SET receipt=%s,updated=%s
                   WHERE workspace_id=%s AND plan_id=%s""",
                (_encode(receipt), now, row["workspace_id"], row["plan_id"]))
    accounts.audit(cur, user, "plan.retry."+decision["choice"], row["plan_id"],
                   project=row["project_id"], reason=original["attempt_id"])
    return new_run


def _view(cur, row):
    item = _public(row)
    if row["state"] == "waiting":
        if "batch" in item["receipt"]:
            cur.execute("""SELECT state, cancel_requested FROM wb_pool_jobs
                           WHERE workspace_id=%s AND task_id=%s""", (row["workspace_id"], row["task_id"]))
            jobs = list(cur.fetchall())
            states = {j["state"] for j in jobs}
            done = sum(j["state"] in ("completed","failed","timed_out","cancelled","interrupted") for j in jobs)
            dispatch = next((s for s in ("unconfirmed","running","claimed","blocked","queued","publish_pending")
                             if s in states), "completed")
            item.update(dispatch="cancelling" if any(j["cancel_requested"] for j in jobs) else dispatch,
                        progress=dict(completed=done, fraction=done/item["recipe"]["runs"]),
                        stream_id=mysql_events.stream_id("task", row["task_id"]),
                        cursor=mysql_events.cursor(cur, row["workspace_id"], row["task_id"]))
            return item
        # Only this approved attempt, never a later manual retry of the same task.
        cur.execute("""SELECT j.state,j.cancel_requested,j.progress,a.status FROM wb_pool_jobs j
            JOIN wb_task_attempts a USING(workspace_id,run_id)
            WHERE j.workspace_id=%s AND j.task_id=%s AND j.run_id=%s""",
            (row["workspace_id"], row["task_id"], item["receipt"]["run_id"]))
        job = cur.fetchone()
        if job:
            state = job["state"] if job["status"] in ("queued","running") else job["status"]
            if state in ("running","unconfirmed") and job["cancel_requested"]:
                state = "cancelling"
            item.update(dispatch=state, progress=json.loads(job["progress"] or "{}"),
                        stream_id=mysql_events.stream_id("task", row["task_id"]),
                        cursor=mysql_events.cursor(cur, row["workspace_id"], row["task_id"]))
    return item


def control(service, pid, digest, action):
    identity = service.identity
    with identity.session(write=True) as (cur, user):
        row = _find(cur, user, pid, True)
        if not row:
            raise FileNotFoundError("没有此计划")
        access = identity._access(cur, user, row["project_id"])
        _check_destination(identity, cur, user, row)
        if digest != row["digest"] or row["decision"] != "approve":
            raise storage.Conflict("请核对已批准计划")
        progress = json.loads(row["receipt"])
        if action == "resume":
            if row["state"] != "blocked":
                raise storage.Conflict("只能重新核对暂停的计划")
            if not row["task_id"]:
                check_skill_budget(cur, _validate(cur, row, access))
            progress.pop("error", None)
            progress["rechecks"] = progress.get("rechecks", 0) + 1
            _update(cur, row, progress, "waiting" if row["task_id"] else "approved")
            accounts.audit(cur, user, "plan.resume", pid, project=row["project_id"])
            return _public(_find(cur, user, pid))
        if action != "cancel":
            raise ValueError("操作无效")
        if row["state"] == "cancelled":
            return _public(row)
        if not row["task_id"]:
            if row["state"] not in ("approved","executing","blocked"):
                raise storage.Conflict("计划已结束")
            if row["state"] == "executing":
                # An in-flight file write must finish and record its receipt before stopping.
                progress["stop_requested"] = True
                _update(cur, row, progress, "executing")
            else:
                _update(cur, row, progress, "cancelled")
            accounts.audit(cur, user, "plan.stop", pid, project=row["project_id"])
            return _public(_find(cur, user, pid))
        if row["state"] != "waiting":
            raise storage.Conflict("计算已结束，请刷新计划")
        if "cancel" not in access["permissions"]:
            raise AccessDenied("无中止权限")
        task, run = row["task_id"], None if "batch" in progress else progress["run_id"]
    # F22 checks current ownership, locks the task, and signals the exact run.
    service.pool.cancel(task, run)
    return read(identity, pid)


def _reserve_continuation(cur, user, spec, now):
    """Serialize competing second proposals with the parent, in the approval transaction."""
    parent = spec["parent"]
    row = _find(cur, user, parent["plan_id"], True)
    if (not row or row["state"] != "completed" or row["decision"] != "approve"
            or row["project_id"] != spec["project_id"] or row["digest"] != parent["digest"]
            or storage.digest(row["recipe"].encode()) != row["digest"]):
        raise storage.Conflict("上一档计划不匹配")
    progress = json.loads(row["receipt"])
    previous = json.loads(row["recipe"])
    goal = previous["goal"]
    if (progress.get("continuation") or progress.get("review",{}).get("status") != "needs_approval"
            or goal["attempt"] != 1 or spec["goal"]["attempt"] != 2 or goal["max_runs"] != 2
            or goal["limit_N"] != spec["goal"]["limit_N"] or goal["max_runs"] != spec["goal"]["max_runs"]
            or progress["case_id"] != spec["case_id"] or progress["revision_id"] != spec["revision_id"]
            or previous["candidate_digest"] == spec["candidate_digest"]):
        raise storage.Conflict("验收额度已使用或输入版本不符，请核对原计划")
    progress.setdefault("plan_ended",row["updated"])
    progress["continuation"] = spec["plan_id"]
    cur.execute("""UPDATE wb_agent_plans SET receipt=%s,updated=%s
                   WHERE workspace_id=%s AND plan_id=%s""",
                (_encode(progress), now, row["workspace_id"], row["plan_id"]))


def dispatch_release(spec):
    # MySQL's native JSON can round the last digit of a double. Preserve the
    # exact grant (including grant time) across the pool job JSON round trip.
    return dict(id=spec["skill"], version=spec["version"], digest=spec["skill_digest"],
                grant=_encode(spec["grant"]))


def dispatch_allowed(release, access):
    """The gateway checks the deployment ledger, never executes the skill or any model code."""
    if (release["grant"] != _encode([access["role"], access["revision"], access["granted_at"]])
            or os.environ.get("WORKBENCH_DISABLE_SKILLS") == "1"):
        return False
    if release.get("id")==VERIFICATION:
        return (release.get("version")==VERIFICATION_VERSION and release.get("digest")==VERIFICATION_DIGEST
                and access["role"] in ("owner","member"))
    from pathlib import Path
    try:
        ledger = storage.read(Path(__file__).resolve().parents[1]/"dynamics_solver_agent"/"skills"/"releases.json")
        head = ledger[release["id"]][-1]
        return (head["enabled"] is True and head["version"] == release["version"]
                and head["digest"] == release["digest"])
    except (KeyError, IndexError, OSError, ValueError, TypeError):
        return False


def skill_limit():
    """Outstanding runs per actor. Pool slot limits separately control concurrency."""
    limit = os.environ.get("WORKBENCH_SKILL_RUN_LIMIT", "3")
    if not limit.isascii() or not limit.isdigit() or len(limit) > 6:
        raise storage.Conflict("后台技能计算配额无效")
    return int(limit)


def check_skill_budget(cur, spec):
    if "skill" not in spec:
        return
    limit = skill_limit()
    study = spec["skill"]==VERIFICATION
    if study and spec["runs"]>verification_rounds.allowance(spec):
        raise storage.Conflict("超出本轮剩余验证预算，请调整方案")
    if (limit != spec["run_limit"] or not (1 if study else 2) <= spec["runs"] <= spec["budget"] <= 3
            or spec["runs"] != len(spec["variants"] if study else spec["grids"])):
        raise storage.Conflict("技能预算或配额变化，请重新预览")
    # Called inside the same actor write session as approve/resume. Include approved
    # but not yet dispatched plans so two tabs cannot spend the same allowance.
    cur.execute("""SELECT recipe FROM wb_agent_plans WHERE workspace_id=%s AND creator=%s
                   AND plan_id<>%s AND state IN ('approved','executing','waiting')""",
                (spec["workspace_id"], spec["creator"], spec["plan_id"]))
    used = sum(p["runs"] for p in (json.loads(r["recipe"]) for r in cur) if "skill" in p)
    if used + spec["runs"] > limit:
        raise storage.Conflict(f"后台技能剩余配额 {max(0,limit-used)} 次，不足以提交全部工况，未新增计算")


def decide(identity, pid, digest, decision):
    with identity.session(write=True) as (cur, user):
        row = _find(cur, user, pid, True)
        if not row:
            raise FileNotFoundError("没有此计划")
        project = row["project_id"]
        access = identity._access(cur, user, project)
        _check_destination(identity, cur, user, row)
        if row["digest"] != digest or decision not in ("approve", "reject"):
            raise storage.Conflict("计划摘要或决定不匹配")
        if row["decision"] == decision:
            return _public(row)
        if row["state"] != "pending" or row["expires"] <= time.time():
            raise storage.Conflict("该计划已处理或已过期")
        now = time.time()
        if decision == "approve":
            spec = _validate(cur, row, access)
            check_skill_budget(cur, spec)
            if "parent" in spec:
                _reserve_continuation(cur, user, spec, now)
        cur.execute("""UPDATE wb_agent_plans SET state=%s,decision=%s,decided_by=creator,decided=%s,updated=%s
                       WHERE workspace_id=%s AND plan_id=%s""",
                    ("approved" if decision == "approve" else "rejected", decision, now, now,
                     identity.workspace_id, pid))
        accounts.audit(cur, user, "plan."+decision, pid, project=project, reason=digest)
        return _public(_find(cur, user, pid))


def preflight(workspace):
    if not accounts.enabled(workspace) or os.environ.get("WORKBENCH_SCHEDULER") != "pool":
        raise storage.Conflict("后台计划需要登录和计算池")
    wid = workspace_id(storage.local(workspace, ".workbench", "mysql.json"))
    with transaction() as cur:
        cur.execute("SELECT plan_id,recipe,digest,claim,receipt FROM wb_agent_plans LIMIT 0")
        cur.execute("SELECT 1 FROM wb_pool_policy WHERE workspace_id=%s", (wid,))
        if not cur.fetchone():
            raise storage.Conflict("未配置工作区任务池")
    return wid


@contextmanager
def take(wid):
    # Hold only a connection-scoped lock while executing. A process exit releases
    # it. A new token fences off late commits from an old, disconnected owner.
    with transaction() as cur:
        cur.execute("""SELECT p.* FROM wb_agent_plans p WHERE p.workspace_id=%s
            AND (p.state IN ('approved','executing') OR (p.state='waiting' AND EXISTS
              (SELECT 1 FROM wb_task_attempts a WHERE a.workspace_id=p.workspace_id
               AND a.run_id=JSON_UNQUOTE(JSON_EXTRACT(p.receipt,'$.run_id'))
               AND a.status IN ('completed','failed','cancelled','timed_out','interrupted')))
              OR (p.state='waiting' AND JSON_EXTRACT(p.receipt,'$.batch') IS NOT NULL AND EXISTS
               (SELECT 1 FROM wb_tasks t WHERE t.workspace_id=p.workspace_id AND t.task_id=p.task_id
                AND t.status IN ('completed','failed','partial','cancelled'))))
            AND IS_FREE_LOCK(CONCAT('wb-plan-',p.plan_id))
            ORDER BY updated LIMIT 1 FOR UPDATE SKIP LOCKED""", (wid,))
        row = cur.fetchone()
        if not row:
            yield None
            return
        cur.execute("SELECT GET_LOCK(%s,0) AS acquired", ("wb-plan-"+row["plan_id"],))
        if not cur.fetchone()["acquired"]:
            yield None
            return
        token = storage.uid()
        if row["state"] == "executing":
            progress = json.loads(row["receipt"])
            progress["recoveries"] = progress.get("recoveries", 0)+1
            row["receipt"] = _encode(progress)
            accounts.audit(cur, dict(workspace_id=wid,user_id=row["creator"]), "plan.recover",
                           row["plan_id"],project=row["project_id"])
        cur.execute("""UPDATE wb_agent_plans SET state='executing',claim=%s,receipt=%s,updated=%s
            WHERE workspace_id=%s AND plan_id=%s""", (token, row["receipt"], time.time(), wid, row["plan_id"]))
        cur.connection.commit()
        yield token, _public(row)


def _claimed(cur, wid, token):
    cur.execute("""SELECT * FROM wb_agent_plans WHERE workspace_id=%s AND claim=%s
        AND state='executing' AND decision='approve' AND decided_by=creator FOR UPDATE""", (wid, token))
    row = cur.fetchone()
    if not row:
        raise AccessDenied("没有可执行的已批准计划")
    return row


def claim_identity(workspace, token):
    if not enabled() or os.environ.get("WORKBENCH_SCHEDULER") != "pool" or not accounts.enabled(workspace):
        raise AccessDenied("未启用后台计划")
    marker = storage.local(workspace, ".workbench", "mysql.json")
    with transaction() as cur:
        row = _claimed(cur, workspace_id(marker), token)
        actor = MySQLIdentity(marker, row["creator"])
        if not row["task_id"]:
            spec = _validate(cur, row, actor.require(row["project_id"]))
            if "history_head" in spec:
                # Only this approved immutable input may differ from the current head.
                actor.history_run = (spec["case_id"], spec["revision_id"], spec["history_head"])
    actor.plan_claim = token
    return actor


def checkpoint(wid, token, receipt, state="executing"):
    with transaction() as cur:
        row = _claimed(cur, wid, token)
        if json.loads(row["receipt"]).get("stop_requested"):
            receipt["stop_requested"] = True
            state = "cancelled"
        _update(cur, row, receipt, state)
        return state


def check_write(actor):
    with actor.session(write=True) as (cur, user):
        row = _claimed(cur, actor.workspace_id, actor.plan_claim)
        if row["task_id"] or json.loads(row["receipt"]).get("stop_requested"):
            raise storage.Conflict("已停止后续写入")
        _validate(cur, row, actor._access(cur, user, row["project_id"]))


def _update(cur, row, receipt, state):
    cur.execute("""UPDATE wb_agent_plans SET receipt=%s,state=%s,claim=%s,updated=%s,task_id=%s
        WHERE workspace_id=%s AND plan_id=%s""", (_encode(receipt), state,
        row["claim"] if state == "executing" else None, time.time(), row["task_id"], row["workspace_id"], row["plan_id"]))
    if state != "executing":
        accounts.audit(cur, dict(workspace_id=row["workspace_id"], user_id=row["creator"]),
                       "plan."+state, row["plan_id"], project=row["project_id"], reason=row["task_id"] or "")


def link_task(cur, actor, user, job):
    # Same transaction as F22 registration: a task and its budget debit commit together.
    row = _claimed(cur, actor.workspace_id, actor.plan_claim)
    spec = _validate(cur, row, actor._access(cur, user, row["project_id"]))
    receipt = json.loads(row["receipt"])
    if (receipt.get("stop_requested") or row["creator"] != user["user_id"] or row["task_id"] or spec["runs"] != 1
            or job["request_id"] != spec["run_request"]
            or job["queued_head"] != spec.get("history_head", job["revision_id"])
            or any(job[k] != receipt.get(k) for k in ("case_id", "revision_id"))):
        raise storage.Conflict("执行范围与审批不一致")
    row["task_id"] = job["task_id"]
    receipt.update(run_id=job["run_id"], request_id=job["request_id"], stage="solve")
    _update(cur, row, receipt, "waiting")


def link_batch(cur, actor, user, request, batch, jobs):
    """Commit all child identities and the plan receipt in the pool registration transaction."""
    row = _claimed(cur, actor.workspace_id, actor.plan_claim)
    spec = _validate(cur, row, actor._access(cur, user, row["project_id"]))
    receipt = json.loads(row["receipt"])
    check_skill_budget(cur, spec)
    if (spec.get("skill") not in ("mesh-study",VERIFICATION) or receipt.get("stop_requested") or row["task_id"]
            or row["creator"] != user["user_id"] or request != spec["run_request"]
            or batch["mode"] != "scan" or batch["axes"] != spec["axes"]
            or batch["sources"] != [spec["base"]] or batch["project_id"] != receipt["project_id"]
            or len(jobs) != spec["runs"] or len(batch["rows"]) != len(jobs)):
        raise storage.Conflict("批次范围与已批准技能不一致")
    expected = dispatch_release(spec)
    if not dispatch_allowed(expected, actor._access(cur, user, row["project_id"])):
        raise storage.Conflict("后台技能版本或授权已失效")
    for i, (job, item) in enumerate(zip(jobs, batch["rows"])):
        values = spec["variants"][i]["values"] if spec["skill"]==VERIFICATION else [spec["grids"][i]["ds_m"]]
        if (job.get("skill_release") != expected or job["queued_head"] != job["revision_id"]
                or job["solver_build"] != spec["solver_build"] or job["request_id"] != request+"-"+str(i)
                or item["values"] != values
                or any(job[k] != item[k] for k in ("step_id", "case_id", "revision_id"))
                or receipt["variants"][i] != [job["case_id"], job["revision_id"], job["input_hash"]]):
            raise storage.Conflict("网格或派发对象与核对结果不一致")
        item.update(run_id=job["run_id"], attempt_id=job["attempt_id"])
    row["task_id"] = batch["task_id"]
    receipt.update(batch=batch, stage="solve", submitted=len(jobs), submitted_at=time.time())
    _update(cur, row, receipt, "waiting")
