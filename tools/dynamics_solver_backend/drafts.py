"""Compose a draft without saving a case, publishing a resource, or running the solver."""
import json

from . import inputs, storage
from .geometry_library import ATTACHMENTS, REF_FIELDS, AttachmentLibrary


def preview(service, project_id, body):
    service._project(project_id)
    service.identity.require(project_id, "read")
    sources = {"config", "blank", "template"}
    if len(sources.intersection(body)) != 1 or body.keys() - sources - {
            "editor", "geometry_version", "material_version", "solid", "files", "changes","attachment_versions"}:
        raise ValueError("请选择唯一草稿来源：config、blank 或 template，并核对其余参数")
    if "config" in body:
        storage.safe_config(body["config"])
    elif "editor" in body:
        raise ValueError("仅已有草稿可以携带编辑信息")
    if "blank" in body and ("changes" in body or not isinstance(body["blank"], dict)):
        raise ValueError("空白表单请直接填写字段值")
    editor = body.get("editor", {})
    if not isinstance(editor, dict) or not isinstance(body.get("files", {}), dict):
        raise ValueError("编辑信息或附件格式错误")
    data = {k:v for k,v in body.items() if k not in ("geometry_version","material_version","solid","attachment_versions")}
    versions=body.get("attachment_versions",{})
    if not isinstance(versions,dict) or versions.keys()-ATTACHMENTS.keys():
        raise ValueError("仅支持海床地形和拖点轨迹附件")
    if versions:
        data["attachments"]={kind:AttachmentLibrary(service,project_id,kind).get(storage.checked_id(version))
                             for kind,version in versions.items()}
    if "solid" in body:
        solid = body["solid"]
        if ("material_version" in body or not isinstance(solid, dict)
                or solid.keys() != {"rho","diameter_mm","modulus_gpa"}):
            raise ValueError("请指定材料版本或实心圆的体密度、直径和模量，不能混用")
        data["definition"] = dict(solid, mode="solid")
    if "material_version" in body:
        version = storage.checked_id(body["material_version"])
        row = next((r for r in service.materials(project_id).list()
                    if r["version_id"] == version and not r["archived"]), None)
        if row is None:
            raise ValueError("本工程没有该可用材料版本")
        row.pop("archived")
        data.update(definition=row["definition"], material=row)
    if "geometry_version" in body:
        library = service.geometries(project_id)
        row = library._find(storage.checked_id(body["geometry_version"]))
        data["geometry"] = {key:row[key] for key in (*REF_FIELDS,"transform")}
        data["text"] = library._source(row).decode("utf-8-sig")
    result = storage.run_rules(data, "--draft")
    if result["valid"]:
        config, metadata = result["config"], result["editor"]
        files=dict(data.get("files", {}))
        for kind,item in data.get("attachments",{}).items():
            name=dict(storage.resource_paths(config))[ATTACHMENTS[kind]]
            files[name]=item["data"]
            result.setdefault("files",{})[name]=item["data"]
            result.setdefault("attachment_refs",{})[name]={k:item[k] for k in REF_FIELDS}
        checked = inputs.preview(dict(kind="input", config=config, files=files),
                                 [], service.get_revision)
        if not checked["valid"] or checked["config"] != config:
            raise ValueError("草稿与输入校验结果不一致")
        result["assets"] = checked["assets"]
        if "centerline" in metadata:
            service.geometries(project_id).verify_binding(metadata["centerline"], config)
        if metadata.get("material") is not None:
            service.materials(project_id).verify_binding(metadata["material"], config)
        result["candidate_digest"] = storage.digest(json.dumps(
            [config, checked["assets"], metadata], sort_keys=True, allow_nan=False).encode())
    return result
