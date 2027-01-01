"""Read-only configuration previews. No implicit current case, save or solver invocation."""
import base64
import json

from . import storage


def templates():
    return storage.run_rules({}, "--templates")


def _keys(obj, allowed, required):
    if not isinstance(obj, dict) or set(obj) - allowed or required - set(obj):
        raise ValueError("请指定完整的模板、输入或已保存版本，不可混用来源")


def _snapshot(source, get_revision):
    kind = source.get("kind") if isinstance(source, dict) else None
    if kind == "template":
        _keys(source, {"kind", "template"}, {"template"})
        if not isinstance(source["template"], str):
            raise ValueError("请指定模板名称")
        return {"template": source["template"]}, {}
    if kind == "revision":
        _keys(source, {"kind", "case_id", "revision_id"}, {"case_id", "revision_id"})
        rev = get_revision(source["case_id"], source["revision_id"])
        return {"config": rev["config"], "files": rev["files"]}, rev["assets"]
    if kind != "input":
        raise ValueError("source.kind 应为 template、input 或 revision")
    _keys(source, {"kind", "config", "files", "assets"}, {"config"})
    cfg = source["config"]
    storage.safe_config(cfg)
    files = source.get("files", {})
    if not isinstance(files, dict):
        raise ValueError("files 应为相对文件名到 Base64 内容的映射")
    refs = dict(storage.resource_paths(cfg))
    if set(files) - set(refs.values()):
        raise ValueError("存在未被输入引用的附件")
    hashes = {}
    for path, encoded in files.items():
        if not isinstance(encoded, str):
            raise ValueError("资源需要 Base64 字符串")
        raw = base64.b64decode(encoded, validate=True)
        if not 0 < len(raw) <= storage.MAX_BYTES:
            raise ValueError("资源文件为空或超过 16 MiB")
        hashes[path] = storage.digest(raw)
    if "assets" in source and hashes != source["assets"]:
        raise ValueError("附件丢失或与原摘要不符")
    return {"config": cfg, "files": files}, hashes


def preview(source, changes, get_revision, *, target="new_copy"):
    if target not in ("new_copy", "new_revision"):
        raise ValueError("target 应为 new_copy 或 new_revision")
    if not isinstance(changes, list):
        raise ValueError("changes 需要有序修改列表")
    payload, hashes = _snapshot(source, get_revision)
    result = storage.run_rules(dict(payload, changes=changes), "--preview")
    cfg = result["config"]
    storage.safe_config(cfg)
    bound = {}
    for key, path in storage.resource_paths(cfg):
        if path in hashes:
            storage.check_asset(key, base64.b64decode(payload["files"][path]))
            bound[path] = hashes[path]
    if len({p.casefold() for p in bound}) != len(list(storage.resource_paths(cfg))) and result["valid"]:
        raise ValueError("资源缺失或同名冲突")
    result.update(target=target, assets=bound, removed_assets=sorted(set(hashes) - set(bound)),
                  requires_review=bool(result["reviews"]))
    if result["valid"]:
        # Bind the candidate to its effective resource contents, not client paths or editor state.
        content = json.dumps([cfg, bound], sort_keys=True, allow_nan=False).encode()
        result["candidate_digest"] = storage.digest(content)
    else:
        # Invalid intermediate edits can be explained but must not become a usable partial draft.
        del result["config"]
    return result
