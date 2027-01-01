"""Permission-scoped, deterministic recall. Candidates and ranking never enter a model request."""
import re

from dynamics_solver_backend import AccessDenied, mysql_memory as db, storage
from . import experience, memory_lifecycle, memory_store, task_context
from .planner import PlanError
from .registry import fingerprint

LIMIT = 5
MAX_RUNS = 8
TOPICS = {
    "二次杆": r"二次(?:曲线)?(?:杆|单元)|quadratic-rod",
    "DER": r"(?<![a-z])der(?![a-z])", "集中质量": "集中质量|centerline-lumped",
    "释放": "释放|拆边|放点|加点", "回收": "回收|合边|删点|收点",
    "张力": "张力|拉力|tension", "波动": "波动|振荡|反弹|震荡|应力波",
    "峰值": "峰|最大值", "应变": "应变",
    "逐点法": "逐点|pointwise", "线性投影": "线性投影|linear-projection", "两点拟合": "两点(?:线性)?拟合|two-point-linear",
    "网格": r"网格|加密|单元长度|\bds\b", "步长": r"时间步|步长|\bdt\b",
    "收放": "收缆|放缆|往返|收放", "来流": "来流|流速|静水",
    "海床": "海床|摩擦|接触|触底", "弯曲": "弯曲|曲率|弯矩",
    "基准": "基准|工程约定", "比较": "对比|比较|对照|差值",
    "偏好": "偏好|表达风格|通俗|简洁|详细推导", "任务": "任务|排队|进度|审批",
    "逐步": "逐步|每步|每一步", "保存帧": "保存帧|采样帧",
}
ELEMENTS = {"二次杆","DER","集中质量"}
STRAINS = {"逐点法","线性投影","两点拟合"}
EVENTS = {"释放":"release", "回收":"retrieval"}
NUMERALS = "零一二三四五六七八九十"
WINDOW = re.compile(r"(\d+(?:\.\d+)?)\s*(?:s|秒)?\s*[-~～至到–]\s*(\d+(?:\.\d+)?)\s*(?:s|秒)")
POSITION = re.compile(r"(?:材料(?:位置|坐标)|距(?:导?缆)?口|[sS]\s*[=＝])\s*(\d+(?:\.\d+)?)\s*(?:m(?![a-z])|米)")


def _topics(text):
    return {name for name, pattern in TOPICS.items() if re.search(pattern, text, re.I)}


def _event(text):
    match = re.search(r"第\s*([1-9][0-9]{0,3}|[一二三四五六七八九十])\s*(?:次|个节点)\s*(释放|回收|拆边|合边)", text)
    if match:
        n, action = match.groups()
        return ("release" if action in ("释放","拆边") else "retrieval",
                int(n) if n.isdigit() else NUMERALS.index(n))


def _focus(service, project, focus):
    if focus is None:
        return {}
    if not project or not isinstance(focus,dict) or set(focus) not in (
            {"case_id","revision_id"}, {"case_id","revision_id","run_id"}):
        raise PlanError("请重新选择本工程的工况版本")
    for value in focus.values():
        storage.checked_id(value)
    experience._case(service,project,focus["case_id"])
    service.get_revision(focus["case_id"],focus["revision_id"])
    return focus


def _same(ref, focus):
    return bool(focus) and all(ref.get(k)==focus[k] for k in ("case_id","revision_id"))


def _candidate(kind, title, use, reasons, source, facts, rank, updated, *, required=False, task_id=None):
    # The token binds display identity and evidence, including the version even after delete/recreate.
    token = fingerprint([kind,source,facts])
    return dict(token=token,kind=kind,title=title,use=use,reasons=reasons,source=source,
                updated=updated or 0,required=required,task_id=task_id,rank=rank,facts=facts)


