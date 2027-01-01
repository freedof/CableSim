"""F22-1b: durable workbench files and the local implementation of worker transfers."""
import hashlib
import os
from pathlib import Path
import shutil
import threading

from . import storage
from .file_catalog import FileCatalog
from .identity import AccessDenied
from .storage import Conflict, checked_id, local, read, uid, write

_BLOCK = 1024 * 1024
_TRANSFERS = threading.BoundedSemaphore(3)


def describe(path):
    sha = hashlib.sha256()
    size = 0
    with path.open("rb") as stream:
        for data in iter(lambda: stream.read(_BLOCK), b""):
            sha.update(data)
            size += len(data)
    return dict(size_bytes=size, sha256=sha.hexdigest())


def _verify(path, entry):
    if not path.is_file() or path.is_symlink() or path.stat().st_size != entry["size_bytes"]:
        raise ValueError("清单文件缺失或大小不符：" + path.name)
    if describe(path)["sha256"] != entry["sha256"]:
        raise ValueError("清单文件摘要不符：" + path.name)


def _copy(source, target, expected):
    # A retry can reuse a finished file or a verified prefix. Never replace a published target.
    if target.exists():
        _verify(target, expected)
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_name("." + target.name + ".part")
    if partial.is_symlink() or source.is_symlink():
        raise ValueError("传输文件不能是链接")
    with source.open("rb") as src, partial.open("a+b") as dest:
        dest.seek(0)
        for data in iter(lambda: dest.read(_BLOCK), b""):
            if src.read(len(data)) != data:
                raise Conflict("未完成文件与源文件不符，须核对后再传")
        shutil.copyfileobj(src, dest, length=_BLOCK)
    _verify(partial, expected)
    partial.rename(target)


def _inputs(info):
    return ["input/case.json", *("input/" + name for name in info["assets"])]


def _published(entry):
    return {key: value for key, value in entry.items() if key != "storage_key"}


def check_outputs(cfg, output, names):
    required = {"case.json"}
    if cfg.get("model", {}).get("element", "").startswith("quadratic-rod"):
        required.update(("shape.csv", "rod_history.csv"))
        if cfg["topology"]["kind"] == "fixed-length":
            required.add("summary.json")
        else:
            required.add("bands.csv")
    else:
        required.update(("summary.json", "line.csv", "edges.csv"))
        history = {"nodes_history.csv", "edges_history.csv", "summary_history.csv"}
        interval = cfg.get("output", {}).get("history_interval", cfg["time"].get("history_interval", 0))
        if interval or history.intersection(names):
            required.update(history)
    if not required.issubset(names):
        raise ValueError("缺少必要结果：" + ", ".join(sorted(required.difference(names))))
    if any(not (output / name).stat().st_size for name in required):
        raise ValueError("必要结果为空")
    if "summary.json" in names and read(output / "summary.json").get("completed") is not True:
        raise ValueError("求解摘要不是完成状态")


