"""Turn-local goals. Only the workbench can supply evidence or an approval handle."""
from . import workspace_tools
from .modeling import Blocked, check
from .workbench_mcp import select, tool


MODES = ("status", "recover", "track")
COPY_READS = ("draft","versions","cases")
RETRY = "retry_preview"
COPY = "propose_page_copy"
TOOL = tool("resolve_outcome", "仅在有 completion_contract 时，先选本轮目标。自动回读或生成待审卡，不批准。"
            "核对原件和副本来流选 saved_flows；核对副本尺寸选 draft；重试并先看原因选 retry_preview；"
            "只看原因不重试选 status；其他问题选 other 再按常规处理。", ["goal"],
            goal=dict(type="string",enum=["saved_flows",*COPY_READS,*MODES,RETRY,"other"]),direct=workspace_tools.DIRECT,
            step=dict(type="integer",minimum=1,description="仅重试时填写用户指定项号；唯一失败项可省略。"))
TOOL.annotations.readOnlyHint = TOOL.annotations.idempotentHint = False


class Contract:
    def __init__(self, page, pair):
        self.task = page.get("attached_task_id")
        self.project = page.get("project_id")
        self.pair = pair
        self.goals = (["saved_flows",*COPY_READS] if pair else []) + ([*MODES,RETRY] if self.task else [])
        self.goal = None
        self.step = None
        self.receipt = None
        self.reason = None

    def describe(self):
        data = dict(tool=TOOL.name, goals=self.goals+["other"])
        if self.pair:
            data.update(original=self.pair[0]["case_name"],copy=self.pair[1]["case_name"],save_as_tool=COPY,
                        versions="副本版本清单用 versions，必须查保存历史，不能从计算任务或当前版本推断。")
        return data

    def invoke(self, bridge, name, args, dispatch):
        try:
            # Looking up the base is an intermediate step when saving another copy.
            # Only the real preview (never the readout) can satisfy this operation.
            if self.pair and name==COPY and self.goal in (None,"other",*COPY_READS,"saved_flows"):
                check(not bridge.pending and (self.goal in (None,"other") or
                                              self.receipt and self.receipt["state"]=="verified"),
                      "无法核实另存基准或已有待审操作。")
                self.goal = "copy_preview"
                self.receipt = None
                return self._record(bridge,dispatch(name,args))
            if (self.pair and name=="workspace_list" and self.goal in (None,"other")
                    and args.get("kind") in COPY_READS and not bridge.pending):
                self.goal = args["kind"]
                return self._record(bridge,dispatch(name,args))
            if not self.goal and name=="workspace_list" and args.get("kind") in ("cases","versions","projects","templates"):
                self.goal = "other"
            if self.goal == "other" and name not in (TOOL.name, "attached_task", workspace_tools.RETRY):
                return dispatch(name,args)
            check(name==TOOL.name,"先调用 resolve_outcome 选择本轮目标，工具会直接返回所需凭证。")
            check(not self.goal and not bridge.pending,"本轮目标已确定，不能重复或改换操作。")
            check(not bridge.stopped and bridge.active(),"请重新核对登录授权。")
            goal = args.get("goal")
            check(goal in self.goals+["other"] and set(args)<={"goal","step"},"目标不适用于本轮页面。")
            check("step" not in args or (goal==RETRY and type(args["step"]) is int and args["step"]>0),
                  "仅重试时可指定从 1 开始的项号。")
            self.goal, self.step = goal, args.get("step")
            if goal=="other":
                return dict(state="unscoped",next="按常规工具处理其他问题；缺信息时先追问。")
            if goal=="saved_flows":
                result = dispatch("workspace_list",dict(kind="flows",names=[r["case_name"] for r in self.pair]))
            elif goal in COPY_READS:
                result = dispatch("workspace_list",dict(kind=goal))
            elif goal in MODES:
                result = dispatch("attached_task",dict(mode=goal))
            else:
                result = dispatch(workspace_tools.RETRY,{} if self.step is None else dict(step=self.step))
            return self._record(bridge,result)
        except Blocked as exc:
            return dict(state="blocked",reason=str(exc))

    def _record(self, bridge, result):
        if result.get("state")=="blocked":
            self.receipt = dict(goal=self.goal,state="blocked")
            self.reason = result["reason"]
            return result
        self.receipt = self.verify(bridge)
        if not self.receipt:
            bridge.pending = None
            bridge.readouts.clear()
            raise Blocked("未核实本轮目标或工况版本，请刷新后重新核对。")
        return result

    def verify(self, bridge):
        # Never accept a model-supplied revision, task ID, ticket, or textual claim.
        goal = self.goal
        if goal=="copy_preview":
            card = bridge.review()
            if not card or card["action"]!=COPY:
                return
            v, base = card["preview"], self.pair[1]
            if (v["project"]["project_id"]==self.project and v["case"]["case_id"]==base["case_id"]
                    and v["base_revision"]==base["revision_id"] and v["page_command"]["id"]=="copy"):
                return dict(goal=goal,state="awaiting_approval",**select(base,"project_id","case_id","revision_id"))
            return
        if goal==RETRY:
            card = bridge.review()
            if not card or card["action"]!=workspace_tools.RETRY:
                return
            v = card["preview"]
            s = v["retry"]
            if (v["task_id"]==self.task and v["project"]["project_id"]==self.project
                    and s["status"] in ("failed","timed_out") and s.get("attempt_no")
                    and self.step in (None,s["number"]) and s.get("run_id") and s.get("revision_id")):
                return dict(goal=goal,state="awaiting_approval",task_id=self.task,project_id=self.project,
                            **select(s,"number","attempt_no","revision_id","run_id"))
            return
        if len(bridge.readouts)!=1 or bridge.pending:
            return
        row, = bridge.readouts
        proof = dict(goal=goal,state="verified",project_id=self.project)
        if goal=="saved_flows" and row["kind"]=="flows":
            refs = [select(r,"case_id","revision_id") for r in row["items"]]
            if refs==[select(r,"case_id","revision_id") for r in self.pair]:
                return dict(proof,versions=refs)
        elif goal in COPY_READS and row["kind"]==goal:
            base = self.pair[1]
            if goal=="versions":
                if row.get("case_id")!=base["case_id"] or not any(
                        r["revision_id"]==base["revision_id"] for r in row["items"]):
                    return
                return dict(proof,case_id=base["case_id"],revision_id=base["revision_id"],count=row["total"])
            if goal=="cases":
                return dict(proof,count=len(row["items"]))
            if len(row["items"])==1 and row["items"][0]["name"]==base["case_name"]:
                return dict(proof,case_id=base["case_id"])
        elif goal in MODES and row["kind"]=="task" and row["task_id"]==self.task and row["mode"]==goal:
            return dict(proof,task_id=self.task)

    def finish(self, bridge, result, corrected):
        if self.goal=="other":
            return
        proof = self.receipt
        if proof and proof["state"]!="blocked" and proof!=self.verify(bridge):
            proof = None
        if not proof or proof["state"]=="blocked":
            bridge.pending = None
            bridge.readouts.clear()
            result["answer"] = self.reason or "缺少可核对的版本或任务凭证，未完成本次操作。请核对当前页面后再试。"
        elif self.goal=="copy_preview":
            result["answer"] = "已准备另存预览。请核对副本名称与参数，确认前不会保存或计算。"
        elif proof["state"]=="awaiting_approval":
            result["answer"] = f"第 {proof['number']} 项尚未重试。请核对下方的失败原因和原始输入，再决定是否批准。"
        elif self.goal=="saved_flows":
            # The two signed vectors and their versions are rendered from readouts.
            result["answer"] = "以下是原工况和副本各自保存的来流，未比较其他参数。"
        elif self.goal=="versions":
            total = proof["count"]
            result["answer"] = f"当前工况有 {total} 个已保存版本。" + ("以下显示最近 50 个。" if total>50 else "")
        result["completion"] = dict(proof or dict(goal=self.goal,state="incomplete"), corrections=int(corrected))


def copy_pair(source, receipt, page):
    """Approval authorizes the browser only. Wait for a different saved case to be open."""
    if not source or receipt.get("action")!=COPY or receipt.get("state")!="accepted":
        return
    command = receipt.get("page_command",{})
    if (command.get("id")=="copy" and command["args"]["name"]==page.get("case_name")
            and source["project_id"]==page.get("project_id") and source.get("revision_id")
            and page.get("revision_id") and page["case_id"]!=source["case_id"]):
        return [select(p,"project_id","case_name","case_id","revision_id") for p in (source,page)]


def for_page(page, previous, approved_copy, pair):
    if approved_copy:
        pair = copy_pair(previous,approved_copy,page)
    if pair and any(page.get(k)!=v for k,v in pair[1].items()):
        pair = None
    if pair or page.get("attached_task_id"):
        return Contract(page,pair)