def _notes(rows, request, topics, event):
    seen = set()
    position = POSITION.search(request)
    for row in sorted(rows,key=lambda r:(-r["updated"],r["key"])):
        value = row["value"]
        ref = dict(key=row["key"],revision=row["revision"])
        if row["key"] == "preference":
            if "偏好" in topics:
                style = memory_store.STYLES[value["style"]]
                yield _candidate("preference",style,"仅限表达风格",["本人确认"],ref,
                                 dict(response_style=style),(1,0,0),row["updated"])
            continue
        if not row["key"].startswith("session-"):
            continue
        note = value["note"]
        digest = fingerprint(value)
        if not value["history"] and digest in seen:
            continue
        seen.add(digest)
        text = note + " " + " ".join(topic for entry in value["history"] for topic in entry["topic"])
        known = _topics(text)
        hits = sorted(known & topics)
        if topics & ELEMENTS and known & ELEMENTS and not known & topics & ELEMENTS:
            continue
        if topics & STRAINS and known & STRAINS and not known & topics & STRAINS:
            continue
        if event and _event(note) and event != _event(note):
            continue
        location = POSITION.search(note)
        if position and location and float(position[1])!=float(location[1]):
            continue
        if event and "海床" in known - topics and not known & (ELEMENTS | EVENTS.keys()):
            continue
        named = note in request or request in note
        if not named and not hits:
            continue
        same_event = bool(event and event == _event(note))
        required = bool(re.search("禁止|不要|不得|不能|未确认|待确认|冲突|暂不|只允许|不可",note))
        same_place = bool(position and location)
        reasons = (["原文匹配"] if named else []) + (["同一次事件"] if same_event else []) + (["同一距离数值"] if same_place else []) + hits
        yield _candidate("session",note,"用户要点，不作计算凭证",reasons,ref,dict(session=value),
                         (3 if named else 5,-int(same_event),-int(same_place),-len(hits)),row["updated"],required=required)


def _run_sources(service, project, focus, scope, request):
    if not project or project=="legacy" or (not focus and scope=="current"):
        return []
    cases = (service.list_cases(project) if scope=="project" else
             [service.get_case(focus["case_id"])])
    sources = []
    rod = "二次杆" in _topics(request)
    for case in sorted(cases,key=lambda c:c["case_id"]):
        cid = case["case_id"]
        name = case.get("name","")
        for row in service.list_runs(cid):
            if row["status"] != "completed" or not row.get("revision_id"):
                continue
            rid = row["run_id"]
            ref = dict(kind="run",case_id=cid,revision_id=row["revision_id"],run_id=rid)
            same_run = rid == focus.get("run_id") and _same(ref,focus)
            if scope=="current" and (not _same(ref,focus) or ("run_id" in focus and not same_run)):
                continue
            named = rid in request or (len(rid)>=8 and rid[:8] in request)
            match = len(name)>=2 and name in request
            rank = (not named,not match,not same_run,not _same(ref,focus),
                    rod and "shape.csv" not in row.get("files",[]))
            sources.append((rank,row.get("created") or 0,ref,name))
    return sorted(sources,key=lambda r:(r[0],-r[1],r[2]["case_id"],r[2]["run_id"]))


def _run(service, project, candidate, event, topics, request):
    order, updated, source, name = candidate
    item = experience.run_evidence(service,project,source,event)
    facts = item["facts"]
    known = _topics(facts.get("element","")+" "+facts.get("axial_strain",""))
    if facts["route"]=="rod":
        known.add("二次杆")
    if facts.get("topology")=="payout-retrieval":
        known.add("收放")
    if facts.get("seabed_enabled"):
        known.add("海床")
    if topics & ELEMENTS and not topics & known & ELEMENTS:
        return None
    if topics & STRAINS and not topics & known & STRAINS:
        return None
    if event and not facts.get("event"):
        return None
    window = WINDOW.search(request)
    if event and window:
        start, end = map(float,window.groups())
        if not start <= facts["event"]["time_s"] <= end:
            return None
    if "逐步" in topics or (facts["sampling"]=="final" and "峰值" in topics):
        return None
    named, same_run, same_version = not order[0] or not order[1], not order[2], not order[3]
    why = (["明确点名"] if named else []) + (["当前运行"] if same_run else ["同一版本"] if same_version else [])
    strain = facts.get("axial_strain")
    if strain:
        why.append(strain)
    params = facts["parameters"]
    for key, label in (("geometry.ds","网格"),("time.dt","步长"),("environment.water.current.velocity","来流")):
        if key in params:
            known.add(label)
    why += sorted(known & topics)
    if event:
        change = facts["event"]
        why.append("第%d次%s · %s s" % (event[1],"释放" if event[0]=="release" else "回收",change["time_s"]))
        use = "事件两侧缆口张力 %s → %s N" % (change["before_N"],change["after_N"])
        # A full run maximum is not the peak of the transient after this event.
        for key in ("peak_N","peak_s","peak_frame_number"):
            facts.pop(key,None)
    else:
        use = ("全程保存帧缆口峰值 %s N" % facts["peak_N"] if "peak_N" in facts else "仅终态")
    why.append("已核验输出")
    priority = 0 if named or same_run else 2
    return _candidate("run",name,use,why,item["ref"],dict(run=facts),
                      (priority,*order[:4],-len(known & topics)),updated)


