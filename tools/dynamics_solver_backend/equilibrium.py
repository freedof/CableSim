"""Explicit one-frame preview. No task, revision or persistent output."""
import base64
import copy
import csv
import functools
import math
from pathlib import Path
import subprocess
import tempfile
import threading

from . import storage

_SLOTS = threading.BoundedSemaphore(2)
STATIC_MODES = ("static", "static-still-water")
_FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_UNAVAILABLE = "当前求解器不支持静力平衡预览，请更新求解器。未执行计算。"


@functools.lru_cache(maxsize=8)
def _probe(exe, size, modified):
    proc = subprocess.run([str(exe), "--help"], timeout=5, capture_output=True,
                          creationflags=_FLAGS, env=storage.child_environment())
    return not proc.returncode and all(k in proc.stdout for k in (b"--static-preview", b"--require-static"))


def supported(exe):
    try:
        stat = exe.stat()
        return _probe(exe, stat.st_size, stat.st_mtime_ns)
    except (OSError, subprocess.TimeoutExpired):
        return False


def _rows(path, columns):
    with path.open(encoding="utf-8-sig", newline="") as f:
        result = []
        for row in csv.DictReader(f):
            values = [float(row[k]) for k in columns]
            if float(row.get("time", row.get("time_s"))) != 0 or not all(map(math.isfinite, values)):
                raise ValueError("预览包含非初始帧或非有限值")
            result.append(values)
        return result


def _result(out, mode):
    summary = storage.read(out / "summary.json")
    stats = summary.get("initialization", {})
    if (summary.get("run_status") != "preview_ready" or summary.get("completed") is not False or summary.get("step_count") != 0 or
            summary.get("final_time") != 0 or stats.get("mode") != mode):
        raise ValueError("未获得独立的第 0 帧静力平衡结果")
    rod = (out / "shape.csv").is_file()
    if rod:
        rows = _rows(out / "shape.csv", ("material", "x", "y", "z", "tension_N"))
        positions = [r[:4] for r in rows]
        tensions = [[r[0], r[-1]] for r in rows]
    else:
        positions = _rows(out / "nodes_history.csv", ("s", "x", "y", "z"))
        tensions = _rows(out / "edges_history.csv", ("s_mid", "tension"))
    if len(positions)<2 or len(tensions) != len(positions) - (not rod):
        raise ValueError("缺少平衡帧的缆形或张力")
    frame = dict(stats=stats, positions=positions, tensions=tensions, sampling="point" if rod else "edge")
    if not rod and summary["contact_node_count"]:
        frame["contact"] = dict(nodes=summary["contact_node_count"], sticking=summary["contact_stick_node_count"],
                                penetration_m=summary["max_contact_penetration"])
    return frame


def preview(exe, config, files=None):
    storage.safe_config(config)
    refs = dict(storage.resource_paths(config))
    files = {} if files is None else files
    if (not isinstance(files, dict) or set(files) != set(refs.values()) or
            len({p.casefold() for p in refs.values()}) != len(refs)):
        raise ValueError("静力预览附件缺失、重名或与当前工况不符")
    if not _SLOTS.acquire(blocking=False):
        raise storage.Conflict("当前已有其他静力预览，请稍后再试")
    try:
        assets = {}
        for key, path in refs.items():
            if not isinstance(files[path], str):
                raise ValueError("预览附件需提供 Base64 内容")
            raw = base64.b64decode(files[path], validate=True)
            if not 0 < len(raw) <= storage.MAX_BYTES:
                raise ValueError("资源文件为空或超过 16 MiB")
            storage.check_asset(key, raw)
            assets[key] = raw
        storage.validate(config, files=files)
        mode = config.get("initialization", {}).get("mode")
        if mode not in STATIC_MODES:
            raise ValueError("请先选择静力平衡")
        g = config.get("geometry", {})
        initial = g.get("initial", {})
        count = (len(initial["positions"]) - 1 if initial.get("kind") == "polyline"
                 else g.get("line_length", 5) / g.get("ds", 1))
        if count > 2000:
            raise ValueError("独立预览最多支持 2000 个单元，未修改原网格")
        if not supported(exe):
            raise ValueError(_UNAVAILABLE)
        with tempfile.TemporaryDirectory(prefix="cable-equilibrium-") as tmp:
            root = Path(tmp)
            # Never resolve client filenames against the server's filesystem.
            local = copy.deepcopy(config)
            for key, raw in assets.items():
                name = "motion.csv" if key.endswith(".csv") else "terrain.dat"
                (root / name).write_bytes(raw)
                *parts, field = key.split(".")
                target = local
                for part in parts:
                    target = target[part]
                target[field] = name
            storage.write(root / "case.json", local)
            args = [str(exe), "--case-config", "case.json", "--output", "frame", "--static-preview"]
            normal = local.get("contact", {}).get("normal", {})
            if normal.get("geometry") == "surface":
                args.extend(["--contact-geometry", "surface"])
            if normal.get("basis") == "per-reference-length":
                args.extend(["--contact-basis", "per-reference-length"])
            proc = subprocess.run(args,
                                  cwd=root, timeout=15, env=storage.child_environment(), creationflags=_FLAGS,
                                  capture_output=True)
            if proc.returncode:
                detail = proc.stderr.decode("utf8", "replace").strip()[:500].replace(str(root), ".")
                raise ValueError("静力平衡未完成，未启动动态计算。"+detail)
            return _result(root / "frame", mode)
    except subprocess.TimeoutExpired as exc:
        raise ValueError("静力预览超过 15 秒，已停止，未启动动态计算") from exc
    finally:
        _SLOTS.release()
