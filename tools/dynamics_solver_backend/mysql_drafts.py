"""Optional F28 catalog. Only the offline management command installs tables."""
from contextlib import contextmanager
import json
import time

from . import accounts, storage
from .identity import AccessDenied, IdentityUnavailable


VERSION = 1


class DraftConflict(storage.Conflict):
    def __init__(self, code, message, **details):
        super().__init__(message)
        self.details = dict(code=code, **details)


CORE = {
    "wb_drafts": """
        workspace_id CHAR(32) NOT NULL, draft_id CHAR(32) NOT NULL,
        user_id CHAR(32) NOT NULL, project_id VARCHAR(80) NOT NULL,
        name VARCHAR(80) NOT NULL, kind ENUM('blank','model') NOT NULL,
        case_id VARCHAR(80), base_revision VARCHAR(80),
        head_seq BIGINT NOT NULL, head_digest CHAR(64) NOT NULL,
        state ENUM('active','trashed') NOT NULL, validation VARCHAR(16) NOT NULL,
        created_at DOUBLE NOT NULL, updated_at DOUBLE NOT NULL, trashed_at DOUBLE,
        PRIMARY KEY(workspace_id,draft_id),
        INDEX by_owner(workspace_id,user_id,project_id,state,updated_at,draft_id),
        INDEX by_case(workspace_id,user_id,project_id,case_id),
        FOREIGN KEY(workspace_id,user_id) REFERENCES wb_users(workspace_id,user_id),
        FOREIGN KEY(workspace_id,project_id) REFERENCES wb_projects(workspace_id,project_id)""",
    "wb_draft_snapshots": """
        workspace_id CHAR(32) NOT NULL, draft_id CHAR(32) NOT NULL, seq BIGINT NOT NULL,
        parent_seq BIGINT, format_version INT NOT NULL, object_id CHAR(32) NOT NULL,
        sha256 CHAR(64) NOT NULL, byte_count INT NOT NULL, created_at DOUBLE NOT NULL,
        PRIMARY KEY(workspace_id,draft_id,seq),
        FOREIGN KEY(workspace_id,draft_id) REFERENCES wb_drafts(workspace_id,draft_id)""",
    "wb_draft_operations": """
        workspace_id CHAR(32) NOT NULL, user_id CHAR(32) NOT NULL, request_id VARCHAR(80) NOT NULL,
        project_id VARCHAR(80) NOT NULL, draft_id CHAR(32) NOT NULL, action VARCHAR(16) NOT NULL,
        request_digest CHAR(64) NOT NULL, result_json JSON NOT NULL, created_at DOUBLE NOT NULL,
        PRIMARY KEY(workspace_id,user_id,request_id),
        FOREIGN KEY(workspace_id,draft_id) REFERENCES wb_drafts(workspace_id,draft_id)""",
    "wb_draft_schema": """
        workspace_id CHAR(32) PRIMARY KEY, schema_version INT NOT NULL,
        FOREIGN KEY(workspace_id) REFERENCES wb_workspaces(workspace_id)""",
}
WORKSPACE = {
    **CORE,
    "wb_draft_workspaces": """
        workspace_id CHAR(32) NOT NULL, user_id CHAR(32) NOT NULL, project_id VARCHAR(80) NOT NULL,
        draft_id CHAR(32), panel VARCHAR(24), updated_at DOUBLE NOT NULL,
        PRIMARY KEY(workspace_id,user_id,project_id),
        FOREIGN KEY(workspace_id,user_id) REFERENCES wb_users(workspace_id,user_id),
        FOREIGN KEY(workspace_id,draft_id) REFERENCES wb_drafts(workspace_id,draft_id)""",
    "wb_draft_publications": """
        workspace_id CHAR(32) NOT NULL, user_id CHAR(32) NOT NULL, project_id VARCHAR(80) NOT NULL,
        draft_id CHAR(32) NOT NULL, request_id VARCHAR(80) NOT NULL, seq BIGINT NOT NULL,
        fingerprint CHAR(64) NOT NULL, name VARCHAR(80) NOT NULL, base_revision VARCHAR(80),
        create_key CHAR(32) NOT NULL, save_key CHAR(32) NOT NULL,
        status ENUM('pending','completed','rejected') NOT NULL,
        case_id VARCHAR(80), revision_id VARCHAR(80), created_at DOUBLE NOT NULL,
        PRIMARY KEY(workspace_id,user_id,request_id),
        INDEX by_draft(workspace_id,draft_id,status),
        FOREIGN KEY(workspace_id,draft_id,seq) REFERENCES wb_draft_snapshots(workspace_id,draft_id,seq)""",
}