def _pair(service, project, row, focus, scope, topics, request):
    value = row["value"]
    source = value["source"]
    runs = source["runs"]
    same = any(_same(r,focus) and (not focus.get("run_id") or focus["run_id"]==r["run_id"]) for r in runs)
    if scope=="current" and not same:
        return None
    sample = "逐步" if source["sampling"]=="accepted_steps" else "保存帧"
    if topics & {"逐步","保存帧"} and sample not in topics:
        return None
    window = WINDOW.search(request)
    if window and list(map(float,window.groups())) != source["window_s"]:
        return None
    facts = memory_lifecycle.materialize(service,project,value)
    required = facts["status"]=="比较待完成"
    why = (["同一版本"] if same else []) + [sample, "指定时间窗" if window else "已保存对照"]
    ref = dict(key=row["key"],revision=row["revision"],runs=runs)
    title = "%s–%s s · %s缆口峰值" % (*source["window_s"],sample)
    return _candidate("pair",title,facts["status"],why,ref,dict(comparison=facts),
                      (1 if window or "比较" in topics else 4,-int(same),0),row["updated"],required=required)


def _retrieve(service, project, request, scope, focus):
    topics, event = _topics(request), _event(request)
    identity = service.identity
    listing = db.listing(identity, project)["items"]
    candidates = list(_notes(listing,request,topics,event))
    warnings = []

    def verified(fn, *args):
        try:
            result = fn(*args)
            if result:
                candidates.append(result)
        except AccessDenied:
            raise
        except (ValueError, FileNotFoundError, KeyError, PlanError):
            if "部分来源已变化或缺少数据，未纳入推荐。" not in warnings:
                warnings.append("部分来源已变化或缺少数据，未纳入推荐。")

    def baseline(row):
        ref = dict(key=row["key"],revision=row["revision"])
        source = row["value"]
        facts = memory_store.materialize(service,project,[ref])
        return _candidate("baseline","工程共享基准","已保存输入，非计算结果",["工程已确认"],
                          dict(ref,case_id=source["case_id"],revision_id=source["revision_id"]),
                          facts,(1,0,0),row["updated"],required=True)

    def task(row):
        tid = row["value"]["source"]["task_id"]
        snap = task_context.read(service,tid)
        if snap["project_id"] != project:
            return None
        return _candidate("task",snap["name"],"单独恢复原任务，不混用草稿",
                          ["任务待核对" if snap["facts"]["needs_review"] else "本人跟踪"],
                          snap["ref"],None,(1,0,0),row["updated"],task_id=tid)

    numerical = bool(topics & (ELEMENTS | STRAINS | {"释放","回收","张力","峰值","波动","比较","收放","应变","网格","步长","来流"}))
    history = bool(re.search("上次|历史|原运行|原计算|之前|算例|运行编号",request))
    for row in listing:
        if row["key"]=="baseline" and ("基准" in topics or "比较" in topics):
            verified(baseline,row)
    records = db.collection(identity, project)
    for key, row in records.items():
        if key.startswith("task-") and "任务" in topics:
            verified(task,row)
        elif (key.startswith("pair-") and not event and not POSITION.search(request)
              and (topics & {"比较","逐步"} or WINDOW.search(request))):
            verified(_pair,service,project,row,focus,scope,topics,request)

    if POSITION.search(request):
        warnings.append("指定位置的张力不能用缆口读数代替，请单独核对该材料位置。")
    elif (numerical or history) and (event or not WINDOW.search(request)) and "逐步" not in topics:
        sources = _run_sources(service,project,focus,scope,request)
        if len(sources)>MAX_RUNS:
            warnings.append("本次最多核对 8 个运行，请指定版本或运行编号缩小范围。")
        for row in sources[:MAX_RUNS]:
            verified(_run,service,project,row,event,topics,request)
    if event and not any(c["kind"]=="run" for c in candidates):
        warnings.append("没有核实到指定次序的事件前后值，不能从波峰推断事件。")
    if not event and ("逐步" in topics or WINDOW.search(request)) and not any(c["kind"]=="pair" for c in candidates):
        warnings.append("没有相同时间窗或采样口径的对照，不能用全程保存帧峰值替代。")
    if project:
        identity.require(project)
    return candidates, warnings


