"""F20-17b. A read-only suggestion can become a separately approved, bounded study."""
from copy import deepcopy
import time

from dynamics_solver_backend import AccessDenied, mysql_plans as plans, playback, storage
from dynamics_solver_backend import verification_assessment as assessment
from dynamics_solver_backend import verification_report, verification_rounds as rounds
from . import registry, result_review, skill_runner, verification_study as study
from .planner import PlanError


TICKETS = skill_runner.PreviewTickets()
FIELDS = {"time.t_end":("总时长","s"),"time.dt":("时间步","s"),
          "geometry.ds":("网格尺寸","m"),"output.history_interval":("保存间隔","步"),
          "time.history_interval":("保存间隔","步")}


def _access(service,ref):
    if not service.pool or not plans.enabled():
        raise PlanError("验证计划需要后台计划服务和计算池")
    access = service.project_access(ref["project"])
    if not {"read","write","run"} <= set(access["permissions"]):
        raise AccessDenied("当前工程仅允许查看验证建议")
    grant = [access["role"],access["revision"],access["granted_at"]]
    release = dict(skill=plans.VERIFICATION,version=plans.VERIFICATION_VERSION,
                   skill_digest=plans.VERIFICATION_DIGEST,grant=grant)
    if not plans.dispatch_allowed(plans.dispatch_release(release),access):
        raise AccessDenied("验证计划已停用")
    return grant


def _metadata(service,ref):
    return service.run_input_metadata(ref["project"],ref["case_id"],ref["revision_id"],ref["run_id"])


def offer(owner,service,ref,args,result,*,require_new=False):
    """No pending plan, filesystem write or approval is created by model selection."""
    if not result["comparisons"] or not plans.enabled() or not service.pool:
        return None
    try:
        grant = _access(service,ref)
    except AccessDenied:
        return None
    if service.get_case(ref["case_id"])["revision_id"]!=ref["revision_id"]:
        return None
    basis = registry.fingerprint([_metadata(service,ref),result])
    data = dict(project=ref["project"],source=ref,topics=args["verify"],basis=basis,grant=grant)
    if require_new:
        data["require_new"] = True
    digest = registry.fingerprint(data)
    return dict(project=ref["project"],preview_id=TICKETS.issue(owner,digest,data),plan_digest=digest)


def _options(result):
    options = []
    for i,change in enumerate(result["comparisons"],1):
        label,unit = FIELDS[change["field"]]
        targets = [study.TITLES[p["topic"]] for p in result["proposals"] if i in p["comparisons"]]
        options.append(dict(change,label=label,unit=unit,targets=targets))
    return sorted(options,key=lambda item:item["field"]=="geometry.ds")


def _selected(options,choices):
    if not isinstance(choices,list) or len(choices)!=len(options) or not 1<=len(choices)<=4:
        raise PlanError("请逐项确认原方案的对照值")
    selected = []
    last_ds = None
    for i,(option,value) in enumerate(zip(options,choices)):
        if value is None:
            continue
        field,old = option["field"],option["old"]
        if type(value) not in (float,int) or not 0<value<1e100:
            raise PlanError("对照值必须为有限正数")
        if field=="time.t_end":
            if not old<value<=4*old:
                raise PlanError("新时长须大于原时长且不超过原来的 4 倍")
        elif field in ("time.dt","geometry.ds"):
            if not old/4<=value<old:
                raise PlanError("新间距或时间步须小于原值，且不小于原值的四分之一")
            if field=="geometry.ds":
                if last_ds is not None and value>=last_ds:
                    raise PlanError("选中的网格尺寸须从粗到细，不能相同")
                last_ds = value
        elif field not in FIELDS or type(value) is not int or value>=old:
            raise PlanError("保存间隔须为小于原间隔的正整数")
        selected.append(dict(option,index=i,value=value))
    if not selected:
        raise PlanError("至少保留一组验证对照")
    return selected


