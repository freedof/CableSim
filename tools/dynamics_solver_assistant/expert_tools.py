"""Scoped, read-only access to the workbench's reviewed engineering sources."""
from collections import OrderedDict
from copy import deepcopy

from dynamics_solver_agent import capabilities, knowledge_queries as knowledge, operation_guard, registry
from dynamics_solver_agent.planner import PlanError

from . import blank_tools
from .modeling import check
from .workbench_mcp import select, tool


TEXT = dict(type="string", minLength=1, maxLength=200)
FILTERS = {k: dict(type="string", enum=list(values)) for k, values in knowledge.CONDITIONS.items()}
CASES = dict(**FILTERS, query=TEXT, limit=dict(type="integer", minimum=1, maximum=3),
             platform=dict(type="boolean"),
             **{k: dict(type="number", minimum=0) for k in ("hold_s", "current_mps", "ei")})
TOOLS = [
    tool("search_knowledge", "查工程助手的专业知识、物理原理、单元选型和适用范围。用简短主题检索。",
         ["query"], query=TEXT, category=TEXT, limit=CASES["limit"]),
    tool("get_parameter_schema", "解释工作台参数时查询定义、单位和软件计算规则，读取 limits。"
         "一次查询一个名称或路径，例如 质量离散、分布力、弹簧原长、Cd_n、Ca_n、line.damping_per_length。"
         "不是当前值。",
         ["query"], query=TEXT, route=dict(enum=["line","wet","dry"])),
    tool("get_capabilities", "核对软件能力。请求执行未支持的物理模型时只填 unsupported_id，由工作台说明上限和可行对照。"
         "其余资料问题用 topic 或组合筛选，不要混用。",
         unsupported_id=dict(type="string",enum=sorted(capabilities.UNSUPPORTED),
                             description="；".join(f"{k}={v[0]}" for k,v in capabilities.UNSUPPORTED.items())),
         topic=TEXT, **FILTERS),
    tool("search_cases", "查公共参考算例库，不是个人工况。可用编号 F02 等或物理条件筛选。"
         "复制时传 require_copy=true。需详细参数或峰值时继续 read_source。",
         **CASES, require_copy=dict(type="boolean")),
    tool("search_validation", "查公共算例的验证记录，只有保存帧的缆口张力峰值，不能当成自己的结果。",
         **CASES, metric=TEXT),
    tool("read_source", "展开此前检索的专业章节或公共参考算例，返回已核验的参数与记录。",
         ["ref"], ref=TEXT),
    tool("propose_page_reference", "提议将可复制的公共参考算例原样导入当前工程的新草稿。"
         "ref 必须来自 search_cases，name 为新工况名；不覆盖、不保存或计算。",
         ["ref","name"], ref=TEXT, name=dict(type="string",minLength=1,maxLength=80)),
]
COPY = TOOLS[-1].name
TOOLS[-1].annotations.readOnlyHint = TOOLS[-1].annotations.idempotentHint = False
READS = {t.name for t in TOOLS[:-1]}


def reviewed_limit(args, english=False):
    """The model selects a capability, never the alternative or a substitute command."""
    key = args.get("unsupported_id")
    check(set(args)=={"unsupported_id"} and isinstance(key,str) and key in capabilities.UNSUPPORTED,
          "请单独指定能力清单中的未支持项。")
    row = capabilities.catalog()[key]
    check(row["software"]=="unsupported", "能力状态已变化，请重新核对。")
    if english:
        if key=="solver.platform_feedback":
            return row, ("The solver does not support two-way vessel-cable dynamics. The tow point follows "
                         "prescribed motion. A spring or damper cannot supply vessel inertia or free the tow point. "
                         "A separate one-way analysis can use an externally supplied trajectory to compute the "
                         "cable response. No input was changed and no run was submitted.")
        return row, ("This capability is not supported. No substitute model was selected, no input was "
                     "changed and no run was submitted.")
    note = ("拖点运动是输入。弹簧和阻尼不能代替船体质量，也不能使给定运动的拖点改由缆力驱动。"
            if key=="solver.platform_feedback" else "")
    alternative = operation_guard.ALTERNATIVES.get(key)
    answer = f"当前不支持「{row['title']}」。{row['limits']}{note}"
    if alternative:
        answer += "\n\n"+alternative
    return row, answer+"\n\n未修改工况，未提交计算。"


class Sources:
    """References belong to one authenticated chat, never to the process-wide catalog."""
    def __init__(self):
        self.refs = OrderedDict()
        self.serial = 0
        self.citations = []

    def pin(self, prefix, data):
        self.serial += 1
        key = prefix + str(self.serial)
        self.refs[key] = deepcopy(data)
        if len(self.refs) > 128:
            self.refs.popitem(last=False)
        return key

    def cite(self, row):
        card = select(row, "source", "title", "version", "section", "ref")
        if card not in self.citations:
            self.citations.append(card)

    def detail(self, ref):
        entry = self.refs.get(ref) if isinstance(ref, str) else None
        check(entry and entry["kind"] in knowledge.DETAILS, "请重新检索本对话的资料，不能使用其他引用。")
        result = knowledge.query(entry["kind"], entry["args"])
        check(len(result["items"]) == 1, "原资料已变化或不可用，请重新检索。")
        row = result["items"][0]
        row.pop("alias", None)
        row["ref"] = ref
        self.cite(row)
        return result

    def query(self, name, args):
        if name == "read_source":
            result = self.detail(args["ref"])
        else:
            result = knowledge.query(name, args)
            for row in result["items"]:
                alias = row.pop("alias", None)
                if name in knowledge.DETAILS.values():
                    kind = "get_case_details" if name == "search_cases" else "read_document"
                    params = dict(search=args, generation=result["generation"], alias=alias)
                    row["ref"] = self.pin(alias[0], dict(kind=kind, args=params))
                self.cite(row)
        return select(result, "status", "items", "missing", "conflicts")


def copy_reference(bridge, args):
    check(set(args) == {"name","ref"}, "请指定参考算例和新工况名。")
    plan = blank_tools.start(bridge, dict(name=args["name"], target="page"))
    try:
        row = bridge.sources.detail(args["ref"])["items"][0]
        check(row.get("copyable") and not row.get("conflicts"), "该资料不能复制或条件不符，未替换为相近算例。")
        matches = [r for r in registry.catalog() if (r["title"],r["version"]) == (row["title"],row["version"])]
        check(len(matches) == 1, "算例版本不唯一，请重新检索。")
        ref = registry.reference(matches[0]["id"])
        check(ref["usable"] and ref["facts"] == row["facts"], "基准已变化，请重新检索。")
        candidate = registry.preview(ref["id"], ref["digest"], {})
    except (PlanError, OSError, ValueError, KeyError):
        check(False, "无法核实参考输入和附件，未生成草稿。")
    # Only the browser receives the actual candidate, not the model-facing command.
    plan.update(action=COPY, reference=select(candidate, "config", "files"), source_digest=ref["digest"])
    plan["preview"].update(reference=select(row,"title","version","assets_required","summary"),
                           page_command=dict(id="reference.copy", args=dict(name=args["name"])))
    return plan