def _rank(candidates, request, warnings):
    ordered = sorted(candidates,key=lambda c:(c["rank"],-c["updated"],c["token"]))
    items, seen = [], set()
    for row in ordered:
        key = row["token"]
        if key not in seen:
            items.append(row)
            seen.add(key)
    runs = [r for r in items if r["kind"]=="run"]
    comparison = "比较" in _topics(request)
    ambiguous = bool(len(runs)>1 and runs[0]["rank"]==runs[1]["rank"] and not comparison)
    if ambiguous:
        warnings.append("多个运行都符合描述，请明确选择其中一个。")
    required = [r for r in items if r["required"]]
    blocked = len(required)>LIMIT or (ambiguous and len(required)==LIMIT)
    if blocked:
        warnings.append("必要依据超出 5 项，需缩小范围或澄清冲突。")
    if any(r["kind"]=="session" and r["required"] for r in items):
        warnings.append("有未确认或限制性要点，请核对；不能当作已验证的结论。")
    picks = {r["token"] for r in required}
    covered = set()
    for row in items:
        if len(picks)>=LIMIT-int(ambiguous) or row["task_id"]:
            continue
        if row["kind"]=="run" and (ambiguous or row["source"]["run_id"] in covered or
                                   (row!=runs[0] and not comparison)):
            continue
        picks.add(row["token"])
        if row["kind"]=="pair":
            covered.update(r["run_id"] for r in row["source"]["runs"])
    return items, dict(blocked=blocked, choose_run=ambiguous, warnings=warnings,
                       selected=[] if blocked else [r["token"] for r in items if r["token"] in picks])


def _search(service, data):
    if not db.enabled():
        raise AccessDenied("记忆未启用")
    if (not isinstance(data,dict) or set(data)!={"project","request","scope","focus"}
            or data["scope"] not in ("current","project") or not isinstance(data["request"],str)
            or not 1<=len(data["request"].strip())<=2000):
        raise PlanError("请提供本轮问题和检索范围")
    project = memory_store.project_id(data["project"])
    if project:
        service.identity.require(project)
    focus = _focus(service,project,data["focus"])
    request = data["request"].strip()
    candidates, warnings = _retrieve(service,project,request,data["scope"],focus)
    items, result = _rank(candidates,request,warnings)
    result["digest"] = fingerprint([service.identity.workspace_id,service.identity.actor_id,
                                    data, [r["token"] for r in items], result])
    return items, result


def lookup(service, data):
    items, result = _search(service,data)
    # No raw outputs, credentials, project internals or model calls in a search response.
    result["items"] = [{k:v for k,v in r.items() if k not in ("rank","facts")} for r in items]
    return result


def resolve(service, project, request, choice):
    if not isinstance(choice,dict) or set(choice)!={"scope","focus","digest","selected"}:
        raise PlanError("请重新检索记忆")
    selected = choice["selected"]
    if (not isinstance(selected,list) or not 1<=len(selected)<=LIMIT or
            not all(isinstance(k,str) for k in selected) or len(set(selected))!=len(selected)):
        raise PlanError("每轮只能选择 1 至 5 份不同的依据")
    data = dict(project=project,request=request,scope=choice["scope"],focus=choice["focus"])
    items, result = _search(service,data)
    if choice["digest"] != result["digest"]:
        raise storage.Conflict("问题、版本或来源已变化，请重新检索")
    chosen = [r for r in items if r["token"] in selected and not r["task_id"]]
    if result["blocked"] or len(chosen)!=len(selected):
        raise PlanError("请缩小范围或重新选择依据")
    if result["choose_run"] and sum(r["kind"]=="run" for r in chosen)!=1:
        raise PlanError("请明确选定一个运行，不能按时间猜测")
    # Only controlled facts cross the model boundary. Missing evidence is a condition, not permission.
    missing = any(r["required"] and r not in chosen for r in items)
    review = missing or any(r["kind"] in ("session","pair") and r["required"] for r in chosen)
    if (POSITION.search(request) or
            (_topics(request) & {"张力","峰值","释放","回收","逐步","保存帧"} or WINDOW.search(request))
            and not any(r["kind"] in ("run","pair") for r in chosen)):
        review = True
    return dict(evidence=[dict(alias="资料"+str(i),**r["facts"]) for i,r in enumerate(chosen,1)],
                needs_review=review, omitted_required=missing)
