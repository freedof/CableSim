"""Public engineering queries. No model call, user file, execution grant or solver invocation."""
import math
import re
import subprocess

from . import capabilities, knowledge, parameter_dictionary as parameters, registry, search_rank, tool_policy
from .planner import PlanError

ELEMENTS = capabilities.ELEMENTS
CONDITIONS = capabilities.CONDITIONS
DETAILS = {"read_document": "search_knowledge", "get_case_details": "search_cases"}
TOOLS = {
    "get_parameter_schema": ("query", "route"),
    "get_capabilities": (*CONDITIONS, "topic"),
    "search_knowledge": ("query", "category", "limit"),
    "search_cases": (*CONDITIONS, "query", "require_copy", "limit", "hold_s", "current_mps", "ei", "platform"),
    "search_validation": (*CONDITIONS, "query", "limit", "metric", "hold_s", "current_mps", "ei", "platform"),
    **{name: ("search", "alias", "generation") for name in DETAILS},
}
# This qualification refers to the public special report, not the input it was derived from.
SPECIAL = "aa10621e9839f1bb3e5d1e034689ce3ab3590feca8f0c860f75d931c9faf17fb"
DICTIONARY_VERSION = 2


def _validate(tool, args):
    if not isinstance(tool, str) or tool not in TOOLS or not isinstance(args, dict) or set(args) - set(TOOLS[tool]):
        raise PlanError("未知的只读查询或参数")
    for key, value in args.items():
        if key == "search":
            if not isinstance(value, dict):
                raise PlanError("需要本次检索条件")
        elif key == "limit":
            if type(value) is not int or not 1 <= value <= 3:
                raise PlanError("一次只读查询最多三项")
        elif key in ("require_copy","platform"):
            if type(value) is not bool:
                raise PlanError("请用布尔值指定复制条件")
        elif key in ("hold_s","current_mps","ei"):
            if type(value) not in (float, int) or not 0 <= value <= 1e9:
                raise PlanError("停缆时长和来流速率需为非负数")
        elif (not isinstance(value, str) or not 1 <= len(value.strip()) <= 200
              or key in CONDITIONS and value not in CONDITIONS[key]
              or key == "route" and value not in ("line", "wet", "dry")):
            raise PlanError("查询条件无效")
    if tool in ("get_parameter_schema", "search_knowledge") and "query" not in args:
        raise PlanError("请提供检索词")
    if tool in DETAILS and set(args) != set(TOOLS[tool]):
        raise PlanError("请提供检索条件、版本及本轮别名")


def _response(tool, args, items=(), missing=(), conflicts=(), *, status=None, revision=None):
    status = status or ("conflict" if conflicts else "partial" if missing else "ok" if items else "no_match")
    result = dict(status=status, items=list(items), missing=list(missing), conflicts=list(conflicts))
    result["generation"] = registry.fingerprint([tool, args, revision, result])
    return result


def _documents(args, pin):
    data = knowledge.search(args["query"], browse=True, track_generation=True, pin=pin)
    items = []
    for row in data["items"]:
        if args.get("category", row["category"]) != row["category"]:
            continue
        items.append(dict(row, alias="K"+str(len(items)+1), conditions=row["section"],
                          match="已审核章节别名匹配"))
        if len(items) == args.get("limit", 3):
            break
    return _response("search_knowledge", args, items, data["unavailable"],
                     status="stale" if not items and data["unavailable"] else None,
                     revision=data.get("generation"))


def _conditions(args):
    return {k:v for k,v in args.items() if k in CONDITIONS}


