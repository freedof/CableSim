"""Immutable project material definitions. An archive flag never invalidates a saved case."""
import base64
import json
import time

from . import storage
from .storage import Conflict, checked_id, local, read, uid, write


def _digest(row):
    return storage.digest(json.dumps(row, sort_keys=True, allow_nan=False).encode())


def _check_csv(data):
    # Store the original UTF-8 bytes (including BOM and CRLF) with the immutable
    # project version, never under a client-supplied file path.
    if "csv" not in data:
        return
    csv = data["csv"]
    if not isinstance(csv, dict) or not isinstance(csv.get("text"), str):
        raise ValueError("缺少材料 CSV 原件")
    raw = csv["text"].encode("utf-8")
    if len(raw) > 65536 or storage.digest(raw) != csv.get("sha256"):
        raise ValueError("材料 CSV 超过 64 KiB 或原件摘要不一致")


def curve_preview(body):
    """Parse an explicitly supplied file; a filename is never a server path."""
    if (set(body) != {"name","data"} or not isinstance(body["data"], str) or
            not 0 < len(body["data"]) <= 4*((65536+2)//3)):
        raise ValueError("请提供不超过 64 KiB 的拉力曲线 CSV")
    raw = base64.b64decode(body["data"], validate=True)
    if len(raw) > 65536:
        raise ValueError("曲线 CSV 最大 64 KiB")
    source = dict(name=body["name"], text=raw.decode("utf-8"), sha256=storage.digest(raw))
    return dict(EA=storage.run_rules(source, "--material-curve"), csv=source)


class MaterialLibrary:
    def __init__(self, service, project_id):
        self.service = service
        self.project_id = checked_id(project_id)
        self.catalog = local(service.workspace, ".project-resources", project_id, "materials", "catalog.json")

    def _access(self, action):
        self.service._project(self.project_id)
        self.service.identity.require(self.project_id, action)

    def _load(self, action="read"):
        self._access(action)
        data = read(self.catalog, {"versions": [], "archived": []})
        for row in data["versions"]:
            if row["project_id"] != self.project_id or row["sha256"] != _digest(
                    {k: v for k, v in row.items() if k != "sha256"}):
                raise ValueError("工程材料目录校验失败")
        return data

    def list(self):
        data = self._load()
        archived = set(data["archived"])
        return [dict(row, archived=row["resource_id"] in archived) for row in reversed(data["versions"])]

    def get(self, version_id):
        key = checked_id(version_id)
        for row in self._load()["versions"]:
            if row["version_id"] == key:
                return row
        raise FileNotFoundError("本工程没有此材料版本")

    @staticmethod
    def _head(rows, resource):
        for row in reversed(rows):
            if row["resource_id"] == resource:
                return row
        raise FileNotFoundError("本工程没有此材料")

    def publish(self, body):
        self._access("write")
        if set(body) not in ({"name","definition"}, {"name","definition","resource_id","base_version"}):
            raise ValueError("请提供材料名称、定义和完整的更新基版")
        name, definition = body["name"], body["definition"]
        if (not isinstance(name,str) or not 1 <= len(name.strip()) <= 80 or
                not name.isprintable()):
            raise ValueError("材料名称应为 1 至 80 个可见字符")
        name = name.strip()
        if not isinstance(definition,dict) or len(json.dumps(definition)) > 160 * 1024:
            raise ValueError("材料定义无效")
        _check_csv(definition)
        storage.run_rules(definition, "--material-definition")
        with storage.writer(self.service.workspace):
            data = self._load("write")
            rows = data["versions"]
            heads = {r["resource_id"]: r for r in rows}
            if "resource_id" in body:
                resource = checked_id(body["resource_id"])
                head = self._head(rows, resource)
                if resource in data["archived"]:
                    raise Conflict("请先恢复已归档材料")
                if head["name"] == name and head["definition"] == definition:
                    return head
                if checked_id(body["base_version"]) != head["version_id"]:
                    raise Conflict("材料已更新，请刷新后核对最新版本")
                version = head["version"] + 1
            else:
                resource, version = uid(), 1
            for key, row in heads.items():
                if key != resource and row["name"].casefold() == name.casefold():
                    if ("resource_id" not in body and key not in data["archived"] and
                            row["name"] == name and row["definition"] == definition):
                        return row
                    raise Conflict("已有同名材料，请选择已有材料发布新版或使用其他名称")
            row = dict(project_id=self.project_id, resource_id=resource, name=name, definition=definition,
                       version=version, version_id=uid(), created=time.time())
            row["sha256"] = _digest(row)
            rows.append(row)
            write(self.catalog, data)
            return row

    def archive(self, resource, body):
        if set(body) != {"base_version","archived"} or type(body["archived"]) is not bool:
            raise ValueError("请指定当前材料版本和归档状态")
        with storage.writer(self.service.workspace):
            data = self._load("write")
            head = self._head(data["versions"], checked_id(resource))
            if head["version_id"] != checked_id(body["base_version"]):
                raise Conflict("材料已更新，请刷新后核对最新版本")
            archived = set(data["archived"])
            (archived.add if body["archived"] else archived.discard)(resource)
            data["archived"] = sorted(archived)
            write(self.catalog, data)
            return dict(head, archived=body["archived"])

    def verify_binding(self, material, config):
        if (not isinstance(material,dict) or not material or set(material) - {"recipe","source","csv"} or
                any(not isinstance(v,dict) or not v for v in material.values())):
            raise ValueError("材料快照缺少有效定义")
        _check_csv(material)
        if "source" in material:
            source = material["source"]
            row = self.get(source.get("version_id"))
            if source != row:
                raise ValueError("材料版本与工程材料库不一致")
        storage.run_rules(dict(config=config,material=material), "--material-snapshot")
