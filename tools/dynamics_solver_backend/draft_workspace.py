"""Authenticated editor pointers and explicit, resumable publication of a frozen draft."""
import time

from . import draft_publish, draft_resources, storage
from .identity import AccessDenied
from .mysql_drafts import CARDS, DraftConflict, HISTORY, TABLES, available
from .personal_drafts import MAX_BYTES, _check_head, _encode, _expected, _id, _only, _evaluate
from .service import title


PANELS = ("geometry", "material", "model", "boundary", "water", "seabed", "payout", "loads", "time")


def resume(service):
    identity = service.identity
    if not getattr(identity, "session_key", None):
        raise AccessDenied("工作空间需要登录")
    with identity.session() as (cur, user):
        if not available(cur, identity.workspace_id):
            return dict(enabled=False)
        cur.execute("""SELECT w.project_id,w.draft_id,w.panel FROM wb_draft_workspaces w
                       JOIN wb_project_members m USING(workspace_id,user_id,project_id)
                       LEFT JOIN wb_drafts d USING(workspace_id,user_id,project_id,draft_id)
                       WHERE w.workspace_id=%s AND w.user_id=%s AND (w.draft_id IS NULL OR d.state='active')
                       ORDER BY w.updated_at DESC LIMIT 1""", (identity.workspace_id, user["user_id"]))
        return dict(enabled=True, recent=cur.fetchone(), notifications=1, merge=1, buffers=int(available(cur, identity.workspace_id, CARDS)),
                    resources=int(available(cur, identity.workspace_id, TABLES)),
                    history=int(available(cur, identity.workspace_id, HISTORY)))


def remember(drafts, body):
    _only(body, {"draft_id", "panel"})
    did, panel = body.get("draft_id"), body.get("panel", "geometry")
    if "draft_id" not in body or panel not in PANELS:
        raise ValueError("请指定草稿和编辑分区")
    db = drafts.db
    with db.session(edit=True, commit=True) as (cur, _):
        if did is not None and db.head(cur, _id(did), lock=True)["state"] != "active":
            raise DraftConflict("draft_state", "草稿不在编辑列表")
        cur.execute("""INSERT INTO wb_draft_workspaces(workspace_id,user_id,project_id,draft_id,panel,updated_at)
                       VALUES (%s,%s,%s,%s,%s,%s) ON DUPLICATE KEY UPDATE
                       draft_id=%s,panel=%s,updated_at=%s""", (*db.scope,did,panel,time.time(),did,panel,time.time()))
    return dict(draft_id=did, panel=panel)


def pending(drafts, did):
    db = drafts.db
    with db.session() as (cur, _):
        if not available(cur, drafts.db.scope[0]):
            return None
        cur.execute("""SELECT request_id,name,seq FROM wb_draft_publications
                       WHERE workspace_id=%s AND user_id=%s AND project_id=%s AND draft_id=%s
                       AND status='pending'""", (*drafts.db.scope, did))
        row = cur.fetchone()
        if row and available(cur,db.scope[0],TABLES):
            done = draft_publish.steps(cur,db.scope,row["request_id"])
            if done:
                row["steps"] = done
        return row


