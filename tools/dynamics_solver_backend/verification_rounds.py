"""Bounded follow-ups for a single verification chain, not a new solver or dispatcher."""
from . import storage


MAX_ROUNDS = 3
MAX_RUNS = 5
POLICY = dict(max_runs=MAX_RUNS,max_rounds=MAX_ROUNDS)


def allowance(spec):
    chain = spec.get("chain",{})
    return min(3,spec["run_limit"],MAX_RUNS-chain.get("spent",0))


def _next_value(field,old,last):
    if field=="time.t_end":
        return min(2*last,4*old)
    if field in ("time.dt","geometry.ds"):
        return max(last/2,old/4)
    if field in ("time.history_interval","output.history_interval"):
        return max(1,last//2)
    raise ValueError("验证字段不支持续算")


def recommend(spec,items):
    """Only machine-readable findings drive recommendations. Never infer intent from text."""
    chain = spec.get("chain",{})
    used = chain.get("spent",0)+spec["runs"]
    current = chain.get("round",1)
    step = dict(round=current,max_rounds=MAX_ROUNDS,spent=used,max_runs=MAX_RUNS,
                remaining=max(0,MAX_RUNS-used),options=[],notes=[])
    if current>=MAX_ROUNDS and used>=MAX_RUNS:
        step["reason"] = "已达到轮次和累计计算预算上限。"
        return step
    if current>=MAX_ROUNDS or used>=MAX_RUNS:
        step["reason"] = "已达到验证轮次上限。" if current>=MAX_ROUNDS else "累计计算预算已用完。"
        return step
    history = [r["variant"] for r in chain.get("prior",[])]+spec["variants"]
    for item in items:
        title,key = item["title"],item["topic"]
        if item["status"] in ("within","omitted"):
            step["notes"].append(title+"："+item["label"]+"，不追加。")
            continue
        choices = [v for v in spec["variants"] if title in v["targets"]]
        if not choices or not (item.get("continue_axis") or item["status"]=="exceeded"):
            step["notes"].append(title+"：请先人工核对判据或证据。")
            continue
        v = choices[-1]
        field,old = v["field"],v["old"]
        if ((key=="steady" and field!="time.t_end") or
                (key=="peak" and field=="time.t_end" and item.get("continue_axis")!="extend")):
            step["notes"].append(title+"：需要改变验证方式，请重新设计。")
            continue
        values = [entry["value"] for entry in history if entry["field"]==field]
        last = max(values) if field=="time.t_end" else min(values)
        value = _next_value(field,old,last)
        if field=="geometry.ds" and value==last and len(values)==1:
            # The user kept only the finest level. Fill in the missing middle grid.
            value = old/2
        if value in values:
            step["notes"].append(title+"：达到原方案允许的参数边界。")
            continue
        target = next((o for o in step["options"] if o["field"]==field),None)
        if target is None:
            target = dict(field=field,old=old,value=value,previous=last,label=v["label"],unit=v["unit"],targets=[])
            step["options"].append(target)
        target["targets"].append(title)
    if not step["options"]:
        step["reason"] = "没有可自动追加的独立对照。"
    return step


def validate_changes(chain,details):
    previous = [r["variant"] for r in chain["prior"]]
    for v in details:
        old = [p for p in previous if p["field"]==v["field"]]
        if not old or any(v["value"]==p["value"] for p in old):
            raise storage.Conflict("不得重复计算已有档位")
        if v["field"]=="geometry.ds":
            if any(v["segments"]==p["segments"] for p in old):
                raise storage.Conflict("该实际网格已计算")
            if len(old)>1 and v["segments"]<=max(p["segments"] for p in old):
                raise storage.Conflict("请选用比已有网格更细的档位")
        elif v["field"]=="time.t_end":
            if v["value"]<=max(p["value"] for p in old):
                raise storage.Conflict("新时长必须超过已完成的最长时长")
        elif v["value"]>=min(p["value"] for p in old):
            raise storage.Conflict("新间隔必须小于已有最小间隔")


def check_parent(parent,spec):
    chain = spec["chain"]
    plan = parent["recipe"]
    previous = parent["receipt"]
    step = previous.get("next_round",{})
    if (parent["state"]!="completed" or parent["decision"]!="approve"
            or plan.get("round_policy")!=POLICY or spec.get("round_policy")!=POLICY
            or parent["plan_id"]!=chain["plan_id"] or parent["digest"]!=chain["digest"]
            or previous.get("next_plan_id") not in (None,spec["plan_id"])
            or any(plan[k]!=spec[k] for k in ("source","project_id","grant","basis","creator","skill",
                                               "skill_digest","solver_build","source_signature"))
            or not step.get("options") or chain["options"]!=step["options"]
            or chain["spent"]!=step["spent"] or chain["round"]!=step["round"]+1
            or not 2<=chain["round"]<=MAX_ROUNDS or not 0<chain["spent"]<MAX_RUNS
            or chain["spent"]!=len(chain["prior"])):
        raise storage.Conflict("上一轮、计算额度或延续方案已失效，请刷新后台计划")
