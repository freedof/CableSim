"""Host-only F28 maintenance. No scheduler, HTTP endpoint, or permanent draft deletion."""
import json
import re
import time

from . import accounts, draft_history, storage
from .draft_buffers import TTL
from .identity import AccessDenied, IdentityUnavailable


def _files(root):
    """Ignore everything except private, scheme-owned regular files."""
    if root.resolve()!=root:
        raise IdentityUnavailable("草稿路径异常，停止清理")
    if not root.is_dir():
        return
    for folder in root.iterdir():
        if not re.fullmatch("[0-9a-f]{32}",folder.name) or folder.resolve()!=folder or not folder.is_dir():
            continue
        for parent,pattern in ((folder,r"[0-9a-f]{32}\.json"),(folder/"objects","[0-9a-f]{64}")):
            if parent.resolve()!=parent or not parent.is_dir():
                continue
            for path in parent.iterdir():
                if re.fullmatch(pattern,path.name) and path.resolve()==path and path.is_file():
                    stat = path.stat()
                    yield (folder.name,path.relative_to(folder).as_posix()),(stat.st_size,stat.st_mtime_ns)


def _plan(cur,wid,root,now,lock):
    policy = draft_history.policy()

    def rows(table):
        cur.execute("SELECT * FROM wb_"+table+" WHERE workspace_id=%s"+(" FOR UPDATE" if lock else ""),(wid,))
        return list(cur.fetchall())

    heads = {r["draft_id"]:r for r in rows("drafts")}
    key = lambda r:(r["draft_id"],r["seq"])
    history = {key(r):r for r in rows("draft_history")}
    snapshots = {key(r):r for r in rows("draft_snapshots")}
    pins = {key(r) for r in rows("draft_publications")}
    pins.update((r["draft_id"],r["restored_from"]) for r in history.values() if r["restored_from"])
    refs = rows("draft_refs")
    objects = rows("draft_objects")
    files = dict(_files(root))
    indexed = {}
    for r in refs:
        indexed.setdefault(key(r),{})[r["purpose"]] = r["sha256"]
    # If an index has lost a reference, do not mistake its still-needed file for garbage.
    def verified(did,name,row):
        if files.get((did,name),(None,))[0]!=row["byte_count"]:
            raise IdentityUnavailable("草稿文件缺失或大小不符，停止清理")
        raw = (root/did/name).read_bytes()
        if storage.digest(raw)!=row["sha256"]:
            raise IdentityUnavailable("草稿文件摘要不符，停止清理")
        return raw
    for r in objects:
        verified(r["draft_id"],"objects/"+r["sha256"],r)
    for (did,seq),r in snapshots.items():
        content = json.loads(verified(did,r["object_id"]+".json",r))
        links = {k:v["sha256"] for k,v in content.get("resources",{}).items()}
        if links!=indexed.get((did,seq),{}):
            raise IdentityUnavailable("资源索引与历史不一致，停止清理")
        if "forked_from" in content:
            fork = content["forked_from"]
            pins.add((fork["draft_id"],fork["seq"]))
    buffers = rows("draft_buffers")
    expired = []
    for b in buffers:
        verified(b["draft_id"],b["object_id"]+".json",b)
        if b["updated_at"] + TTL <= now:
            expired.append((b["draft_id"],b["buffer_id"],b["buffer_seq"]))
        else:
            pins.add((b["draft_id"],b["based_on_seq"]))
    remove = []
    for (did,seq),row in snapshots.items():
        h = history.get((did,seq))
        d = heads[did]
        # Unknown/pre-upgrade snapshots and all event boundaries are kept indefinitely.
        if not h or h["action"]!="edit" or h["protected"] or h["label"] or (did,seq) in pins or seq>=d["head_seq"]:
            continue
        trash = d["trashed_at"] and d["trashed_at"]+policy["trash_days"]*86400<=now
        old = row["created_at"]+policy["history_days"]*86400<=now and seq<=d["head_seq"]-policy["keep"]
        if trash or old:
            remove.append((did,seq))
    removed = set(remove)
    live = {(r["draft_id"],r["sha256"]) for r in refs if key(r) not in removed}
    drop = [(o["draft_id"],o["sha256"]) for o in objects if (o["draft_id"],o["sha256"]) not in live]
    # A file retired in this transaction cannot be deleted until a later, confirmed sweep.
    known = {(r["draft_id"],r["object_id"]+".json") for r in [*snapshots.values(),*buffers]}
    known.update((r["draft_id"],"objects/"+r["sha256"]) for r in objects)
    marked = {(r["draft_id"],r["filename"]):r["retired_at"] for r in rows("draft_retired")}
    for did,d in heads.items():
        head = snapshots.get((did,d["head_seq"]))
        if not head or head["sha256"]!=d["head_digest"]:
            raise IdentityUnavailable("草稿头与快照不一致，停止清理")
    if known-files.keys():
        raise IdentityUnavailable("存在缺失的草稿文件，停止清理")
    orphan = files.keys()-known
    retired = {(did,snapshots[did,seq]["object_id"]+".json") for did,seq in remove}
    retired.update((did,"objects/"+sha) for did,sha in drop)
    retired.update((r["draft_id"],r["object_id"]+".json") for r in buffers if r["updated_at"]+TTL<=now)
    grace = policy["grace_hours"]*3600
    sweep = {k for k in orphan & marked.keys() if max(marked[k],files[k][1]/1e9)+grace<=now}
    mark = retired | (orphan-marked.keys())
    forget = marked.keys()-orphan-retired
    plan = dict(workspace_id=wid,policy=policy,snapshots=sorted(remove),buffers=sorted(expired),
                objects=sorted(drop),mark=sorted(mark),forget=sorted(forget),sweep=sorted(sweep),
                pending_bytes=sum(files[k][0] for k in mark),reclaim_bytes=sum(files[k][0] for k in sweep))
    signature = [plan, sorted((k,files[k]) for k in mark|sweep),
                 sorted((did,d["head_seq"],d["head_digest"]) for did,d in heads.items())]
    plan["sha256"] = storage.digest(json.dumps(signature,sort_keys=True).encode())
    return plan,files


