"""Private, versioned card input. Not a model input, revision, or executable action."""
import time

from . import accounts, storage
from .identity import IdentityUnavailable
from .mysql_drafts import CARDS, DraftConflict, available
from .personal_drafts import _check_head, _encode, _id, _number, _only, TooLarge


VERSION = 1
TTL = 7 * 86400
LIMIT = 8


def _head(drafts, cur, did, lock=False):
    db = drafts.db
    if not available(cur, db.scope[0], CARDS):
        raise IdentityUnavailable("未启用卡片暂存")
    head = db.head(cur, did, lock=lock)
    if head["state"] != "active":
        raise DraftConflict("draft_state", "请先还原草稿")
    return head


def _get(cur, wid, did, bid, lock=False):
    cur.execute("""SELECT * FROM wb_draft_buffers WHERE workspace_id=%s AND draft_id=%s AND buffer_id=%s"""
                + (" FOR UPDATE" if lock else ""), (wid, did, bid))
    return cur.fetchone()


def _summary(row, head):
    summary = {k:row[k] for k in ("draft_id","buffer_id","based_on_seq","buffer_seq","guide",
                                  "step","format_version","status","updated_at")}
    now = time.time()
    summary["expires_at"] = row["updated_at"] + TTL
    if row["status"] != "active":
        reason = row["status"]
    elif row["format_version"] != VERSION:
        reason = "unsupported"
    elif now >= summary["expires_at"]:
        reason = "expired"
    elif row["based_on_seq"] != head["seq"] or head["kind"] != "blank":
        reason = "stale"
    else:
        reason = None
    return dict(summary, reason=reason)


def _verify(row, head, expected):
    if not row:
        raise FileNotFoundError("卡片不存在")
    if row["buffer_seq"] != expected or _summary(row, head)["reason"]:
        raise DraftConflict("stale_buffer", "卡片已过期或内容已变化，请重新核对")


def _validate(drafts, did, card, seq):
    _only(card, {"version","guide","step","fields"})
    if (type(card.get("version")) is not int or card["version"] != VERSION or card.get("guide") != "blank"
            or not isinstance(card.get("step"),str) or not isinstance(card.get("fields"),dict)
            or not 0 < len(card["fields"]) <= 32):
        raise ValueError("不支持的卡片格式")
    _, content = drafts._load(did, seq)
    if "blank" not in content:
        raise ValueError("请选择空白表单")
    storage.run_rules(dict(blank=content["blank"],card=card), "--draft-card")


def read(drafts, did, bid=None):
    db = drafts.db
    with db.session() as (cur, _):
        head = _head(drafts, cur, did)
        if bid is None:
            cur.execute("""SELECT * FROM wb_draft_buffers WHERE workspace_id=%s AND draft_id=%s
                           AND status='active' ORDER BY updated_at DESC,buffer_id""", (db.scope[0],did))
            return dict(items=[_summary(row, head) for row in cur])
        row = _get(cur,db.scope[0],did,bid)
        if not row:
            raise FileNotFoundError("卡片不存在")
        info = _summary(row,head)
    if info["reason"] not in (None,"stale"):
        return info
    card = drafts._read(did,row)
    try:
        _validate(drafts, did, card, row["based_on_seq"])
    except ValueError:
        return dict(info, reason="unsupported")
    return dict(info,card=card)


