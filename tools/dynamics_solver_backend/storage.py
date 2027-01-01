"""Workspace files, shared input checks and immutable revisions."""
import base64
import csv
import errno
import hashlib
import io
import json
import math
import ntpath
import os
import re
import shutil
import subprocess
import threading
import time
import uuid
from contextlib import contextmanager
from pathlib import Path, PureWindowsPath

LOCK = threading.RLock()
MAX_BYTES = 16 * 1024 * 1024


def checked_id(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}", value) or value.endswith("."):
        raise ValueError("无效的工作区 ID")
    return value


def local(root, *parts):
    path = root.joinpath(*parts).resolve()
    if root.resolve() not in path.parents:
        raise ValueError("路径超出工作区")
    return path


def read(path, fallback=None):
    if not path.is_file():
        if fallback is not None:
            return fallback
        raise FileNotFoundError(path.name)
    # On Windows an atomic run-status swap can briefly block the reader as
    # well as the writer. Retry only the open/read, never a solver submission.
    for attempt in range(6):
        try:
            data = path.read_bytes()
            break
        except PermissionError as exc:
            if (path.name != "run.json" or attempt == 5 or
                    (getattr(exc, "winerror", None) not in (5, 32)
                     and not (os.name == "nt" and exc.errno == errno.EACCES))):
                raise
            time.sleep(.005 * 2**attempt)
    return json.loads(data)


def write(path, obj):
    path.parent.mkdir(exist_ok=True, parents=True)
    tmp = path.with_name(uuid.uuid4().hex + ".tmp")
    data = json.dumps(obj, ensure_ascii=False, allow_nan=False, indent=2)
    handle = tmp.open("x", encoding="utf8")
    try:
        with handle:
            handle.write(data)
        # On Windows a concurrent reader can briefly deny replacement. Retry
        # only the same atomic rename, never the operation that produced it.
        for attempt in range(6):
            try:
                tmp.replace(path)
                return
            except PermissionError as exc:
                if attempt == 5 or getattr(exc, "winerror", None) not in (5, 32):
                    raise
                time.sleep(.005 * 2**attempt)
    finally:
        tmp.unlink(missing_ok=True)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def uid():
    return uuid.uuid4().hex


def _reserved_filename(name):
    # A revision saved on Linux must remain extractable by a Windows worker.
    if hasattr(ntpath, "isreserved"):
        return ntpath.isreserved(name)
    return PureWindowsPath(name).is_reserved()


def resource_paths(config):
    for path in ("environment.seabed.grid_path", "boundary.tow_point.motion.csv"):
        value = config
        for k in path.split("."):
            value = value.get(k) if isinstance(value, dict) else None
        if value:
            if not isinstance(value, str):
                raise ValueError(path)
            name = value.replace("\\", "/")
            parts = name.split("/")
            if (len(parts) > 12 or len(name) > 160 or
                    any(not p or p in (".", "..") or p[-1] in " ." or
                        re.search(r'[<>:"|?*\x00-\x1f]', p) or _reserved_filename(p) for p in parts)
                    or parts[0].lower() == "case.json"):
                raise ValueError(path + "：请重新绑定为工程内相对路径")
            yield path, name


def safe_config(config):
    if not isinstance(config, dict):
        raise ValueError("输入必须是嵌套 JSON 对象")
    if not isinstance(config.get("output", {}), dict):
        raise ValueError("output 必须为对象")
    list(resource_paths(config))
    json.dumps(config, allow_nan=False)


def check_asset(field, data):
    text = data.decode("utf-8-sig")
    if field.endswith("csv"):
        rows = csv.DictReader(io.StringIO(text))
        required = ["time", "x", "y", "z"]
        if not set(required).issubset(rows.fieldnames or []):
            raise ValueError("轨迹缺少 time,x,y,z")
        for cols in (["vx", "vy", "vz"], ["ax", "ay", "az"]):
            if set(cols).intersection(rows.fieldnames or []):
                required.extend(cols)
        times = set()
        for row in rows:
            if any(not math.isfinite(float(row.get(k) or "nan")) for k in required) or float(row["time"]) in times:
                raise ValueError("轨迹列缺失、非有限或时间重复")
            times.add(float(row["time"]))
        if not times:
            raise ValueError("轨迹为空")
    else:
        nums = [float(x) for line in text.splitlines() for x in line.split("#")[0].replace(",", " ").split()]
        if len(nums) < 6 or not all(map(math.isfinite, nums)):
            raise ValueError("无效地形")
        dx, dy, nx, ny = nums[2:6]
        if min(dx, dy) <= 0 or min(nx, ny) < 2 or not nx.is_integer() or not ny.is_integer() or len(nums) != 6 + nx * ny:
            raise ValueError("地形网格尺寸或高程数量错误")


