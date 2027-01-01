"""OpenCode work bookmarks. No prompts, model sessions, draft values or approval tickets."""
import logging

from dynamics_solver_backend import AccessDenied, mysql_memory, mysql_plans, storage

from .workbench_mcp import select


def _check(ok):
    if not ok:
        raise storage.Conflict("工程范围或记录已变化，请重新核对。")


def _describe(service, row, projects):
    data, pid = row["context"], row["project_id"]
    _check(pid in projects)
    view = dict(project_id=pid,project_name=projects[pid],**select(row,"key","updated"),
                **select(data,"case_id","revision_id","kind","steps","fields","draft_skipped","pending_skipped",
                         "frame_number","selection"))
    if data.get("case_id"):
        meta = service.get_case(data["case_id"])
        _check(meta["project_id"]==pid)
        view.update(case_name=meta["name"],stale=meta.get("revision_id")!=data["revision_id"])
    return view


def recent(service):
    if not mysql_memory.enabled():
        return dict(enabled=False,items=[])
    projects = {p["project_id"]:p["name"] for p in service.list_projects()}
    items = []
    for row in mysql_memory.opencode_records(service.identity):
        try:
            items.append(_describe(service,row,projects))
        except (ValueError,AccessDenied,FileNotFoundError,KeyError):
            continue
    return dict(enabled=True,items=items)


def load(service, key, page=None):
    """Always resolve the original IDs, never infer a task from the newest run."""
    _check(mysql_memory.enabled() and isinstance(key,str) and len(key)==32)
    rows = mysql_memory.opencode_records(service.identity,key)
    _check(len(rows)==1)
    row = rows[0]
    data, pid = row["context"], row["project_id"]
    view = _describe(service,row,{p["project_id"]:p["name"] for p in service.list_projects()})
    _check(not view.get("stale"))
    cid, rid = data.get("case_id"), data.get("revision_id")
    if cid:
        revision = service.get_revision(cid,rid)
        _check(revision["case_id"]==cid and revision["revision_id"]==rid)
    if page is not None:
        _check(page.get("project_id")==pid and page.get("case_id")==cid and page.get("revision_id")==rid)
    if data["kind"]=="run":
        if "request_id" in data:
            # The tab may have closed before dispatch. Absence is never permission to submit.
            run = service.find_run(cid,data["request_id"])
        else:
            run = service.get_run_status(cid,data["run_id"])
        _check(run and run["case_id"]==cid and run["revision_id"]==rid
               and run["run_id"]==data.get("run_id",run["run_id"]))
        view["run"] = select(run,"run_id","task_id","status","case_id","revision_id")
    elif data["kind"]=="batch":
        from workbench_batch import batches
        _, batch = batches(service,"GET",[data["batch_id"]],{})
        _check(batch["task_id"]==data["task_id"] and batch["batch_id"]==data["batch_id"])
        view["batch"] = dict(source_project_id=pid,groups=len(batch["rows"]),
                             **select(batch,"project_id","batch_id","task_id","mode","name","status"))
    elif data["kind"]=="study":
        _check(mysql_plans.enabled())
        plan = mysql_plans.read(service.identity,data["plan_id"])
        spec = plan["recipe"]
        _check(plan["project_id"]==pid and spec["skill"] in ("mesh-study",mysql_plans.VERIFICATION) and
               (spec["case_id"],spec["revision_id"])==(cid,rid))
        view["study"] = select(plan,"plan_id","state","task_id")
    if page is not None:
        _check((page.get("run") or {}).get("run_id")==view.get("run",{}).get("run_id"))
    return view


class Bookmarks:
    def __init__(self):
        self.slots = {}
        self.fields = {}
        self.steps = {}
        self.requests = {}

    def seed(self, saved):
        target = (saved["project_id"],saved.get("case_id"),saved.get("revision_id"))
        self.steps[target] = list(saved.get("steps",[]))
        if saved.get("fields"):
            self.fields[target] = saved["fields"]

    def remember(self, service, bridge, page, result, *, saved=False):
        # A failure to record history must never convert a successful receipt into a retry.
        if not mysql_memory.enabled() or service is None:
            return
        try:
            self._save(service,bridge,page,result,saved)
        except Exception as exc:
            logging.getLogger(__name__).warning("OpenCode checkpoint: %s",type(exc).__name__)
            result["memory_warning"] = True

    def _save(self, service, bridge, page, result, saved):
        receipt = result.get("receipt") or {}
        action = "propose_page_save" if saved else receipt.get("action")
        if receipt.get("state") in ("rejected","expired"):
            return
        if action=="propose_page_save" and not saved:
            return  # browser save: wait for the confirmed revision
        if action in ("propose_project","propose_case","propose_edit","propose_save","propose_run") or (
                not page and bridge.project):
            page = dict(project_id=bridge.project["project_id"],case_id=(bridge.case or {}).get("case_id"),
                        revision_id=bridge.revision)
        pid = page.get("project_id")
        if not pid or pid=="legacy":
            return
        data = dict(kind="project")
        if page.get("case_id") and page.get("revision_id"):
            data.update(kind="case",**select(page,"case_id","revision_id"))
        if "unsaved_parameters" in page or bridge.dirty or (
                action and action.startswith("propose_page_") and action not in ("propose_page_run","propose_page_save")):
            data["draft_skipped"] = True
        if bridge.pending:
            data["pending_skipped"] = True
        run = page.get("run") or {}
        if action=="propose_page_run":
            data.update(kind="run",request_id=receipt["run_request"])
        elif action=="propose_run":
            data.update(kind="run",run_id=receipt["run_id"])
        elif receipt.get("batch_id"):
            data.update(kind="batch",**select(receipt,"batch_id","task_id"))
        elif receipt.get("study_id"):
            data.update(kind="study",plan_id=receipt["study_id"])
        elif bridge.read_batch and bridge.read_batch["source_project_id"]==pid and not action:
            data.update(kind="batch",**select(bridge.read_batch,"batch_id","task_id"))
        elif run and run["revision_id"]==data.get("revision_id"):
            data.update(kind="run",run_id=run["run_id"])
            if page.get("frame"):
                data["frame_number"] = page["frame"]["frame_number"]
                if page.get("selection"):
                    data["selection"] = select(page["selection"],"kind","index")
        target = (pid,data.get("case_id"),data.get("revision_id"))
        history = self.steps.setdefault(target,[])
        if action:
            history.append(action)
        elif not bridge.pending:
            history.extend(bridge.reads)
        del history[:-5]
        data["steps"] = history
        if bridge.read_fields and not action:
            # The MCP trace is cleared at the beginning of each new turn.
            self.fields[target] = list(bridge.read_fields)
        if target in self.fields:
            data["fields"] = self.fields[target]
        # Distinct cases, batches and tabs never overwrite each other's position.
        anchor = (*target,data["kind"],data.get("batch_id") or data.get("plan_id") or
                  data.get("run_id") or data.get("request_id"))
        if data.get("request_id"):
            self.requests[target] = data["request_id"]
        elif data.get("run_id") and target in self.requests:
            # Replace a browser dispatch receipt only when this is the same run.
            request = self.requests[target]
            original = service.find_run(data["case_id"],request)
            if original and original["run_id"]==data["run_id"]:
                self.slots[anchor] = self.slots[(*target,"run",request)]
                del self.requests[target]
        slot = self.slots.setdefault(anchor,"oc-"+storage.uid())
        mysql_memory.save_opencode(service.identity,pid,slot,data)
