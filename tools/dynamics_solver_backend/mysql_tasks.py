"""Record and query workbench submissions; never schedule or launch a process."""
import json
import time

from . import mysql_events
from .events import stream_id
from .identity import AccessDenied
from .mysql_events import TaskEvents
from .mysql_pool import Pool
from .storage import Conflict, checked_id, digest, uid


TABLES = {
    "wb_tasks": """
        workspace_id CHAR(32) NOT NULL, task_id CHAR(32) NOT NULL, project_id VARCHAR(80) NOT NULL,
        created_by CHAR(32) NOT NULL, origin VARCHAR(16) NOT NULL, kind VARCHAR(16) NOT NULL,
        client_request_id VARCHAR(80) NOT NULL, intent_digest CHAR(64) NOT NULL,
        batch_id CHAR(32), name VARCHAR(80) NOT NULL, status VARCHAR(24) NOT NULL,
        created DOUBLE NOT NULL, updated DOUBLE NOT NULL, step_count INT NOT NULL,
        PRIMARY KEY(workspace_id,task_id), UNIQUE(workspace_id,created_by,client_request_id),
        UNIQUE(workspace_id,batch_id), INDEX(workspace_id,project_id,created),
        FOREIGN KEY(workspace_id,project_id) REFERENCES wb_projects(workspace_id,project_id),
        FOREIGN KEY(workspace_id,created_by) REFERENCES wb_users(workspace_id,user_id)""",
    "wb_task_steps": """
        workspace_id CHAR(32) NOT NULL, task_id CHAR(32) NOT NULL, step_id CHAR(32) NOT NULL,
        ordinal_no INT NOT NULL, action VARCHAR(16) NOT NULL, source_project_id VARCHAR(80) NOT NULL,
        source_case_id VARCHAR(80) NOT NULL, source_revision_id VARCHAR(80) NOT NULL,
        parameters JSON, status VARCHAR(24) NOT NULL, error TEXT,
        PRIMARY KEY(workspace_id,step_id), UNIQUE(workspace_id,task_id,ordinal_no),
        FOREIGN KEY(workspace_id,task_id) REFERENCES wb_tasks(workspace_id,task_id),
        FOREIGN KEY(workspace_id,source_project_id) REFERENCES wb_projects(workspace_id,project_id)""",
    "wb_task_attempts": """
        workspace_id CHAR(32) NOT NULL, step_id CHAR(32) NOT NULL, attempt_id CHAR(32) NOT NULL,
        attempt_no INT NOT NULL, request_id VARCHAR(80) NOT NULL, case_id VARCHAR(80) NOT NULL,
        revision_id VARCHAR(80) NOT NULL, run_id CHAR(32) NOT NULL, input_hash CHAR(64) NOT NULL,
        solver_build CHAR(64) NOT NULL, manifest_id CHAR(32), status VARCHAR(24) NOT NULL, error TEXT,
        created DOUBLE NOT NULL, finished DOUBLE,
        PRIMARY KEY(workspace_id,attempt_id), UNIQUE(workspace_id,step_id,attempt_no),
        UNIQUE(workspace_id,run_id),
        FOREIGN KEY(workspace_id,step_id) REFERENCES wb_task_steps(workspace_id,step_id)""",
    "wb_task_events": mysql_events.TABLE,
}


def task_status(states):
    if "running" in states:
        return "running"
    if "queued" in states:
        return "queued" if states == {"queued"} else "running"
    if "publish_pending" in states:
        return "publish_pending"
    if states == {"completed"}:
        return "completed"
    if states & {"skipped", "cancelled"}:
        return "cancelled"
    return "partial" if "completed" in states else "failed"


_TASK_FROM = """
    FROM wb_tasks t
    JOIN wb_projects p ON p.workspace_id=t.workspace_id AND p.project_id=t.project_id
    JOIN wb_users u ON u.workspace_id=t.workspace_id AND u.user_id=t.created_by
"""
_NAMES = "p.name AS project_name,u.display_name AS creator_name"


def _page_number(value, lower, upper):
    if not (str(value).isascii() and str(value).isdigit() and len(str(value)) <= 10
            and lower <= int(value) <= upper):
        raise ValueError("任务分页参数无效")
    return int(value)


