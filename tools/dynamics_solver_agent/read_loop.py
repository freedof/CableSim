"""F20-12c: isolated, opt-in observation turns. No plan compiler or write dispatcher."""
import os
import threading
import time
import uuid

from dynamics_solver_backend.storage import checked_id
from . import context_builder, discovery, experience, knowledge_queries, parameter_dictionary, task_context, tool_protocol, tool_registry
from .planner import PlanError
from .registry import fingerprint
from .turns import TTL

REVISION = "F20-12c/v1"
MAX_CALLS, MAX_READS, SECONDS = 6, 10, 120
FIELDS = {"geometry.line_length": ("缆长", "m"), "geometry.ds": ("网格间距", "m"),
          "time.dt": ("主时间步", "s"), "time.t_end": ("结束时间", "s"),
          "output.history_interval": ("保存间隔", "步")}
TOOLS = ("revision.list", "get_run_input", "get_tension_history", "task.status", "get_parameter_schema")
STOPS = {
    "no_result": "所选工况没有可核验的已完成运行。未替换为其他结果，也未提交计算。",
    "no_history": "只有末帧或没有保存帧张力，不能判断全程峰值。",
    "no_task": "没有与本次运行绑定的任务记录。",
    "no_data": "没有找到可核验的资料，请补充参数名或选择其他来源。",
    "duplicate": "重复查询没有新证据，已停止。",
    "not_found": "在本轮可见工具中未找到匹配项，请换个说法或明确查询对象。",
    "limit": "达到本轮查询上限，已停止。",
    "timeout": "本轮查询超时，已停止。",
    "invalid_evidence": "模型没有完整引用本轮证据，不能确认答案。",
    "clarify": "本轮只能核对所选工况的版本、运行参数、任务、保存帧张力和参数定义。请明确查询对象；修改或计算须另行审批。",
    "stale": "来源、权限或模型已变化，请重新预览。",
    "unavailable": "只读核对失败，未提交任何操作。",
}


class Halt(PlanError):
    def __init__(self, code):
        self.code = code
        super().__init__(STOPS[code])


def _task(service, tid, project, cid, run):
    if not tid:
        return None
    task = service.get_task(checked_id(tid))
    steps = task["steps"]
    if task["project_id"] != project or not run or any(s["source_project_id"] != project for s in steps):
        raise PlanError("任务与当前工程、工况或运行不匹配")
    # Only the step containing this run, never sibling cases or diagnostic messages.
    matches = [s for s in steps if s["source_case_id"] == cid and s["attempts"]
               and s["attempts"][-1].get("run_id") == run["run_id"]]
    if len(matches) != 1:
        raise PlanError("所选运行不是该任务步骤的最近尝试")
    step = matches[0]
    return dict(status=task_context._state(step), attempts=len(step["attempts"]))