def _mentioned(text):
    text = search_rank.normalize(text)
    rules = {
        "element": {"quadratic-rod": r"二次(?:曲线)?杆|二次单元|quadratic-rod",
                    "der-axial-bending": r"弯曲\s*der|der-axial-bending|der\s*弯曲",
                    "der-axial": r"纯轴向\s*der|der-axial(?!-bending)",
                    "centerline-lumped": "集中质量线|centerline-lumped"},
        "water": {"still": "静水|无来流|零流速", "uniform": "有流|有来流|非零来流|均匀来流|定常来流"},
        "operation": {"fixed": "固定长度|固定缆长|定长|不收放",
                      "round-trip": "往返|三放|三收|(?<!不)收放|连续回收|(?:放出|放缆).{0,24}(?:收回|回收|拉回|收缆)"},
        "bed": {"none": "无床|无海床|没有海床|不含海床|开阔水域", "flat": "平床|平坦海床|平面海床", "grid": "网格海床|坡面"},
    }
    result = {}
    rates = _rates(text)
    if rates:
        result["water"] = "uniform" if rates[0] else "still"
    for key, choices in rules.items():
        matches = [v for v, pattern in choices.items() if re.search(pattern, text.lower())]
        if len(matches) > 1 or matches and key in result and result[key]!=matches[0]:
            return None
        if matches:
            result[key] = matches[0]
    return result


def _holds(text):
    return {float(t) for t in re.findall(r"停(?:缆)?(?:时长|时间)?\s*为?\s*(\d+(?:\.\d+)?)\s*(?:s|秒)", text.lower())}


def _rates(text):
    rate = r"(\d+(?:\.\d+)?)\s*m/s"
    flow = r"(?:来流(?:速度)?|流速)"
    return [float(n) for pattern in (rate+r"\s*的?(?:均匀)?"+flow,flow+r"\s*为?\s*"+rate)
            for n in re.findall(pattern,text.lower())]


def _capabilities(args, digest):
    query = _conditions(args)
    topic = args.get("topic", "")
    if topic:
        matches = capabilities.match(topic)
        found = _mentioned(topic)
        if found is None:
            return _response("get_capabilities", args, missing=["请分别核对不同组合"])
        wet = "operation" in found or "element" in found and ("water" in found or "bed" in found)
        if len(matches) > 1 or (matches and wet and matches[0]["software"] != "unsupported"):
            return _response("get_capabilities", args, missing=["涉及多项能力，请分别核对"])
        if matches:
            record = matches[0]
            item = dict(record, alias="A1", conditions="软件能力范围", entry=capabilities.verdict(record),
                        summary=capabilities.statement(record))
            return _response("get_capabilities", args, [item], revision=capabilities.VERSION)
        if wet:
            query = found
    card = next((r for r in knowledge.search("单元选型", extensions=False)["items"] if "wet_cycle" in r), None)
    if not card or digest != parameters.REVIEWED:
        return _response("get_capabilities", args, status="stale", missing=["组合依据需重新核对"])
    if topic and not query:
        rows = knowledge.search(topic, extensions=False, ranked=False)
        subset = [dict(r,conditions=r["section"]) for r in rows["items"] if r["category"]=="项目模型"]
        return _response("get_capabilities", args, subset, rows["unavailable"], revision=digest)
    if not query:
        return _response("get_capabilities", args, [dict(card, conditions="基础单元概览")], revision=digest)
    extra = search_rank.extra_conditions(topic)
    rates, holds = set(_rates(topic)), _holds(topic)
    if extra is None or len(rates) > 1 or len(holds) > 1:
        return _response("get_capabilities", args, missing=["请分别核对不同的流速、停缆时长、刚度或平台条件"])
    specific = bool(extra or rates or holds or case_codes(topic))
    item, missing, conflicts = capabilities.wet_combination(
        query, card, lambda conditions: _cases("search_validation", dict(conditions, query=topic))["items"],
        specific=specific)
    return _response("get_capabilities", args, [item], missing, conflicts, revision=[digest,card])