class TaskCatalog:
    def __init__(self, identity, origin, *, pool=False):
        self.identity = identity
        self.wid = identity.workspace_id
        self.origin = origin
        self.pool = Pool(self) if pool else None

    def _require(self, cur, user, project, action):
        if action not in self.identity._access(cur, user, project)["permissions"]:
            raise AccessDenied("无权操作该工程任务")

    def by_request(self, request_id):
        """A committed reservation can outlive the HTTP response and the first disk receipt."""
        with self.identity.session() as (cur, user):
            cur.execute("""SELECT task_id FROM wb_tasks
                           WHERE workspace_id=%s AND created_by=%s AND client_request_id=%s""",
                        (self.wid, user["user_id"], checked_id(request_id)))
            row = cur.fetchone()
        return self.get(row["task_id"]) if row else None

    def check_publication(self, result):
        """Reject a stale transfer before it can publish files under another attempt."""
        task = self.get(result["task_id"], action="write")
        step = next((s for s in task["steps"] if s["step_id"] == result["step_id"]), None)
        attempt = step["attempts"][-1] if step and step["attempts"] else None
        if (not attempt or result.get("batch_id") != task["batch_id"]
                or result.get("created_by") != task["created_by"]
                or any(result.get(k) != attempt[k] for k in (
                    "attempt_id", "request_id", "run_id", "case_id", "revision_id", "input_hash", "solver_build"))
                or attempt["status"] not in ("running", "publish_pending", result["status"])):
            raise Conflict("传输回执与登记的任务、版本或执行记录不符")

    def _create(self, cur, user, request, fingerprint, kind, name, sources, rows, batch_id=None, axes=()):
        # A short write session locks the workspace identity, not the subsequent calculation.
        cur.execute("""SELECT task_id FROM wb_tasks
                       WHERE workspace_id=%s AND created_by=%s AND client_request_id=%s FOR UPDATE""",
                    (self.wid, user["user_id"], checked_id(request)))
        if cur.fetchone():
            raise Conflict("该请求号已有任务，请核对原任务，不能重复启动")
        task_id, now = uid(), time.time()
        for project in {source["project_id"] for source in sources}:
            self._require(cur, user, project, "run")
        cur.execute("""INSERT INTO wb_tasks
                       (workspace_id,task_id,project_id,created_by,origin,kind,client_request_id,
                        intent_digest,batch_id,name,status,created,updated,step_count)
                       VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'queued',%s,%s,%s)""",
                    (self.wid, task_id, sources[0]["project_id"], user["user_id"], self.origin, kind, request,
                     fingerprint, batch_id, name, now, now, len(rows)))
        events = TaskEvents(cur, self.wid, task_id)
        events.append("task_state", dict(status="queued", kind=kind, step_count=len(rows),
                                         project_id=sources[0]["project_id"]))
        for index, row in enumerate(rows):
            source = sources[0 if kind == "scan" else index]
            row["step_id"] = uid()
            cur.execute("""INSERT INTO wb_task_steps
                           (workspace_id,task_id,step_id,ordinal_no,action,source_project_id,
                            source_case_id,source_revision_id,parameters,status)
                           VALUES (%s,%s,%s,%s,'solve',%s,%s,%s,%s,'queued')""",
                        (self.wid, task_id, row["step_id"], index + 1, source["project_id"],
                         source["case_id"], source["revision_id"],
                         json.dumps(dict(zip(axes, row.get("values", []))))))
            events.step(row["step_id"], "queued")
        return task_id

    def reserve_batch(self, batch, request, sources):
        with self.identity.session(write=True) as (cur, user):
            batch["task_id"] = self._create(cur, user, request, batch["digest"], batch["mode"],
                                            batch["name"], sources, batch["rows"], batch["batch_id"],
                                            [axis["key"] for axis in batch.get("axes", [])])

    def scan_project(self, task_id, project):
        with self.identity.session(write=True) as (cur, user):
            self._require(cur, user, project, "run")
            cur.execute("""UPDATE wb_tasks SET project_id=%s WHERE workspace_id=%s AND task_id=%s
                           AND created_by=%s AND kind='scan' AND status='queued'""",
                        (project, self.wid, task_id, user["user_id"]))
            if cur.rowcount != 1:
                raise Conflict("扫描任务与目标工程不一致")
            TaskEvents(cur, self.wid, task_id).append("task_state", dict(status="queued", project_id=project))

    def start(self, case, run, step_id):
        """Bind one new run before a solver thread can start. Batch rows already have a step."""
        cid, rev = run["case_id"], run["revision_id"]
        with self.identity.session(write=True) as (cur, user):
            if step_id is None:
                fingerprint = digest(json.dumps(["single", cid, rev]).encode())
                row = {}
                task_id = self._create(cur, user, run["request_id"], fingerprint, "single", case["name"],
                                       [dict(case, revision_id=rev)], [row])
                step_id = row["step_id"]
            else:
                cur.execute("""SELECT t.task_id,t.project_id,t.batch_id,t.kind,s.source_project_id,
                                      s.source_case_id,s.source_revision_id FROM wb_tasks t
                               JOIN wb_task_steps s USING(workspace_id,task_id)
                               WHERE t.workspace_id=%s AND s.step_id=%s AND t.created_by=%s
                                 AND t.batch_id IS NOT NULL AND s.status='queued' FOR UPDATE""",
                            (self.wid, checked_id(step_id), user["user_id"]))
                row = cur.fetchone()
                if not row:
                    raise Conflict("该批次步骤不能重复启动")
                self._require(cur, user, row["source_project_id"], "run")
                if row["kind"] == "scan":
                    if case["project_id"] != row["project_id"]:
                        raise Conflict("扫描副本不在目标工程")
                elif (cid, rev) != (row["source_case_id"], row["source_revision_id"]):
                    raise Conflict("运行与批次中的固定版本不符")
                task_id = row["task_id"]
                run["batch_id"] = row["batch_id"]
            run.update(task_id=task_id, step_id=step_id, attempt_id=uid(), created_by=user["user_id"])
            cur.execute("""INSERT INTO wb_task_attempts
                           (workspace_id,step_id,attempt_id,attempt_no,request_id,case_id,revision_id,run_id,
                            input_hash,solver_build,status,created)
                           VALUES (%s,%s,%s,1,%s,%s,%s,%s,%s,%s,'running',%s)""",
                        (self.wid, step_id, run["attempt_id"], run["request_id"], cid, rev, run["run_id"],
                         run["input_hash"], run["solver_build"], run["created"]))
            cur.execute("UPDATE wb_task_steps SET status='running' WHERE workspace_id=%s AND step_id=%s",
                        (self.wid, step_id))
            events = TaskEvents(cur, self.wid, task_id)
            events.step(step_id, "running", attempt_id=run["attempt_id"], case_id=cid,
                        revision_id=rev, run_id=run["run_id"])
            self._refresh(cur, events)

    def _refresh(self, cur, events):
        cur.execute("SELECT status FROM wb_task_steps WHERE workspace_id=%s AND task_id=%s FOR UPDATE",
                    (self.wid, events.task_id))
        status = task_status({item["status"] for item in cur})
        cur.execute("UPDATE wb_tasks SET status=%s,updated=%s WHERE workspace_id=%s AND task_id=%s",
                    (status, time.time(), self.wid, events.task_id))
        if status != events.status:
            events.append("task_state", dict(status=status))

    def finish(self, run, *, published=False):
        if not run.get("task_id"):
            return  # A pre-F22-2a publication retry does not create historical tasks.
        status = run["status"]
        if status == "completed" and not published:
            raise Conflict("不能将未发布结果标记为完成")
        with self.identity.session(write=True) as (cur, user):
            cur.execute("""SELECT a.status,t.project_id,s.source_project_id FROM wb_task_attempts a
                           JOIN wb_task_steps s USING(workspace_id,step_id)
                           JOIN wb_tasks t USING(workspace_id,task_id)
                           WHERE a.workspace_id=%s AND s.task_id=%s AND a.step_id=%s AND a.attempt_id=%s
                             AND a.run_id=%s AND a.case_id=%s AND a.revision_id=%s AND a.input_hash=%s FOR UPDATE""",
                        (self.wid, run["task_id"], run["step_id"], run["attempt_id"], run["run_id"],
                         run["case_id"], run["revision_id"], run["input_hash"]))
            row = cur.fetchone()
            if not row:
                raise Conflict("执行记录与任务不匹配")
            for project in {row["project_id"], row["source_project_id"]}:
                self._require(cur, user, project, "write")
            if run.get("pool") and row["status"] != status:
                cur.execute("""UPDATE wb_pool_jobs SET state=%s,deadline=NULL
                               WHERE workspace_id=%s AND run_id=%s AND task_id=%s AND step_id=%s
                               AND state IN ('running','unconfirmed','publish_pending')""",
                            (status, self.wid, run["run_id"], run["task_id"], run["step_id"]))
                if not cur.rowcount and row["status"] in ("running", "publish_pending"):
                    raise Conflict("不能更新已失效的派发记录")
            if row["status"] not in ("running", "publish_pending"):
                if row["status"] != status and status != "publish_pending":
                    raise Conflict("执行记录已结束，拒绝更改终态")
                return
            if row["status"] == status:
                return
            cur.execute("""UPDATE wb_task_attempts SET status=%s,error=%s,finished=%s,manifest_id=%s
                           WHERE workspace_id=%s AND attempt_id=%s""",
                        (status, run.get("error", ""), run.get("finished"), run["manifest_id"] if published else None,
                         self.wid, run["attempt_id"]))
            cur.execute("UPDATE wb_task_steps SET status=%s,error=%s WHERE workspace_id=%s AND step_id=%s",
                        (status, run.get("error", ""), self.wid, run["step_id"]))
            events = TaskEvents(cur, self.wid, run["task_id"])
            events.receipt(run, row["status"], published)
            self._refresh(cur, events)

    def close_batch(self, batch):
        # A cancelled or invalid row may have no execution. Never invent a run for it.
        with self.identity.session(write=True) as (cur, user):
            events = None
            for row in batch["rows"]:
                if row.get("run_id") or row["status"] not in ("failed", "skipped"):
                    continue
                cur.execute("""UPDATE wb_task_steps s JOIN wb_tasks t USING(workspace_id,task_id)
                               SET s.status=%s,s.error=%s WHERE t.workspace_id=%s AND t.task_id=%s
                               AND t.created_by=%s AND s.step_id=%s AND s.status='queued'""",
                            ("skipped" if row["status"] == "skipped" else "failed", row.get("error", ""),
                             self.wid, batch["task_id"], user["user_id"], row["step_id"]))
                if cur.rowcount:
                    events = events or TaskEvents(cur, self.wid, batch["task_id"])
                    events.step(row["step_id"], row["status"])
            if events:
                self._refresh(cur, events)

    def history(self, filters, *, queue=False):
        choices = {"kind": ("single", "cases", "scan"), "origin": ("api", "service", "agent"),
                   "status": ("queued", "running", "publish_pending", "completed", "partial", "failed", "cancelled")}
        if set(filters) - choices.keys() - {"limit", "offset", "project_id", "mine"}:
            raise ValueError("不支持的任务筛选条件")
        limit = _page_number(filters.get("limit", 15), 1, 50)
        offset = _page_number(filters.get("offset", 0), 0, 2147483647)
        mine = _page_number(filters.get("mine", 0), 0, 1)
        # Apply both destination and ALL source memberships before counting or paging.
        # A scan can have a different destination, a batch can span several projects.
        query = _TASK_FROM + """
            JOIN wb_project_members m ON m.workspace_id=t.workspace_id AND m.project_id=t.project_id
            WHERE t.workspace_id=%s AND m.user_id=%s AND NOT EXISTS (
                SELECT 1 FROM wb_task_steps s
                LEFT JOIN wb_project_members sm ON sm.workspace_id=s.workspace_id
                    AND sm.project_id=s.source_project_id AND sm.user_id=m.user_id
                WHERE s.workspace_id=t.workspace_id AND s.task_id=t.task_id AND sm.user_id IS NULL)
        """
        with self.identity.session() as (cur, user):
            args = [self.wid, user["user_id"]]
            if queue:
                query += """ AND EXISTS (SELECT 1 FROM wb_pool_jobs q WHERE q.workspace_id=t.workspace_id
                             AND q.task_id=t.task_id AND q.state IN ('queued','claimed','blocked','running','unconfirmed'))"""
            if mine:
                query += " AND t.created_by=%s"
                args.append(user["user_id"])
            for key, options in choices.items():
                if key in filters:
                    # These predicates describe steps, not the aggregate task state.
                    # Filter before COUNT/LIMIT, within the same membership scope.
                    if key == "status" and filters[key] == "has_failures":
                        query += """ AND EXISTS (SELECT 1 FROM wb_task_steps s
                            WHERE s.workspace_id=t.workspace_id AND s.task_id=t.task_id
                            AND s.status IN ('failed','timed_out'))"""
                        continue
                    if key == "status" and filters[key] == "retried":
                        query += """ AND EXISTS (SELECT 1 FROM wb_task_steps s
                            JOIN wb_task_attempts a ON a.workspace_id=s.workspace_id AND a.step_id=s.step_id
                            WHERE s.workspace_id=t.workspace_id AND s.task_id=t.task_id AND a.attempt_no>1)"""
                        continue
                    if filters[key] not in options:
                        raise ValueError("无效的任务筛选值")
                    query += " AND t." + key + "=%s"
                    args.append(filters[key])
            if "project_id" in filters:
                query += """ AND (t.project_id=%s OR EXISTS (
                    SELECT 1 FROM wb_task_steps s WHERE s.workspace_id=t.workspace_id
                    AND s.task_id=t.task_id AND s.source_project_id=%s))"""
                args.extend([checked_id(filters["project_id"])] * 2)
            cur.execute("SELECT COUNT(*) AS n " + query, args)
            total = cur.fetchone()["n"]
            cur.execute("""SELECT t.task_id,t.name,t.project_id,t.batch_id,t.created,t.updated,t.kind,
                                  t.origin,t.status,t.step_count,""" + _NAMES + query +
                        " ORDER BY t.created DESC,t.task_id DESC LIMIT %s OFFSET %s", args + [limit, offset])
            items = list(cur.fetchall())
            by_id = {task["task_id"]: dict() for task in items}
            if items:
                # One bounded query for the page, no reads of old result files.
                cur.execute("""SELECT s.task_id,s.step_id,s.ordinal_no,s.status,
                                      a.attempt_id,a.case_id,a.revision_id,a.run_id,a.input_hash
                               FROM wb_task_steps s LEFT JOIN wb_task_attempts a
                                 ON a.workspace_id=s.workspace_id AND a.step_id=s.step_id AND a.status='running'
                               WHERE s.workspace_id=%s AND s.task_id IN %s ORDER BY s.ordinal_no""",
                            (self.wid, tuple(by_id)))
                for row in cur:
                    by_id[row["task_id"]][row["step_id"]] = row
            for task in items:
                task["steps"] = list(by_id[task["task_id"]].values())
            if self.pool:
                self.pool.attach(cur, items)
            return dict(items=items, limit=limit, offset=offset, total=total)

    def _authorized(self, cur, user, task_id, action, *, detail=True):
        cur.execute("SELECT t.*," + _NAMES + _TASK_FROM + " WHERE t.workspace_id=%s AND t.task_id=%s",
                    (self.wid, checked_id(task_id)))
        task = cur.fetchone()
        if not task:
            raise FileNotFoundError("任务不存在")
        self._require(cur, user, task["project_id"], action)
        if detail:
            cur.execute("""SELECT step_id,ordinal_no,action,source_project_id,source_case_id,
                                  source_revision_id,parameters,status,error FROM wb_task_steps
                           WHERE workspace_id=%s AND task_id=%s ORDER BY ordinal_no""", (self.wid, task_id))
        else:
            cur.execute("""SELECT DISTINCT source_project_id FROM wb_task_steps
                           WHERE workspace_id=%s AND task_id=%s""", (self.wid, task_id))
        steps = list(cur.fetchall())
        for project in {s["source_project_id"] for s in steps} - {task["project_id"]}:
            self._require(cur, user, project, action)
        if (action in ("cancel", "write", "run")
                and task["created_by"] != user["user_id"]):
            projects = {s["source_project_id"] for s in steps} | {task["project_id"]}
            if any(self.identity._access(cur,user,p)["role"] != "owner" for p in projects):
                raise AccessDenied("仅提交人或相应工程负责人可操作任务")
        return task, steps

    def events(self, task_id, filters):
        if set(filters) - {"after", "limit"}:
            raise ValueError("不支持的事件查询条件")
        with self.identity.session() as (cur, user):
            self._authorized(cur, user, task_id, "read", detail=False)
            return mysql_events.read_page(cur, self.wid, task_id, **filters)

    def authorize_stop(self, task_id, target):
        from .accounts import audit
        with self.identity.session(write=True) as (cur,user):
            task, _ = self._authorized(cur,user,task_id,"cancel",detail=False)
            audit(cur,user,"task.cancel",target,project=task["project_id"],reason=task_id)

    def get(self, task_id, *, action="read"):
        with self.identity.session() as (cur, user):
            task, steps = self._authorized(cur, user, task_id, action)
            by_id = {}
            for step in steps:
                step.update(parameters=json.loads(step["parameters"]), attempts=[])
                by_id[step["step_id"]] = step
            cur.execute("""SELECT a.* FROM wb_task_attempts a JOIN wb_task_steps s USING(workspace_id,step_id)
                           WHERE s.workspace_id=%s AND s.task_id=%s ORDER BY a.attempt_no""",
                        (self.wid, task_id))
            for attempt in cur:
                by_id[attempt["step_id"]]["attempts"].append(attempt)
            if mysql_events.installed(cur):
                task.update(stream_id=stream_id("task", task_id),
                            cursor=mysql_events.cursor(cur, self.wid, task_id))
            task["steps"] = steps
            if self.pool:
                self.pool.attach(cur, [task])
            return task
