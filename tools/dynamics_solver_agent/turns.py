"""Bounded, process-local planning turns. No write tools and no automatic retries."""
import socket
import threading
import time
import uuid
from dynamics_solver_backend.events import envelope, stream_id
from dynamics_solver_backend.storage import Conflict, checked_id
from . import context_builder as context
from . import decision, knowledge, retrieval, source_view, tool_policy, modeling_intent
from .planner import PROMPT_REVISION, PlanError
from .registry import fingerprint, skill_for_tool

TTL = 600
CAPACITY = 128


class Snapshot:
    def __init__(self, owner, data, model, access, previous=None, selected=None):
        self.selected = selected
        self.owner = owner
        self.previous = previous
        self.project = data.get("project")
        self.created = time.monotonic()
        self.id = uuid.uuid4().hex
        self.data = data
        self.knowledge_generation = None
        self.built = self.build(access)
        self.knowledge_generation = self.built.get("knowledge_generation")
        self.digest = fingerprint(self.built)
        self.check_model(model)

    def build(self, access):
        data = dict(self.data)
        if "modeling" in data:
            return modeling_intent.build(data, access, selected=self.selected)
        view = data.pop("source_view",0)
        if type(view) is not int or view not in (0,1):
            raise PlanError("不支持的资料展示版本")
        lookup = data.pop("retrieval",False)
        if type(lookup) is not bool:
            raise PlanError("补查开关必须是布尔值")
        if "batch" in data:
            from . import batch_workflow
            return batch_workflow.build(data,access)
        if "review" in data:
            if (set(data) != {"project","request","review","mode","stream","version"} or not self.project
                    or not isinstance(data["review"],dict) or data["mode"]!="answer" or type(data["stream"]) is not bool
                    or not isinstance(data["request"],str) or not 1<=len(data["request"].strip())<=2000):
                raise PlanError("结果分析仅用于独立只读问答")
            facts = access(self.project, review=data["review"])
            skills = [skill_for_tool(facts["query"].get("tool","review_tension"))]
            outbound = dict(request=data["request"],scope="check",phase="问答",available_tools=[],allowed_actions=[],
                            software=knowledge.software(),basis=dict(context.skill_basis(skills),assessment=facts))
            return dict(outbound=outbound, skills=skills, reference=None, copy=False, review=True)
        if "task" in data:
            if (set(data) != {"project", "request", "task", "mode", "stream", "version"}
                    or not isinstance(data["task"], dict) or data["mode"] != "answer" or not isinstance(data["stream"], bool)
                    or not isinstance(data["request"], str) or not 1 <= len(data["request"].strip()) <= 2000):
                raise PlanError("恢复任务仅支持只读答疑，不能混入草稿、计划或其他上下文")
            facts = access(self.project, task=data["task"])
            outbound = dict(request=data["request"], scope="check", phase="任务问答", available_tools=[], allowed_actions=[],
                            software=knowledge.software(),basis=dict(skills=[], task=facts))
            return dict(outbound=outbound, skills=[], reference=None, copy=False, task=data["task"])
        refs = data.pop("memories", None)
        notes = data.pop("page_notes", None)
        mentions = data.pop("mentions", None)
        choice = data.pop("recall", None)
        goal = data.pop("goal", None)
        built = context.build(data, access(self.project), previous=self.previous, pin=self.knowledge_generation,
                              result_reference=bool(mentions or refs or choice or goal),
                              knowledge_only=self.selected=="search_knowledge")
        if goal is not None:
            if (not isinstance(goal, dict) or not self.project or
                    (goal.get("parent") is not None and not isinstance(goal["parent"],str))):
                raise PlanError("请先选定峰值验收的工程")
            previous = access(self.project, goal_parent=goal.get("parent"))
            decision.bind(built, goal, previous)
        if choice is not None:
            if data["mode"] != "answer" or any(v is not None for v in (refs,notes,mentions,built.get("reference"))):
                raise PlanError("检索资料仅用于只读问答，本轮请勿混用手选资料或参考算例")
            built["outbound"]["basis"]["memory"] = access(self.project, recall=(data["request"],choice))
            built["recall"] = True
        if mentions is not None:
            built["outbound"]["basis"]["mentions"] = access(self.project, mentions=mentions)
            built["mentions"] = mentions
        if refs is not None:
            built["outbound"]["basis"]["memory"] = access(self.project, refs)
            built["memories"] = refs
        if notes is not None:
            if data["mode"] != "answer":
                raise PlanError("本页临时摘要仅用于只读答疑")
            memory = built["outbound"]["basis"].setdefault("memory", {})
            memory["page_notes"] = access(self.project, page_notes=notes)
            built["page_notes"] = True
        if (lookup and data.get("context") is None and
                all(v is None for v in (goal,refs,notes,mentions,choice))):
            offer = retrieval.offer(built)
            if (view and (offer or built["outbound"]["basis"].get("knowledge") or built.get("unavailable"))
                    and not built.get("reference") and not built.get("clarification")
                    and built["outbound"].get("intent") in ("guide","ordinal")
                    and built["outbound"]["phase"]=="问答" and not built["outbound"]["available_tools"]):
                built["source_view"] = view
            if offer:
                built["retrieval"] = offer
        return built

    def authorize(self, access):
        if self.built.get("modeling"):
            if access(self.project, modeling=self.data["source"])!=self.built["grant"]:
                raise PlanError("工程权限已变化，请重新规划")
            return
        if "task" in self.built:
            return access(self.project, task_id=self.built["task"]["task_id"])
        return access(self.project)

    def check_model(self, model):
        if model.version != self.data.get("version"):
            raise PlanError("模型配置已改变，请刷新助手后重试")

    def verify(self, model, access):
        self.check_model(model)
        if time.monotonic()-self.created > TTL:
            raise PlanError("摘要已过期，请重新预览")
        if fingerprint(self.build(access)) != self.digest:
            raise PlanError("资料、技能、基准输入或工程权限已变化，请重新预览")


