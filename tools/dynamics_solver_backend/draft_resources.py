"""Private draft objects and immutable project bindings. No case/library writes here."""
import base64
import copy
import os
import re
import tempfile
import time

from . import storage
from .geometry_library import ATTACHMENTS, AttachmentLibrary, MAX_GEOMETRY, REF_FIELDS, _check
from .identity import IdentityUnavailable
from .mysql_drafts import TABLES, available


def check_request(body):
    """Only documented binary/text slots are exempt from the short scalar checks."""
    from .personal_drafts import _check_values
    snapshot = body.get("snapshot")
    if not isinstance(snapshot,dict):
        return _check_values(body)
    view = snapshot.copy()
    if "files" in view:
        if not isinstance(view["files"],dict) or len(view["files"])>2:
            raise ValueError("附件清单无效")
        view["files"] = dict.fromkeys(view["files"])
    if isinstance(view.get("centerline"),dict) and "data" in view["centerline"]:
        view["centerline"] = dict(view["centerline"],data=None)
    if isinstance(view.get("editor"),dict) and isinstance(view["editor"].get("material"),dict):
        material = view["editor"]["material"].copy()
        for path in (("csv",),("source","definition","csv")):
            parent = material
            for key in path[:-1]:
                if not isinstance(parent.get(key),dict):
                    break
                parent[key] = parent[key].copy()
                parent = parent[key]
            else:
                if isinstance(parent.get("csv"),dict) and "text" in parent["csv"]:
                    parent["csv"] = dict(parent["csv"],text=None)
        view["editor"] = dict(view["editor"],material=material)
    _check_values(dict(body,snapshot=view))