def revision(root, key):
    folder = local(root, "revisions", checked_id(key))
    item = read(folder / "manifest.json")
    if item["case_id"] != root.name or item["revision_id"] != key:
        raise ValueError("输入版本与工况不符")
    return dict(item, config=read(folder / "input" / "case.json"), editor=read(folder / "editor.json", {}))


def resources(folder, info):
    data = {}
    for path, checksum in info.get("assets", {}).items():
        raw = local(folder, path).read_bytes()
        if digest(raw) != checksum:
            raise ValueError("资源已损坏：" + path)
        data[path] = base64.b64encode(raw).decode("ascii")
    return data


def child_environment(**extra):
    # Neither the solver nor the validation process needs service credentials.
    private = ("CABLE_AGENT_", "WORKBENCH_")
    return {**{k:v for k,v in os.environ.items() if not k.upper().startswith(private)}, **extra}


def run_rules(payload, mode=None):
    program = Path(__file__).resolve().parents[1] / "dynamics_solver_contracts" / "validate.cjs"
    args = ["node", str(program)] + ([mode] if mode else [])
    proc = subprocess.run(args, input=json.dumps(payload, ensure_ascii=False, allow_nan=False).encode(),
                          capture_output=True, timeout=15, check=False, env=child_environment())
    if proc.returncode:
        raise ValueError(proc.stdout.decode("utf8")[:1000] or "配置检查未完成，请检查 Node.js 环境")
    if mode:
        return json.loads(proc.stdout)


def validate(config, *, scan=False, files=None):
    if scan:
        return run_rules(config, "--scan")
    issues = run_rules(dict(config=config, files=files or {}), "--check")
    failures = [i["path"] + "：" + i["message"] for i in issues if i["level"] == "fail"]
    if failures:
        raise ValueError("\n".join(failures))


class Conflict(ValueError):
    """The requested write would conflict with the current workspace state."""


@contextmanager
def writer(workspace):
    """Serialize the check-and-publish step across local services sharing a workspace."""
    with LOCK, file_lock(workspace):
        yield


@contextmanager
def file_lock(workspace):
    """Hold only a directory lock, e.g. during a single job transfer."""
    workspace.mkdir(parents=True, exist_ok=True)
    with local(workspace, ".writer.lock").open("a+b") as handle:
        if os.name == "nt":
            import msvcrt
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl
            fcntl.flock(handle, fcntl.LOCK_EX)
        # Closing the file releases the OS lock, including on a process exit.
        yield


def save_revision(root, meta, cfg, asset_ids, editor, *, fileservice=None, draft_source=None):
    safe_config(cfg)
    assets, files = {}, {}
    for key, path in resource_paths(cfg):
        file_id = asset_ids.get(path)
        if not file_id:
            raise ValueError(key + "：未绑定文件 " + path)
        blob = local(root, "assets", checked_id(file_id))
        raw = blob.read_bytes()
        if digest(raw) != file_id:
            raise ValueError("文件内容与摘要不符")
        check_asset(key, raw)
        assets[path] = file_id
        files[path] = base64.b64encode(raw).decode("ascii")
    if len({p.casefold() for p in assets}) != len(list(resource_paths(cfg))):
        raise ValueError("资源同名冲突")
    validate(cfg, files=files)
    fingerprint = digest(json.dumps([cfg, assets, editor], sort_keys=True, allow_nan=False).encode())
    if meta.get("digest") == fingerprint:
        if fileservice:
            fileservice.check_revision(root, meta["revision_id"])
        return revision(root, meta["revision_id"])
    key = uid()
    folder = local(root, "revisions", key)
    stage = folder.with_name("." + key)
    manifest = dict(revision_id=key, case_id=root.name, created=time.time(), assets=assets,
                    route=cfg.get("model", {}).get("element", "centerline-lumped"), digest=fingerprint)
    # Lineage describes the write, not the input. Keep it out of the revision digest.
    manifest["base_revision"] = meta.get("revision_id")
    if draft_source:
        manifest["draft_source"] = draft_source
    if fileservice:
        manifest["manifest_id"] = key
    write(stage / "input" / "case.json", cfg)
    for path, blob in assets.items():
        dest = local(stage / "input", path)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(root / "assets" / blob, dest)
    write(stage / "manifest.json", manifest)
    write(stage / "editor.json", editor)
    stage.rename(folder)
    if fileservice:
        fileservice.publish_revision(root, manifest)
    meta.update(revision_id=key, digest=fingerprint, updated=manifest["created"])
    write(root / "case.meta.json", meta)
    return dict(manifest, config=cfg, editor=editor)
