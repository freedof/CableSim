"""Project-scoped file versions, outside solver input. No client-supplied server paths."""
import base64
import re
import time

from . import storage
from .storage import Conflict, digest, local, read, uid, write


MAX_GEOMETRY = 4 * 1024 * 1024
REF_FIELDS = ("project_id", "resource_id", "version_id", "version", "name", "sha256")


def _check(raw, transform, config=None):
    if not isinstance(transform, dict) or set(transform) - {
            "method", "unit", "head", "frame", "tow", "ds", "rest_mode", "rest_length", "mesh"}:
        raise ValueError("无效的几何转换参数")
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValueError("几何文件须为 UTF-8 文本") from exc
    return storage.run_rules(dict(text=text, transform=transform, config=config), "--centerline")


class _ProjectFiles:
    def __init__(self, service, project_id):
        self.service = service
        self.project_id = project_id
        self.root = local(service.workspace, ".project-resources", storage.checked_id(project_id), self.folder)
        self.catalog = self.root / "catalog.json"

    def _versions(self, action="read"):
        self.service._project(self.project_id)
        self.service.identity.require(self.project_id, action)
        rows = read(self.catalog, [])
        if any(row["project_id"] != self.project_id for row in rows):
            raise ValueError("资源目录与工程不匹配")
        return rows

    def list(self):
        return self._versions()[::-1]

    def _source(self, row):
        key = row["sha256"]
        if not re.fullmatch("[a-f0-9]{64}", key):
            raise ValueError("文件摘要无效")
        raw = local(self.root, "blobs", key).read_bytes()
        if digest(raw) != key:
            raise ValueError("工程资源原文件校验失败")
        return raw

    def _find(self, version_id):
        for row in self._versions():
            if row["version_id"] == version_id:
                return row
        raise FileNotFoundError("本工程没有此资源版本")

    def get(self, version_id):
        row = self._find(version_id)
        return dict(row, data=base64.b64encode(self._source(row)).decode("ascii"))

    def publish(self, body):
        self.service._project(self.project_id)
        self.service.identity.require(self.project_id, "write")
        fields = self.fields
        if set(body) not in (fields, fields | {"resource_id", "base_version"}):
            raise ValueError("请提供文件、资源参数及完整的更新基版")
        name, data, transform = (body.get(k) for k in ("name", "data", "transform"))
        if (not isinstance(name, str) or len(name) > 200 or not name.lower().endswith(self.suffixes)
                or re.search(r'[<>:"/\\|?*\x00-\x1f]', name)):
            raise ValueError("请核对文件名及类型："+" / ".join(self.suffixes))
        if not isinstance(data, str) or not data or len(data) > 4*((self.limit+2)//3):
            raise ValueError(f"文件为空或超过 {self.limit//1048576} MiB")
        raw = base64.b64decode(data, validate=True)
        if not 0 < len(raw) <= self.limit:
            raise ValueError(f"文件为空或超过 {self.limit//1048576} MiB")
        counts = self.inspect(raw, transform)
        key = digest(raw)
        resource, base = body.get("resource_id"), body.get("base_version")
        with storage.writer(self.service.workspace):
            rows = self._versions("write")
            if resource is None and base is None:
                for row in reversed(rows):
                    if row["sha256"] == key and row["name"] == name and row.get("transform") == transform:
                        self._source(row)
                        return row
                    if self.unique_names and row["name"].casefold()==name.casefold():
                        raise Conflict("已有同名文件，请指定基版发布新版")
                resource, version = uid(), 1
            else:
                versions = [r for r in rows if r["resource_id"] == resource]
                if not versions:
                    raise FileNotFoundError("本工程没有此文件资源")
                head = versions[-1]
                if self.unique_names and name!=head["name"]:
                    raise ValueError("更新时请保留资源名称")
                if head["sha256"] == key and head["name"] == name and head.get("transform") == transform:
                    self._source(head)
                    return head
                if head["version_id"] != base:
                    raise Conflict("资源版本已更新，请重新选择最新版本后再发布")
                version = head["version"] + 1
            item = dict(project_id=self.project_id, resource_id=resource, version_id=uid(), version=version,
                        created=time.time(), name=name, sha256=key, size=len(raw), **counts)
            path = local(self.root, "blobs", key)
            if path.exists():
                self._source(item)
            else:
                path.parent.mkdir(parents=True, exist_ok=True)
                temp = path.with_name(uid() + ".tmp")
                try:
                    temp.write_bytes(raw)
                    temp.replace(path)
                finally:
                    temp.unlink(missing_ok=True)
            # Readers see the new version only after its bytes are complete.
            write(self.catalog, [*rows, item])
            return item


ATTACHMENTS = {"seabed": "environment.seabed.grid_path", "trajectory": "boundary.tow_point.motion.csv"}


class AttachmentLibrary(_ProjectFiles):
    fields = {"name","data"}
    limit = storage.MAX_BYTES
    unique_names = True

    def __init__(self,service,project_id,kind):
        self.field = ATTACHMENTS[kind]
        self.folder = kind
        self.suffixes = (".csv",) if kind=="trajectory" else (".txt",".csv")
        super().__init__(service,project_id)

    def inspect(self,raw,transform):
        storage.check_asset(self.field,raw)
        return {"field":self.field}


class GeometryLibrary(_ProjectFiles):
    folder = "centerlines"
    fields = {"name","data","transform"}
    limit = MAX_GEOMETRY
    suffixes = (".csv",".txt")
    unique_names = False

    def inspect(self,raw,transform):
        return dict(transform=transform,**_check(raw,transform))

    def verify_binding(self, ref, config):
        if not isinstance(ref, dict) or set(ref) != {*REF_FIELDS, "transform"}:
            raise ValueError("工况需要完整的几何版本引用")
        row = self._find(ref["version_id"])
        if any(ref[k] != row[k] for k in REF_FIELDS):
            raise ValueError("工况与工程几何版本不匹配")
        _check(self._source(row), ref["transform"], config)
