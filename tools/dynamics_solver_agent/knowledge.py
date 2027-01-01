"""Reviewed engineering summaries only. A changed source section needs a new review."""
import re

from . import publications, registry, search_rank
from .planner import PlanError
from dynamics_solver_backend import storage

ROOT = registry.ROOT.parents[1]
BOOKS = {
    "imex": ("理论推导", "拖曳缆 IMEX 求解器推导", "docs/拖曳缆IMEX求解器推导.md"),
    "architecture": ("项目模型", "架构设计", "docs/architecture.md"),
    "rod": ("专项算例", "静水三放三收：六次换网格的累计影响",
            "work/dynamics_solver_cpp/cases/f18_wet_pair/three.md"),
}


def _sections(path):
    text = registry._read(ROOT, path).decode("utf-8-sig").replace("\r\n", "\n")
    return {part.split("\n",1)[0][3:]: storage.digest(part.strip().encode())
            for part in re.split(r"(?=^#{1,2} )",text,flags=re.M) if part.startswith("## ")}


def _catalog():
    try:
        rows = registry._index(registry.ROOT / "theory", "catalog.json")
        for row in rows:
            if (row["book"] not in BOOKS or type(row["version"]) is not int or row["version"] < 1
                    or not isinstance(row["aliases"],list) or not row["aliases"]
                    or not all(isinstance(s,str) and s.strip() for s in row["aliases"])
                    or not all(isinstance(row[k],str) and row[k].strip()
                               for k in ("title","section","summary","limits","sha256"))):
                raise PlanError("知识目录不完整")
        return rows
    except (OSError, ValueError, KeyError, TypeError, PlanError):
        return []


def _valid_elements(row):
    """Only expose complete reviewed records keyed by a registered base element."""
    models = row.get("models")
    if (not isinstance(models,list) or not 1 <= len(models) <= 12
            or any(not isinstance(m,dict) or set(m)!={"id","name"} or not isinstance(m["id"],str)
                   or not re.fullmatch(r"[a-z][a-z0-9-]{0,47}",m["id"])
                   or not isinstance(m["name"],str) or not 1<=len(m["name"])<=32
                   or m["id"] not in row["summary"] or m["name"] not in row["summary"]
                   for m in models)):
        return False
    ids = {m["id"] for m in models}
    cycle, fixed = row.get("wet_cycle"), row.get("wet_fixed")
    if (len(ids)!=len(models) or not isinstance(cycle,dict) or set(cycle)!=ids
            or not isinstance(fixed,dict) or not fixed or not set(fixed)<=ids):
        return False
    return all(isinstance(record,dict) and set(record)=={"entry","verified","limits"}
               and record["entry"] in ("正式入口","专项验证")
               and all(isinstance(v,str) and 0<len(v.strip())<=180 for v in record.values())
               for routes in (fixed,cycle) for record in routes.values())


def software_snapshot():
    """Keep revision metadata for revalidation, separate from public model input."""
    rows = {row["id"]:row for row in _catalog()}
    try:
        scope, elements = rows["solver-scope"], rows["elements"]
        sections = _sections(BOOKS["architecture"][2])
        for row in (scope, elements):
            if row["book"]!="architecture" or sections.get(row["section"])!=row["sha256"]:
                return None, None
        if len(scope["summary"])>400 or not _valid_elements(elements):
            return None, None
        return (dict(scope=scope["summary"], elements=elements["models"]),
                dict(scope=scope["version"],elements=elements["version"]))
    except (OSError, ValueError, TypeError, KeyError, PlanError):
        return None, None


def software():
    return software_snapshot()[0]


def listed_elements(answer, directory):
    """Bind ordinals to the numbered list the user saw, never to catalog order."""
    if not directory:
        return []
    ids = {model["id"] for model in directory["elements"]}
    order = []
    for line in answer.lower().splitlines():
        marker = re.match(r"^\s*(?:#+\s*|\*\*)*(\d{1,2})[.、)）]\s*",line)
        if not marker:
            continue
        matches = ids.intersection(re.findall(r"[a-z][a-z0-9-]*",line))
        if len(matches)!=1 or int(marker[1])!=len(order)+1:
            return []
        order.append(matches.pop())
    return order if len(order)==len(ids) and set(order)==ids else []


def _ranked(text, candidates):
    # Prefer another topic over a substring of a model name we already matched.
    covered, overlap = set(), []
    for _, item, matches in sorted(candidates,key=lambda pair:-pair[0]):
        positions = {i for word in matches for hit in re.finditer(re.escape(word),text)
                     for i in range(hit.start(),hit.end())}
        if positions and positions <= covered:
            overlap.append(item)
        else:
            covered.update(positions)
            yield item
    yield from overlap


def search(query, *, browse=False, extensions=True, pin=None, track_generation=False, ranked=True):
    """Browse all on an empty query, but never inject the whole library into a turn."""
    if not isinstance(query,str) or len(query)>2000:
        raise PlanError("检索请求过长")
    mixed = bool(ranked and query.strip() and search_rank.mode() != "alias")
    text = registry.topic_text(search_rank.normalize(query) if mixed else query)
    rows = _catalog()
    if not rows:
        return dict(items=[], unavailable=["知识目录"])
    candidates = []
    words = set(re.findall(r"[a-z0-9]+",text))
    # Configuration names include punctuation; keep exact names as well as EA / IMEX tokens.
    words.update(re.findall(r"[a-z0-9]+(?:[-_][a-z0-9]+)+",text))
    words.update(w[:-len("-bilinear")] for w in tuple(words) if w.endswith("-bilinear"))
    generation, extra, unavailable = (publications.selected(ROOT, "" if mixed else text, words, browse=browse or mixed, pin=pin)
                                      if extensions else (None, [], []))
    books, approved = {}, {}
    for item in rows + extra:
        matches = [word for word in item["aliases"] if word in (words if word.isascii() else text)]
        if not mixed and not matches and not (browse and not text):
            continue
        if "book" in item:
            book = item["book"]
            path = BOOKS[book][2]
            if book not in books:
                try:
                    books[book] = _sections(path)
                except (OSError, ValueError, PlanError):
                    books[book] = {}
            if (books[book].get(item["section"]) != item["sha256"]
                    or item["id"]=="elements" and not _valid_elements(item)):
                if matches or browse and not text:
                    unavailable.append(item["title"])
                continue
        if item["id"] in approved:
            continue
        approved[item["id"]] = item
        if matches or (browse and not text):
            candidates.append((sum(map(len,matches)),item,matches))
    order = [item["id"] for item in _ranked(text,candidates)]
    route = "alias"
    if mixed and approved:
        # Preserve the distinct alias matches already selected by _ranked (e.g. model + event + force).
        order, route = search_rank.rank(query, list(approved.values()), order, exact=order[:3])
    items = []
    used = False
    for key in order:
        item = approved[key]
        if "book" in item:
            kind, title, _ = BOOKS[item["book"]]
        else:
            kind, title = item["category"], item["document"]
            used = True
        card = dict(alias="资料 K"+str(len(items)+1),category=kind,source=title,
                    **{k:item[k] for k in ("title","section","version","summary","limits")})
        if item["id"]=="elements":
            card["wet_fixed"] = item["wet_fixed"]
            card["wet_cycle"] = item["wet_cycle"]
        items.append(card)
        if not browse and len(items)==3:
            break
    result = dict(items=items,unavailable=unavailable)
    if ranked and text:
        result["search_mode"] = route
    if used and (not browse or track_generation):
        result["generation"] = generation
    return result