class ReadSnapshot:
    knowledge_generation = None

    def __init__(self, owner, data, model, access, protocol, discover=False, *, selected=None):
        self.discover = discover
        self.selected = selected
        self.pilot_mode = os.environ.get("CABLE_AGENT_PILOT")
        required = {"project", "case_id", "request", "stream", "version"}
        optional = {"run_id", "task_id"} | ({"memories"} if discover else set())
        if (protocol not in ("native", "json") or not required <= set(data) <= required | optional
                or type(data["stream"]) is not bool or not isinstance(data["request"], str)
                or not 0 < len(data["request"].strip()) <= 2000 or model.version != data["version"]):
            raise PlanError("请指定工况、只读问题和当前模型版本")
        self.id, self.created = uuid.uuid4().hex, time.monotonic()
        self.owner, self.data, self.protocol = owner, dict(data), protocol
        self.project, self.cid = checked_id(data["project"]), checked_id(data["case_id"])
        if "memories" in data and (not isinstance(data["memories"], list) or not data["memories"]):
            raise PlanError("只接受明确勾选的记忆")
        for key in ("run_id", "task_id"):
            if key in data:
                checked_id(data[key])
        _, source, _, catalog = self._source(access)
        self.pin = fingerprint(source)
        self.names = source["tools"]
        if selected and selected not in self.names:
            raise PlanError("所选只读工具当前不可用")
        if discover:
            self.catalog = discovery.Catalog(catalog, source["grants"], self.names)
        self.built = dict(read_loop=dict(protocol=protocol, discovery=discover, max_calls=MAX_CALLS, max_reads=MAX_READS,
                                         seconds=SECONDS, max_new_runs=0, case_id=self.cid,
                                         run_id=source["run_id"], revision_id=source["revision_id"],
                                         task_id=source["task_id"]),
                          outbound=dict(request=data["request"], phase="只读核对", available_tools=list(self.names),
                                        scope="版本数量及是否最新、运行参数（缆长、网格、时间及保存间隔）、"
                                              "关联步骤状态和尝试次数、保存帧张力峰值和末值、参数字典。"),
                          skills=[])
        if "memory" in source:
            self.built["outbound"]["basis"] = dict(memory=source["memory"])
        if discover:
            self.built["outbound"]["scope"] += " 可按需补查已审核的公开理论资料。"

    def authorize(self, access):
        service = access(self.project, read_protocol=self.protocol)
        if self.pilot_mode or os.environ.get("CABLE_AGENT_PILOT"):
            from .pilot import settings
            if self.pilot_mode not in ("pilot-read", "pilot-approved") or settings(service.identity) != self.pilot_mode:
                raise Halt("stale")
        experience._case(service, self.project, self.cid)
        return service

    def _source(self, access):
        service = self.authorize(access)
        grants = sorted(service.project_access(self.project)["permissions"])
        catalog = tool_registry.for_project(service, self.project, read_only=True, page=True)
        allowed = {t["id"] for t in tool_registry.descriptions(catalog)
                   if t["effects"] == ["read"] and not t["approval"]}
        if not allowed or "read" not in grants:
            raise PlanError("无工程读取权限")
        revisions = service.list_revisions(self.cid)
        runs = service.list_runs(self.cid)
        if "run_id" in self.data:
            runs = [r for r in runs if r["run_id"] == self.data["run_id"]]
            if len(runs) != 1:
                raise PlanError("所选运行不在当前工况中")
        run = runs[0] if runs else {}
        rid, rev = run.get("run_id"), run.get("revision_id")
        meta = None
        if run.get("status") == "completed" and rev:
            meta = service.run_input_metadata(self.project, self.cid, rev, rid)
        tid = self.data.get("task_id", run.get("task_id"))
        task = _task(service, tid, self.project, self.cid, run)
        ceiling = TOOLS + (("search_knowledge",) if self.discover else ())
        source = dict(generation=catalog["generation"], grants=grants, tools=tuple(t for t in ceiling if t in allowed),
                      dictionary=parameter_dictionary.revision(),
                      run_id=rid, revision_id=rev, task_id=tid, task=task, status=run.get("status"),
                      revisions=[r["revision_id"] for r in revisions], metadata=fingerprint(meta))
        if "memories" in self.data:
            source["memory"] = access(self.project, refs=self.data["memories"])
            if not source["memory"]:
                raise PlanError("记忆不可用，请重新选择")
        return service, source, meta, catalog

    def verify(self, model, access):
        if model.version != self.data["version"] or time.monotonic() - self.created > TTL:
            raise Halt("stale")
        service, source, meta, _ = self._source(access)
        if fingerprint(source) != self.pin:
            raise Halt("stale")
        return service, source, meta

    def _read(self, name, args, service, source, meta):
        rid, rev = source["run_id"], source["revision_id"]
        if name == "search_knowledge":
            reply = knowledge_queries.query(name, args)
            if reply["status"] != "ok" or not reply["items"]:
                raise Halt("no_data")
            cards = [{k:row[k] for k in ("source","title","summary","limits","version")}
                     for row in reply["items"][:3]]
            return dict(cards=cards), "\n".join(
                f'《{c["source"]}》{c["title"]}：{c["summary"]} {c["limits"]}' for c in cards)
        if name == "get_parameter_schema":
            reply = knowledge_queries.query(name, args)
            if reply["status"] != "ok" or not reply["items"]:
                raise Halt("no_data")
            items = [{k: item.get(k) for k in ("path", "title", "unit", "type", "limits")}
                     for item in reply["items"][:3]]
            return dict(parameters=items), "参数字典：" + "；".join(
                f'{i["title"]}（{i["path"]}，{i["unit"] or i["type"]}）：{i["limits"] or "未注明限制"}' for i in items)
        if name == "revision.list":
            versions = source["revisions"]
            if not versions:
                raise Halt("no_data")
            latest = rev == versions[0] if rev else None
            match = "无关联运行" if latest is None else ("运行使用最新版本" if latest else "运行使用历史版本")
            return dict(count=len(versions), run_uses_latest=latest), f"工况有 {len(versions)} 个已保存版本，{match}。"
        if name == "task.status":
            task = source["task"]
            if not task:
                raise Halt("no_task")
            return task, f'关联任务步骤状态：{task["status"]}，共尝试 {task["attempts"]} 次。'
        if not meta:
            raise Halt("no_result")
        if name == "get_run_input":
            params = context_builder._parameters(meta["config"])
            values = {k: params[k] for k in FIELDS if k in params}
            if not values:
                raise Halt("no_data")
            fields = "，".join(f"{FIELDS[k][0]} {v} {FIELDS[k][1]}" for k, v in values.items())
            return values, "本次运行实际输入：" + fields + "。"
        if name != "get_tension_history":
            raise Halt("unavailable")
        ref = dict(kind="run", case_id=self.cid, revision_id=rev, run_id=rid)
        result = experience.inspect(service, dict(project=self.project, source=ref))["facts"]
        if result["sampling"] != "saved_frames":
            raise Halt("no_history")
        facts = {k: result[k] for k in ("frames", "sampling", "peak_N", "peak_s", "peak_frame_number", "final_N")}
        return facts, (f'在 {facts["frames"]} 个保存帧中，缆口最大张力为 {facts["peak_N"]} N，'
                       f'首次出现在 {facts["peak_s"]} s（第 {facts["peak_frame_number"]} 帧），'
                       f'末帧为 {facts["final_N"]} N。未保存的时间步可能有更高峰值。')

    def run(self, turn, current, access):
        deadline = time.monotonic() + SECONDS
        evidence, lines, seen = [], [], set()

        def stop(code, state="failed"):
            with turn.condition:
                if turn.state == "running":
                    turn.read_trace["stop"] = code
                    turn.finish(state, STOPS.get(code, "模型请求未通过只读核对。"))

        with turn.condition:
            if turn.state != "running":
                return
            turn.read_trace = dict(calls=0, reads=0, stop=None, steps=[], new_runs=0)
        timer = threading.Timer(SECONDS, stop, args=("timeout",))
        timer.start()
        try:
            names, menu = self.names, None
            if self.selected:
                names = [self.selected]
                turn.read_trace["candidates"] = [dict(names=names,group="selected")]
            elif self.discover:
                menu = self.catalog.groups
                first = self.catalog.search(self.data["request"], limit=3)
                names = first["names"]
                turn.read_trace["candidates"] = [first]
            for index in range(MAX_CALLS):
                turn.check()
                client = current()
                service, source, meta = self.verify(client, access)
                self._check_sources(evidence, service, source, meta)
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise Halt("timeout")
                with turn.condition:
                    turn.check()
                    turn.read_trace["calls"] = index + 1
                    turn.emit("phase_changed", phase="deciding")
                result = tool_protocol.propose(client, service, self.project, self.data["request"], names,
                    protocol=self.protocol, stream=self.data["stream"], timeout=min(45, remaining),
                    read_only=True, page=True, live=turn, observations=list(evidence), menu=menu,
                    memory=source.get("memory"))
                turn.check()
                service, bound, meta = self.verify(current(), access)
                if result["generation"] != source["generation"]:
                    raise Halt("stale")
                self._check_sources(evidence, service, bound, meta)
                decision = result["decision"]
                if self.selected and (decision["kind"]=="search" or decision.get("tool",self.selected)!=self.selected):
                    raise Halt("invalid_evidence")
                if self.discover and decision["kind"] == "search":
                    found = self.catalog.search(**decision["arguments"])
                    names = found["names"]
                    with turn.condition:
                        turn.check()
                        pages = turn.read_trace["candidates"]
                        if any(set(names)==set(p["names"]) for p in pages):
                            raise Halt("duplicate" if names else "not_found")
                        turn.read_trace["candidates"] = pages + [found]
                        turn.emit("phase_changed", phase="discovering")
                    continue
                if decision["kind"] == "clarify":
                    raise Halt("clarify")
                if decision["kind"] == "answer":
                    refs = [v.strip() for v in decision["text"].split(",")]
                    if not evidence or sorted(refs) != sorted(e["id"] for e in evidence):
                        raise Halt("invalid_evidence")
                    with turn.condition:
                        turn.check()
                        turn.read_trace.update(stop="answered", evidence=evidence)
                        turn.delta("\n".join(lines))
                        turn.finish("completed")
                    return
                if (decision["kind"] != "observe" or decision["effects"] != ["read"]
                        or decision["approval_required"] or decision["tool"] not in names):
                    raise Halt("unavailable")
                name, args = decision["tool"], decision["arguments"]
                key = fingerprint([name, args])
                if key in seen:
                    raise Halt("duplicate")
                if len(seen) >= MAX_READS:
                    raise Halt("limit")
                seen.add(key)
                eid = "E" + str(len(seen))
                with turn.condition:
                    turn.check()
                    trace = turn.read_trace
                    trace.update(reads=len(seen), steps=trace["steps"] + [dict(id=eid, tool=name, version=decision["version"])])
                    turn.emit("phase_changed", phase="observing", tool=name)
                facts, line = self._read(name, args, service, bound, meta)
                evidence.append(dict(id=eid, tool=name, arguments=args, facts=facts))
                lines.append(f"[{eid}] {line}")
            raise Halt("limit")
        except (Halt, tool_protocol.ProtocolError) as exc:
            stop(exc.code, "stopped" if exc.code in ("clarify", "no_result", "no_history", "no_task", "no_data",
                                                     "limit", "duplicate") else "failed")
        except Exception:
            stop("unavailable")
        finally:
            timer.cancel()

    def _check_sources(self, evidence, service, source, meta):
        for item in evidence:
            if item["tool"] == "search_knowledge":
                current, _ = self._read(item["tool"], item["arguments"], service, source, meta)
                if current != item["facts"]:
                    raise Halt("stale")
