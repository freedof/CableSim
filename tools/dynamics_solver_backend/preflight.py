"""Offline, read-only inventory of the file store, independent of the management DB."""
import argparse
import hashlib
import json
from pathlib import Path

from .storage import checked_id, digest as checksum, local, read, resource_paths


def _sha256(path):
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def inspect_workspace(workspace):
    base = Path(workspace).resolve(strict=True)
    if not base.is_dir():
        raise NotADirectoryError(base)
    counts = dict(projects=0, cases=0, legacy_cases=0, legacy_summaries=0,
                  revisions=0, runs=0, batches=0, pending_receipts=0)
    hashes, issues, ids = {}, [], set()

    def issue(path, message):
        issues.append(f"{path.relative_to(base).as_posix()}: {message}")

    def record(path):
        try:
            data = read(path)
            if isinstance(data, dict):
                return data
        except (OSError, ValueError):
            pass
        issue(path, "缺失或损坏的 JSON 记录")
        return {}

    def identifier(path, item, key, expected):
        value = item.get(key)
        if value != expected:
            issue(path, key + " 与路径不符")
        if isinstance(value, str):
            try:
                checked_id(value)
            except ValueError:
                issue(path, "无效编号 " + key)
            if (key, value) in ids:
                issue(path, "重复编号 " + value)
            ids.add((key, value))

    def matches(path, digest=None):
        key = path.relative_to(base).as_posix()
        if key not in hashes or (digest is not None and hashes[key] != digest):
            issue(path, "文件缺失或摘要不符")

    def legacy_input(path):
        try:
            for _, name in resource_paths(record(path)):
                matches(local(path.parent, name))
        except ValueError:
            issue(path, "旧输入引用了无效附件路径")

    def snapshot(folder, item):
        cfg = folder / "case.json"
        config = record(cfg)
        matches(cfg, item.get("input_hash"))
        assets = item.get("assets", {})
        if not isinstance(assets, dict):
            issue(folder, "附件清单损坏")
            return
        try:
            if set(assets) != {name for _, name in resource_paths(config)}:
                issue(folder, "输入与附件清单不符")
        except ValueError:
            issue(folder, "附件不是合法相对路径")
        for name, digest in assets.items():
            try:
                matches(local(folder, name), digest)
            except ValueError:
                issue(folder, "无效附件路径")
        if "digest" in item and "run_id" not in item:
            editor = record(folder.parent / "editor.json")
            value = checksum(json.dumps([config, assets, editor], sort_keys=True).encode())
            if value != item["digest"]:
                issue(folder, "版本内容摘要不符")

    def walk(root):
        for path in sorted(root.iterdir()):
            if path.name == ".writer.lock" or (root == base and path.name == ".workbench"):
                continue
            if path.is_symlink() or path.resolve() != path:
                issue(path, "未跟随链接")
            elif path.name.endswith((".tmp", ".part")) or (root.name == "revisions" and path.name.startswith(".")):
                issue(path, "发现未完成写入")
            elif path.is_dir():
                yield from walk(path)
            elif path.is_file():
                yield path

    # Do not call WorkbenchService, monitor a process or create a lock during inventory.
    for path in walk(base):
        hashes[path.relative_to(base).as_posix()] = _sha256(path)
    for key in hashes:
        path = base / key
        parts = path.relative_to(base).parts
        if len(parts) == 2 and path.suffix == ".json" and parts[0] in ("projects", "batches", ".operations"):
            if parts[0] in ("projects", "batches"):
                counts[parts[0]] += 1
                item = record(path)
                identifier(path, item, "project_id" if parts[0] == "projects" else "batch_id", path.stem)
                if parts[0] == "batches":
                    pending = ("running", "queued", "cancelling", "interrupted", "publish_pending")
                    if item.get("status") in pending or any(
                            row.get("status") in pending for row in item.get("rows", [])):
                        issue(path, "批次状态待核对")
            elif parts[0] == ".operations" and record(path).get("status") == "pending":
                counts["pending_receipts"] += 1
                issue(path, "写入回执待核对")
        elif len(parts) == 2 and path.name == "case.meta.json":
            counts["cases"] += 1
            item = record(path)
            identifier(path, item, "case_id", parts[0])
            try:
                matches(base / "projects" / (checked_id(item.get("project_id")) + ".json"))
                if item.get("revision_id"):
                    matches(path.parent / "revisions" / checked_id(item["revision_id"]) / "manifest.json")
            except ValueError:
                issue(path, "工程或版本编号无效")
        elif parts[1:] == ("input", "case.json") and f"{parts[0]}/case.meta.json" not in hashes:
            counts["legacy_cases"] += 1
            legacy_input(path)
            if f"{parts[0]}/output/summary.json" in hashes:
                counts["legacy_summaries"] += 1
                record(base / parts[0] / "output/summary.json")
        elif parts[1:] == ("latest_run.json",):
            try:
                latest = checked_id(record(path).get("run_id"))
                matches(path.parent / "runs" / latest / "run.json")
            except ValueError:
                issue(path, "本工况的运行引用无效")
        elif len(parts) == 4 and (parts[1], parts[3]) in (("revisions", "manifest.json"), ("runs", "run.json")):
            counts[parts[1]] += 1
            item = record(path)
            if item.get("case_id") != parts[0]:
                issue(path, "工况编号不符")
            run = parts[1] == "runs"
            identifier(path, item, "run_id" if run else "revision_id", parts[2])
            if run and f"{parts[0]}/case.meta.json" not in hashes:
                matches(base / parts[0] / "input/case.json")
                snapshot_path = base / parts[0] / "input" / (parts[2] + ".json")
                if snapshot_path.is_file():
                    legacy_input(snapshot_path)
                    matches(snapshot_path, item.get("input_hash"))
            else:
                matches(base / parts[0] / "case.meta.json")
                snapshot(path.parent / "input", item)
                if run:
                    try:
                        revision = base / parts[0] / "revisions" / checked_id(item.get("revision_id"))
                        matches(revision / "manifest.json")
                        if hashes.get(parts[0]+"/revisions/"+revision.name+"/input/case.json") != hashes.get(
                                "/".join(parts[:3])+"/input/case.json"):
                            issue(path, "运行快照与指定版本不一致")
                        if record(revision / "manifest.json").get("assets", {}) != item.get("assets", {}):
                            issue(path, "运行附件与指定版本不一致")
                    except ValueError:
                        issue(path, "运行的版本编号无效")
            if run:
                if item.get("status") in ("running", "cancelling", "publish_pending", "interrupted"):
                    issue(path, "运行状态待核对")
                files = item.get("files", [])
                if isinstance(files, list) and all(isinstance(f, str) and f not in ("", ".", "..")
                                                   and Path(f).name == f for f in files):
                    for name in files:
                        matches(path.parent / "output" / name)
                else:
                    issue(path, "结果文件清单损坏")
    return dict(counts=counts, issues=issues, files=hashes)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workspace", type=Path)
    parser.add_argument("--files", action="store_true", help="include per-file SHA-256")
    args = parser.parse_args()
    report = inspect_workspace(args.workspace)
    report["file_count"] = len(report["files"])
    if not args.files:
        del report["files"]
    print(json.dumps(report, ensure_ascii=False, indent=2))
    raise SystemExit(1 if report["issues"] else 0)