def capability_check(data):
    """A scoped, read-only answer. No per-user state or execution is inferred here."""
    if not isinstance(data, dict):
        raise PlanError("请提供能力查询对象")
    if set(data) == {"request"}:
        text = data["request"]
        if not isinstance(text, str) or not 1 <= len(text.strip()) <= 200:
            raise PlanError("请用 1 至 200 字描述一个能力或工况组合")
        args = {"topic": text.strip()}
    elif set(data) == {"conditions"} and isinstance(data["conditions"], dict) and data["conditions"] and \
            set(data["conditions"]) <= CONDITIONS.keys():
        args = data["conditions"]
    else:
        raise PlanError("请指定一项能力或湿缆组合，不接受执行参数")
    result = query("get_capabilities", args)
    reply = dict(version=capabilities.VERSION, generation=result["generation"], outcome="unknown",
                 answer="目录没有足够依据，不能据此认定软件不支持。", handled=False)
    if result["status"] in ("unavailable", "stale"):
        reply.update(answer="能力依据不可用或已过期，请重新核对。", handled=True)
        return reply
    if result["missing"] and not result["items"]:
        reply.update(answer="；".join(result["missing"]), outcome="clarify", handled=True)
        return reply
    if len(result["items"]) != 1 or "software" not in result["items"][0]:
        if result["status"] == "no_match" and re.search("是否支持|是否兼容|软件支持|助手支持", args.get("topic", "")):
            reply["handled"] = True
        return reply
    row = result["items"][0]
    if row["id"] == "solver.wet":
        label = capabilities.verdict(row)
        if row["compatibility"] == "incompatible":
            outcome = "incompatible"
            reason = " ".join(result["conflicts"])
            if row["verification"] == "special_only":
                reason += " 仅有专项验证："+row["summary"]
        elif row["compatibility"] == "incomplete":
            outcome = "clarify"
            reason = "请补充："+"、".join(k for k in result["missing"] if k != "同条件验证记录")+"。"
        elif row["verification"] == "unverified":
            outcome = "unverified"
            reason = "没有查到同条件验证记录，不等于不支持或已证明可用。"
        else:
            outcome = "supported"
            reason = "仅在登记范围内有验证记录："+row["summary"]
        message = label+"。"+reason+" "+row["limits"]
    else:
        outcome = ("unsupported" if row["software"] == "unsupported" else
                   "not_connected" if row["agent"] == "not_connected" else "supported")
        message = row["title"]+"："+row["summary"]
    reply.update(outcome=outcome, capability=row, handled=True, answer=message)
    return reply


def _case(row):
    if row["entry"] == "special":
        if row["id"] != "f18.special" or row.get("digest") != SPECIAL:
            return None
        return dict(element="quadratic-rod", operation="round-trip", water="still", bed="none")
    facts = row.get("facts")
    if not facts or not row["usable"]:
        return None
    operation = "fixed"
    if "payout_m" in facts:
        operation = "round-trip" if facts["payout_m"] and facts["retrieval_m"] else "one-way"
    return dict(element=facts["element"], water="uniform" if any(facts["current"]) else "still",
                operation=operation,
                bed=facts["seabed"])


def case_codes(text):
    return list(dict.fromkeys(re.findall(r"(?<![a-z0-9])(?:f\d+|7b\.[a-z]+)(?![a-z0-9])", text.lower())))