class FileService:
    def __init__(self, workspace, identity):
        self.workspace = workspace
        self.identity = identity
        self.catalog = FileCatalog(identity)
        base = Path(os.environ.get("WORKBENCH_SCRATCH") or workspace.parent / ".workbench-scratch").resolve()
        if base == workspace or workspace in base.parents or base in workspace.parents:
            raise ValueError("计算临时根目录与正式工作区必须相互独立")
        self.scratch = local(base, identity.workspace_id)

    def _binding(self, root, kind, key, revision_id, **extra):
        meta = read(root / "case.meta.json")
        if meta["case_id"] != root.name:
            raise AccessDenied("工况编号不匹配")
        return dict(project_id=meta["project_id"], case_id=root.name, manifest_id=key,
                    kind=kind, revision_id=revision_id, **extra)

    def _register(self, folder, binding, inventory):
        entries = {}
        for name, info in inventory.items():
            path = local(folder, name)
            _verify(path, info)
            entries[name] = dict(info, storage_key=path.relative_to(self.workspace).as_posix())
        self.catalog.publish(binding, entries)

    def _path(self, row):
        root = local(self.workspace, checked_id(row["case_id"]))
        if "batch_id" in row:
            path = local(self.workspace, row["storage_key"])
            if root not in path.parents:
                raise AccessDenied("历史文件不在对应工况目录")
            return path
        kind = row["kind"]
        base = local(root, kind + "s", checked_id(row["manifest_id"]))
        path = local(base, row["relative_name"])
        if path.relative_to(self.workspace).as_posix() != row["storage_key"]:
            raise AccessDenied("文件位置与登记不符")
        return path

    def entries(self, root, kind, key):
        try:
            rows = self.catalog.lookup(manifest_id=checked_id(key))
        except FileNotFoundError:
            if not self.identity.history_batch or kind not in ("run", "revision"):
                raise
            rows = self.catalog.history(root.name, kind, key)
        first = rows[0]
        if (first["case_id"] != root.name or first["kind"] != kind
                or first["project_id"] != read(root / "case.meta.json", {}).get("project_id")):
            raise AccessDenied("文件清单不属于本工况")
        return {row["relative_name"]: row for row in rows}

    def manifest(self, root, kind, key):
        return [_published(row) for row in self.entries(root, kind, key).values()]

    def download(self, file_id):
        entry = self.catalog.lookup(file_id=checked_id(file_id))[0]
        path = self._path(entry)
        data = path.read_bytes()
        if len(data) != entry["size_bytes"] or storage.digest(data) != entry["sha256"]:
            raise ValueError("文件与发布清单不符")
        return data

    def publish_revision(self, root, info):
        key = info["revision_id"]
        folder = local(root, "revisions", key)
        inventory = {name: describe(local(folder, name))
                     for name in [*_inputs(info), "editor.json", "manifest.json"]}
        for name, expected in info["assets"].items():
            if inventory["input/" + name]["sha256"] != expected:
                raise ValueError("版本附件与上传摘要不同")
        binding = self._binding(root, "revision", key, key, base_revision=info["base_revision"])
        try:
            self._register(folder, binding, inventory)
        except OSError:
            # A lost COMMIT reply must not leave a confirmed head pointing at an older file.
            confirmed = self.entries(root, "revision", key)
            if (set(confirmed) != set(inventory) or
                    any(confirmed[n]["sha256"] != e["sha256"] for n, e in inventory.items())):
                raise

    def check_revision(self, root, key):
        folder = local(root, "revisions", checked_id(key))
        info = read(folder / "manifest.json")
        try:
            entries = self.entries(root, "revision", key)
        except FileNotFoundError:
            if "manifest_id" in info or self.identity.history_batch:
                raise
            return None  # Historical snapshot predating the file catalog.
        historical = "batch_id" in entries.get("manifest.json", {})
        required = {*_inputs(info), "manifest.json"}
        if not historical or (folder / "editor.json").exists():
            required.add("editor.json")
        if (not historical and info.get("manifest_id") != key) or set(entries) != required:
            raise ValueError("版本文件清单不完整")
        for name, entry in entries.items():
            _verify(local(folder, name), entry)
        return entries

    def stage_inputs(self, case_id, key, destination):
        """Trusted worker adapter: materialize a pinned version into a fresh private directory."""
        destination = Path(destination).resolve()
        if destination == self.workspace or self.workspace in destination.parents:
            raise ValueError("不能在正式工作区创建计算目录")
        root = local(self.workspace, checked_id(case_id))
        meta = read(root / "case.meta.json")
        if meta["case_id"] != case_id:
            raise AccessDenied("工况编号与请求不符")
        self.identity.require(meta["project_id"], "run")
        entries = self.check_revision(root, key)
        info = storage.revision(root, key)
        src = local(root, "revisions", key)
        if entries is None:
            storage.resources(src / "input", info)
        destination.mkdir(parents=True, exist_ok=False)
        with _TRANSFERS:
            for name in _inputs(info):
                source = local(src, name)
                _copy(source, local(destination, name), entries[name] if entries else describe(source))
        return info

    def prepare(self, root, key, folder):
        worker = local(self.scratch, folder.name)
        info = self.stage_inputs(root.name, key, worker)
        # Preserve an independent input snapshot even for interrupted/failed runs.
        for name in _inputs(info):
            source = local(worker, name)
            _copy(source, local(folder, name), describe(source))
        (worker / "output").mkdir()
        return worker

    def seal(self, folder, worker, result):
        """Pin exactly what the solver produced before transferring any result bytes."""
        inventory = {name: describe(local(worker, name)) for name in [*_inputs(result), "run.log"]}
        if inventory["input/case.json"]["sha256"] != result["input_hash"]:
            raise ValueError("运行输入已改变")
        if result["status"] == "completed":
            output = worker / "output"
            check_outputs(read(folder / "input/case.json"), output, result["files"])
            for name in result["files"]:
                if Path(name).name != name or (output / name).is_symlink():
                    raise ValueError("非法结果名称")
                inventory["output/" + name] = describe(output / name)
        write(worker / ".transfer.json", dict(result=result, inventory=inventory))

    def publish_run(self, folder, *, tasks=None, reconcile=False):
        """Retry transfer/commit by run ID, never call the solver from this operation."""
        root, key = folder.parent.parent, folder.name
        worker = local(self.scratch, key)
        with storage.file_lock(folder):
            current = read(folder / "run.json")
            terminal = current["status"] not in ("running", "publish_pending")
            if terminal and not reconcile:
                return current
            saved = folder / ".transfer.json"
            receipt = read(saved if saved.is_file() else worker / ".transfer.json")
            result, inventory = receipt["result"], receipt["inventory"]
            if terminal and current != result:
                raise Conflict("已结束的运行与传输回执不一致，未覆盖")
            if (result["run_id"] != key or result["case_id"] != root.name
                    or result["manifest_id"] != key or result["status"] not in ("completed", "failed", "timed_out", "cancelled")
                    or any(result.get(k) != current.get(k) for k in (
                        "case_id", "run_id", "revision_id", "manifest_id", "task_id", "step_id", "attempt_id",
                        "request_id", "created_by", "batch_id", "input_hash", "solver_build", "assets"))):
                raise Conflict("传输回执与本次运行不符")
            if tasks and result.get("task_id"):
                tasks.check_publication(result)
            names = result["files"]
            if (any(not name or Path(name).name != name for name in names)
                    or set(inventory) != {*_inputs(result), "run.log", *("output/" + n for n in names)}
                    or inventory["input/case.json"]["sha256"] != result["input_hash"]
                    or (result["status"] != "completed" and names)):
                raise Conflict("传输文件清单与运行不符")
            binding = self._binding(root, "run", key, result["revision_id"], run_id=key)
            self.identity.require(binding["project_id"], "write")
            if not saved.is_file():
                write(saved, receipt)
            with _TRANSFERS:
                for name, entry in inventory.items():
                    _copy(local(worker, name), local(folder, name), entry)
            if result["status"] == "completed":
                check_outputs(read(folder / "input/case.json"), folder / "output", names)
            self._register(folder, binding, inventory)
            self.entries(root, "run", key)
            if tasks:
                tasks.finish(result, published=True)
            if not terminal:
                write(folder / "run.json", result)
        # Only this attempt's private directory, never the storage root or legacy files.
        try:
            if (worker.parent == self.scratch and worker.name == key
                    and read(worker / ".transfer.json", {}) == receipt):
                shutil.rmtree(worker, ignore_errors=True)
        except (OSError, ValueError):
            pass  # A cleanup failure must not invalidate a committed publication.
        return result

    def verify_run(self, folder, record, *, outputs=False):
        if record["status"] in ("running", "cancelling", "interrupted", "unconfirmed", "publish_pending"):
            return
        if not record.get("manifest_id"):
            if self.identity.history_batch:
                entries = self.entries(folder.parent.parent, "run", folder.name)
                for name, entry in entries.items():
                    if name == "run.json" or outputs == name.startswith("output/"):
                        _verify(self._path(entry), entry)
                return entries
            return
        if record["status"] == "failed" and not (folder / ".transfer.json").exists():
            return  # Validation failed before any file could be sealed.
        entries = self.entries(folder.parent.parent, "run", folder.name)
        names = {"output/" + name for name in record["files"]}
        if (record["manifest_id"] != folder.name or set(entries) != {*_inputs(record), "run.log", *names}
                or entries["input/case.json"]["revision_id"] != record["revision_id"]):
            raise ValueError("运行文件清单不完整")
        for name in (names if outputs else _inputs(record)):
            _verify(local(folder, name), entries[name])

    def save_report(self, root, run, data):
        if not isinstance(data, bytes) or not 0 < len(data) <= storage.MAX_BYTES:
            raise ValueError("报告为空或超过 16 MiB")
        key = uid()
        folder = local(root, "reports", key)
        folder.mkdir(parents=True, exist_ok=False)
        path = folder / "report.html"
        path.write_bytes(data)
        binding = self._binding(root, "report", key, run["revision_id"], run_id=run["run_id"])
        self._register(folder, binding, {"report.html": describe(path)})
        return self.manifest(root, "report", key)[0]
