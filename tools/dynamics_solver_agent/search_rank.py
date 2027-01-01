"""Rank already authorized public records. Similarity never decides physical compatibility."""
from collections import Counter
import math
import os
import re

from . import semantic

# Short topic descriptions for indexing only. Never returned as an answer or a source.
TOPICS = {
    "axial": "一段缆绳被拉长时拉力有多大，放松以后还有张力吗",
    "bending": "线缆为什么会抵抗弯折，转角与弯曲力有什么关系",
    "inertia": "在水里加速拖缆时为什么比在空气中更费劲，周围水的惯性",
    "drag": "绳子在水中移动受到的水流阻力，横向与纵向有什么不同",
    "weight": "缆绳浸入水里后重量怎么变化，绳子会往下沉还是浮起来",
    "contact": "缆绳落到海底后为什么会进入地面以下，海床怎样向上支撑它",
    "friction": "线缆贴着海底时怎样才能拖动，何时开始滑动或停住",
    "fairlead": "船转动时缆绳连接点的位置和速度怎样变化，缆会对船施加多大的力",
    "transport": "从绞车送出或卷回绳子时质量和动量如何变化",
    "material-options": "缆绳松了会被压短还是会鼓起来，能不能承受压力，如何选择质量分配",
    "integrators": "计算过程采用哪种积分器，多少步保存一帧结果",
    "integration": "为什么要把力分成两类，哪些部分隐式求解",
    "step": "时间间隔影响计算稳定和捕捉快速波动的精度吗",
    "loads": "浮力套、浮筒绑在缆绳上或距缆口固定，如何在一段缆上施加随材料移动的分布力",
    "boundaries": "如何指定缆端随时间运动或固定，怎样设置海床",
    "elements": "哪类单元能表示缆绳内部弯曲，几种模型各有什么用途",
    "rod": "二次曲线杆各位置的拉伸和张力如何求，静水试验有哪些",
    "solver-scope": "这个软件能模拟什么水下线缆工况",
}
CASE_TOPICS = {
    "7b.current": "固定长度的缆绳在稳定水流下拖曳",
    "7b.flat": "平坦海底的摩擦，缆绳触底后是否打滑",
    "7b.slope": "倾斜的海底，缆绳与带坡度的海床地形接触",
    "7b.loads": "缆绳末端向下施加集中力，中间有向上的浮力段，载荷随时间变化",
    "f05.heave": "船上下运动带动连接点，同时在均匀流中放缆再收回",
    "f02.uniform-current.hold-3": "固定缆口，湿缆先放出，停一段时间再收回，末端持续牵引",
    "f18.special": "静止水中的二次曲线缆绳，解除末端拉力再回收的专项验证",
}
TOKEN = re.compile(r"[a-z0-9]+(?:[._-][a-z0-9]+)*|[\u4e00-\u9fff]+")
STOP = set("如何 什么 怎样 可以 是否 哪些 为什么 怎么 这个 一下 介绍 支持 计算 结果 当前 软件".split())
LIMIT = 10


def mode():
    default = "hybrid" if os.environ.get("WORKBENCH_EMBEDDING_DIR") else "lexical"
    name = os.environ.get("WORKBENCH_SEARCH_MODE", default)
    return name if name in ("alias","lexical","hybrid") else "lexical"


def normalize(text):
    return (text.lower().replace("放线","放缆").replace("收线","收缆")
            .replace("导缆器","导缆口").replace("水不动","静水").replace("无来流","静水")
            .replace("不收放","定长").replace("固定缆长","定长"))


def extra_conditions(text):
    values = {float(n) for n in re.findall(r"(?<![a-z0-9_])ei\s*(?:=|＝|为)\s*(\d+(?:\.\d+)?(?:e[-+]?\d+)?)",text.lower())}
    if len(values)>1 or any(v>1e9 for v in values):
        return None
    result = {"ei":values.pop()} if values else {}
    if re.search(r"(?:(?<!有)没有|不含|不带|(?<!有)无)(?:平台|船体|船只)(?:上下)?(?:运动|升沉|起伏)",text):
        result["platform"] = False
    elif re.search(r"(?:平台|船只|船体|船舶)(?:上下)?(?:运动|升沉|起伏)",text):
        result["platform"] = True
    return result


def _tokens(text):
    for word in TOKEN.findall(normalize(text)):
        if word.isascii():
            yield word
        else:
            for i in range(len(word)-1):
                pair = word[i:i+2]
                if pair not in STOP:
                    yield pair


def document(item):
    title = item["title"]
    body = item.get("summary",item.get("note",""))
    hint = TOPICS.get(item["id"], "") if "book" in item else ""
    if item.get("entry"):
        hint = CASE_TOPICS.get(item["id"],"")
    return dict(id=item["id"], version=item["version"], text=title+"。"+(hint or body),
                full=" ".join([title,title,*item["aliases"],body,item.get("limits","")]))


def _fulltext(query, docs):
    # The reviewed collection is small. Build frequencies after filtering out revoked records.
    words = set(_tokens(query))
    counts = {d["id"]:Counter(_tokens(d["full"])) for d in docs}
    avg = sum(sum(row.values()) for row in counts.values()) / len(counts) or 1
    df = Counter(word for row in counts.values() for word in words.intersection(row))
    result = {}
    for key, row in counts.items():
        hits = sorted(words.intersection(row))
        if not hits:
            continue
        if len(hits)==1 and not hits[0].isascii() and len(words)>2:
            continue
        k = 1.2 * (0.25 + 0.75 * sum(row.values())/avg)
        result[key] = sum(math.log(1+(len(counts)-df[w]+0.5)/(df[w]+0.5))*row[w]*2.2/(row[w]+k)
                          for w in hits)
    floor = max(result.values(),default=0) * 0.35
    return {key:value for key,value in result.items() if value>=floor}


def case_order(query, rows):
    if not query or not rows or mode() == "alias":
        return {}
    text = normalize(query)
    hits = {r["id"]:sum(len(w) for w in r["aliases"] if w in text) for r in rows}
    aliases = _top({key:n for key,n in hits.items() if n})
    order, _ = rank(query, rows, aliases)
    return {key:position for position,key in enumerate(order)}


def _top(scores):
    return sorted(scores, key=lambda key:(-scores[key],key))[:LIMIT]


def rank(query, items, aliases, *, exact=()):
    """Fuse ordered lists, not raw score scales. Strong direct matches are reserved first."""
    mode_name = mode()
    if not items or not query or mode_name=="alias":
        return aliases, "alias"
    docs = [document(row) for row in items]
    lists = [aliases[:LIMIT], _top(_fulltext(query, docs))]
    route = "lexical"
    if mode_name=="hybrid" and re.search("[\u4e00-\u9fff]",query):
        try:
            vector = semantic.scores(query,docs)
            cutoff = max(0.51, max(vector.values())-0.06)
            lists.append([key for key in _top(vector) if vector[key]>=cutoff])
            route = "hybrid"
        except Exception:
            # A local optional runtime can fail to import, open its files or execute inference.
            route = "fallback"
    totals = Counter()
    for group in lists:
        for position, key in enumerate(group,1):
            totals[key] += 1/(60+position)
    ranked = sorted(totals,key=lambda key:(-totals[key],key))
    allowed = {doc["id"] for doc in docs}
    return [key for key in dict.fromkeys([*exact,*ranked]) if key in allowed],route
