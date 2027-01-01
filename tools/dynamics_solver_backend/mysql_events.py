"""Task events share their caller's transaction; no background dispatcher or solver calls."""
import json
import math

from .events import MAX_CURSOR, envelope, stream_id
from .identity import IdentityUnavailable


TABLE = """
    workspace_id CHAR(32) NOT NULL, task_id CHAR(32) NOT NULL, seq BIGINT UNSIGNED NOT NULL,
    body JSON NOT NULL,
    PRIMARY KEY(workspace_id,task_id,seq),
    FOREIGN KEY(workspace_id,task_id) REFERENCES wb_tasks(workspace_id,task_id)"""


def installed(cur):
    cur.execute("""SELECT 1 FROM information_schema.tables
                   WHERE table_schema=DATABASE() AND table_name='wb_task_events'""")
    return bool(cur.fetchone())


def _require_table(cur):
    if not installed(cur):
        raise IdentityUnavailable("任务事件表尚未安装，请停写并备份后离线执行 init-events")


def cursor(cur, wid, task_id, *, lock=False):
    cur.execute("""SELECT seq FROM wb_task_events WHERE workspace_id=%s AND task_id=%s
                   ORDER BY seq DESC LIMIT 1""" + (" FOR UPDATE" if lock else ""), (wid, task_id))
    row = cur.fetchone()
    return row["seq"] if row else 0


class TaskEvents:
    def __init__(self, cur, wid, task_id):
        _require_table(cur)
        # Serialize even the first append on the parent row. Use current reads after lock waits.
        cur.execute("SELECT status FROM wb_tasks WHERE workspace_id=%s AND task_id=%s FOR UPDATE",
                    (wid, task_id))
        self.status = cur.fetchone()["status"]
        self.cur, self.wid, self.task_id = cur, wid, task_id
        self.seq = cursor(cur, wid, task_id, lock=True)

    def append(self, event, payload, **refs):
        self.seq += 1
        item = envelope("task", self.task_id, self.seq, event, "task_catalog", payload, **refs)
        self.cur.execute("INSERT INTO wb_task_events(workspace_id,task_id,seq,body) VALUES (%s,%s,%s,%s)",
                         (self.wid, self.task_id, self.seq, json.dumps(item, allow_nan=False)))

    def step(self, step_id, status, **refs):
        # Detailed errors can include paths or solver logs. Keep them out of the event feed.
        payload = {"status": status}
        if status in ("timed_out", "failed", "skipped", "cancelled", "publish_pending"):
            payload["reason_code"] = "step_" + status
        self.append("step_state", payload, step_id=step_id, **refs)

    def receipt(self, run, previous, published):
        refs = {k: run[k] for k in ("step_id", "attempt_id", "case_id", "revision_id", "run_id")}
        sample = run.get("progress") or {}
        if (previous == "running" and isinstance(sample, dict)
                and type(sample.get("step")) is int and 0 <= sample["step"] <= MAX_CURSOR
                and all(type(sample.get(k)) in (float, int) and 0 <= sample[k] < math.inf
                        for k in ("time_s", "target_s")) and sample["target_s"] > 0):
            self.append("task_progress", {k: sample[k] for k in ("step", "time_s", "target_s")}, **refs)
        self.step(status=run["status"], **refs)
        if published and run["status"] == "completed":
            self.append("artifact_ready", {"manifest_id": run["manifest_id"]}, **refs)


def _number(value, minimum, maximum):
    digits = str(value)
    if (not digits.isascii() or not digits.isdigit() or len(digits) > 16
            or not minimum <= int(digits) <= maximum):
        raise ValueError("事件游标或分页大小无效")
    return int(digits)


def read_page(cur, wid, task_id, *, after=0, limit=100):
    after = _number(after, 0, MAX_CURSOR)
    limit = _number(limit, 1, 200)
    _require_table(cur)
    latest = cursor(cur, wid, task_id)
    cur.execute("""SELECT seq,body FROM wb_task_events WHERE workspace_id=%s AND task_id=%s
                   AND seq>%s ORDER BY seq LIMIT %s""", (wid, task_id, after, limit))
    rows = cur.fetchall()
    # Never advance over a missing prefix or let a future cursor silently suppress notifications.
    reset = (len(rows) != min(latest - after, limit)
             or any(row["seq"] != after + i for i, row in enumerate(rows, 1)))
    items = [] if reset else [json.loads(row["body"]) for row in rows]
    end = after + len(items)
    return dict(stream_id=stream_id("task", task_id), cursor=end, latest_cursor=latest, items=items,
                has_more=not reset and end < latest, reset_required=reset)