CARDS = {
    **WORKSPACE,
    "wb_draft_buffers": """
        workspace_id CHAR(32) NOT NULL, draft_id CHAR(32) NOT NULL, buffer_id CHAR(32) NOT NULL,
        based_on_seq BIGINT NOT NULL, buffer_seq BIGINT NOT NULL, format_version INT NOT NULL,
        guide VARCHAR(24) NOT NULL, step VARCHAR(24) NOT NULL, status ENUM('active','discarded','applied') NOT NULL,
        object_id CHAR(32) NOT NULL, sha256 CHAR(64) NOT NULL, byte_count INT NOT NULL,
        last_request CHAR(32) NOT NULL, updated_at DOUBLE NOT NULL,
        PRIMARY KEY(workspace_id,draft_id,buffer_id),
        INDEX by_draft(workspace_id,draft_id,status,updated_at),
        FOREIGN KEY(workspace_id,draft_id,based_on_seq) REFERENCES wb_draft_snapshots(workspace_id,draft_id,seq)""",
}


TABLES = {
    **CARDS,
    "wb_draft_objects": """
        workspace_id CHAR(32) NOT NULL, draft_id CHAR(32) NOT NULL, sha256 CHAR(64) NOT NULL,
        byte_count BIGINT NOT NULL, created_at DOUBLE NOT NULL,
        PRIMARY KEY(workspace_id,draft_id,sha256),
        FOREIGN KEY(workspace_id,draft_id) REFERENCES wb_drafts(workspace_id,draft_id)""",
    "wb_draft_refs": """
        workspace_id CHAR(32) NOT NULL, draft_id CHAR(32) NOT NULL, seq BIGINT NOT NULL,
        purpose VARCHAR(64) NOT NULL, sha256 CHAR(64) NOT NULL,
        PRIMARY KEY(workspace_id,draft_id,seq,purpose),
        FOREIGN KEY(workspace_id,draft_id,seq) REFERENCES wb_draft_snapshots(workspace_id,draft_id,seq),
        FOREIGN KEY(workspace_id,draft_id,sha256) REFERENCES wb_draft_objects(workspace_id,draft_id,sha256)""",
    "wb_draft_publish_steps": """
        workspace_id CHAR(32) NOT NULL, user_id CHAR(32) NOT NULL, request_id VARCHAR(80) NOT NULL,
        step_key VARCHAR(64) NOT NULL, result_json JSON NOT NULL,
        PRIMARY KEY(workspace_id,user_id,request_id,step_key),
        FOREIGN KEY(workspace_id,user_id,request_id) REFERENCES wb_draft_publications(workspace_id,user_id,request_id)""",
}


HISTORY = {
    **TABLES,
    "wb_draft_history": """
        workspace_id CHAR(32) NOT NULL, draft_id CHAR(32) NOT NULL, seq BIGINT NOT NULL,
        action VARCHAR(16) NOT NULL, name VARCHAR(80) NOT NULL, validation VARCHAR(16) NOT NULL,
        protected VARCHAR(32), label VARCHAR(80), restored_from BIGINT,
        PRIMARY KEY(workspace_id,draft_id,seq),
        FOREIGN KEY(workspace_id,draft_id,seq) REFERENCES wb_draft_snapshots(workspace_id,draft_id,seq)
        ON DELETE CASCADE""",
    "wb_draft_retired": """
        workspace_id CHAR(32) NOT NULL, draft_id CHAR(32) NOT NULL, filename VARCHAR(72) NOT NULL,
        retired_at DOUBLE NOT NULL, PRIMARY KEY(workspace_id,draft_id,filename),
        FOREIGN KEY(workspace_id) REFERENCES wb_draft_schema(workspace_id)""",
}