def _save(drafts, did, bid, body, creating):
    db, wid = drafts.db, drafts.db.scope[0]
    _only(body, {"buffer_id","based_on_seq","expected_buffer_seq","request_id","card","discard"})
    if not creating and "buffer_id" in body:
        raise ValueError("卡片编号由路径确定")
    request = _id(body.get("request_id"))
    base = _number(body.get("based_on_seq"))
    expected = _number(body.get("expected_buffer_seq"),0)
    discard = body.get("discard",False)
    if (type(discard) is not bool or discard == ("card" in body) or creating != (expected == 0)
            or creating and discard):
        raise ValueError("请核对卡片内容及序号")
    if not discard:
        card = body["card"]
        data = _encode(card)
        if len(data)>16384:
            raise TooLarge("卡片内容超出上限")
        with db.session(edit=True) as (cur,_):
            head = _head(drafts,cur,did)
            _check_head(head,base,"edit")
        _validate(drafts,did,card,base)
        obj = drafts._stage(did,data)
    with drafts.reject_overflow(did,None if discard else obj), db.session(edit=True,commit=True) as (cur,user):
        head = _head(drafts,cur,did,True)
        row = _get(cur,wid,did,bid,True)
        if row and row["last_request"] == request:
            if (row["buffer_seq"] == expected+1 and row["based_on_seq"] == base and
                    (row["status"]=="discarded" if discard else
                     row["status"]=="active" and row["sha256"]==obj["sha256"])):
                return _summary(row,head)
            raise DraftConflict("request_reused","卡片请求内容不一致")
        if not creating and not row:
            raise FileNotFoundError("卡片不存在")
        if row and (creating or row["buffer_seq"] != expected or row["based_on_seq"] != base
                    or row["status"] != "active"):
            raise DraftConflict("stale_buffer","暂存卡片已变化，请重新打开核对")
        now = time.time()
        if discard:
            cur.execute("""UPDATE wb_draft_buffers SET status='discarded',buffer_seq=buffer_seq+1,
                           last_request=%s,updated_at=%s WHERE workspace_id=%s AND draft_id=%s AND buffer_id=%s""",
                        (request,now,wid,did,bid))
        else:
            _check_head(head,base,"edit")
            from .draft_history import check_growth
            drafts._read(did,obj)
            check_growth(cur,db.scope,len(data)-(row["byte_count"] if row else 0))
            if creating:
                cur.execute("""SELECT COUNT(*) AS n FROM wb_draft_buffers
                               WHERE workspace_id=%s AND draft_id=%s AND status='active' FOR UPDATE""",(wid,did))
                if cur.fetchone()["n"] >= LIMIT:
                    raise DraftConflict("buffer_limit","请先处理已有卡片")
                cur.execute("""INSERT INTO wb_draft_buffers (workspace_id,draft_id,buffer_id,based_on_seq,buffer_seq,
                            format_version,guide,step,status,object_id,sha256,byte_count,last_request,updated_at)
                            VALUES (%s,%s,%s,%s,1,%s,%s,%s,'active',%s,%s,%s,%s,%s)""",
                            (wid,did,bid,base,VERSION,card["guide"],card["step"],obj["object_id"],obj["sha256"],
                             obj["byte_count"],request,now))
            else:
                _verify(row,head,expected)
                if (row["guide"],row["step"]) != (card["guide"],card["step"]):
                    raise ValueError("不能更换暂存步骤")
                cur.execute("""UPDATE wb_draft_buffers SET buffer_seq=buffer_seq+1,object_id=%s,sha256=%s,
                               byte_count=%s,last_request=%s,updated_at=%s
                               WHERE workspace_id=%s AND draft_id=%s AND buffer_id=%s""",
                            (obj["object_id"],obj["sha256"],obj["byte_count"],request,now,wid,did,bid))
        accounts.audit(cur,user,"draft.buffer.discard" if discard else "draft.buffer.save",bid,project=drafts.pid)
        return _summary(_get(cur,wid,did,bid,True),head)


def check_ref(drafts, did, seq, ref):
    _only(ref, {"buffer_id","buffer_seq","based_on_seq"})
    if type(ref.get("buffer_seq")) is not int or type(ref.get("based_on_seq")) is not int or ref["based_on_seq"] != seq:
        raise ValueError("卡片基准不一致")
    result = read(drafts,did,_id(ref.get("buffer_id")))
    if result["reason"] or result["buffer_seq"] != ref["buffer_seq"]:
        raise DraftConflict("stale_buffer","请重新核对卡片")
    return result["card"]


def consume(drafts,cur,did,seq,ref):
    # Called under the draft head lock and rolled back together with the edited snapshot.
    wid = drafts.db.scope[0]
    row = _get(cur,wid,did,ref["buffer_id"],True)
    _verify(row,dict(seq=seq,kind="blank"),ref["buffer_seq"])
    cur.execute("""UPDATE wb_draft_buffers SET status='applied',buffer_seq=buffer_seq+1,updated_at=%s
                   WHERE workspace_id=%s AND draft_id=%s AND buffer_id=%s""",(time.time(),wid,did,ref["buffer_id"]))


def route(drafts, did, path, method, body):
    did = _id(did)
    if method == "GET" and not body:
        return 200, read(drafts,did,_id(path[0]) if path else None)
    if method == "POST" and not path:
        return 201, _save(drafts,did,_id(body.get("buffer_id")),body,True)
    if method == "PATCH" and path:
        return 200, _save(drafts,did,_id(path[0]),body,False)
    raise KeyError("unknown buffer API")
