"""Append-only, workspace- and actor-scoped personal skill definitions."""
from contextlib import contextmanager
import json
import re
import time

from . import storage
from .identity import AccessDenied, IdentityUnavailable


_COLUMNS = """
    workspace_id CHAR(32) NOT NULL, user_id CHAR(32) NOT NULL,
    skill_id VARCHAR(40) NOT NULL, version INTEGER NOT NULL,
    digest CHAR(64) NOT NULL, definition TEXT NOT NULL, archived INTEGER NOT NULL,
    created_at DOUBLE NOT NULL,
    PRIMARY KEY(workspace_id,user_id,skill_id,version)"""
DDL = "CREATE TABLE IF NOT EXISTS wb_personal_skills (" + _COLUMNS + """,
    FOREIGN KEY(workspace_id,user_id) REFERENCES wb_users(workspace_id,user_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin"""


def personal(sid):
    return isinstance(sid, str) and bool(re.fullmatch("mine-[a-f0-9]{32}", sid))


@contextmanager
def _session(actor, write=False):
    # The identity session locks the workspace before each version update.
    with actor.session(write=write) as (cur, user):
        cur.execute("SELECT 1 FROM information_schema.tables WHERE table_schema=DATABASE() "
                    "AND table_name='wb_personal_skills'")
        if not cur.fetchone():
            if write:
                raise IdentityUnavailable("请先安装个人技能表")
            yield None, None
            return
        scope = (user["workspace_id"], user["user_id"])

        def query(sql, args=()):
            cur.execute(sql.replace("?", "%s"), scope + args)
            return cur
        yield query, scope


def _digest(scope, sid, version, content, archived):
    return storage.digest(json.dumps([scope, sid, version, content, archived],
                                     sort_keys=True, allow_nan=False).encode())


def _row(row, scope):
    content = json.loads(row["definition"])
    sid, version, archived = row["skill_id"], row["version"], bool(row["archived"])
    if _digest(scope, sid, version, content, archived) != row["digest"]:
        raise storage.Conflict("个人技能版本摘要不符")
    return dict(id=sid, version=version, digest=row["digest"], definition=content,
                archived=archived, created_at=row["created_at"])


_SELECT = "SELECT s.* FROM wb_personal_skills s WHERE s.workspace_id=? AND s.user_id=?"
_ONE = _SELECT + " AND s.skill_id=? ORDER BY s.version DESC"


def current(actor):
    with _session(actor) as (query, scope):
        if not query:
            return None
        rows = query(_SELECT + """ AND s.archived=0 AND NOT EXISTS (
            SELECT 1 FROM wb_personal_skills n WHERE n.workspace_id=s.workspace_id
            AND n.user_id=s.user_id AND n.skill_id=s.skill_id AND n.version>s.version)
            ORDER BY s.created_at DESC, s.skill_id""")
        return [_row(row, scope) for row in rows]


def history(actor, sid):
    if not personal(sid):
        raise AccessDenied("只能管理个人技能")
    with _session(actor) as (query, scope):
        rows = query(_ONE, (sid,)).fetchall() if query else []
        if not rows:
            raise AccessDenied("个人技能不可用")
        return [_row(row, scope) for row in rows]


def publish(actor, content, expected=None, *, archive=False):
    if expected and not personal(expected["id"]):
        raise AccessDenied("不能改写内置技能")
    with _session(actor, write=True) as (query, scope):
        if expected:
            sid = expected["id"]
            # Use a current read even if the MySQL session already saw an earlier snapshot.
            lock = " FOR UPDATE"
            head = query(_ONE + " LIMIT 1" + lock, (sid,)).fetchone()
            if not head or head["archived"]:
                raise AccessDenied("个人技能不可用")
            head = _row(head, scope)
            if any(expected[key] != head[key] for key in ("version", "digest")):
                raise storage.Conflict("个人技能已有新版本，请刷新")
            version = head["version"] + 1
            if archive:
                content = head["definition"]
        else:
            sid, version = "mine-" + storage.uid(), 1
        digest = _digest(scope, sid, version, content, archive)
        query("""INSERT INTO wb_personal_skills
            (workspace_id,user_id,skill_id,version,digest,definition,archived,created_at)
            VALUES (?,?,?,?,?,?,?,?)""", (sid, version, digest,
                  json.dumps(content, ensure_ascii=False, allow_nan=False), int(archive), time.time()))
        return dict(id=sid, version=version, digest=digest, archived=archive)
