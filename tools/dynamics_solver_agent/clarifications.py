"""Short-lived, non-executable questions for the structured tool router."""
from . import structured_edits
from .planner import PlanError


# A tool must opt in. In particular, a reply can never start, stop or retry a job.
SLOTS = {
    "update_parameters": {
        **{k: v for k, v in structured_edits.MISSING.items() if k != "name"},
        "parameter": "要修改的参数名", "value": "目标值和单位", "unit": "数值的单位",
    },
    "case.save_as": {k: structured_edits.MISSING[k] for k in ("name", "speed", "direction")},
    "case.rename": {"name": "工况的新名称"},
    "project.create": {"name": "新工程的名称"},
    "case.open": {"case": "要打开的工况名称"},
    "project.open": {"project": "要打开的工程名称"},
    "draft.inspect": {"parameter": "要查询的参数名", "section": "材料段号"},
}
MAX_REPLIES = 3


def instructions(tools, follow):
    options = {tool: list(slots) for tool, slots in SLOTS.items() if tool in tools}
    if not options:
        return ""
    prompt = ('\n已确定单一工具但缺少必要信息时，返回 {"tool":"工具完整编号","clarify":true,"missing":["缺项键"]}。'
              '只填真正缺少的项，不带 arguments。各工具允许的缺项：' +
              "；".join(tool + "=" + ",".join(keys) for tool, keys in options.items()))
    if follow:
        prompt += ('\n这是同一操作的补充回答。request 最后一行是用户的新回答，之前是原请求和已有补充。'
                   'missing 是上一轮的问题。合并全部明确条件，给出唯一原工具的完整 arguments，不能丢掉已给参数。'
                   '若仍不全只问剩余缺项。若取消、改变原目标、另提请求、要求执行或批准、前后矛盾，'
                   '只返回 {"cancel":true}，不能用回答替换原操作。')
    return prompt


def parse(reply, available, follow):
    if not isinstance(reply, dict):
        return
    if (set(reply) == {"tool", "arguments"} and reply["tool"] == "project.create"
            and reply["arguments"] == {"name": None} and reply["tool"] in available):
        return "project.create", ["name"]
    if reply.get("clarify") is not True or "missing" not in reply:
        return
    fields = reply["missing"]
    if (set(reply) - {"tool", "clarify", "missing"} or not isinstance(fields, list)
            or not 1 <= len(fields) <= 8 or not all(isinstance(f, str) for f in fields)):
        raise PlanError("补充问题格式无效，未执行操作。")
    # Older edit prompts did not include a tool. Ambiguous replies stay questions only.
    key = reply.get("tool")
    if "tool" not in reply:
        if follow:
            key = follow["tool"]
        elif set(fields) <= structured_edits.MISSING.keys():
            key = "case.save_as" if "name" in fields else "update_parameters"
    if (not isinstance(key, str) or key not in available or key not in SLOTS
            or not set(fields) <= SLOTS[key].keys()):
        raise PlanError("当前操作不支持这些补充项，未执行操作。")
    return key, list(dict.fromkeys(fields))


def check_answer(follow, tool, args, data):
    if not follow:
        return
    if tool != follow["tool"] or not isinstance(args, dict):
        raise PlanError("补充回答不能切换操作，请重新提出需求。")
    # A clarification about which parameter must not turn into a multi-field change.
    if "parameter" in follow["asked"]:
        fields = list(args.get("changes", {})) if tool == "update_parameters" else [args.get("field")]
        candidates = data.get("subject", {}).get("fields", [])
        if len(fields) != 1 or not fields[0] or (candidates and fields[0] not in candidates):
            raise PlanError("请从上一步的候选参数中明确选择一项。")
    if "name" in follow["asked"] and args.get("name") not in follow["answers"]:
        raise PlanError("名称必须来自补充回答，请重新明确名称。")
    if tool in ("update_parameters", "case.save_as"):
        changes = args.get("changes", {})
        required = {"direction": structured_edits.FLOW, "speed": structured_edits.FLOW,
                    "length": "geometry.line_length", "spacing": "geometry.ds"}
        if any(required[k] not in changes for k in follow["asked"] if k in required):
            raise PlanError("提议遗漏了刚补充的参数，请重新核对。")