def _variants(revision,idx,selected):
    # Each comparison starts afresh from the source, never from the previous variant.
    cfg = revision["config"]
    sizes = [c["value"] for c in selected if c["field"]=="geometry.ds"]
    meshes = iter(study.mesh_variants(revision,idx,sizes)[1:] if sizes else [])
    original = {c["field"]:c["old"] for c in selected}
    variants,rows,details = [],[],[]
    for i,c in enumerate(selected,1):
        key,value = c["field"],c["value"]
        if key=="geometry.ds":
            variant = next(meshes)
            grid = variant["grid"]
            c.update(segments=grid["segments"],actual_m=grid["actual_m"])
        else:
            candidate = study.time_variant(cfg,key,value)
            variant = dict(config=candidate,remesh=revision.get("editor",{}).get("remesh"))
        values = [value if k==key else original[k] for k in original]
        name = f"{i:02d} · {c['label']}={value:.9g}{c['unit']}"
        note = "、".join(c["targets"])
        variant.update(name=name,values=values)
        variants.append(variant)
        rows.append(dict(name=name,values=values,note=note,status="queued"))
        details.append(dict(c,values=values))
    axes = [dict(key=k,values=list(dict.fromkeys(r["values"][j] for r in rows))) for j,k in enumerate(original)]
    return variants,rows,details,axes


def _prepare(service,spec,choices):
    ref = spec["source"]
    if spec["grant"]!=_access(service,ref):
        raise AccessDenied("权限已变化，请重新提出验证请求")
    meta = service.get_case(ref["case_id"])
    if meta["revision_id"]!=ref["revision_id"]:
        raise storage.Conflict("基准版本已更新，请重新核对运行")
    snapshot = _metadata(service,ref)
    if "source_signature" in spec and spec["source_signature"]!=assessment.signature(snapshot):
        raise storage.Conflict("原运行已变化，请重新生成")
    build = storage.digest(service.solver_exe.read_bytes())
    if snapshot["solver_build"]!=build:
        raise storage.Conflict("求解器版本不同，不能直接复用基准计算")
    revision,run,report = result_review.bound_run(service,ref)
    result = study.generate(revision,run,report,dict(verify=spec["topics"]))
    if spec["basis"]!=registry.fingerprint([snapshot,result]):
        raise storage.Conflict("原运行或建议已变化，请重新生成")
    options = _options(result)
    chain = spec.get("chain")
    if chain:
        previous = plans.read(service.identity,chain["plan_id"])
        rounds.check_parent(previous,spec)
        for record in chain["prior"]:
            if assessment.signature(_metadata(service,record["ref"]))!=record["signature"]:
                raise storage.Conflict("已复用的运行发生变化，请重新核对")
        options = chain["options"]
    if choices is None:
        choices = [c["value"] for c in options]
    selected = _selected(options,choices)
    variants,rows,details,axes = _variants(revision,playback.indexed(run),selected)
    if chain:
        rounds.validate_changes(chain,details)
        kept = assessment.applicable(details)
        expected = {k:v for k,v in previous["recipe"]["limits"].items() if k in kept}
        spec["limits"] = expected
    try:
        assessment.validate_limits(details,spec.get("limits",{}))
    except ValueError as exc:
        raise PlanError(str(exc)) from exc
    base = dict(case_id=ref["case_id"],revision_id=ref["revision_id"])
    checks = dict(project=service._project(ref["project"])["name"],name=meta["name"],base=base,
                  options=options,choices=choices,variants=details,axes=axes,runs=len(rows),budget=len(rows),
                  run_limit=plans.skill_limit(),solver_build=build,
                  candidate_digest=registry.fingerprint([spec["basis"],variants,rows]))
    if _metadata(service,ref)!=snapshot:
        raise storage.Conflict("核对期间原运行已变化")
    return checks,(rows,variants,revision,[dict(base,project_id=ref["project"])])


def preview(owner,service,ticket):
    if set(ticket)!={"project","preview_id","plan_digest"}:
        raise PlanError("请从验证建议创建待批预览")
    _,data = TICKETS.take(owner,ticket)
    actor = service.identity
    require_new = data.pop("require_new",False)
    ref = data["source"]
    key = storage.uid()
    spec = dict(skill=plans.VERIFICATION,version=plans.VERIFICATION_VERSION,skill_digest=plans.VERIFICATION_DIGEST,
                rules="verification-v1",workspace_id=actor.workspace_id,creator=actor.actor_id,
                plan_id=key,expires=time.time()+900,run_request="verify-"+key,tools=[],model_calls=0,
                project_id=ref["project"],case_id=ref["case_id"],revision_id=ref["revision_id"],
                requires=["read","write","run"],edit_no=0,**data)
    spec.update(limits={},source_signature=assessment.signature(_metadata(service,ref)),round_policy=rounds.POLICY)
    return _save_preview(service,spec,require_new=require_new)


