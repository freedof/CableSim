"""Opt-in, versioned Agent memory. Never a source of permissions or execution state."""
import json
import os
import re
import time

from . import accounts, storage
from .identity import AccessDenied

DDL = """CREATE TABLE IF NOT EXISTS wb_agent_memories (
    workspace_id CHAR(32) NOT NULL, owner_id VARCHAR(32) NOT NULL,
    project_id VARCHAR(80) NOT NULL, slot VARCHAR(40) NOT NULL,
    revision CHAR(32) NOT NULL, payload TEXT NOT NULL, updated DOUBLE NOT NULL,
    PRIMARY KEY(workspace_id,owner_id,project_id,slot),
    FOREIGN KEY(workspace_id) REFERENCES wb_workspaces(workspace_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin"""


def enabled():
    return os.environ.get("WORKBENCH_AGENT_MEMORY") == "1"


def kind(key):
    if key in ("preference", "baseline"):
        return key
    if isinstance(key, str) and re.fullmatch(r"session-[a-f0-9]{32}", key):
        return "session"
    if isinstance(key, str) and re.fullmatch(r"pair-[a-f0-9]{32}", key):
        return "pair"
    raise ValueError("无效的记忆类型")


def _scope(user_id, project, key):
    category = kind(key)
    if category == "baseline" and not project:
        raise ValueError("请先打开工程")
    # Empty owner = shared engineering convention; empty project = unfiled, never a wildcard.
    return ("" if category == "baseline" else user_id,
            "" if category == "preference" else project or "", key)


def _item(row):
    return dict(key=row["slot"], revision=row["revision"], updated=row["updated"],
                value=json.loads(row["payload"]))


def _get(cur, wid, scope, *, lock=False):
    cur.execute("""SELECT * FROM wb_agent_memories
        WHERE workspace_id=%s AND owner_id=%s AND project_id=%s AND slot=%s"""
        + (" FOR UPDATE" if lock else ""), (wid, *scope))
    return cur.fetchone()


# Private, immutable resume points are not user notes or model-visible memory.
# Rotating the handle also keeps two copies of a browser tab from overwriting one another.
RESUME_AGE = 7 * 86400


# Separate from the original assistant's resume handles, note quotas and maintenance.
# A revision identifies exactly the snapshot shown by the history picker.
def save_opencode(identity, project, slot, data):
    if not re.fullmatch(r"oc-[a-f0-9]{32}", slot):
        raise ValueError("无效的工作记录")
    now, revision = time.time(), storage.uid()
    with identity.session(write=True) as (cur, user):
        grant = identity._access(cur, user, project)
        owner = (user["workspace_id"], user["user_id"])
        cur.execute("""SELECT project_id, slot, updated FROM wb_agent_memories
            WHERE workspace_id=%s AND owner_id=%s AND slot LIKE 'oc-%%'
            ORDER BY updated DESC FOR UPDATE""",owner)
        kept = 0
        for row in cur.fetchall():
            if row["slot"] != slot and kept < 19 and row["updated"] > now-RESUME_AGE:
                kept += 1
                continue
            cur.execute("""DELETE FROM wb_agent_memories
                WHERE workspace_id=%s AND owner_id=%s AND project_id=%s AND slot=%s""",
                        (*owner,row["project_id"],row["slot"]))
        payload = dict(grant=[grant["role"],grant["revision"],grant["granted_at"]],context=data)
        cur.execute("""INSERT INTO wb_agent_memories
            (workspace_id,owner_id,project_id,slot,revision,payload,updated)
            VALUES (%s,%s,%s,%s,%s,%s,%s)""",
                    (*owner,project,slot,revision,json.dumps(payload,allow_nan=False),now))
    return revision


def opencode_records(identity, key=None, *, forget=False):
    if key is not None:
        storage.checked_id(key)
    with identity.session(write=forget) as (cur,user):
        owner = (user["workspace_id"], user["user_id"])
        if forget:
            cur.execute("""DELETE FROM wb_agent_memories WHERE workspace_id=%s AND owner_id=%s
                AND slot LIKE 'oc-%%' AND revision=%s""",(*owner,key))
            return []
        cur.execute("""SELECT project_id,revision,updated,payload FROM wb_agent_memories
            WHERE workspace_id=%s AND owner_id=%s AND slot LIKE 'oc-%%' AND updated>%s
            ORDER BY updated DESC LIMIT 20""",(*owner,time.time()-RESUME_AGE))
        result = []
        for row in cur.fetchall():
            if key is not None and row["revision"] != key:
                continue
            pid = row["project_id"]
            try:
                grant = identity._access(cur,user,pid)
            except AccessDenied:
                continue
            payload = json.loads(row["payload"])
            if payload["grant"] == [grant["role"],grant["revision"],grant["granted_at"]]:
                result.append(dict(key=row["revision"],updated=row["updated"],project_id=pid,
                                   context=payload["context"]))
        return result