def _reserve(db, did, rid, seq, name, body, fingerprint):
    # Same row lock as autosave. Never hold it across a file operation or a solver invocation.
    with db.session(edit=True, commit=True) as (cur, _):
        prior = db.receipt(cur, rid, fingerprint, lock=True)
        if prior:
            return prior
        head = db.head(cur, did, lock=True)
        _check_head(head, seq, "publish")
        if head["base_revision"] != body["base_revision"] or head["digest"] != body["digest"]:
            raise DraftConflict("base_changed", "草稿基版或内容已变化")
        cur.execute("""SELECT * FROM wb_draft_publications WHERE workspace_id=%s AND user_id=%s
                       AND (request_id=%s OR (draft_id=%s AND status='pending')) FOR UPDATE""",
                    (*db.scope[:2],rid,did))
        row = cur.fetchone()
        if row:
            if row["fingerprint"] != fingerprint or row["status"] != "pending":
                raise DraftConflict("publish_pending", "请先核对上一次保存或使用新请求号")
            return row
        if available(cur,db.scope[0],CARDS):
            cur.execute("""SELECT buffer_id FROM wb_draft_buffers WHERE workspace_id=%s
                           AND draft_id=%s AND based_on_seq=%s AND status='active' LIMIT 1""",
                        (db.scope[0],did,seq))
            if cur.fetchone():
                raise DraftConflict("buffer_pending","请先核对或丢弃未确认的卡片")
        from .draft_history import check_growth
        check_growth(cur,db.scope,MAX_BYTES)
        # A rejected first revision may already have created an empty case.
        cid = head["case_id"]
        if cid is None:
            cur.execute("""SELECT case_id FROM wb_draft_publications
                           WHERE workspace_id=%s AND user_id=%s AND project_id=%s AND draft_id=%s
                           AND status='rejected' AND case_id IS NOT NULL AND name=%s
                           ORDER BY created_at DESC LIMIT 1""", (*db.scope,did,name))
            previous = cur.fetchone()
            if previous:
                cid = previous["case_id"]
        cur.execute("""INSERT INTO wb_draft_publications
                       (workspace_id,user_id,project_id,draft_id,request_id,seq,fingerprint,name,base_revision,
                        create_key,save_key,status,case_id,created_at)
                       VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'pending',%s,%s)""",
                    (*db.scope,did,rid,seq,fingerprint,name,head["base_revision"],storage.uid(),
                     storage.uid(),cid,time.time()))
        if body.get("publish_geometry"):
            cur.execute("INSERT INTO wb_draft_publish_steps VALUES (%s,%s,%s,'geometry_approved','true')",
                        (*db.scope[:2],rid))
        cur.execute("""SELECT * FROM wb_draft_publications WHERE workspace_id=%s AND user_id=%s
                       AND request_id=%s FOR UPDATE""", (*db.scope[:2], rid))
        return cur.fetchone()