def install(cur, existing):
    # DDL commits implicitly. Check all existing pieces before resuming a partial installation.
    for table in HISTORY.keys() & existing:
        cur.execute("""SELECT engine AS storage_engine,table_comment AS ddl_label FROM information_schema.tables
                       WHERE table_schema=DATABASE() AND table_name=%s""", (table,))
        row = cur.fetchone()
        if not row or row["storage_engine"] != "InnoDB" or row["ddl_label"] != f"F28:{VERSION}:{table}":
            raise IdentityUnavailable("草稿表结构标识不匹配，未自动覆盖")
    if "wb_draft_schema" in existing and not CORE.keys() <= existing:
        raise IdentityUnavailable("已安装的草稿表缺失，请核对备份，未重建空表")
    for table, definition in HISTORY.items():
        if table not in existing:
            cur.execute(f"""CREATE TABLE {table} ({definition}) ENGINE=InnoDB
                            DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin COMMENT='F28:{VERSION}:{table}'""")


def enable(identity):
    with identity.session(write=True) as (cur, user):
        if not user["is_manager"]:
            raise AccessDenied("仅工作区管理员可启用草稿")
        cur.execute("""INSERT INTO wb_draft_schema VALUES (%s,%s)
                       ON DUPLICATE KEY UPDATE workspace_id=workspace_id""", (identity.workspace_id, VERSION))
        _ready(cur, identity.workspace_id)


def available(cur, wid, tables=WORKSPACE):
    cur.execute("""SELECT table_name AS draft_table FROM information_schema.tables
                   WHERE table_schema=DATABASE() AND table_name IN %s""", (tuple(tables),))
    if {row["draft_table"] for row in cur} != set(tables):
        return False
    cur.execute("""SELECT schema_version FROM wb_draft_schema WHERE workspace_id=%s""", (wid,))
    row = cur.fetchone()
    return bool(row and row["schema_version"] == VERSION)


def _ready(cur, wid):
    if not available(cur, wid, CORE):
        raise IdentityUnavailable("此工作区未启用草稿或草稿版本不匹配")