def maintain(identity,workspace,confirm=None):
    wid = identity.workspace_id
    root = workspace/".workbench"/"drafts"/wid
    apply = confirm is not None
    with identity.session(write=apply) as (cur,user):
        if not user["is_manager"] or not accounts.enabled(workspace):
            raise AccessDenied("仅限工作区管理员离线维护")
        draft_history.require(cur,wid)
        if apply:
            cur.execute("SELECT workspace_id FROM wb_draft_schema WHERE workspace_id=%s FOR UPDATE",(wid,))
            cur.fetchone()
        now = time.time()
        plan,files = _plan(cur,wid,root,now,apply)
        if not apply:
            return dict(plan,dry_run=True)
        if confirm!=plan["sha256"]:
            raise ValueError("清理清单已变化或确认摘要无效，请重新预演")
        for did,bid,version in plan["buffers"]:
            cur.execute("""DELETE FROM wb_draft_buffers WHERE workspace_id=%s AND draft_id=%s
                           AND buffer_id=%s AND buffer_seq=%s""",(wid,did,bid,version))
        for did,seq in plan["snapshots"]:
            for table in ("wb_draft_refs","wb_draft_snapshots"):
                cur.execute(f"DELETE FROM {table} WHERE workspace_id=%s AND draft_id=%s AND seq=%s",(wid,did,seq))
        for did,sha in plan["objects"]:
            cur.execute("DELETE FROM wb_draft_objects WHERE workspace_id=%s AND draft_id=%s AND sha256=%s",
                        (wid,did,sha))
        for did,name in plan["mark"]:
            cur.execute("""INSERT INTO wb_draft_retired VALUES (%s,%s,%s,%s)
                           ON DUPLICATE KEY UPDATE retired_at=%s""",(wid,did,name,now,now))
        for did,name in plan["sweep"]:
            path = root/did/name
            stat = path.stat()
            if path.resolve()!=path or files[did,name]!=(stat.st_size,stat.st_mtime_ns):
                raise ValueError("清理目标已变化，请重新预演")
            path.unlink()
        for did,name in plan["forget"]+plan["sweep"]:
            cur.execute("DELETE FROM wb_draft_retired WHERE workspace_id=%s AND draft_id=%s AND filename=%s",
                        (wid,did,name))
        accounts.audit(cur,user,"draft.cleanup",wid,reason=confirm)
        return dict(plan,dry_run=False)