def _cases(tool, args):
    query = args.get("query", "").lower().strip()
    verification = tool == "search_validation"
    if verification and args.get("metric", "saved_fairlead_peak") != "saved_fairlead_peak":
        return _response(tool, args, status="no_match", missing=["仅登记全程保存帧的缆口张力峰值"])
    mentioned = _mentioned(query)
    if mentioned is None or any(k in args and args[k]!=v for k,v in mentioned.items()):
        return _response(tool, args, conflicts=["请分别核对不同的工况条件"])
    conditions = {**mentioned, **_conditions(args)}
    extra = search_rank.extra_conditions(query)
    if extra is None or any(k in args and args[k]!=v for k,v in extra.items()):
        return _response(tool,args,conflicts=["请分别核对不同刚度或平台条件"])
    extra.update({k:args[k] for k in ("ei","platform") if k in args})
    rates = set(_rates(query))
    durations = _holds(query)
    if "current_mps" in args:
        rates.add(args["current_mps"])
    if "hold_s" in args:
        durations.add(args["hold_s"])
    if len(rates)>1 or len(durations)>1:
        return _response(tool,args,conflicts=["请分别检索不同流速或时长"])
    speed, hold = next(iter(rates),None), next(iter(durations),None)
    if speed is not None and conditions.get("water") and (conditions["water"]=="still") != (speed==0):
        return _response(tool,args,conflicts=["来流速率与水环境条件冲突"])
    specified = case_codes(query)
    ranked, invalid, records = [], [], []
    for spec in registry.catalog():
        if specified and not any(spec["id"]==code or spec["id"].startswith(code+".") for code in specified):
            continue
        row = registry.reference(spec["id"])
        actual = _case(row)
        records.append((row,actual))
    order = (search_rank.case_order(query,[row for row,actual in records if actual])
             if not verification and not specified else {})
    for row,actual in records:
        hits = [w for w in row["aliases"] if w in query]
        named = query and (query in row["title"].lower() or query == row["id"])
        if query and not hits and not named and not mentioned and not durations and not specified and not extra and row["id"] not in order:
            continue
        if actual is None:
            invalid.append(row["title"]+" 输入、附件或验证依据待复核")
            continue
        differs = [f"用户查询的 {key} 为 {v}，算例中的 {key} 为 {actual[key]}" for key,v in conditions.items() if actual[key]!=v]
        facts = row.get("facts", {})
        for key,value in extra.items():
            if facts.get(key)!=value:
                label = "弯曲刚度 EI" if key=="ei" else "平台给定运动"
                differs.append(f"用户查询的{label}为 {value}，算例记录为 {facts.get(key, '未核实')}")
        if hold is not None and not any(end-start==hold for start,end in facts.get("holds_s",[])):
            differs.append(f"用户查询停缆 {hold:g} s，公开算例没有对应停缆时长的记录")
        if speed is not None:
            actual_speed = math.hypot(*facts["current"]) if facts else 0
            if not math.isclose(actual_speed,speed,rel_tol=1e-12):
                differs.append(f"用户查询的来流速率为 {speed:g} m/s；公开算例「{row['title']}」的来流速率为 {actual_speed:g} m/s。")
        if args.get("require_copy") and not row["usable"]:
            differs.append("专项程序不可直接复制")
        proof = row.get("evidence")
        if verification and (not proof or differs):
            continue
        item = dict(title=row["title"], source="公共参考算例 "+row["title"], version=row["version"],
                    entry=row["entry"], conditions=actual, conflicts=differs, copyable=row["usable"] and not differs,
                    summary=row["note"], assets_required=len(row["assets"]), facts=facts,
                    limits="仅为公共参考算例，非本次运行；重新建模需独立校验和审批。" if proof else "仅专项，不提供可复制输入。")
        if proof:
            item["saved_fairlead_peak"] = dict(peak_N=proof["peak_N"], time_s=proof["peak_s"],
                                                samples=proof["frames"], window="全程保存帧，不代表逐步峰值")
        ranked.append(((bool(differs), not named, order.get(row["id"],100), "element" in conditions and conditions["element"]!=actual["element"],
                        len(differs), -len(hits), row["id"]), item, row["digest"]))
    chosen = sorted(ranked)[:args.get("limit", 3)]
    items = [dict(item,alias="C"+str(i)) for i,(_,item,_) in enumerate(chosen,1)]
    conflicts = (["没有完全匹配的算例，逐项差异见候选"] if items and all(i["conflicts"] for i in items) else [])
    return _response(tool, args, items, invalid, conflicts, status="stale" if invalid and not items else None,
                     revision=[digest for _,_,digest in chosen])


def _lookup(tool, arguments, pin=None):
    _validate(tool, arguments)
    args = arguments
    if tool=="get_capabilities" and "topic" in args and _conditions(args):
        raise PlanError("主题概览和组合核对应分别查询")
    if tool in DETAILS:
        prior = _lookup(DETAILS[tool], args["search"], pin)
        if prior["generation"] != args["generation"]:
            return _response(tool, args, status="stale", missing=["原有检索已失效，请重新查询"])
        items = [i for i in prior["items"] if i["alias"] == args["alias"]]
        if not items:
            raise PlanError("只能读取本次候选的别名")
        return _response(tool, args, items, conflicts=items[0].get("conflicts", []))
    try:
        if tool == "search_knowledge":
            return _documents(args,pin)
        if tool in ("search_cases","search_validation"):
            return _cases(tool,args)
        digest = parameters.revision()
        if tool == "get_capabilities":
            return _capabilities(args,digest)
        if digest != parameters.REVIEWED:
            return _response(tool,args,status="stale",missing=["字段契约变化，请重新核对"])
        rows, missing, conflicts = parameters.search(args["query"],args.get("route"),digest)
        items = [dict(row,alias="P"+str(i)) for i,row in enumerate(rows,1)]
        return _response(tool,args,items,missing,conflicts,revision=digest)
    except (OSError, KeyError, ValueError, TypeError, PlanError, subprocess.SubprocessError):
        return _response(tool,args,status="unavailable",missing=["当前公共资料不可用"])


