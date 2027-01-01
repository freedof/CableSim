"""Shared workbench operations. No HTTP, UI state or model provider required."""
import io
import json
import os
import time
import zipfile
from pathlib import Path

from . import analysis, inputs, solver, storage, task_progress
from .file_service import FileService, check_outputs
from .geometry_library import GeometryLibrary
from .material_library import MaterialLibrary
from .identity import AccessDenied
from .mysql_tasks import TaskCatalog
from .results import RunResults
from .storage import LOCK, Conflict, checked_id, digest, local, read, uid, write


def title(name):
    if not isinstance(name, str) or not 1 <= len(name.strip()) <= 80:
        raise ValueError("名称应为 1 至 80 个字符")
    return name.strip()


class WorkbenchService:
    """An explicit workspace and executable; all operations use stable IDs."""

    def __init__(self, workspace, solver_exe, *, timeout=solver.RUN_TIMEOUT, origin="service", identity=None,
                 _plan_claim=None):
        self.workspace = Path(workspace).resolve()
        self.solver_exe = Path(solver_exe).resolve()
        self.timeout = timeout
        if _plan_claim is not None:
            if identity is not None:
                raise AccessDenied("后台执行凭证与交互会话不能混用")
            from .mysql_plans import claim_identity
            self.identity = claim_identity(self.workspace, _plan_claim)
            origin = "agent"
        else:
            from .accounts import verify_binding
            self.identity = verify_binding(self.workspace, identity)
        self.files = FileService(self.workspace, self.identity)
        self.history_batch = self.identity.history_batch
        mode = os.environ.get("WORKBENCH_SCHEDULER", "local")
        if mode not in ("local", "pool"):
            raise Conflict("计算池需要 MySQL 工作区，请检查 WORKBENCH_SCHEDULER")
        self.tasks = TaskCatalog(self.identity, origin, pool=mode == "pool")
        self.pool = self.tasks.pool

    def get_me(self):
        return self.identity.me()

    def rename_me(self, display_name):
        return self.identity.rename(display_name)

    def project_access(self, project_id):
        with LOCK:
            if project_id != "legacy":
                self._project(project_id)
            return self.identity.require(project_id)

    def list_templates(self):
        return inputs.templates()

    def preview_equilibrium(self, project_id, config, files=None):
        from .equilibrium import preview
        self.identity.require(project_id, "run")
        self._project(project_id)
        frame = preview(self.solver_exe, config, files)
        self.identity.require(project_id, "run")
        return frame

    def describe_input(self, source):
        return self.preview_input(source, [])

    def preview_input(self, source, changes, *, target="new_copy"):
        """Compute a candidate against one explicit snapshot; never write a revision."""
        return inputs.preview(source, changes, self.get_revision, target=target)

    def _project(self, project_id):
        item = read(local(self.workspace, "projects", checked_id(project_id) + ".json"))
        if item["project_id"] != project_id:
            raise AccessDenied("工程编号与文件不符")
        return item

    def _case(self, case_id, *, legacy=False, action="read"):
        root = local(self.workspace, checked_id(case_id))
        if (root / "case.meta.json").is_file():
            meta = read(root / "case.meta.json")
            if meta.get("case_id", case_id) != case_id:
                raise AccessDenied("工况编号与目录不符")
            project_id = meta.get("project_id", "legacy")
            if project_id != "legacy" and action != "read":
                self._project(project_id)
            self.identity.require(project_id, action)
            return root
        if legacy and (root / "input" / "case.json").is_file():
            self.identity.require("legacy", action)
            return root
        raise FileNotFoundError(case_id)

    def _receipt_path(self, request_id):
        # The original ID may contain reserved filenames or differ only by case.
        key = checked_id(request_id)
        key = self.get_me()["user_id"] + ":" + key
        return local(self.workspace, ".operations", digest(key.encode()) + ".json")

    def get_operation(self, request_id):
        """Read a creation/save receipt without attempting the write again."""
        with LOCK:
            receipt = read(self._receipt_path(request_id))
            target = receipt["target"]
            if "project_id" in target:
                self.identity.require(target["project_id"])
            else:
                self._case(target["case_id"])
            return receipt

    def _write_once(self, request_id, action, payload, target, commit):
        with storage.writer(self.workspace):
            if hasattr(self.identity, "plan_claim"):
                from .mysql_plans import check_write
                check_write(self.identity)
            if action == "create_case":
                self._project(target["project_id"])
                self.identity.require(target["project_id"], "write")
            elif action == "save_revision":
                self._case(target["case_id"], action="write")
            if request_id is None:
                return commit()
            path = self._receipt_path(request_id)
            fingerprint = digest(json.dumps([action, payload], sort_keys=True, allow_nan=False).encode())
            if path.exists():
                receipt = self.get_operation(request_id)
                if receipt["digest"] != fingerprint:
                    raise Conflict("同一请求不能更换操作、目标或输入")
                if receipt["status"] != "completed":
                    raise Conflict("原请求未确认完成，请先核对操作记录")
                ids = receipt["result"]
                if action == "save_revision":
                    root = self._case(ids["case_id"])
                    if self.files:
                        self.files.check_revision(root, ids["revision_id"])
                    return storage.revision(root, ids["revision_id"])
                return ids
            # A crash after publishing the files must not cause a second creation.
            receipt = dict(request_id=request_id, action=action, digest=fingerprint,
                           target=target, status="pending")
            write(path, receipt)
            try:
                result = commit()
            except (ValueError, KeyError, FileNotFoundError) as exc:
                write(path, dict(receipt, status="rejected", error=str(exc)))
                raise
            # The original revision (including bound files) stays in the case directory.
            ref = ({k: result[k] for k in ("case_id", "revision_id")}
                   if action == "save_revision" else result)
            write(path, dict(receipt, status="completed", result=ref))
            return result

    def list_projects(self):
        with LOCK:
            files = sorted((self.workspace / "projects").glob("*.json"))
            visible = self.identity.visible_projects()
            items = [self._project(f.stem) for f in files if f.stem in visible]
            # An offline grant exposes the read-only archive without adding project files.
            if self.history_batch and "legacy" in visible:
                items.append(dict(project_id="legacy", name="历史工况（只读）"))
            return items

    def create_project(self, name, *, request_id=None):
        name = title(name)
        project_id = uid()

        def commit():
            item = dict(project_id=project_id, name=name, created=time.time())
            with self.identity.owner(project_id, name):
                write(local(self.workspace, "projects", item["project_id"] + ".json"), item)
            return item

        return self._write_once(request_id, "create_project", name, dict(project_id=project_id), commit)

    def list_cases(self, project_id):
        with LOCK:
            self.project_access(project_id)
            rows = []
            for root in self.workspace.iterdir() if self.workspace.exists() else ():
                if not root.is_dir() or root.is_symlink() or root.name.startswith("."):
                    continue
                meta = read(root / "case.meta.json", {})
                if not meta and (root / "input/case.json").is_file():
                    meta = dict(name=root.name, case_id=root.name, project_id="legacy")
                if meta.get("project_id") == project_id:
                    rows.append(meta)
            return sorted(rows, key=lambda r: -r.get("updated", 0))

    def create_case(self, project_id, name, *, request_id=None):
        name = title(name)
        case_id = uid()

        def commit():
            item = dict(name=name, case_id=case_id, project_id=project_id, updated=time.time())
            write(local(self.workspace, item["case_id"], "case.meta.json"), item)
            return item

        return self._write_once(request_id, "create_case", [project_id, name],
                                dict(project_id=project_id, case_id=case_id), commit)

    def get_case(self, case_id):
        with LOCK:
            root = self._case(case_id, legacy=True)
            meta = read(root / "case.meta.json", {})
            if meta:
                return meta
            if self.history_batch:
                files = {e["relative_name"]: e for e in self.legacy_files(case_id)}
                config = json.loads(self.download_file(files["input/case.json"]["file_id"]))
            else:
                config = read(root / "input" / "case.json")
            return dict(case_id=case_id, name=case_id, project_id="legacy", config=config)

    def rename_case(self, case_id, name, *, expected=None):
        with storage.writer(self.workspace):
            path = self._case(case_id, action="write") / "case.meta.json"
            meta = read(path)
            if expected is not None and expected != dict(name=meta["name"], revision_id=meta.get("revision_id")):
                raise Conflict("工况名称或版本已更新，请重新核对")
            meta = dict(meta, name=title(name))
            write(path, meta)
            return meta

    def put_asset(self, case_id, data):
        if not isinstance(data, bytes) or not 0 < len(data) <= storage.MAX_BYTES:
            raise ValueError("资源文件为空或超过 16 MiB")
        with storage.writer(self.workspace):
            if hasattr(self.identity, "plan_claim"):
                from .mysql_plans import check_write
                check_write(self.identity)
            key = digest(data)
            target = local(self._case(case_id, action="write"), "assets", key)
            target.parent.mkdir(parents=True, exist_ok=True)
            if not target.exists():
                target.write_bytes(data)
            return key

    def geometries(self, project_id):
        return GeometryLibrary(self, project_id)

    def materials(self, project_id):
        return MaterialLibrary(self, project_id)

    def personal_drafts(self, project_id):
        from .personal_drafts import PersonalDrafts
        return PersonalDrafts(self, project_id)

    def _revision_editor(self, root, key):
        # Saving needs the binding metadata, not another Base64 copy of every attachment.
        checked_id(key)
        if self.files:
            self.files.check_revision(root, key)
        return storage.revision(root, key)["editor"]

    def _draft_source(self, meta, source):
        if not isinstance(source, dict):
            raise ValueError("草稿来源必须是对象")
        kind = source.get("kind")
        if kind in ("blank", "template", "import"):
            if set(source) != {"kind"} or meta.get("revision_id"):
                raise ValueError("新建来源仅用于首次保存")
            return None
        if kind not in ("copy", "restore") or set(source) != {"kind", "case_id", "revision_id"}:
            raise ValueError("请指定复制或恢复的源版本")
        cid = checked_id(source["case_id"])
        if self.get_case(cid)["project_id"] != meta["project_id"]:
            raise AccessDenied("不能跨工程关联源版本")
        if kind == "restore":
            if cid != meta["case_id"] or not meta.get("revision_id"):
                raise ValueError("只能恢复当前工况的历史版本")
        elif meta.get("revision_id") or cid == meta["case_id"]:
            raise ValueError("副本必须保存为新工况")
        return self._revision_editor(self._case(cid), source["revision_id"])

    def save_revision(self, case_id, config, *, base_revision=None, assets=None, editor=None,
                      request_id=None, draft_source=None):
        """Save a complete configuration against the last revision seen by this caller."""
        assets = {} if assets is None else assets
        editor = {} if editor is None else editor

        def commit():
            root = self._case(case_id)
            meta = read(root / "case.meta.json")
            if base_revision != meta.get("revision_id"):
                raise Conflict("版本已更新，请重新打开或另存为新的工况")
            source_editor = self._draft_source(meta, draft_source) if draft_source is not None else None
            metadata = editor
            if not isinstance(metadata, dict):
                raise ValueError("工况编辑信息必须是对象")
            previous = self._revision_editor(root, base_revision) if base_revision else {}
            for old in (previous, source_editor or {}):
                extensions = old.keys() - {"plan", "centerline", "remesh", "material"}
                if any(k not in metadata or metadata[k] != old[k] for k in extensions):
                    raise ValueError("无法保留该版本的扩展编辑信息，请使用兼容的工作台")
            geometry = config.get("geometry") if isinstance(config, dict) else None
            initial = geometry.get("initial") if isinstance(geometry, dict) else None
            if ("centerline" not in metadata and isinstance(initial, dict)
                    and initial.get("kind") == "polyline"):
                binding = (source_editor if source_editor is not None else previous).get("centerline")
                if binding:
                    metadata = dict(metadata, centerline=binding)
            if "centerline" in metadata:
                self.geometries(meta["project_id"]).verify_binding(metadata["centerline"], config)
            if "remesh" in metadata:
                storage.run_rules(dict(config=config, remesh=metadata["remesh"]), "--mesh-info")
            inherited = (source_editor if source_editor is not None else previous).get("material")
            if "material" not in metadata and inherited:
                metadata = dict(metadata, material=inherited)
            if "material" in metadata:
                if metadata["material"] is None:
                    # Explicit opt-out: preserve the numeric case and remove only the link.
                    metadata = {k:v for k,v in metadata.items() if k != "material"}
                else:
                    self.materials(meta["project_id"]).verify_binding(metadata["material"],config)
            return storage.save_revision(root, meta, config, assets, metadata, fileservice=self.files,
                                         draft_source=draft_source)

        payload = [case_id, base_revision, config, assets, editor]
        if draft_source is not None:
            payload.append(draft_source)
        return self._write_once(request_id, "save_revision", payload,
                                dict(case_id=case_id, base_revision=base_revision), commit)

    def list_revisions(self, case_id):
        with LOCK:
            root = self._case(case_id, legacy=True)
            rows = []
            for f in root.glob("revisions/*/manifest.json"):
                if f.parent.name.startswith("."):
                    continue
                item = read(f)
                if self.files and "manifest_id" in item:
                    try:
                        self.files.entries(root, "revision", f.parent.name)
                    except FileNotFoundError:
                        continue  # Staged before the publication transaction.
                rows.append(item)
            return sorted(rows, key=lambda v: -v["created"])

    def get_revision(self, case_id, revision_id):
        with LOCK:
            root = self._case(case_id)
            if self.files:
                self.files.check_revision(root, revision_id)
            item = storage.revision(root, revision_id)
            item["files"] = storage.resources(root / "revisions" / revision_id / "input", item)
            return item

    def export_revision(self, case_id, revision_id):
        with LOCK:
            item = self.get_revision(case_id, revision_id)
            folder = self._case(case_id) / "revisions" / revision_id / "input"
            stream = io.BytesIO()
            with zipfile.ZipFile(stream, "w", zipfile.ZIP_DEFLATED) as package:
                for name in ["case.json", *item["files"]]:
                    package.write(local(folder, name), name)
            return stream.getvalue()

    def submit_run(self, case_id, revision_id, request_id):
        """Return (started, record). A replay returns the existing record, not another process."""
        return self._submit_run(case_id, revision_id, request_id)

    def _submit_run(self, case_id, revision_id, request_id, *, step_id=None):
        with storage.writer(self.workspace):
            if self.pool:
                return self.pool.single(self, case_id, revision_id, request_id)
            return solver.start_run(self._case(case_id, action="run"), self.solver_exe, revision_id,
                                    request_id, self.timeout, fileservice=self.files, tasks=self.tasks, step_id=step_id)

    def _task_catalog(self):
        if not self.tasks:
            raise Conflict("统一任务记录需要 MySQL 工作区")
        return self.tasks

    def list_tasks(self, filters=None, *, queue=False):
        if queue and not self.pool:
            raise Conflict("未开启计算池")
        page = self._task_catalog().history(filters or {}, queue=queue)
        for task in page["items"]:
            if queue:
                task["dispatch"] = [dict(step_id=s["step_id"], **s["dispatch"])
                                    for s in task["steps"] if s.get("dispatch")]
            task_progress.snapshot(self.workspace, task, detail=False)
        return page

    def get_task(self, task_id):
        task = self._task_catalog().get(task_id)
        return task_progress.snapshot(self.workspace, task, detail=True)

    def task_events(self, task_id, filters=None):
        return self._task_catalog().events(task_id, filters or {})

    def cancel_task(self, task_id, *, approved_jobs=None):
        if not self.pool:
            raise Conflict("未开启计算池")
        self.pool.cancel(task_id, approved_jobs=approved_jobs)
        return self.get_task(task_id)

    def emergency_stop(self, task_id, reason):
        """Administrative stop by exact task id. No task contents in the reply."""
        from .accounts import audit
        checked_id(task_id)
        if not isinstance(reason,str) or not 1 <= len(reason.strip()) <= 240:
            raise ValueError("请填写紧急中止原因（1 至 240 字）")
        if not self.tasks or not getattr(self.identity, "session_key", None) or not self.get_me()["is_manager"]:
            raise AccessDenied("仅管理员可紧急中止")
        if self.pool:
            self.pool.cancel(task_id, emergency=reason.strip())
        else:
            with LOCK:
                with self.identity.session(write=True) as (cur,user):
                    cur.execute("SELECT batch_id FROM wb_tasks WHERE workspace_id=%s AND task_id=%s",
                                (user["workspace_id"],task_id))
                    task = cur.fetchone()
                    if not task:
                        raise FileNotFoundError("任务不存在")
                    stop = None
                    if task["batch_id"]:
                        path = local(self.workspace, "batches", checked_id(task["batch_id"])+".json")
                        stop = task_progress.ACTIVE_BATCHES.get(path)
                    folders = [f for f in solver.RUNS if f.parent.parent.parent == self.workspace
                               and read(f/"run.json").get("task_id") == task_id]
                    if stop is None and not folders:
                        raise Conflict("本服务没有该任务的活动计算")
                    audit(cur,user,"task.emergency",task_id,reason=reason.strip())
                if stop is not None:
                    stop.set()
                for folder in folders:
                    solver.monitor(folder, True)
        return dict(task_id=task_id, requested=True)

    def retry_task(self, task_id, body):
        if not self.pool:
            raise Conflict("未开启计算池")
        rid = self.pool.retry(task_id, body)
        return dict(run_id=rid, task=self.get_task(task_id))

    def find_task(self, request_id):
        task = self._task_catalog().by_request(request_id)
        if not task:
            raise FileNotFoundError("未找到已登记任务，不能据此断定未提交")
        return task_progress.snapshot(self.workspace, task, detail=True)

    def reconcile_task(self, task_id):
        """Repair receipts for existing attempts only. No scheduling, cancellation or solver calls."""
        catalog = self._task_catalog()
        task = catalog.get(task_id, action="write")
        checked = []
        for step in task["steps"]:
            if not step["attempts"]:
                continue
            a = step["attempts"][-1]
            if a["status"] == "queued":
                continue
            folder = self._run_folder(a["case_id"], a["run_id"], action="write")
            if folder in solver.RUNS:
                continue
            record = task_progress.matched_run(self.workspace, task_id, step["step_id"], a)
            if not record:
                continue
            if record["status"] == a["status"] and a["status"] not in ("running", "publish_pending"):
                continue
            if record["status"] == "failed" and not (folder / ".transfer.json").exists():
                # A recorded pre-launch failure has no sealed outputs to transfer.
                catalog.check_publication(record)
                catalog.finish(record)
            else:
                worker = local(self.files.scratch, a["run_id"])
                if not any((d / ".transfer.json").is_file() for d in (folder, worker)):
                    continue
                self.files.publish_run(folder, tasks=catalog, reconcile=True)
            checked.append(a["run_id"])
        return dict(task=self.get_task(task_id), reconciled=checked)

    def task_result(self, task_id, step_id):
        step = next((s for s in self.get_task(task_id)["steps"] if s["step_id"] == step_id), None)
        if not step:
            raise FileNotFoundError("任务中没有该步骤")
        if not step.get("result"):
            raise Conflict("该步骤尚无已确认的完整结果")
        ref = step["result"]
        return dict(ref, readings=self.batch_readings(ref["case_id"], ref["run_id"]))

    def _managed(self):
        if not self.files:
            raise Conflict("此操作需要 MySQL 文件服务")
        return self.files

    def revision_files(self, case_id, revision_id):
        return self._managed().manifest(self._case(case_id), "revision", revision_id)

    def run_files(self, case_id, run_id):
        root = self._case(case_id, legacy=True)
        record = solver.run_record(local(root, "runs", checked_id(run_id)))
        if record["status"] not in ("completed", "failed", "cancelled", "timed_out"):
            raise Conflict("文件发布尚未确认")
        return self._managed().manifest(root, "run", run_id)

    def legacy_files(self, case_id):
        root = self._case(case_id, legacy=True)
        if (root / "case.meta.json").is_file():
            raise ValueError("版本化工况请按版本或运行查询清单")
        rows = self._managed().catalog.history(case_id, "legacy")
        return [{k: v for k, v in row.items() if k != "storage_key"} for row in rows]

    def download_file(self, file_id):
        return self._managed().download(file_id)

    def archived_outputs(self, case_id):
        """Resolve the old latest-output route only through the verified import manifest."""
        rows = self.legacy_files(case_id)
        pointer = next((e for e in rows if e["origin"] == "run_pointer"), None)
        if pointer:
            rid = json.loads(self.download_file(pointer["file_id"]))["run_id"]
            rows = self.run_files(case_id, rid)
        return {e["relative_name"][7:]: e["file_id"] for e in rows
                if e["relative_name"].startswith("output/") and e["run_status"] in (None, "completed")}

    def resume_publication(self, case_id, run_id):
        folder = self._run_folder(case_id, run_id, action="write")
        record = read(folder / "run.json")
        if self.tasks:
            if not record.get("task_id"):
                raise AccessDenied("无法确认运行的任务归属")
            self.tasks.get(record["task_id"], action="write")
        if folder in solver.RUNS or not record.get("manifest_id"):
            raise Conflict("运行仍在进行或没有待补传的文件")
        return self._managed().publish_run(folder, tasks=self.tasks)

    def save_report(self, case_id, run_id, html):
        root = self._case(case_id, action="write")
        record = solver.run_record(local(root, "runs", checked_id(run_id)))
        if record["status"] != "completed" or record["run_id"] != run_id or record["case_id"] != case_id:
            raise Conflict("报告须绑定已完成的运行")
        if not isinstance(html, str):
            raise ValueError("报告必须是 HTML 文本")
        return self._managed().save_report(root, record, html.encode("utf8"))

    def list_reports(self, case_id, run_id):
        root = self._case(case_id)
        files = self._managed()
        keys = files.catalog.reports(read(root / "case.meta.json")["project_id"], case_id, checked_id(run_id))
        return [files.manifest(root, "report", key)[0] for key in keys]

    def find_run(self, case_id, request_id):
        with LOCK:
            if self.pool:
                task = self.tasks.by_request(request_id)
                if task and task["kind"] == "single":
                    first = task["steps"][0]["attempts"][0]
                    if first["case_id"] == case_id:
                        return self.get_run_status(case_id, first["run_id"])
            return solver.find_run(self._case(case_id), request_id, tasks=self.tasks)

    def list_runs(self, case_id):
        with LOCK:
            root = self._case(case_id, legacy=True)
            records = [solver.run_record(f.parent, archived=bool(self.history_batch))
                       for f in root.glob("runs/*/run.json")]
            if self.pool:
                queued = self.pool.active_runs(case_id)
                records = [r for r in records if r["run_id"] not in queued] + list(queued.values())
            return sorted(records, key=lambda r: -r.get("created", 0))

    def _run_folder(self, case_id, run_id, *, action="read"):
        return local(self._case(case_id, legacy=True, action=action), "runs", checked_id(run_id))

    def run_input_metadata(self, project_id, case_id, revision_id, run_id):
        """Pin input and publication metadata without reading result contents."""
        with LOCK:
            root = self._case(case_id)
            if read(root / "case.meta.json")["project_id"] != checked_id(project_id):
                raise AccessDenied("运行不属于当前工程")
            record = read(local(root, "runs", checked_id(run_id), "run.json"))
            if (record.get("case_id"), record.get("revision_id"), record.get("run_id")) != (
                    case_id, checked_id(revision_id), run_id):
                raise Conflict("工况、版本与运行记录不匹配")
            if record.get("status") != "completed":
                raise Conflict("只能预览已完成的运行")
            if self.files:
                self.files.check_revision(root, revision_id)
            saved = storage.revision(root, revision_id)
            raw = json.dumps([saved["config"], saved["assets"], saved["editor"]], sort_keys=True, allow_nan=False)
            config = local(root, "revisions", revision_id, "input", "case.json")
            if digest(raw.encode()) != saved["digest"] or digest(config.read_bytes()) != record.get("input_hash"):
                raise Conflict("运行与输入版本摘要不一致，请核对原始记录")
            # Same file identity as playback. The actual read still goes through verified_results.
            stamps = []
            folder = local(root, "runs", run_id, "output")
            for name in record.get("files", []):
                if not isinstance(name, str) or Path(name).name != name:
                    raise Conflict("运行输出清单无效")
                try:
                    stat = local(folder, name).stat()
                except FileNotFoundError:
                    raise Conflict("运行输出不完整，请检查历史记录") from None
                stamps.append((name, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns))
            return dict(config=saved["config"], revision_digest=saved["digest"],
                        publication=[record.get("manifest_id"), stamps],
                        solver_build=record.get("solver_build"), input_hash=record.get("input_hash"))

    def get_run_status(self, case_id, run_id):
        with LOCK:
            if self.pool:
                record = self.pool.record(case_id, run_id)
                if record:
                    return record
            return solver.monitor(self._run_folder(case_id, run_id), False, archived=bool(self.history_batch))

    def cancel_run(self, case_id, run_id):
        with LOCK:
            if self.pool:
                record = self.pool.record(case_id, run_id)
                if record:
                    self.pool.cancel(record["task_id"], run_id)
                    return self.get_run_status(case_id, run_id)
            folder = self._run_folder(case_id, run_id, action="cancel")
            if self.tasks:
                record = read(folder/"run.json")
                if not record.get("task_id") or record.get("run_id") != run_id:
                    raise AccessDenied("无法确认运行的任务归属")
                self.tasks.authorize_stop(record["task_id"], run_id)
            return solver.monitor(folder, True)

    def get_run(self, case_id, run_id):
        with LOCK:
            folder = self._run_folder(case_id, run_id)
            root = folder.parent.parent
            if self.pool:
                record = self.pool.record(case_id, run_id)
                if record:
                    rev = revision(root, record["revision_id"])
                    return dict(record, config=rev["config"], log="",
                                resources=storage.resources(root/"revisions"/record["revision_id"]/"input", rev))
            item = solver.run_record(folder, archived=bool(self.history_batch))
            history = self.files.verify_run(folder, item) if self.files else None
            snap = (folder / "input" / "case.json" if (root / "case.meta.json").is_file()
                    else root / "input" / (run_id + ".json"))
            has_snapshot = "input/case.json" in history if history is not None else snap.exists()
            item["config"] = read(snap) if has_snapshot else None
            if history is not None:
                item["origin"] = history["run.json"]["origin"]
                item["input_hash"] = history["run.json"]["input_hash"]
            item["resources"] = storage.resources(folder / "input", item)
            log = folder / "run.log"
            hidden = self.files and item["status"] in ("running", "cancelling", "interrupted", "unconfirmed", "publish_pending")
            has_log = "run.log" in history if history is not None else log.exists()
            item["log"] = log.read_text(encoding="utf8", errors="replace")[-16000:] if not hidden and has_log else ""
            return item

    def read_output(self, case_id, run_id, filename):
        """Read one published file, never the current draft or another run's latest output."""
        with LOCK:
            folder = self._run_folder(case_id, run_id)
            record = solver.run_record(folder)
            if (record["status"] != "completed" or filename not in record.get("files", [])
                    or Path(filename).name != filename):
                raise FileNotFoundError(filename)
            output = local(folder, "output")
            path = local(output, filename)
        if self.files and (record.get("manifest_id") or self.identity.history_batch):
            entry = self.files.entries(folder.parent.parent, "run", run_id).get("output/" + filename)
            if not entry:
                raise FileNotFoundError(filename)
            return self.files.download(entry["file_id"])
        return path.read_bytes()

    def _results(self, case_id, run_id):
        # Only resolve the immutable run under the workspace lock. Large scans
        # must not block progress checks and cancellation of unrelated jobs.
        with LOCK:
            folder = self._run_folder(case_id, run_id)
            record = solver.run_record(folder)
            if record.get("case_id") != case_id or record.get("run_id") != run_id:
                raise ValueError("运行记录与指定工况或运行不符")
            if record["status"] != "completed":
                raise Conflict("仅可分析已完成的运行")
            output = local(folder, "output")
        if self.files:
            history = self.files.verify_run(folder, record, outputs=True)
            if history is not None:
                record["input_hash"] = history["run.json"]["input_hash"]
        return RunResults(output, record)

    def verified_results(self, case_id, run_id, revision):
        """Bind a read-only analysis to the inputs actually published for this run."""
        run = self._results(case_id, run_id)
        if run.ref["revision_id"] != revision["revision_id"] or revision["case_id"] != case_id:
            raise Conflict("该运行不属于指定工况版本")
        folder = self._run_folder(case_id, run_id)
        record = solver.run_record(folder)
        snap = local(folder, "input", "case.json").read_bytes()
        if (not run.ref["input_hash"] or digest(snap) != run.ref["input_hash"]
                or json.loads(snap) != revision["config"]
                or record.get("assets", {}) != revision.get("assets", {})):
            raise Conflict("运行输入快照与工况版本不符")
        storage.resources(folder / "input", record)
        if not all(local(folder / "output", name).is_file() for name in record["files"]):
            raise Conflict("该运行的输出文件不完整")
        check_outputs(revision["config"], folder / "output", record["files"])
        return run, record.get("solver_build")

    def output_catalog(self, case_id, run_id):
        return analysis.catalog(self._results(case_id, run_id))

    def playback(self, case_id, run_id, query):
        from .playback import indexed
        if not isinstance(query, dict):
            raise ValueError("回放参数必须为对象")
        run = self._results(case_id, run_id)
        return dict(**run.ref, **indexed(run).query(run, query))

    def view_runs(self, sources):
        if not isinstance(sources, list) or not 1 <= len(sources) <= 4:
            raise ValueError("请选择 1 至 4 次已完成的运行")
        runs = []
        for ref in sources:
            if not isinstance(ref, dict) or set(ref) != {"case_id", "run_id"}:
                raise ValueError("每项须指定工况和运行编号")
            runs.append(self._results(**ref))
        return runs

    def view_comparison(self, sources, query):
        from .view_compare import compare
        return compare(self.view_runs(sources), query)

    def read_frames(self, case_id, run_id, query):
        return analysis.frames(self._results(case_id, run_id), query)

    def read_series(self, case_id, run_id, query):
        return analysis.analyze(self._results(case_id, run_id), query, metric=False)

    def metrics(self, case_id, run_id, query):
        return analysis.analyze(self._results(case_id, run_id), query, metric=True)

    def preview_comparison(self, sources, query):
        if not isinstance(sources, list) or not 2 <= len(sources) <= 4:
            raise ValueError("请选择 2 至 4 个明确的运行")
        return analysis.compare(self.view_runs(sources), query)

    def batch_readings(self, case_id, run_id):
        run = self._results(case_id, run_id)
        if run.final or "fairlead_tension" not in analysis.fields(run):
            return {}
        values = analysis.samples(run, "fairlead_tension", None, "saved_frames", None)
        peak = analysis.summarize(values, "max")
        result = {"final": peak["last_value"]}
        if peak["at"]:
            result.update(peak=peak["value"], peak_time=peak["at"]["time_s"])
        return result