def save_context(identity, project, value):
    slot = "resume-" + storage.uid()
    now = time.time()
    with identity.session(write=True) as (cur, user):
        identity._access(cur, user, project)
        owner = (user["workspace_id"], user["user_id"])
        cur.execute("""SELECT project_id, slot, updated FROM wb_agent_memories
            WHERE workspace_id=%s AND owner_id=%s AND slot LIKE 'resume-%%'
            ORDER BY updated DESC FOR UPDATE""", owner)
        for i, row in enumerate(cur.fetchall()):
            if i >= 19 or row["updated"] <= now - RESUME_AGE:
                cur.execute("""DELETE FROM wb_agent_memories
                    WHERE workspace_id=%s AND owner_id=%s AND project_id=%s AND slot=%s""",
                            (*owner, row["project_id"], row["slot"]))
        cur.execute("""INSERT INTO wb_agent_memories
            (workspace_id,owner_id,project_id,slot,revision,payload,updated)
            VALUES (%s,%s,%s,%s,%s,%s,%s)""",
                    (*owner, project, slot, storage.uid(), json.dumps(value), now))
    return {"key": slot}


def load_context(identity, key):
    if not isinstance(key, str) or not re.fullmatch(r"resume-[a-f0-9]{32}", key):
        raise ValueError("会话恢复标识无效")
    with identity.session() as (cur, user):
        cur.execute("""SELECT project_id, payload, updated FROM wb_agent_memories
            WHERE workspace_id=%s AND owner_id=%s AND slot=%s""",
                    (user["workspace_id"], user["user_id"], key))
        row = cur.fetchone()
        if not row or row["updated"] <= time.time() - RESUME_AGE:
            raise storage.Conflict("会话已过期或不可用")
        identity._access(cur, user, row["project_id"])
        return row["project_id"], json.loads(row["payload"])


def resolve(cur, wid, user_id, project, refs, *, lock=False):
    """Caller must check project membership in this transaction, including at approval."""
    if not enabled():
        raise storage.Conflict("记忆已停用，请移除引用并重新规划")
    if not isinstance(refs, list) or not 1 <= len(refs) <= 4:
        raise ValueError("每种记忆最多选择一项")
    result = {}
    for ref in refs:
        if not isinstance(ref, dict) or set(ref) != {"key", "revision"}:
            raise ValueError("需要记忆引用和版本")
        key = ref["key"]
        category = kind(key)
        if category in result:
            raise ValueError("不能重复选择同类记忆")
        row = _get(cur, wid, _scope(user_id, project, key), lock=lock)
        if not row or row["revision"] != ref["revision"]:
            raise storage.Conflict("引用的记忆已更改或清除，请重新选择并规划")
        result[category] = _item(row)["value"]
    return result


def check_plan(cur, spec):
    if spec.get("memories"):
        project = spec["memory_project"]
        if project and project != spec["project_id"]:
            raise AccessDenied("不能跨工程使用记忆")
        resolve(cur, spec["workspace_id"], spec["creator"], project, spec["memories"], lock=True)


def selected(identity, project, refs):
    with identity.session() as (cur, user):
        if project:
            identity._access(cur, user, project)
        return resolve(cur, user["workspace_id"], user["user_id"], project, refs)


def listing(identity, project):
    with identity.session() as (cur, user):
        access = identity._access(cur, user, project) if project else None
        cur.execute("""SELECT * FROM wb_agent_memories WHERE workspace_id=%s AND (
            (owner_id=%s AND project_id='' AND slot='preference') OR
            (owner_id=%s AND project_id=%s AND slot LIKE 'session-%%') OR
            (owner_id='' AND project_id=%s AND slot='baseline'))
            ORDER BY updated DESC""", (user["workspace_id"], user["user_id"], user["user_id"],
                                       project or "", project or ""))
        return dict(items=[_item(r) for r in cur.fetchall()],
                    can_share=bool(access and "write" in access["permissions"]))


