"""Submit and monitor version-pinned solver processes without a web server."""
import math
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import threading
import time

from .storage import (LOCK, Conflict, checked_id, child_environment, digest, file_lock, local,
                      read, resource_paths, resources, revision, safe_config, uid, validate, write)

RUNS = {}
RUN_TIMEOUT = 3600


def solver_path():
    configured = os.environ.get("WORKBENCH_SOLVER_EXE")
    if configured:
        return Path(configured).resolve()
    cpp = Path(__file__).resolve().parents[2] / "work" / "dynamics_solver_cpp"
    if os.name == "nt":
        return cpp / "build-msvc" / "Release" / "dynamics_solver_run_case.exe"
    return cpp / "build" / "dynamics_solver_run_case"


def require_executable(exe):
    if not exe.is_file():
        raise ValueError("未找到 Release 求解器")
    if os.name == "posix" and not os.access(exe, os.X_OK):
        raise ValueError("求解器没有执行权限，请检查程序与所在文件系统")


def _portable_input(config, folder):
    # POSIX treats a backslash as a literal filename character. Rebase all
    # references together, outside the immutable input tree, only when needed.
    bindings = []
    for key, path in resource_paths(config):
        *parts, field = key.split(".")
        parent = config
        for part in parts:
            parent = parent[part]
        bindings.append((parent, field, path))
    if not any(parent[field] != path for parent, field, path in bindings):
        return None
    for parent, field, path in bindings:
        parent[field] = "input/" + path
    temporary = folder / (".case-" + uid() + ".json")
    write(temporary, config)
    return temporary


class CapacityBusy(Conflict):
    """Only this conflict is safe for the existing batch worker to wait out."""


def progress(folder, elapsed):
    data = {"elapsed_s": max(0., elapsed)}
    try:
        with (folder / "run.progress").open("rb") as stream:
            stream.seek(max(0, stream.seek(0, 2) - 1024))
            # Ignore a partial final line if the child is writing or was stopped.
            lines = stream.read().split(b"\n")[:-1]
        if lines:
            step, now, end = lines[-1].split()
            step, now, end = int(step), float(now), float(end)
            if step >= 0 and 0 <= now < math.inf and 0 < end < math.inf:
                data.update(step=step, time_s=now, target_s=end, fraction=min(1., now / end))
    except (OSError, ValueError):
        pass  # Older binaries and the initial input-validation phase have no samples.
    return data


class ActiveRun:
    def __init__(self, workdir, fileservice, tasks=None):
        self.workdir = workdir
        self.fileservice = fileservice
        self.tasks = tasks
        self.started = time.monotonic()
        self.proc = None
        self.stop = threading.Event()


