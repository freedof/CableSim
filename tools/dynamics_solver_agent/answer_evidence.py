"""Separate search filters from statements supported by public evidence."""
import re

from . import answer_completeness


def flow_distribution(request):
    """A speed alone does not describe the spatial distribution of the current."""
    if re.search(r"(?:非(?!零)|不|未|无须|无需|不限|是否|没)[^，。；？\n]{0,8}均匀", request):
        return False
    return bool(re.search(r"均匀(?:定常|稳定|恒定)?(?:水流|来流|流场|流)|(?:流场|来流)均匀", request))


def answer_conditions(ctx, filters):
    # _mentioned maps any nonzero flow to the catalog's uniform-flow route.
    # Never feed that internal substitution back as a user requirement.
    result = dict(filters)
    if result.get("water") == "uniform" and not flow_distribution(ctx["request"]):
        del result["water"]
    if ctx.get("subject"):
        result.pop("element", None)  # previous selection is separately labeled in subject
    return result


SCOPES = {
    "理论推导": "物理关系和成立条件，不是软件输入要求",
    "项目模型": "已描述的计算方法，不推演未记录的切换过程、时间或算法细节",
    "参数字典": "字段定义与默认规则，不是当前取值，也不能据此推断软件会自动计算其他量",
    "专项算例": "专项结果，不能证明正式入口支持",
    "参考算例": "仅为该例条件及结果",
    "组合核对": "按单元、入口及工况核对适用范围",
}


def instructions(ctx):
    """Only fixed policy text and validated source numbers may enter the system role."""
    cards = ctx["basis"]["knowledge"]
    research = ctx.get("research", {})
    primary = set()
    if research.get("direct"):
        for obs in research.get("observations", []):
            if obs.get("tool") in ("search_validation", "search_cases"):
                primary.update(obs.get("aliases", []))
    groups = {}
    for card in cards:
        key = card.get("alias", "").rpartition(" ")[2]
        if not re.fullmatch(r"K[1-9][0-9]*", key):
            continue
        scope = ("指定算例的首要依据，只证明该例实际条件和记录" if key in primary
                 else SCOPES.get(card.get("category"), "限该资料明确记载的内容"))
        groups.setdefault(scope, []).append(key)
    rules = "；".join("、".join(keys) + "：" + scope for scope, keys in groups.items())
    msg = (" 逐句检查事实归属，只回答所问及必要限制，不附带未问的操作建议、猜测或旁支结论。"
           "开头结论必须与后文条件一致。资料只列出部分事实时，不能推断这些是唯一原因、差异或共同点。"
           "理论公式里的量不一定是必须填写的字段；不具备完整模型不等于毫无相关能力。"
           "本轮依据分工：" + rules + "。")
    if primary:
        msg += (" request 是问题原文；research.conditions 是提取的部分条件。"
                "只用指定算例作答，算例独有的流场分布、海床等只能列作算例事实，不说所有条件均匹配。"
                "分清用户给出的条件和算例实际条件，不能把有流或给出流速解释成用户要求均匀流。"
                "只报告能核实的匹配或冲突，未给出的其他条件不能判为相同。")
    elif cards[0].get("category") == "参数字典":
        msg += " 查询默认值或单位时，只给字段、表单路径、默认值、单位、取值约束和必要限制，不扩展物理用途。"
    elif cards[0].get("category") == "理论推导":
        msg += (" 保留原式的向量、大小和方向区别，不能把向量直接等同于其大小。"
                "未给正负方向时不要自行指定；能用已有关系说明时不额外推导。")
    elif "wet_cycle" in cards[0]:
        msg += (" 问某项能力时仅比较该能力及直接相关的限制，不罗列无关的材料、收放或其他共同特性。"
                "只有问到单元分类或选型时才展开类型清单。")
    for kind in answer_completeness.requirements(ctx):
        msg += " 发送前核对：" + answer_completeness.INSTRUCTIONS[kind]
    return msg


def misattributed_condition(text, request, filters):
    """Flag explicit attribution, not the case description or a statement of uncertainty."""
    unsupported = []
    if filters.get("water") == "uniform" and not flow_distribution(request):
        unsupported.append(r"(?<![非不])均匀(?:定常|稳定|恒定)?(?:水流|来流|流场|流)")
    if "bed" not in filters and not re.search("床|海底|开阔水域", request):
        unsupported.append(r"无海床|无床|平坦海床|网格海床")
    if not unsupported:
        return False
    for sentence in re.split(r"[。；！？\n]", text):
        for claim in re.finditer("|".join(unsupported), sentence):
            before, after = sentence[:claim.start()], sentence[claim.end():]
            clause = re.split(r"[，,]", before)[-1]
            if re.search(r"未|没有|没说|并非|不能|不要求|不代表|不一定|无法|不等于|不需要", clause):
                continue
            label = re.search(r"用户(?:要验证的|指定的|给出的|要求的)?条件[:：]([^:：]*)$", before)
            if label and not re.search(r"算例|记录|参考|未|没有|不要求|不指定", label[1]):
                return True
            if re.search(r"(?:用户|你|您)(?:明确)?(?:指定|要求|给定|提供|要验证)(?:的条件|的是|的)?[:：]?"
                         r"(?:(?:来流|流速)?(?:为)?[0-9.]+m/s(?:的)?)?$", before):
                return True
            if re.search(r"^(?:[、，,及与和][^；。]{1,16})?(?:等|[一二三四五六\d]项)?条件(?:均|都|全部)(?:已)?匹配", after):
                return True
    return False