def _save_preview(service,spec,*,require_new=False):
    checks,_ = _prepare(service,spec,None)
    spec.update(checks)
    spec["criteria"] = [dict(topic=k,title=assessment.TITLES[k],fields=assessment.CRITERIA[k],
                             options=[v["index"] for v in spec["variants"] if k in assessment.applicable([v])])
                        for k in spec["topics"] if k in assessment.applicable(spec["variants"])]
    # A sampling study, a longer run and two finer meshes can exceed one approval.
    # Show every suggestion; the user, not the model, chooses which ones to omit.
    return plans.save(service.identity,spec,require_new_study=require_new)


def followup(service,parent,data):
    if (set(data)!={"digest"} or data["digest"]!=parent["digest"] or parent["state"]!="completed"
            or parent["decision"]!="approve" or parent["recipe"].get("skill")!=plans.VERIFICATION):
        raise storage.Conflict("仅可从已批准并完成的验证计划继续")
    receipt,old = parent["receipt"],parent["recipe"]
    if _access(service,old["source"])!=old["grant"]:
        raise AccessDenied("工程权限已变化")
    if receipt.get("next_plan_id"):
        return plans.read(service.identity,receipt["next_plan_id"])
    step = receipt.get("next_round",{})
    if not step.get("options"):
        raise storage.Conflict("本次没有可继续的验证组")
    # The original F22 task may have been retried or the files may have changed.
    # Rebuild its verified report before pinning any previous measurements.
    report = verification_report.verified_round(service,parent)
    prior = list(old.get("chain",{}).get("prior",[]))
    for variant,row in zip(old["variants"],report["rows"]):
        ref = dict(project=receipt["project_id"],case_id=row["case_id"],
                   revision_id=row["revision_id"],run_id=row["run_id"])
        prior.append(dict(ref=ref,variant=variant,signature=assessment.signature(_metadata(service,ref))))
    chain = dict(plan_id=parent["plan_id"],digest=parent["digest"],options=step["options"],
                 round=step["round"]+1,spent=step["spent"],prior=prior,
                 max_runs=rounds.MAX_RUNS,max_rounds=rounds.MAX_ROUNDS)
    key = storage.uid()
    spec = dict(old,chain=chain,plan_id=key,edit_no=0,run_request="verify-"+key,expires=time.time()+900)
    return _save_preview(service,spec)


def adjust(service,row,data):
    spec = deepcopy(row["recipe"])
    if (set(data)-{"digest","choices","limits"} or not isinstance(data.get("choices"),list) or not data.get("digest")
            or spec.get("skill")!=plans.VERIFICATION or row["state"]!="pending" or row["digest"]!=data["digest"]):
        raise storage.Conflict("只能调整当前待审批的验证方案")
    if "limits" in data:
        if spec.get("chain"):
            raise storage.Conflict("续轮须沿用上一轮批准的判读上限")
        spec["limits"] = data["limits"]
    checks,_ = _prepare(service,spec,data["choices"])
    spec.update(checks,edit_no=spec["edit_no"]+1)
    return plans.revise_verification(service.identity,spec,data["digest"])


def verify(service,spec):
    if spec["runs"]>min(3,plans.skill_limit()) or ("chain" in spec and spec["runs"]>rounds.allowance(spec)):
        raise storage.Conflict("对照组超过计算上限，请先调整方案")
    validated = deepcopy(spec)
    checks,params = _prepare(service,validated,spec["choices"])
    if (spec!=validated or any(spec[k]!=v for k,v in checks.items()) or spec["rules"]!="verification-v1"
            or spec["version"]!=plans.VERIFICATION_VERSION or spec["skill_digest"]!=plans.VERIFICATION_DIGEST):
        raise storage.Conflict("验证工况、权限或执行条件已变化，请重新预览")
    return params
