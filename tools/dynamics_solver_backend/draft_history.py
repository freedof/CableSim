"""Optional history, recovery and private storage accounting."""
import os

from . import storage
from .identity import IdentityUnavailable
from .mysql_drafts import DraftConflict, HISTORY, available
from .personal_drafts import (MAX_BYTES, _check_head, _check_values, _encode, _expected, _id, _number, _only, TooLarge)
from .service import title


def policy():
    def setting(key, default, minimum=1):
        value = os.environ.get("WORKBENCH_DRAFT_"+key, str(default))
        if not value.isascii() or not value.isdecimal() or len(value)>7 or int(value)<minimum:
            raise IdentityUnavailable("草稿保留或容量配置无效："+key)
        return int(value)
    return dict(user_bytes=setting("USER_MIB",256,0)*1048576,
                project_bytes=setting("PROJECT_MIB",1024,0)*1048576,
                keep=setting("KEEP",50), history_days=setting("HISTORY_DAYS",30),
                trash_days=setting("TRASH_DAYS",30), grace_hours=setting("GRACE_HOURS",24))


def require(cur,wid):
    if not available(cur,wid,HISTORY):
        raise IdentityUnavailable("当前工作区未启用草稿历史，请由管理员升级草稿表")


def usage(cur,scope,*,project=False,lock=False):
    wid,uid,pid = scope
    key,value = ("project_id",pid) if project else ("user_id",uid)
    result = {}
    for kind in ("snapshots","buffers","objects"):
        cur.execute(f"""SELECT COALESCE(SUM(b.byte_count),0) AS n FROM wb_draft_{kind} b
                        JOIN wb_drafts d USING(workspace_id,draft_id)
                        WHERE b.workspace_id=%s AND d.{key}=%s""" + (" FOR UPDATE OF b" if lock else ""),
                    (wid,value))
        result[kind] = int(cur.fetchone()["n"])
    # Reserve room for the final JSON before a publication can write any formal files.
    cur.execute(f"""SELECT COUNT(*) AS n FROM wb_draft_publications p
                    WHERE p.workspace_id=%s AND p.{key}=%s AND p.status='pending'""" +
                (" FOR UPDATE" if lock else ""), (wid,value))
    result["reserved"] = cur.fetchone()["n"] * MAX_BYTES
    return dict(result,total=sum(result.values()))


def check_growth(cur,scope,extra):
    if not available(cur,scope[0],HISTORY):
        return False
    if extra<=0:
        return True
    limits = policy()
    for project,key in ((False,"user_bytes"),(True,"project_bytes")):
        if usage(cur,scope,project=project,lock=True)["total"] + extra > limits[key]:
            raise TooLarge("超出"+("工程" if project else "个人")+"草稿容量，未保存。请联系管理员核对历史保留策略或配额。")
    return True


def capacity(db):
    with db.session() as (cur,_):
        require(cur,db.scope[0])
        return dict(usage=usage(cur,db.scope),policy=policy())


def before_change(previous, stored, origin, merge):
    if origin != "edit":
        return origin
    if merge:
        return "merge"
    if any(previous.get(k)!=stored.get(k) for k in ("resources","centerline","attachment_refs")) or (
            previous.get("source")!=stored.get("source") and (stored.get("source") or {}).get("kind")=="import"):
        return "import"
    def geometry(item):
        return (item.get("config",{}).get("geometry"),item.get("editor",{}).get("remesh"),
                {k:v for k,v in item.get("blank",{}).items() if k.startswith("geometry.")})
    if geometry(previous)!=geometry(stored):
        return "mesh"
    return None