class Catalog:
    def __init__(self, identity, project_id):
        if not getattr(identity, "session_key", None) or project_id == "legacy":
            raise AccessDenied("草稿需要登录并选择可用工程")
        self.identity = identity
        self.scope = identity.workspace_id, identity.actor_id, project_id

    @contextmanager
    def session(self, *, edit=False, commit=False, grant=None):
        with self.identity.session(write=commit) as (cur, user):
            access = self.identity._access(cur, user, self.scope[2], lock=commit)
            if edit and "write" not in access["permissions"]:
                raise AccessDenied("只读成员不能修改草稿")
            if grant is not None and grant != {key:access[key] for key in ("user_id","role","revision","granted_at")}:
                raise AccessDenied("草稿审批期间工程权限已变化，请重新核对")
            _ready(cur, self.scope[0])
            if commit:
                # Order all private writes before quota checks, publication and offline GC.
                cur.execute("SELECT workspace_id FROM wb_draft_schema WHERE workspace_id=%s FOR UPDATE",
                            (self.scope[0],))
                cur.fetchone()
            yield cur, user

    def head(self, cur, draft_id, *, lock=False):
        cur.execute("""SELECT draft_id,name,kind,case_id,base_revision,head_seq AS seq,
                              head_digest AS digest,state,validation,created_at,updated_at,trashed_at
                       FROM wb_drafts WHERE workspace_id=%s AND user_id=%s AND project_id=%s
                       AND draft_id=%s""" + (" FOR UPDATE" if lock else ""), (*self.scope, draft_id))
        row = cur.fetchone()
        if not row:
            raise FileNotFoundError("草稿不存在")
        return row

    def page(self, state, case_id, limit, offset):
        with self.session() as (cur, _):
            cur.execute("""SELECT draft_id,name,kind,case_id,base_revision,head_seq AS seq,
                                  head_digest AS digest,state,validation,created_at,updated_at,trashed_at
                           FROM wb_drafts WHERE workspace_id=%s AND user_id=%s AND project_id=%s
                           AND state=%s AND (%s IS NULL OR case_id=%s)
                           ORDER BY updated_at DESC,draft_id DESC LIMIT %s OFFSET %s""",
                        (*self.scope, state, case_id, case_id, limit + 1, offset))
            rows = list(cur.fetchall())
            return dict(items=rows[:limit], next_offset=offset + limit if len(rows) > limit else None)

    def snapshot(self, cur, head, seq, *, lock=False):
        cur.execute("""SELECT format_version,object_id,sha256,byte_count FROM wb_draft_snapshots
                       WHERE workspace_id=%s AND draft_id=%s AND seq=%s""" + (" FOR UPDATE" if lock else ""),
                    (self.scope[0], head["draft_id"], seq))
        row = cur.fetchone()
        if not row and seq != head["seq"]:
            raise FileNotFoundError("草稿快照不存在")
        if (not row or row["format_version"] != VERSION or
                (seq == head["seq"] and row["sha256"] != head["digest"])):
            raise IdentityUnavailable("草稿记录不完整或格式不受支持")
        return row

    def receipt(self, cur, request_id, fingerprint=None, *, lock=False):
        cur.execute("""SELECT project_id,request_digest,result_json FROM wb_draft_operations
                       WHERE workspace_id=%s AND user_id=%s AND request_id=%s""" +
                    (" FOR UPDATE" if lock else ""), (*self.scope[:2], request_id))
        row = cur.fetchone()
        if not row:
            if fingerprint is None:
                raise FileNotFoundError("草稿回执不存在")
            return None
        if fingerprint is None and row["project_id"] != self.scope[2]:
            raise FileNotFoundError("草稿回执不存在")
        if row["project_id"] != self.scope[2] or (fingerprint and fingerprint != row["request_digest"]):
            raise DraftConflict("request_reused", "请求号已用于其他草稿操作")
        return json.loads(row["result_json"])

    def save(self, cur, user, request_id, fingerprint, action, head, obj, missing, *,
             protect=None, restored_from=None):
        wid, uid, pid = self.scope
        did, seq = head["draft_id"], head["seq"]
        if action != "publish" and available(cur, wid):
            cur.execute("""SELECT request_id FROM wb_draft_publications WHERE workspace_id=%s AND user_id=%s
                           AND (request_id=%s OR (draft_id=%s AND status='pending')) FOR UPDATE""",
                        (wid, uid, request_id, did))
            if cur.fetchone():
                raise DraftConflict("publish_pending", "保存版本尚待核对或请求号已使用")
        now = time.time()
        if obj:
            parent = None if action == "create" else seq
            seq += 1
            values = (head["name"], head["kind"], seq, obj["sha256"], head["state"],
                      head["validation"], now, now if head["state"] == "trashed" else None)
            if action == "create":
                cur.execute("""INSERT INTO wb_drafts
                    (workspace_id,user_id,project_id,draft_id,case_id,base_revision,created_at,
                     name,kind,head_seq,head_digest,state,validation,updated_at,trashed_at)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                            (wid, uid, pid, did, head["case_id"], head["base_revision"], now, *values))
            else:
                cur.execute("""UPDATE wb_drafts SET name=%s,kind=%s,head_seq=%s,head_digest=%s,
                               state=%s,validation=%s,updated_at=%s,trashed_at=%s
                               WHERE workspace_id=%s AND user_id=%s AND project_id=%s AND draft_id=%s
                               AND head_seq=%s""", (*values, wid, uid, pid, did, parent))
                if cur.rowcount != 1:
                    raise storage.Conflict("草稿已更新，请重新核对")
            cur.execute("""INSERT INTO wb_draft_snapshots
                           (workspace_id,draft_id,seq,parent_seq,format_version,object_id,sha256,byte_count,created_at)
                           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                        (wid, did, seq, parent, VERSION, obj["object_id"], obj["sha256"], obj["byte_count"], now))
            if available(cur, wid, HISTORY):
                if action == "publish":
                    protect = "publish"
                if protect and parent:
                    cur.execute("""UPDATE wb_draft_history SET protected=COALESCE(protected,%s)
                                   WHERE workspace_id=%s AND draft_id=%s AND seq=%s""",
                                (protect,wid,did,parent))
                cur.execute("""INSERT INTO wb_draft_history
                               (workspace_id,draft_id,seq,action,name,validation,restored_from)
                               VALUES (%s,%s,%s,%s,%s,%s,%s)""",
                            (wid,did,seq,action,head["name"],head["validation"],restored_from))
        result = dict(request_id=request_id, action=action, changed=bool(obj), missing=missing,
                      **self.head(cur, did, lock=True))
        cur.execute("""INSERT INTO wb_draft_operations
                       (workspace_id,user_id,request_id,project_id,draft_id,action,request_digest,result_json,created_at)
                       VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                    (wid, uid, request_id, pid, did, action, fingerprint, json.dumps(result), now))
        accounts.audit(cur, user, "draft." + action, did, project=pid, reason=f"seq={seq}")
        # MySQL JSON may round the least significant digit of a DOUBLE timestamp.
        # The first response and every replay must return the same persisted receipt.
        return self.receipt(cur, request_id, fingerprint)