def _decode(value, limit):
    if not isinstance(value,str) or not 0 < len(value) <= 4*((limit+2)//3):
        raise ValueError("草稿资源文件为空或超过大小限制")
    raw = base64.b64decode(value,validate=True)
    if not 0 < len(raw) <= limit:
        raise ValueError("草稿资源文件为空或超过大小限制")
    return raw


def centerline_text(raw):
    return _decode(raw.get("data"),MAX_GEOMETRY).decode("utf-8-sig")


def attachments(content):
    files = content.get("files",{})
    paths = list(storage.resource_paths(content.get("config",{})))
    if len({path.casefold() for _,path in paths}) != len(paths) or set(files) != {path for _,path in paths}:
        raise ValueError("附件与海床或运动轨迹路径不一致，请补齐并核对文件")
    for purpose,path in paths:
        raw = _decode(files[path],storage.MAX_BYTES)
        storage.check_asset(purpose,raw)
        yield purpose,path,raw


def _binding(drafts, ref):
    if not isinstance(ref,dict) or set(ref) != {*REF_FIELDS,"transform"} or ref["project_id"]!=drafts.pid:
        raise ValueError("几何引用不完整或不属于当前工程")
    row = drafts.service.geometries(drafts.pid).get(storage.checked_id(ref["version_id"]))
    if any(row[k]!=ref[k] for k in REF_FIELDS):
        raise ValueError("工程几何原件或版本不一致")
    return row


def verify(drafts, content):
    editor = content.get("editor",{})
    if not isinstance(editor,dict) or editor.keys()-{"plan","centerline","material","remesh"}:
        raise ValueError("不支持的草稿编辑信息")
    local = content.get("centerline")
    refs = content.get("attachment_refs",{})
    if refs.keys()-content.get("files",{}).keys():
        raise ValueError("工程附件引用缺少文件")
    if not (editor or local or content.get("files") or content.get("blank",{}).get("geometry.initial.kind")=="xyz"):
        return
    with drafts.db.session() as (cur,_):
        if not available(cur,drafts.db.scope[0],TABLES):
            raise IdentityUnavailable("请先升级个人草稿的资源存储")
    cfg = content.get("config")
    blank = content.get("blank")
    if refs:
        kinds = {name:kind for kind,field in ATTACHMENTS.items()
                 for key,name in storage.resource_paths(cfg or {}) if key==field}
        for name,ref in refs.items():
            if (name not in kinds or not isinstance(ref,dict) or set(ref)!=set(REF_FIELDS)
                    or ref["project_id"]!=drafts.pid):
                raise ValueError("附件版本不属于当前工程或用途不符")
            row = AttachmentLibrary(drafts.service,drafts.pid,kinds[name]).get(storage.checked_id(ref["version_id"]))
            if row["data"]!=content["files"][name] or any(row[k]!=ref[k] for k in REF_FIELDS):
                raise ValueError("附件与指定的工程版本不一致")
    if local is not None:
        if (not isinstance(local,dict) or not isinstance(local.get("name"),str) or len(local["name"])>200
                or not re.fullmatch(r'[^<>:"/\\|?*\x00-\x1f]+\.(txt|csv)',local["name"],re.I)
                or "centerline" in editor):
            raise ValueError("请核对原始中心线文件名及绑定")
        raw = _decode(local.get("data"),MAX_GEOMETRY)
        if blank is not None:
            if local.keys()-{"name","data","resource"} or blank.get("geometry.initial.kind")!="xyz":
                raise ValueError("原件需要外部中心线模式")
            if "resource" in local:
                row = _binding(drafts,local["resource"])
                if row["data"]!=local["data"] or row["name"]!=local["name"]:
                    raise ValueError("草稿与工程几何原件不一致")
        else:
            if local.keys()-{"data","name","transform","base"}:
                raise ValueError("原始几何参数无效")
            if "base" in local:
                _binding(drafts,local["base"])
            _check(raw,local.get("transform"),cfg)
    if blank is not None:
        if editor.keys()-{"material"} or content.get("files"):
            raise ValueError("空白表单不能绑定模型附件")
        cfg = dict(line={},geometry=dict(line_length=blank.get("geometry.line_length")),
                   model=dict(element=blank.get("model.element","der-axial"),integrator="imex-axial"),
                   environment=dict(water=dict(rho=blank.get("environment.water.rho"))))
        cfg["line"].update({k[5:]:v for k,v in blank.items() if k.startswith("line.")})
        if isinstance(cfg["line"].get("EA"),dict):
            cfg["model"]["imex_axial_nonlinear_enabled"] = True
    if "material" in editor:
        drafts.service.materials(drafts.pid).verify_binding(editor["material"],cfg)
    if "centerline" in editor:
        drafts.service.geometries(drafts.pid).verify_binding(editor["centerline"],cfg)
    if "remesh" in editor:
        storage.run_rules(dict(config=cfg,remesh=editor["remesh"]),"--mesh-info")
    plan = editor.get("plan")
    if plan is not None:
        keys = {"wait","out","v1","a1","b1","hold","back","v2","a2","b2","rest"}
        if (not isinstance(plan,dict) or plan.keys() - keys - {"curve"} or
                plan.get("curve","linear") not in ("linear","smooth") or
                any(type(plan[k]) not in (int,float) or plan[k]<0 for k in plan.keys() & keys)):
            raise ValueError("收放时序应使用工作台的速度曲线及非负参数")


def _curves(material):
    if "csv" in material:
        yield "curve",material["csv"]
    definition = material.get("source",{}).get("definition",{})
    if "csv" in definition:
        yield "library_curve",definition["csv"]


def pack(content):
    stored = content.copy()
    blobs, refs = {}, {}
    def add(purpose,name,raw):
        sha = storage.digest(raw)
        refs[purpose] = dict(name=name,sha256=sha,byte_count=len(raw))
        blobs[sha] = raw
    for purpose,path,raw in attachments(content):
        add(purpose,path,raw)
    stored.pop("files",None)
    if "centerline" in content:
        line = stored["centerline"] = content["centerline"].copy()
        add("centerline",line["name"],_decode(line.pop("data"),MAX_GEOMETRY))
    if content.get("editor",{}).get("material"):
        stored["editor"] = content["editor"].copy()
        material = stored["editor"]["material"] = copy.deepcopy(content["editor"]["material"])
        for purpose,csv in _curves(material):
            raw = csv.pop("text").encode("utf-8")
            if len(raw)>65536 or storage.digest(raw)!=csv["sha256"]:
                raise ValueError("拉力曲线原件与摘要不一致")
            add(purpose,csv["name"],raw)
    if refs:
        stored["resources"] = refs
    return stored,blobs


def _file(drafts,did,key):
    if not re.fullmatch("[a-f0-9]{64}",key):
        raise ValueError("无效草稿附件编号")
    path = drafts._path(did,key[:32]).parent / "objects" / key
    if path.resolve()!=path:
        raise IdentityUnavailable("草稿资源路径异常")
    return path


def _read(path,key,size):
    try:
        with path.open("rb") as stream:
            data = stream.read(storage.MAX_BYTES+1)
        if len(data)==size and storage.digest(data)==key:
            return data
    except OSError:
        pass
    raise IdentityUnavailable("草稿原件丢失或摘要不一致，未替换为其他文件")


def restore(drafts,did,seq,content):
    refs = content.pop("resources",{})
    if refs:
        with drafts.db.session() as (cur,_):
            cur.execute("""SELECT r.purpose,r.sha256,o.byte_count FROM wb_draft_refs r
                JOIN wb_draft_objects o USING(workspace_id,draft_id,sha256)
                WHERE r.workspace_id=%s AND r.draft_id=%s AND r.seq=%s""",(drafts.db.scope[0],did,seq))
            actual = {r["purpose"]:(r["sha256"],r["byte_count"]) for r in cur.fetchall()}
        if actual!={k:(v["sha256"],v["byte_count"]) for k,v in refs.items()}:
            raise IdentityUnavailable("草稿原件索引与快照不一致")
        curves = dict(_curves(content.get("editor",{}).get("material",{})))
        for purpose,(key,size) in actual.items():
            raw = _read(_file(drafts,did,key),key,size)
            if purpose in curves:
                curves[purpose]["text"] = raw.decode("utf-8")
                continue
            value = base64.b64encode(raw).decode("ascii")
            if purpose=="centerline":
                content["centerline"]["data"] = value
            else:
                content.setdefault("files",{})[refs[purpose]["name"]] = value
    return content


def register(drafts,cur,did,seq,stored,blobs):
    if not blobs:
        return
    from .personal_drafts import TooLarge
    wid,uid,pid = drafts.db.scope
    # Serialize checks across drafts of the same account/project before registering new bytes.
    cur.execute("SELECT workspace_id FROM wb_draft_schema WHERE workspace_id=%s FOR UPDATE",(wid,))
    cur.fetchone()
    cur.execute("SELECT sha256 FROM wb_draft_objects WHERE workspace_id=%s AND draft_id=%s FOR UPDATE",(wid,did))
    existing = {r["sha256"] for r in cur.fetchall()}
    extra = sum(len(raw) for key,raw in blobs.items() if key not in existing)
    from .draft_history import check_growth
    if extra and not check_growth(cur,drafts.db.scope,extra):
        # Older resource-only workspaces have no total quota.
        for col,value,limit in (("user_id",uid,256),("project_id",pid,1024)):
            cur.execute(f"""SELECT COALESCE(SUM(o.byte_count),0) AS used_bytes FROM wb_draft_objects o
                      JOIN wb_drafts d USING(workspace_id,draft_id) WHERE o.workspace_id=%s AND d.{col}=%s
                      FOR UPDATE OF o""",
                        (wid,value))
            capacity = int(os.environ.get("WORKBENCH_DRAFT_"+col.split("_")[0].upper()+"_MIB",limit))
            if int(cur.fetchone()["used_bytes"])+extra > capacity*1024*1024:
                raise TooLarge("超出用户或工程的草稿资源配额，原快照未改变")
    for key,raw in blobs.items():
        path = _file(drafts,did,key)
        if key in existing or path.exists():
            _read(path,key,len(raw))
        else:
            path.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
            f = tempfile.NamedTemporaryFile(dir=path.parent,delete=False)
            try:
                with f:
                    f.write(raw)
                    f.flush()
                    os.fsync(f.fileno())
                os.replace(f.name,path)
            finally:
                if os.path.exists(f.name):
                    os.unlink(f.name)
        if key not in existing:
            cur.execute("INSERT INTO wb_draft_objects VALUES (%s,%s,%s,%s,%s)",(wid,did,key,len(raw),time.time()))
    for purpose,ref in stored["resources"].items():
        cur.execute("INSERT INTO wb_draft_refs VALUES (%s,%s,%s,%s,%s)",(wid,did,seq,purpose,ref["sha256"]))