def publish(drafts, did, body):
    _only(body, {"request_id","name","expected_seq","base_revision","digest","publish_geometry"})
    if "base_revision" not in body or not isinstance(body.get("digest"), str):
        raise ValueError("请核对保存基版与草稿摘要")
    db, service = drafts.db, drafts.service
    did, rid = _id(did), storage.checked_id(body.get("request_id"))
    seq, name = _expected(body), title(body.get("name"))
    fingerprint = storage.digest(_encode([drafts.pid, did, "publish", body]))
    with db.session(edit=True) as (cur, _):
        if not available(cur, db.scope[0]):
            raise ValueError("当前工作区尚未启用草稿发布")
        prior = db.receipt(cur, rid, fingerprint)
        if prior:
            return prior
    head, content = drafts._load(did)
    _check_head(head, seq, "publish")
    if "config" not in content:
        raise ValueError("请先生成并核对有效的工况输入")
    if body.get("publish_geometry",False) is not ("centerline" in content):
        raise ValueError("原始缆形加入工程几何库需要单独确认")
    draft_resources.verify(drafts,content)
    draft_resources.pack(content)
    if not _evaluate(content, [])["valid"]:
        raise ValueError("请先生成并核对有效的工况输入")
    linked = bool(content.get("editor") or content.get("files") or content.get("centerline"))
    if head["case_id"]:
        meta = service.get_case(head["case_id"])
        if meta["project_id"] != drafts.pid:
            raise AccessDenied("工况与工程不符")
        if meta.get("revision_id") != head["base_revision"] and not pending(drafts, did):
            raise DraftConflict("base_changed", "正式版本已经更新，请核对或另存")
        base = drafts._simple_revision(head["case_id"], head["base_revision"])
        linked = linked or bool(base["editor"] or base["files"])
        if base["editor"].get("centerline") and not (content.get("centerline") or
                content.get("editor",{}).get("centerline")) and content["config"]["geometry"]["initial"]["kind"]=="polyline":
            raise ValueError("请先核对原版的几何绑定")
    origin = content.get("source") or {}
    if origin.get("kind") in ("restore","copy"):
        prior = drafts._simple_revision(origin["case_id"],origin["revision_id"])
        linked = linked or bool(prior["editor"] or prior["files"])
        if (prior["editor"].get("centerline") and not content.get("centerline")
                and not content.get("editor",{}).get("centerline")
                and content["config"].get("geometry",{}).get("initial",{}).get("kind")=="polyline"):
            raise ValueError("请先核对来源工况的几何绑定")
    row = _reserve(db, did, rid, seq, name, body, fingerprint)
    if row.get("action") == "publish":
        return row
    source = content["source"]
    if source and source["kind"] == "revision" and source["revision_id"] != head["base_revision"]:
        source = dict(source,kind="restore")
    if source and source["kind"] not in ("copy","restore","blank","import","template"):
        source = None
    if source and source["kind"] == "template":
        source = {"kind":"template"}
    cid = row["case_id"]
    try:
        if linked:
            rev = draft_publish.publish(drafts,row,content,name,source)
            cid = rev["case_id"]
        else:
            if not cid:
                cid = service.create_case(drafts.pid, name, request_id=row["create_key"])["case_id"]
            rev = service.save_revision(cid, content["config"], base_revision=row["base_revision"],
                                        draft_source=source, request_id=row["save_key"])
    except AccessDenied:
        raise
    except (ValueError, FileNotFoundError, KeyError) as error:
        # Unknown delivery must stay frozen. Only a definite refusal permits editing again.
        if linked and not cid:
            cid = (pending(drafts,did) or {}).get("steps",{}).get("case")
        try:
            receipt = service.get_operation(row["save_key"] if cid else row["create_key"])
        except FileNotFoundError:
            receipt = None
        if (receipt and receipt["status"] == "rejected") or isinstance(error,draft_publish.GeometryRejected):
            with db.session(edit=True, commit=True) as (cur, _):
                cur.execute("""UPDATE wb_draft_publications SET status='rejected',case_id=%s
                               WHERE workspace_id=%s AND user_id=%s AND request_id=%s AND status='pending'""",
                            (cid, *db.scope[:2], rid))
        raise
    if (rev["case_id"] != cid or rev["config"] != content["config"] or
            service.get_case(cid)["project_id"] != drafts.pid):
        raise storage.Conflict("版本回执不匹配，请先核对保存记录")
    content.update(name=name, source=None)
    stored,blobs = draft_resources.pack(content)
    obj = drafts._stage(did, _encode(stored))
    with db.session(edit=True, commit=True) as (cur, user):
        prior = db.receipt(cur, rid, fingerprint, lock=True)
        if prior:
            return prior
        head = db.head(cur, did, lock=True)
        _check_head(head, seq, "publish")
        drafts._read(did,obj)
        head["name"] = name
        cur.execute("""UPDATE wb_draft_publications SET status='completed',case_id=%s,revision_id=%s
                       WHERE workspace_id=%s AND user_id=%s AND request_id=%s AND status='pending'""",
                    (cid, rev["revision_id"], *db.scope[:2], rid))
        if cur.rowcount != 1:
            raise storage.Conflict("保存状态已变化，请重新读取")
        cur.execute("""UPDATE wb_drafts SET case_id=%s,base_revision=%s
                       WHERE workspace_id=%s AND user_id=%s AND project_id=%s AND draft_id=%s""",
                    (cid, rev["revision_id"], *db.scope, did))
        result = db.save(cur, user, rid, fingerprint, "publish", head, obj, [])
        draft_resources.register(drafts,cur,did,result["seq"],stored,blobs)
        return result