def query(tool, arguments, *, pin=None):
    """Bind the compact list to the full records. Re-check before expanding one alias."""
    result = _lookup(tool, arguments, pin)
    if tool in DETAILS.values():
        detail = {"facts", "saved_fairlead_peak", "wet_cycle", "wet_fixed"}
        result["items"] = [{k:v for k,v in row.items() if k not in detail} for row in result["items"]]
    return result


def _case_summary(item):
    """Keep verified inputs together so an abbreviated note cannot hide combined conditions."""
    facts = item.get("facts")
    if not facts:
        return item["summary"]
    current = math.hypot(*facts["current"])
    water = f"来流速率 {current:g} m/s" if current else "静水"
    platform = "给定平台运动" if facts["platform"] else "未指定平台运动"
    motion = (f'放出 {facts["payout_m"]:g} m、收回 {facts["retrieval_m"]:g} m'
              if "payout_m" in facts else "定长")
    return f"同一算例输入：{platform}，{water}，{motion}。{item['summary']}"


def preview_card(question):
    """Only deterministic, single-lookup public advice; never a follow-up model call."""
    if len(question) <= 200 and capabilities.match(question) and re.search(
            r"支持|(?:能|可以).{0,60}吗|能否|是否|接入", question):
        decision = capability_check(dict(request=question))
        if "capability" in decision:
            row = decision["capability"]
            return dict(category="软件能力", title=row["title"], source=row["source"], section=row["title"],
                        summary=decision["answer"], limits=capabilities.BOUNDARY, version=capabilities.VERSION), []
    try:
        term = parameters.topic(question, parameters.revision())
    except (OSError, ValueError, PlanError, subprocess.SubprocessError):
        return None, ["参数字典待复核"]
    category = "参数字典"
    if term:
        result = query("get_parameter_schema", {"query":term})
    elif tool_policy.asks_for_example(question) or re.search(r"参考算例|可复制的算例|[Ff](?:02|05|18).{0,12}(?:算例|复制|峰值)", question):
        category = "参考算例"
        if len(question)>200:
            return None, ["请缩短查询条件后分别核对算例"]
        result = _lookup("search_cases", {"query":question, "limit":1})
    else:
        conditions = _mentioned(question)
        if not conditions or "operation" not in conditions or not (
                "element" in conditions or re.search("贴床|海床",question)):
            return None, []
        category = "组合核对"
        if len(question) > 200:
            return None, ["请缩短条件后分别核对组合"]
        result = query("get_capabilities", {"topic":question})
    if not result["items"] or result["missing"] and category == "参数字典":
        return None, result["missing"]
    item = result["items"][0]
    limits = [item["limits"], *result["conflicts"], *item.get("conflicts", [])]
    if result["missing"]:
        limits.append("尚需核对：" + "、".join(result["missing"]))
    if category == "参数字典":
        summary = f'{item["path"]}，{item["unit"]}。{item["summary"]}。适用：'+"、".join(item["conditions"].values())
        limits.append("默认规则不是当前输入值；可填写不等于允许助手修改。")
    elif category == "组合核对":
        summary = item["entry"]+"。"+item["summary"]
    else:
        summary = _case_summary(item) + (" 该输入可复制，仍须核对差异。" if item["copyable"] else " 不可直接用作本工况副本。")
        if "峰值" in question and "saved_fairlead_peak" in item and not item["conflicts"]:
            peak = item["saved_fairlead_peak"]
            summary += f' 参考缆口张力峰值 {peak["peak_N"]} N，时刻 {peak["time_s"]} s，{peak["window"]}。'
    return dict(category=category,title=item["title"],source=item["source"],
                section=item.get("path",item["title"]),summary=summary,limits=" ".join(limits),
                version=item.get("version",DICTIONARY_VERSION)), []