def execute(exe, folder, item, task, timeout):
    out = folder / "output"
    args = [str(exe), "--case-config", str(folder / "input" / "case.json"), "--output", str(out)]
    if task.fileservice:
        args = [str(exe), "--case-config", "input/case.json", "--output", "output"]
    code, status, error = None, "failed", ""
    log_path = folder / "run.log"
    portable = None
    try:
        config = read(folder / "input" / "case.json")
        if os.name == "posix":
            portable = _portable_input(config, folder)
            if portable:
                args[2] = portable.name
        # Older executables ignore unknown JSON fields. Require a matching CLI option too.
        normal = config.get("contact", {}).get("normal", {})
        if normal.get("geometry") == "surface":
            args.extend(["--contact-geometry", "surface"])
        if normal.get("basis") == "per-reference-length":
            args.extend(["--contact-basis", "per-reference-length"])
        from .equilibrium import STATIC_MODES, supported
        mode = config.get("initialization", {}).get("mode")
        static = mode in STATIC_MODES
        if static:
            if not supported(exe):
                raise ValueError("当前求解器不支持静力平衡，未按给定缆形替代计算")
            args.append("--require-static")
        with log_path.open("wb") as log:
            command = [exe.name, *args[1:]] if task.fileservice else args
            display = subprocess.list2cmdline(command) if os.name == "nt" else shlex.join(command)
            log.write((display + "\n").encode("utf8"))
            log.flush()
            with LOCK:
                if not task.stop.is_set():
                    task.proc = subprocess.Popen(
                        args, cwd=folder, env=child_environment(CABLE_WORKBENCH_PROGRESS="1"),
                        stdout=log, stderr=subprocess.STDOUT, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            proc = task.proc
            if proc is not None:
                with proc:
                    while proc.poll() is None:
                        if task.stop.wait(0.15) or time.monotonic() - task.started >= timeout:
                            if proc.poll() is not None:
                                break
                            status = "cancelled" if task.stop.is_set() else "timed_out"
                            proc.terminate()
                            try:
                                proc.wait(timeout=2)
                            except subprocess.TimeoutExpired:
                                proc.kill()
                            break
                    code = proc.wait()
            else:
                status = "cancelled"
        if status == "cancelled":
            error = "已中止计算，本次数据不作为完整结果。"
        elif status == "timed_out":
            error = f"运行超过 {timeout} 秒，已停止"
        else:
            result = read(out / "summary.json", {})
            if static and not code and result.get("initialization", {}).get("mode") != mode:
                raise ValueError("求解器缺少静力平衡诊断，结果未通过核对")
            if not code and result.get("completed") is not False:
                status = "completed"
            else:
                code = code or 1
                error = result.get("run_message") or log_path.read_text(encoding="utf8", errors="replace").strip()[-2000:]
    except Exception as exc:
        status, code, error = "failed", -1, str(exc)
    finally:
        if portable:
            portable.unlink(missing_ok=True)
    if task.fileservice:
        # The CLI resolves its relative output path and prints the worker's full path.
        log_text = log_path.read_text(encoding="utf8", errors="replace") if log_path.is_file() else ""
        for path in (str(folder), folder.as_posix(), str(exe.parent), exe.parent.as_posix()):
            error = error.replace(path, ".")
            log_text = log_text.replace(path, ".")
        log_path.write_text(log_text, encoding="utf8")
    if error and (not log_path.exists() or not log_path.read_text(encoding="utf8", errors="replace").strip().endswith(error)):
        with log_path.open("a", encoding="utf8") as log:
            log.write("\n" + error + "\n")
    files = sorted(p.name for p in out.iterdir() if p.is_file()) if status == "completed" else []
    return dict(item, status=status, return_code=code, finished=time.time(),
                progress=progress(folder, time.monotonic() - task.started), error=error, files=files)


def run_worker(exe, folder, item, task, timeout):
    sealed = False
    try:
        result = execute(exe, task.workdir, item, task, timeout)
        if task.fileservice is None:
            write(folder / "run.json", result)
        else:
            task.fileservice.seal(folder, task.workdir, result)
            sealed = True
            task.fileservice.publish_run(folder, tasks=task.tasks)
    except Exception as exc:
        if sealed:
            pending = dict(result, status="publish_pending", files=[],
                           error="文件发布未确认，请核对后按原运行编号补传")
        else:
            pending = dict(item, status="failed", finished=time.time(), error="运行文件校验失败：" + str(exc))
        if task.tasks:
            try:
                task.tasks.finish(pending)
            except (OSError, ValueError):
                pending["error"] += "；任务回执待核对"
        # A different service may already have recovered this receipt after a lost commit reply.
        with file_lock(folder):
            if read(folder / "run.json")["status"] in ("running", "publish_pending"):
                write(folder / "run.json", pending)
    finally:
        with LOCK:
            RUNS.pop(folder, None)


def run_record(folder, *, archived=False):
    item = read(folder / "run.json")
    if "status" not in item:
        item["status"] = "completed" if item.get("ok") else "failed"
    if item["status"] == "running":
        task = RUNS.get(folder)
        if task is None:
            item.update(status="unconfirmed" if item.get("task_id") else "interrupted",
                        error="当前服务未接管此次运行，无法确认结果")
        else:
            item["progress"] = progress(task.workdir, time.monotonic() - task.started)
            if task.stop.is_set():
                item["status"] = "cancelling"
    if archived:
        # A copy's directory timestamp and the old server's paths are not run metadata.
        item.pop("input_path", None)
        item.pop("output_dir", None)
    else:
        item.setdefault("created", folder.stat().st_mtime)
    return item


def monitor(folder, cancel, *, archived=False):
    # Only a live handle owned by this service can stop this exact case/run pair.
    task = RUNS.get(folder)
    if cancel and task and (task.proc is None or task.proc.poll() is None):
        task.stop.set()
    item = run_record(folder, archived=archived)
    fields = ("case_id", "run_id", "revision_id", "task_id", "step_id", "attempt_id", "batch_id",
              "created", "finished", "status", "return_code", "error", "progress")
    return {key: item[key] for key in fields if key in item}


def find_run(root, request_id, *, tasks=None):
    checked_id(request_id)
    actor = tasks.identity.me()["user_id"] if tasks else None
    for path in root.glob("runs/*/run.json"):
        item = read(path)
        if item.get("request_id") == request_id and (actor is None or item.get("created_by", actor) == actor):
            return run_record(path.parent)
    if tasks:
        task = tasks.by_request(request_id)
        if task and task["kind"] == "single":
            step = task["steps"][0]
            attempt = step["attempts"][-1]
            if attempt["case_id"] == root.name:
                return dict(attempt, task_id=task["task_id"], status="unconfirmed", files=[],
                            error="已登记原运行，但未找到执行回执；请到任务中心核对，未重复启动")
    return None


def start_run(root, exe, revision_id, request_id, timeout, *, fileservice=None, tasks=None, step_id=None):
    previous = find_run(root, request_id, tasks=tasks)
    if previous is not None:
        if tasks and (previous.get("batch_id") or step_id) and previous.get("step_id") != step_id:
            raise Conflict("请求号已绑定其他任务步骤")
        if previous["revision_id"] != revision_id:
            if tasks:
                raise Conflict("同一请求不能引用不同版本")
            raise ValueError("同一请求不能引用不同版本")
        return False, previous
    require_executable(exe)
    if fileservice:
        fileservice.check_revision(root, revision_id)
    rev = revision(root, revision_id)
    safe_config(rev["config"])
    if len(RUNS) >= 3:
        raise CapacityBusy("本地计算任务已满")
    key = uid()
    folder = local(root, "runs", key)
    src = local(root, "revisions", rev["revision_id"], "input")
    validate(rev["config"], files=resources(src, rev))
    item = dict(case_id=root.name, revision_id=rev["revision_id"], run_id=key, request_id=request_id,
                created=time.time(), status="running", route=rev["route"], assets=rev["assets"],
                solver_build=digest(exe.read_bytes()), input_hash=digest((src / "case.json").read_bytes()),
                files=[], error="", return_code=None)
    if fileservice:
        item["manifest_id"] = key
    if tasks:
        tasks.start(read(root / "case.meta.json"), item, step_id)
    try:
        if fileservice:
            workdir = fileservice.prepare(root, revision_id, folder)
        else:
            workdir = folder
            (folder / "output").mkdir(parents=True)
            shutil.copytree(src, folder / "input")
        if digest((folder / "input/case.json").read_bytes()) != item["input_hash"]:
            raise Conflict("准备运行时输入发生改变")
        write(folder / "run.json", item)
        task = RUNS[folder] = ActiveRun(workdir, fileservice, tasks)
        threading.Thread(target=run_worker, args=(exe, folder, item, task, timeout), daemon=True).start()
    except Exception:
        RUNS.pop(folder, None)
        if tasks:
            failed = dict(item, status="failed", finished=time.time(), error="运行准备失败，未启动求解器")
            write(folder / "run.json", failed)
            tasks.finish(failed)
        raise
    return True, item
