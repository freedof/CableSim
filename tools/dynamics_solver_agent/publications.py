"""Read-only access to reviewed extensions. The candidate index is never a runtime input."""
import json
import os

from dynamics_solver_backend import storage
from dynamics_solver_backend.knowledge_store import KnowledgeStore
from . import registry
from .planner import PlanError

MANIFEST = "docs/f20-6b-sources.json"
FAILURES = (OSError, ValueError, KeyError, TypeError, AttributeError, PlanError)


def source_text(root, path):
    file = (root / path).resolve(strict=True)
    if root not in file.parents or file.relative_to(root).as_posix() != path:
        raise ValueError("资料路径不符")
    return registry._read(root, path).decode("utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")


def contract(root):
    return registry.fingerprint({name: storage.digest(
        source_text(root, "tools/dynamics_solver_contracts/" + name + ".js").encode())
        for name in ("case_schema", "case_checks", "case_validator")})


def evidence_key(card):
    # Withdrawal applies to the original section, including copies under different aliases.
    return registry.fingerprint([card["source_id"], card["sha256"]])


def metadata(bundle):
    return {c["id"]: dict(version=c["version"], evidence=evidence_key(c), digest=registry.fingerprint(c))
            for c in bundle["cards"]}


def read_bundle(store, state, generation):
    if generation not in state["versions"] or generation in state["retired"]:
        raise ValueError("版本未发布或已停用")
    bundle = storage.read(store.file(generation))
    if (registry.fingerprint(bundle) != generation or bundle["schema"] != 1
            or state["versions"][generation] != metadata(bundle)):
        raise ValueError("版本文件与审核记录不符")
    return bundle


def check_sources(root, bundle, cards):
    if contract(root) != bundle["contract"]:
        raise ValueError("输入契约已变化")
    manifest = json.loads(source_text(root, MANIFEST))
    if (manifest["schema_version"] != 1 or manifest["default_policy"] != "deny"
            or manifest["purpose"] != "inventory_only"):
        raise ValueError("来源清单已变化")
    sources = {row["id"]: row for row in manifest["sources"]}
    if len(sources) != len(manifest["sources"]):
        raise ValueError("清单来源重复")
    checked = set()
    for card in cards:
        row = sources[card["source_id"]]
        if (row["policy"] != "candidate" or card["section"] not in row["sections"]
                or registry.fingerprint(row) != card["registration"]):
            raise ValueError("登记范围已变化")
        if row["path"] not in checked:
            text = source_text(root, row["path"])
            if storage.digest(text.encode()) != card["file"]:
                raise ValueError("来源文件已变化")
            checked.add(row["path"])
        for link in card["links"]:
            target = (root / row["path"]).parent.joinpath(link).resolve()
            if root not in target.parents or not target.is_file():
                raise ValueError("资料引用失效")


def selected(root, text, words, *, browse=False, pin=None):
    """One pointer read per lookup. Never fall back to another release on failure."""
    if not os.environ.get("WORKBENCH_KNOWLEDGE_ROOT"):
        return None, [], []
    try:
        store = KnowledgeStore()
        with store.state() as state:
            generation = pin or state["active"]
            if not generation:
                return None, [], []
            bundle = read_bundle(store, state, generation)
            revoked = set(state["revoked"])
        selected_ids = set()
        for alias, ids in bundle["lookup"].items():
            if (browse and not text) or alias in (words if alias.isascii() else text):
                selected_ids.update(ids)
        cards = [c for c in bundle["cards"] if c["id"] in selected_ids and evidence_key(c) not in revoked]
        if cards:
            check_sources(root, bundle, cards)
        return generation, cards, []
    except FAILURES:
        return None, [], ["扩展资料失效，请联系维护人员"]