class Turn:
    def __init__(self, snapshot, request_id):
        self.id = uuid.uuid4().hex
        self.request_id = request_id
        self.snapshot = snapshot
        self.condition = threading.Condition()
        self.events = []
        self.state = "running"
        self.body = ""
        self.pending = ""
        self.error = ""
        self.plan = None
        self.read_trace = None
        self.pilot_trace = None
        self.bound_plan = False
        self.proposals = 0
        self.sock = None
        self.research = retrieval.Session(snapshot) if snapshot.built.get("retrieval") else None
        self.sources = None
        if snapshot.built.get("source_view"):
            cards = source_view.initial(snapshot.built)
            self.sources = dict(version=1,phase="started",mode=snapshot.built.get("search_mode"),
                                initial=len(cards),categories=list(dict.fromkeys(c["category"] for c in cards)),steps=[])
        self.emit("turn_started")

    def emit(self,event,**payload):
        with self.condition:
            if self.sources and event=="phase_changed":
                self.sources["phase"] = payload["phase"]
            self.events.append(envelope("turn",self.id,len(self.events)+1,event,"agent",payload))
            self.condition.notify_all()

    def report_lookup(self):
        with self.condition:
            if self.sources and self.state=="running":
                self.sources["steps"] = source_view.progress(self.research)
                self.emit("evidence_found",steps=self.sources["steps"])

    def public(self):
        with self.condition:
            result = dict(turn_id=self.id,stream_id=stream_id("turn",self.id),cursor=len(self.events),
                          state=self.state,text=self.body,error=self.error,plan=self.plan)
            if self.read_trace is not None:
                result["read_loop"] = dict(self.read_trace)
            if self.pilot_trace is not None:
                result["pilot"] = dict(self.pilot_trace)
            if self.sources:
                result["source_view"] = dict(self.sources,question=self.snapshot.data["request"])
            if self.research:
                if self.state=="awaiting_evidence":
                    result["evidence"] = self.research.pending
                if self.state=="completed":
                    result["research"] = dict(decisions=self.research.decisions,queries=len(self.research.results),
                                              cards=self.research.cards())
            return result

    def check(self):
        if self.state != "running":
            raise PlanError("生成已结束")

    def discard_pilot(self):
        # Background records have a separate, persistent approve/reject path.
        with self.condition:
            if not self.pilot_trace or self.state != "completed" or self.pilot_trace.get("submitted"):
                raise PlanError("该提议不可放弃，请核对原任务")
            if self.bound_plan:
                raise PlanError("请在后台计划中拒绝")
            self.plan = None
            self.pilot_trace["discarded"] = True

    def attach(self, conn):
        with self.condition:
            self.check()
            self.sock = conn.sock

    def delta(self,text):
        with self.condition:
            self.check()
            if len(self.body)+len(self.pending)+len(text)>16000 or len(self.events)>512:
                raise PlanError("回复过长，生成已停止")
            # Revocable evidence needs a final source check before any text reaches SSE.
            if self.snapshot.knowledge_generation or self.research or self.sources:
                self.pending += text
                return
            self.body += text
            if text:
                self.emit("text_delta",text=text)

    def finish(self,state,error=""):
        with self.condition:
            if self.state not in ("running","awaiting_evidence"):
                return
            self.state,self.error = state,error
            if self.read_trace is not None and state == "stopped" and not self.read_trace["stop"]:
                self.read_trace["stop"] = "user_stopped"
            if self.sources:
                self.sources["phase"] = state
            self.pending = ""
            self.emit("turn_finished",state=state)
            if self.sock and state != "completed":
                try:
                    self.sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
            self.sock=None

    def resume(self,data,current,access):
        if set(data)!={"approved","digest"} or type(data["approved"]) is not bool or not self.research:
            raise PlanError("需要本轮补充资料的明确确认")
        with self.condition:
            if self.state!="awaiting_evidence" or data["digest"]!=self.research.pending["digest"]:
                raise Conflict("资料确认已变更或已处理")
            self.snapshot.verify(current(),access)
            self.research.verify()
            self.research.accept(data["approved"])
            self.state="running"
            if self.sources:
                self.sources["approval"] = data["approved"]
                self.emit("phase_changed",phase="researching")
        threading.Thread(target=self.run,args=(current,access),daemon=True).start()

    def run(self, current, access):
        if "read_loop" in self.snapshot.built or "pilot" in self.snapshot.built:
            return self.snapshot.run(self, current, access)
        model = current()
        if not model.lock.acquire(blocking=False):
            self.finish("failed","规划服务繁忙，请稍后重试")
            return
        remaining = self.research.remaining if self.research else 50
        end = time.monotonic()+remaining
        deadline = threading.Timer(remaining,self.finish,args=("failed","模型响应超时"))
        waiting = False
        deadline.start()
        try:
            snap = self.snapshot
            snap.verify(model,access)
            if "clarification" in snap.built:
                self.delta(snap.built["clarification"])
                self.finish("completed")
                return
            text = snap.data["mode"]=="answer" or snap.built["outbound"]["phase"]=="问答"
            if self.research:
                message = self.research.run(self,model,current,access,end)
                self.research.recheck(self,current,access)
                if message is None:
                    waiting = True
                    return
                if message:
                    self.delta(message)
                if not self.pending.strip():
                    raise PlanError("未收到模型正文")
                plan = None
            elif "goal" in snap.built["outbound"]:
                self.emit("phase_changed",phase="generating")
                plan = decision.propose(self, model, lambda: snap.verify(current(),access))
            elif snap.built.get("modeling"):
                self.emit("phase_changed",phase="generating")
                prompt = modeling_intent.case_currents.PROMPT if snap.built["modeling"]=="case" else modeling_intent.PROMPT
                if snap.built.get("structured"):
                    prompt = modeling_intent.modeling_arguments.PROMPT
                raw = model._chat(prompt, snap.built["outbound"], live=self,
                                  streaming=snap.data["stream"], timeout=45)
                self.check()
                self.emit("phase_changed",phase="checking")
                plan = modeling_intent.check(raw,snap.built)
            else:
                self.emit("phase_changed",phase="generating")
                raw = model._complete(snap.built["outbound"],live=self,text=text,streaming=snap.data["stream"])
                self.check()
                self.emit("phase_changed",phase="checking")
                if text and not (self.pending or self.body).strip():
                    raise PlanError("未收到模型正文")
                plan = None if text else context.check_plan(raw,snap.built)
            snap.verify(current(),access)
            with self.condition:
                self.check()
                if self.pending:
                    if self.sources:
                        self.pending, details = source_view.finalize(self.pending, snap.built, self.research)
                        self.sources.update(details)
                        self.emit("sources_verified",count=len(details["cards"]),fallback=bool(details["warning"]),
                                  warning_code=details["warning_code"], supplements=details["supplements"])
                    self.body = self.pending
                    self.emit("text_delta",text=self.body)
                if plan and "question" in plan:
                    self.body = plan["question"]
                elif plan:
                    self.plan = plan
                    self.emit("plan_ready",plan_id=self.id,count=len(plan["steps"]))
                self.finish("completed")
        except PlanError as exc:
            self.finish("failed",str(exc))
        except Exception:
            # Neither upstream bodies nor connection details are safe UI messages.
            self.finish("failed","模型连接中断、来源失效或响应格式不正确，请核对后重试")
        finally:
            deadline.cancel()
            model.lock.release()
            if waiting:
                deadline.join()
                with self.condition:
                    if self.state=="running":
                        self.sock=None
                        self.research.remaining = end-time.monotonic()
                        self.state="awaiting_evidence"
                        self.emit("phase_changed",phase="awaiting_evidence")