def page(db,did,query):
    _only(query,{"before","limit","checkpoints"})
    limit = _number(query.get("limit",20),1,100)
    before = _number(query.get("before",2**53-1))
    compact = _number(query.get("checkpoints",0),0,1)
    with db.session() as (cur,_):
        require(cur,db.scope[0])
        head = db.head(cur,_id(did))
        cur.execute("""SELECT s.seq,s.parent_seq,s.created_at,s.byte_count,s.sha256 AS digest,
                              h.action,h.name,h.validation,h.protected,h.label,h.restored_from
                       FROM wb_draft_snapshots s LEFT JOIN wb_draft_history h USING(workspace_id,draft_id,seq)
                       WHERE s.workspace_id=%s AND s.draft_id=%s AND s.seq<%s
                       AND (%s=0 OR s.seq=%s OR h.action IS NULL OR h.action<>'edit'
                            OR h.protected IS NOT NULL OR h.label IS NOT NULL)
                       ORDER BY s.seq DESC LIMIT %s""",
                    (db.scope[0],did,before,compact,head["seq"],limit+1))
        rows = list(cur.fetchall())
        cur.execute("""SELECT COUNT(*) AS n FROM wb_draft_buffers
                       WHERE workspace_id=%s AND draft_id=%s AND status='active'""",(db.scope[0],did))
        return dict(head=head,items=rows[:limit],active_buffers=cur.fetchone()["n"],
                    next_before=rows[limit-1]["seq"] if len(rows)>limit else None)


def checkpoint(db,did,body):
    _only(body,{"expected_seq","seq","digest","label","previous","request_id"})
    _check_values(body)
    did,seq,rid = _id(did),_number(body.get("seq")),storage.checked_id(body.get("request_id"))
    label = title(body.get("label")) if body.get("label") is not None else None
    fingerprint = storage.digest(_encode([db.scope,did,"checkpoint",body]))
    with db.session(edit=True,commit=True) as (cur,user):
        wid = db.scope[0]
        require(cur,wid)
        receipt = db.receipt(cur,rid,fingerprint,lock=True)
        if receipt:
            return receipt
        head = db.head(cur,did,lock=True)
        _check_head(head,_expected(body),"checkpoint")
        if db.snapshot(cur,head,seq,lock=True)["sha256"]!=body.get("digest"):
            raise DraftConflict("base_changed","检查点内容已变化")
        cur.execute("""SELECT label FROM wb_draft_history WHERE workspace_id=%s AND draft_id=%s
                       AND seq=%s FOR UPDATE""",(wid,did,seq))
        row = cur.fetchone()
        if (row or {}).get("label")!=body.get("previous") or (not label and not body.get("previous")):
            raise DraftConflict("label_changed","检查点标记已变化，请重新核对")
        if not row:
            cur.execute("""INSERT INTO wb_draft_history (workspace_id,draft_id,seq,action,name,validation)
                           VALUES (%s,%s,%s,'legacy','','unknown')""",(wid,did,seq))
        cur.execute("""UPDATE wb_draft_history SET label=%s WHERE workspace_id=%s AND draft_id=%s AND seq=%s""",
                    (label,wid,did,seq))
        return db.save(cur,user,rid,fingerprint,"checkpoint",head,None,[])


def source(drafts,did,body,expected):
    from .draft_workspace import pending
    _only(body,{"expected_seq","seq","digest","candidate_digest","request_id"})
    seq = _number(body.get("seq"),1,expected-1)
    db = drafts.db
    with db.session(edit=True) as (cur,_):
        require(cur,db.scope[0])
        head = db.head(cur,_id(did))
        _check_head(head,expected,"restore")
        obj = db.snapshot(cur,head,seq)
        if obj["sha256"]!=body.get("digest"):
            raise DraftConflict("base_changed","所选历史快照摘要不一致")
    if pending(drafts,did):
        raise DraftConflict("publish_pending","请先核对待确认的保存记录")
    from .draft_resources import restore
    content = restore(drafts,did,seq,drafts._read(did,obj))
    if head["case_id"]:
        if drafts.service.get_case(head["case_id"])["revision_id"]!=head["base_revision"]:
            raise DraftConflict("base_changed","正式工况基版已变化，请先核对或另存")
        # A publication can have established a case since the requested snapshot.
        content["source"] = None
    content["state"] = "active"
    head.update(kind="blank" if "blank" in content else "model", name=title(content["name"]))
    return head,content
