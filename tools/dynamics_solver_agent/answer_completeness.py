"""Bounded completeness checks for the primary, already approved public card."""
import re


INSTRUCTIONS = {
    "field": "给出完整配置路径和表单各级名称，使用资料中的当前面板名，勿缩写。",
    "variants": "列举基础类型时明确区分本构变体，说明是否另算一种基础单元。",
    "threshold": "区分实际值和上限。若允许取等，回答是否必然相等时用“不一定等于”，不能断言“不等于”。"
                 "说明恰好等于、超过上限时各怎样，勿混同重新进入该状态的条件。",
}
# These delimiters are produced by the dictionary and the reviewed workflow cards.
MENU = re.compile(r"[^。；，（）\n]+?(?: → [^。；，（）\n]+)+")
PATH = re.compile(r"[a-z_][a-z0-9_]*(?:\[\])?(?:\.[a-z_][a-z0-9_]*(?:\[\])?)+")


def requirements(ctx):
    """Never look up new material or apply a secondary hit to an unrelated question."""
    cards = ctx.get("basis", {}).get("knowledge", [])
    if not cards or ctx.get("research") or ctx.get("subject") or ctx.get("intent") != "guide":
        return {}
    card = cards[0]
    question = ctx.get("request", "")
    if card.get("category") == "参数字典":
        path = card.get("section", "")
        summary = card["summary"]
        menu = MENU.search(summary)
        if menu and PATH.fullmatch(path) and summary.startswith(path + "，"):
            return {"field": (summary.split("。", 1)[0], menu[0])}
    if card.get("category") != "项目模型" or card.get("source") != "架构设计":
        return {}
    if "wet_cycle" in card and re.search(r"单元|模型|类型|选型", question) and re.search(
            r"哪些|几种|种类|列举|介绍|单元类型|单元选型|分别|列出|对比|区别", question):
        for clause in card["limits"].split("。"):
            if "变体" in clause and "基础" in clause:
                return {"variants": (clause,)}
    if re.search(r"静摩擦|粘着|黏着|起滑|摩擦上限", question):
        for clause in card["limits"].split("。"):
            if "粘着" in clause and "等于上限" in clause and "超过上限" in clause:
                return {"threshold": (clause,)}
    for clause in card["summary"].split("。"):
        menu = MENU.match(clause)
        if menu:
            path = PATH.search(clause, menu.end())
            if path and (menu[0].split(" → ")[-1] in question or path[0] in question):
                return {"field": (path[0], menu[0])}
    return {}


def _has_unit(text, unit):
    if not unit or unit == "无量纲":
        return True
    unit = re.sub(r"^(?:三维表?|数表|表) ", "", unit).replace(" ", "")
    if unit == "步":
        return bool(re.search(r"接受.*步|步数|按步|单位[:：为]?步|[0-9]步", text))
    # A field such as geometry.ds contains both 'm' and 's'. Neither is a unit.
    if unit.isascii() or "·" in unit or "³" in unit or "²" in unit:
        token = r"(?<![A-Za-z_./·])" + re.escape(unit) + r"(?![A-Za-z_²³/·^])"
        return bool(re.search(token, text))
    return unit in text


def _present(kind, parts, plain):
    if kind == "field":
        path, menu = parts
        labels = re.split(r"\s*→\s*", menu)
        location = r"[^。；\n]{0,12}".join(re.escape(label) for label in labels)
        field, _, unit = path.partition("，")
        return field in plain and bool(re.search(location, plain)) and _has_unit(plain, unit)
    if kind == "variants":
        return (bool(re.search(r"变体|抗压|bilinear", plain)) and
                bool(re.search(r"不另|不再单|不单|不是新|不算|不增加|不计入|并非新|不构成新|不属于新", plain)))
    return (bool(re.search(r"等于上限|达到上限|不超过|小于等于|≤|<=", plain))
            and bool(re.search(r"仍可|仍能|仍然|仍粘着|保持粘着|维持粘着|可以粘着|可维持|可保持|不必然滑", plain))
            and bool(re.search(r"(?<![不未])(?:超过|超出|大于)|(?<!-)>", plain)))


def _conflict(kind, parts, plain):
    if kind == "field":
        # Do not put a correct menu underneath an explicitly different panel name.
        panel, *tail = [s.replace(" ", "") for s in parts[1].split(" → ")]
        arrow = r"(?:→|->|/|>)"
        suffix = arrow.join(map(re.escape, tail))
        for m in re.finditer(r"([\w]+)" + arrow + suffix, plain):
            if not m[1].endswith(panel) and not re.search(r"不是|而非|旧版|原来", m[1]):
                return "回答中的面板名称与当前表单不符。"
    if kind == "variants" and re.search(
            r"(?:抗压变体|bilinear)(?:是|算作|属于|为)(?:新的|第[五5]种)基础(?:单元|类型|模型)", plain):
        return "回答把本构变体另算成了基础单元。"
    if kind == "threshold":
        for clause in re.split(r"[。；，\n]", plain):
            if re.search(r"并非|不是|不能说|不意味着|不代表", clause):
                continue
            # An unconditional exclusion of equality contradicts an inclusive bound,
            # even when a later sentence correctly describes the threshold.
            if re.fullmatch(r"(?:在?已?[粘黏]着(?:状态)?[时下]?)?(?:实际)?静摩擦力"
                            r"(?:的大小)?(?:一定|必然|始终|绝对)?"
                            r"(?:不等于|不能等于|严格小于)(?:其|静摩擦力?)?上限[！!]*", clause):
                return "回答排除了已粘着节点恰好达到静摩擦上限的情形。"
            if re.search(r"(?<![不未非])(?:等于|达到)(?:静摩擦(?:力)?)?上限(?:时)?(?:就|即|必然|一定|立刻|立即)"
                         r"(?:会|转为|进入|发生|开始)?(?:滑动|滑移|起滑)", clause):
                return "已粘着节点的保持条件与回答冲突。"
    return ""


def complete(text, ctx):
    """Only append short, cited excerpts; a detected contradiction must take priority."""
    required = requirements(ctx)
    if not required:
        return text, [], ""
    key = ctx["basis"]["knowledge"][0]["alias"].split()[-1]
    if not re.fullmatch(r"K[1-9][0-9]*", key):
        return text, [], ""
    plain = re.sub(r"[ \t*]", "", text)
    added = []
    for kind, parts in required.items():
        conflict = _conflict(kind, parts, plain)
        if conflict:
            return text, [], conflict
        if _present(kind, parts, plain):
            continue
        quote = "，".join(parts)
        if len(quote) <= 240 and len(text) + len(quote) + 32 <= 16000:
            text += f"\n\n资料补充 [{key}]：{quote}。"
            added.append(dict(kind=kind, source=key))
    return text, added, ""