class Store:
    def __init__(self):
        self.lock = threading.Lock()
        self.snapshots = {}
        self.turns = {}

    def _expire(self):
        now = time.monotonic()
        for ref,snapshot in list(self.snapshots.items()):
            if now-snapshot.created > TTL:
                del self.snapshots[ref]
        for ref,turn in list(self.turns.items()):
            if turn.snapshot.id not in self.snapshots:
                del self.turns[ref]

    def _previous_list(self, owner, ref, data):
        if not isinstance(ref,str):
            return None
        with self.lock:
            self._expire()
            turn = self.turns.get(ref)
        if not turn or turn.snapshot.owner!=owner or turn.snapshot.project!=data.get("project"):
            return None
        with turn.condition:
            prior = turn.snapshot
            if (turn.state!="completed" or turn.plan or prior.data["version"]!=data.get("version")
                    or not any(s["id"]=="element-selection" for s in prior.built["skills"])):
                return None
            directory = prior.built["outbound"].get("software")
            order = knowledge.listed_elements(turn.body,directory)
            return dict(directory=directory,order=order,revisions=prior.built["catalog_revisions"]) if order else None

    def preview(self, owner, data, model, access, *, selected=None):
        data = dict(data)
        ref = data.pop("previous_turn",None)
        previous = None
        if ref and tool_policy.standalone(data.get("request")) and tool_policy.ORDINAL.search(data["request"]):
            previous = self._previous_list(owner,ref,data)
        snap = Snapshot(owner,data,model,access,previous,selected)
        return self._register(snap, PROMPT_REVISION)

    def preview_readonly(self, owner, data, model, access, protocol, *, discover=False, selected=None):
        from . import read_loop
        return self._register(read_loop.ReadSnapshot(owner, data, model, access, protocol, discover,
                                                    selected=selected), read_loop.REVISION)

    def preview_pilot(self, owner, data, model, access, *, selected=None, arguments=None):
        from . import pilot
        return self._register(pilot.Proposal(owner, data, model, access, selected=selected, arguments=arguments), pilot.VERSION)

    def _register(self, snap, revision):
        with self.lock:
            self._expire()
            if len(self.snapshots)>=CAPACITY:
                raise PlanError("预览过多，请稍后再试")
            self.snapshots[snap.id]=snap
        preview = dict(snapshot_id=snap.id,prompt_revision=revision,**snap.built)
        preview.pop("knowledge_generation", None)
        return preview

    def create(self, owner, data, current, access):
        if set(data)!={"snapshot_id","request_id"}:
            raise PlanError("请指定摘要和唯一请求号")
        rid = checked_id(data["request_id"])
        with self.lock:
            self._expire()
            snap = self.snapshots.get(checked_id(data["snapshot_id"]))
            if not snap or snap.owner!=owner:
                raise PlanError("摘要不存在或已过期，请重新预览")
        # Check the selected versions before acknowledging the turn, outside the cache lock.
        if any(k in snap.built for k in ("memories","page_notes","mentions","task","recall","review","knowledge_generation","retrieval","read_loop","pilot")):
            snap.verify(current(), access)
        with self.lock:
            if self.snapshots.get(snap.id) is not snap:
                raise PlanError("摘要已过期，请重新预览")
            for other in self.turns.values():
                if other.snapshot is snap or (other.snapshot.owner==owner and other.snapshot.project==snap.project
                                               and other.request_id==rid):
                    if other.snapshot is not snap or other.request_id!=rid:
                        raise Conflict("本轮请求已使用，请重新预览")
                    snap.authorize(access)
                    return other
            if not current().endpoint:
                raise PlanError("尚未配置模型")
            turn=Turn(snap,rid)
            self.turns[turn.id]=turn
        threading.Thread(target=turn.run,args=(current,access),daemon=True).start()
        return turn

    def get(self, owner, turn_id, access):
        with self.lock:
            self._expire()
            turn=self.turns.get(turn_id)
        if not turn or turn.snapshot.owner!=owner:
            raise FileNotFoundError("回复不可用、已过期或服务已重启")
        turn.snapshot.authorize(access)
        return turn
