"""Public, turn-scoped evidence. Never interpret the model's text as a source record."""
import re

from . import answer_completeness, answer_evidence

CATEGORIES = {
    "search_validation": "同条件验证", "search_cases": "参考算例", "get_case_details": "算例详情",
    "get_capabilities": "功能与适用条件", "search_knowledge": "知识库", "read_document": "章节核对",
    "get_parameter_schema": "参数字典",
}
CITATION = re.compile(r"(?<![a-zA-Z0-9_])K[0-9]+(?![a-zA-Z0-9_])")
FORCE = re.compile(r"(?<![\d.])([-+]?\d+(?:\.\d+)?)\s*(?:N(?![a-zA-Z/·])|牛顿|牛)")
TIME = re.compile(r"(?<![\d.])([-+]?\d+(?:\.\d+)?)\s*(?:s(?![a-zA-Z])|秒)")
NEGATED = re.compile(r"(?:不|未|无|不能|不可|无法|并非|没有|不足以|并不|尚未)(?:据此|直接|由此)?(?:判定|认定|证明|表明|说明|确认|推断|认为|代表|等于|算作|视为)?(?:该|此|同条件|所问工况|该组合|二次杆|与之)?$")


def _asserts(text, pattern):
    # Only guard explicit claims. "不能证明正式入口支持" is not a positive claim.
    return any(not NEGATED.search(text[:m.start()]) and not text[m.end():].startswith(("吗","？","?"))
               for m in re.finditer(pattern,text))


def initial(built):
    cards = built["outbound"]["basis"].get("knowledge", [])
    versions = built.get("knowledge_revisions", {})
    return [dict(card, version=versions.get(card["alias"])) for card in cards]


def progress(session):
    # Only report categories and counts, including while waiting for supplemental approval.
    steps = []
    for result in session.results:
        steps.append(dict(label=CATEGORIES[result.call["tool"]], count=len(result.cards),
                          status=result.status, gaps=len(result.missing)))
    return steps


def _check(text, cards, session, facts):
    if set(CITATION.findall(text)) - {row["key"] for row in cards}:
        return "unknown_source", "回答引用了本轮未提供的编号。"
    plain = text.replace("**", "").replace(" ", "")
    if session and session.offer.get("direct") and answer_evidence.misattributed_condition(
            plain, session.ctx["request"], session.offer["conditions"]):
        return "case_attribution", "回答把参考算例的条件当成了用户要求。"
    if any(c.get("section") == "environment.water.rho" for c in cards):
        if _asserts(plain, r"(?:软件|求解器|系统)(?:会|可)?(?:根据|按|用)?水密度自动(?:重算|计算|换算)(?:缆的)?湿重|"
                           r"(?:在本软件中|本软件中|求解器中)(?:水密度|rho)(?:会|可|将)?(?:用于|参与)湿重(?:的)?计算"):
            return "parameter_derivation", "工程等效模式中水密度和湿重独立输入；只有保留实心圆换算关系时工作台才联动更新湿重。"
    if session and session.offer.get("direct") == "case_difference":
        if (any(FORCE.search(s) and ("峰" in s or "最大张力" in s) for s in re.split("[。；\n]",plain))
                or _asserts(plain,r"已(?:经)?(?:通过|验证|复现)|完全匹配|条件一致")):
            return "case_conflict", "算例条件不同，不能确认所问工况的验证结果。"
    if any(c["summary"].startswith("明确拒绝") for c in cards):
        if _asserts(plain,r"正式入口(?:已|可以|能够|可)?(?:支持|运行|完成)|已通过正式验证"):
            return "entry_conflict", "回答与正式入口的适用限制冲突。"
    if session and session.offer.get("direct") == "verified_case" and len(facts)==1:
        fact = facts[0]
        for sentence in re.split(r"[。；\n，,]",text.replace("**","")):
            if "峰" not in sentence and "最大张力" not in sentence:
                continue
            if any(float(v)!=fact["peak_N"] for v in FORCE.findall(sentence)):
                return "peak_value", "回答的峰值与登记的保存帧数据不一致。"
            if any(float(v)!=fact["time_s"] for v in TIME.findall(sentence)):
                return "peak_time", "回答的峰时与登记的保存帧数据不一致。"
    return "", ""


def finalize(text, built, session):
    cards = initial(built)
    facts = []
    gaps = list(built.get("unavailable", []))
    if session:
        for card in session.cards():
            # Join only collected, authorized cards. Preview candidates are not citations.
            record = next(meta for result in session.results
                          for item,meta in zip(result.cards,result.metadata)
                          if dict(item,alias=card["alias"]) == card)
            cards.append(dict(card, version=record.get("version")))
            if record.get("saved_fairlead_peak"):
                facts.append(dict(record["saved_fairlead_peak"],key=card["alias"].split()[-1]))
        if session.refused:
            gaps.append("已拒绝补充资料，未发送新增内容")
        for result, observation in zip(session.results,session.observations):
            if observation["unmatched_conditions"]:
                gaps.append("补查条件与原问题不完全一致")
            gaps.extend(result.missing)
            gaps.extend(result.conflicts)
        if any(r.status=="no_match" and r.call["tool"]=="search_validation" for r in session.results):
            gaps.append("未找到同条件验证记录")
    for card in cards:
        card["key"] = card["alias"].split()[-1]
    reason, warning = _check(text, cards, session, facts)
    supplements = []
    if not warning and not session:
        text, supplements, warning = answer_completeness.complete(text, built["outbound"])
        if warning:
            reason = "completeness_conflict"
    if warning:
        text = warning + ("以下仅列出本轮资料摘要：" if cards else "暂无可核实资料。")
        text += "".join(f'\n\n[{c["key"]}] {c["summary"]}\n{c["limits"]}' for c in cards)
    mentioned = set(CITATION.findall(text))
    for card in cards:
        card["cited"] = card["key"] in mentioned
    return text, dict(cards=cards, facts=facts, gaps=list(dict.fromkeys(gaps)), warning=warning,
                      warning_code=reason, supplements=supplements)
