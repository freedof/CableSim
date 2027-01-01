"""Recoverable resource steps of an explicitly authorized personal draft publication."""
import json

from . import draft_resources, storage
from .geometry_library import REF_FIELDS
from .mysql_drafts import DraftConflict


class GeometryRejected(storage.Conflict):
    """The library has refused an update before creating any case or version."""


def steps(cur, scope, rid):
    cur.execute("""SELECT step_key,result_json FROM wb_draft_publish_steps
                   WHERE workspace_id=%s AND user_id=%s AND request_id=%s""", (*scope[:2],rid))
    return {r["step_key"]:json.loads(r["result_json"]) for r in cur.fetchall()}


def _record(drafts, row, step, result):
    db = drafts.db
    rid = row["request_id"]
    with db.session(edit=True,commit=True) as (cur,_):
        cur.execute("""SELECT status FROM wb_draft_publications WHERE workspace_id=%s AND user_id=%s
                       AND request_id=%s AND draft_id=%s FOR UPDATE""",(*db.scope[:2],rid,row["draft_id"]))
        state = cur.fetchone()
        if not state or state["status"]!="pending":
            raise DraftConflict("publish_pending","发布状态已变化，请核对原回执")
        prior = steps(cur,db.scope,rid)
        if step in prior:
            if prior[step]!=result:
                raise DraftConflict("step_conflict","发布记录与原件不一致")
            return
        cur.execute("INSERT INTO wb_draft_publish_steps VALUES (%s,%s,%s,%s,%s)",
                    (*db.scope[:2],rid,step,json.dumps(result)))
        if step=="case":
            cur.execute("""UPDATE wb_draft_publications SET case_id=%s
                           WHERE workspace_id=%s AND user_id=%s AND request_id=%s""",
                        (result,*db.scope[:2],rid))


def _geometry(drafts, row, line, done):
    library = drafts.service.geometries(drafts.pid)
    if "geometry" in done:
        version = library.get(done["geometry"])
    else:
        body = {k:line[k] for k in ("name","transform","data")}
        if "base" in line:
            body.update(resource_id=line["base"]["resource_id"],base_version=line["base"]["version_id"])
        try:
            item = library.publish(body)
        except storage.Conflict as exc:
            raise GeometryRejected(str(exc)) from exc
        version = library.get(item["version_id"])
    if any(version[k]!=line[k] for k in ("name","data","transform")):
        raise storage.Conflict("几何库回执与原始几何不符")
    if "geometry" not in done:
        _record(drafts,row,"geometry",version["version_id"])
    return {k:version[k] for k in (*REF_FIELDS,"transform")}


def publish(drafts, row, content, name, source):
    service, db = drafts.service, drafts.db
    with db.session(edit=True) as (cur,_):
        done = steps(cur,db.scope,row["request_id"])
    editor = dict(content.get("editor",{}))
    if "centerline" in content:
        editor["centerline"] = _geometry(drafts,row,content["centerline"],done)
    cid = row["case_id"]
    if not cid:
        created = _completed(service,row["create_key"],"create_case",dict(project_id=drafts.pid))
        cid = (created or service.create_case(drafts.pid,name,request_id=row["create_key"]))["case_id"]
    if service.get_case(cid)["project_id"]!=drafts.pid or done.get("case",cid)!=cid:
        raise storage.Conflict("目标工况与发布记录不符")
    if "case" not in done:
        _record(drafts,row,"case",cid)
    completed = _completed(service,row["save_key"],"save_revision",dict(case_id=cid))
    assets = {}
    for purpose,path,raw in draft_resources.attachments(content):
        key = storage.digest(raw)
        if purpose in done and done[purpose]!=key:
            raise storage.Conflict("已传附件与草稿原件不符")
        if not completed:
            blob = storage.local(service._case(cid,action="write"),"assets",key)
            if not blob.exists() and service.put_asset(cid,raw)!=key:
                raise storage.Conflict("附件上传回执不匹配")
            if storage.digest(blob.read_bytes())!=key:
                raise storage.Conflict("目标工况附件与草稿摘要不匹配")
        if purpose not in done:
            _record(drafts,row,purpose,key)
        assets[path] = key
    metadata = editor.copy()
    if "material" not in metadata and (source and source.get("revision_id") or row["base_revision"]):
        metadata["material"] = None
    rev = completed or service.save_revision(cid,content["config"],assets=assets,editor=metadata,
                                base_revision=row["base_revision"],draft_source=source,request_id=row["save_key"])
    saved = service.get_revision(cid,rev["revision_id"])
    if (saved["case_id"]!=cid or saved["assets"]!=assets or saved["config"]!=content["config"] or
            saved["editor"]!=editor or saved["files"]!=content.get("files",{})):
        raise storage.Conflict("正式版本与冻结的草稿资源不一致，未确认保存")
    if "version" not in done:
        _record(drafts,row,"version",saved["revision_id"])
    elif done["version"]!=saved["revision_id"]:
        raise storage.Conflict("版本回执不匹配")
    content.pop("centerline",None)
    if editor:
        content["editor"] = editor
    return saved


def _completed(service,key,action,target):
    try:
        receipt = service.get_operation(key)
    except FileNotFoundError:
        return None
    if (receipt["status"]!="completed" or receipt["action"]!=action or receipt["request_id"]!=key
            or any(receipt["target"].get(k)!=v for k,v in target.items())
            or receipt["target"]["case_id"]!=receipt["result"]["case_id"]):
        raise storage.Conflict("正式操作回执尚未确认或目标不一致，请先核对")
    return receipt["result"]