def change(identity, project, key, revision, value):
    # Versions are fresh random tokens even after deletion/recreation (no stale overwrite).
    if key == "session" and value is not None and revision is None:
        key = "session-" + storage.uid()
    elif revision is None and kind(key) == "session":
        raise ValueError("修改会话需要指定旧版本")
    category = kind(key)
    if category == "pair":
        raise ValueError("对照记录由核验服务管理")
    with identity.session(write=True) as (cur, user):
        access = identity._access(cur, user, project) if project else None
        scope = _scope(user["user_id"], project, key)
        if category == "baseline" and "write" not in access["permissions"]:
            raise AccessDenied("工程只读")
        wid = user["workspace_id"]
        row = _get(cur, wid, scope, lock=True)
        if (row and row["revision"] != revision) or (not row and (revision is not None or value is None)):
            raise storage.Conflict("记忆版本已变化，请刷新后重试")
        if row and category == "session" and value is not None:
            value["history"] = _item(row)["value"]["history"]
        if row and _item(row)["value"] == value:
            return _item(row)
        if not row and category == "session":
            cur.execute("""SELECT * FROM wb_agent_memories WHERE workspace_id=%s
                AND owner_id=%s AND project_id=%s AND slot LIKE 'session-%%' FOR UPDATE""", (wid, *scope[:2]))
            existing = cur.fetchall()
            for source in existing:
                if not value["history"] and _item(source)["value"] == value:
                    return _item(source)
            if len(existing) >= 20:
                raise storage.Conflict("已保存 20 份会话，请先删除不需要的摘要")
        if value is None:
            cur.execute("""DELETE FROM wb_agent_memories WHERE workspace_id=%s AND owner_id=%s
                           AND project_id=%s AND slot=%s""", (wid, *scope))
        else:
            raw = json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
            fields = (storage.uid(), raw, time.time())
            if row:
                cur.execute("""UPDATE wb_agent_memories SET revision=%s,payload=%s,updated=%s
                    WHERE workspace_id=%s AND owner_id=%s AND project_id=%s AND slot=%s""",
                            (*fields, wid, *scope))
            else:
                cur.execute("""INSERT INTO wb_agent_memories
                    (workspace_id,owner_id,project_id,slot,revision,payload,updated) VALUES (%s,%s,%s,%s,%s,%s,%s)""",
                            (wid, *scope, *fields))
        accounts.audit(cur, user, "memory.forget" if value is None else "memory.set",
                       key, project=scope[1] or None)
        return _item(_get(cur, wid, scope)) if value is not None else dict(removed=True)


def _collection(cur, user, project, *, lock=False):
    # Never include the global preference, another member's notes or unrelated future slots.
    cur.execute("""SELECT * FROM wb_agent_memories WHERE workspace_id=%s AND project_id=%s AND (
        (owner_id=%s AND (slot LIKE 'session-%%' OR slot LIKE 'pair-%%'
         OR slot LIKE 'task-%%' OR slot='maintenance')) OR (owner_id='' AND slot='baseline'))
        ORDER BY updated, slot""" + (" FOR UPDATE" if lock else ""),
                (user["workspace_id"], project or "", user["user_id"]))
    return {row["slot"]: _item(row) for row in cur.fetchall()}


def collection(identity, project):
    with identity.session() as (cur, user):
        if project:
            identity._access(cur, user, project)
        return _collection(cur, user, project)


def versions(items):
    return {key: row["revision"] for key, row in items.items()}


def revise(identity, project, expected, changes, *, action):
    """Compare and swap one private collection, including its maintenance clock."""
    with identity.session(write=True) as (cur, user):
        access = identity._access(cur, user, project) if project else None
        rows = _collection(cur, user, project, lock=True)
        if versions(rows) != expected:
            raise storage.Conflict("记忆已变化，请重新打开核对")
        if "baseline" in changes and (not access or "write" not in access["permissions"]
                                      or changes["baseline"] is not None):
            raise AccessDenied("不能更改工程基准")
        for key, value in changes.items():
            owner = "" if key == "baseline" else user["user_id"]
            scope = (user["workspace_id"], owner, project or "", key)
            if value is None:
                cur.execute("""DELETE FROM wb_agent_memories WHERE workspace_id=%s AND owner_id=%s
                               AND project_id=%s AND slot=%s""", scope)
            else:
                if key != "maintenance" and not re.fullmatch(r"(pair|task)-[0-9a-f]{32}", key):
                    raise ValueError("无效的整理目标")
                raw = json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
                fields = (storage.uid(), raw, time.time())
                if key in rows:
                    cur.execute("""UPDATE wb_agent_memories SET revision=%s,payload=%s,updated=%s
                        WHERE workspace_id=%s AND owner_id=%s AND project_id=%s AND slot=%s""",
                                (*fields, *scope))
                else:
                    cur.execute("""INSERT INTO wb_agent_memories
                        (workspace_id,owner_id,project_id,slot,revision,payload,updated)
                        VALUES (%s,%s,%s,%s,%s,%s,%s)""", (*scope, *fields))
        if changes:
            accounts.audit(cur, user, "memory." + action, "collection", project=project)
        return _collection(cur, user, project)
