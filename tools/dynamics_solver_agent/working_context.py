"""Conversation references are hints, never approvals or execution credentials."""
from dynamics_solver_backend import AccessDenied, mysql_memory, mysql_plans, storage
from .planner import FORM_FIELDS, PARAMETERS, PlanError
from . import error_context


def subject_summary(subject):
    """Expose counts only. Even the material section number stays in the ticket."""
    if (not isinstance(subject,dict) or not {"fields"}<=set(subject)<={"fields","section"}
            or not isinstance(subject["fields"],list) or len(subject["fields"])>len(PARAMETERS)
            or not all(isinstance(k,str) and k in PARAMETERS for k in subject["fields"])
            or len(set(subject["fields"]))!=len(subject["fields"])
            or ("section" in subject and (type(subject["section"]) is not int or not 0<=subject["section"]<=10000))
            or (subject.get("section") and subject["fields"])):
        raise PlanError("对话对象无效，请重新核对当前草稿。")
    return dict(parameters=len(subject["fields"]),material="section" in subject)


def ask_subject(subject):
    labels={"geometry.ds":"网格间距","geometry.line_length":"缆长","time.dt":"主时间步",
            "time.t_end":"结束时间","output.history_interval":"输出间隔",
            "environment.water.current.velocity":"来流速度","line.diameter":"直径",
            "line.wet_weight_per_length":"湿重","line.mass_per_length":"结构线密度"}
    paths=subject.get("fields",[])
    if len(paths)>1:
        names="、".join(labels.get(k,FORM_FIELDS.get(k,(k,))[0]) for k in paths)
        return "刚才涉及"+names+"。请说明具体是哪一项及要做的操作，尚未修改。"
    if subject.get("section"):
        return "刚才查看的是分段材料，请明确材料段和目标属性。不能用整缆参数替代分段修改。"
    return "请明确所指的参数或材料。当前没有唯一可沿用的对象，未执行操作。"


def resolve(service, project, anchor):
    if not isinstance(anchor, dict) or set(anchor) != {"plan_id", "digest", "case_id", "revision_id"}:
        raise PlanError("会话只接受已批准计划和原工况版本，不接受任务或结果编号。")
    # read() scopes to workspace + creator and checks source and destination access.
    plan = mysql_plans.read(service.identity, storage.checked_id(anchor["plan_id"]))
    recipe = plan["recipe"]
    if (plan["project_id"] != project or plan["decision"] != "approve"
            or plan["digest"] != anchor["digest"] or not recipe.get("runs")
            or any(storage.checked_id(anchor[k]) != recipe.get(k) for k in ("case_id", "revision_id"))):
        raise AccessDenied("计划和当前工程或工况版本不一致，请重新选择。")
    return plan


def _verified_context(service, project, data):
    if data in ({"focus": "recent"}, {"focus": "project"}):
        service.project_access(project)
        return dict(project=project, focus=data["focus"])
    if not isinstance(data, dict) or not {"case_id", "revision_id"} <= set(data) <= {
            "case_id", "revision_id", "subject", "plan_id", "previous_id", "issue"}:
        raise PlanError("只能恢复工况、参数和已批准的计算引用。")
    cid = storage.checked_id(data["case_id"])
    rid = storage.checked_id(data["revision_id"])
    meta = service.get_case(cid)
    if meta.get("project_id") != project or meta.get("revision_id") != rid:
        raise storage.Conflict("原工况版本已变化，请重新打开工况。")
    result = dict(project=project, case_id=cid, head=rid, case_name=meta["name"])
    if "issue" in data:
        if not isinstance(data["issue"],str):
            raise PlanError("恢复点不接受任务编号或日志。")
        error_context.validate(data["issue"])
        result["issue"] = data["issue"]
    if "subject" in data:
        subject = data["subject"]
        subject_summary(subject)
        if "section" in subject:
            line = service.get_revision(cid, rid)["config"]["line"]
            sections = line.get("sections") or []
            if subject["section"] > len(sections) or (not subject["section"] and sections):
                raise PlanError("请重新选择当前版本的材料段。")
        result["subject"] = subject
    if "previous_id" in data and ("plan_id" not in data or data["previous_id"] == data["plan_id"]):
        raise PlanError("前后两次计算必须是同一工况的不同计划。")
    for field, key in (("plan_id", "working"), ("previous_id", "previous")):
        if field not in data:
            continue
        if not mysql_plans.enabled():
            raise AccessDenied("后台计划未启用")
        plan = mysql_plans.read(service.identity, storage.checked_id(data[field]))
        recipe = plan["recipe"]
        if (plan["project_id"] != project or plan["decision"] != "approve" or not recipe.get("runs")
                or recipe.get("case_id") != cid or not recipe.get("revision_id")
                or (key == "working" and recipe["revision_id"] != rid)):
            raise AccessDenied("只能恢复本人工况上已批准的计算。")
        result[key] = dict(plan_id=plan["plan_id"], digest=plan["digest"], case_id=cid,
                           revision_id=recipe["revision_id"])
    return result


def checkpoint(service, data):
    if set(data) != {"project", "context"}:
        raise PlanError("会话恢复请求无效。")
    project = storage.checked_id(data["project"])
    _verified_context(service, project, data["context"])
    return mysql_memory.save_context(service.identity, project, data["context"])


def resume(service, data):
    if set(data) != {"key"}:
        raise PlanError("请使用本次会话的恢复标识。")
    project, saved = mysql_memory.load_context(service.identity, data["key"])
    return _verified_context(service, project, saved)


def pending(plan):
    label = {"approved":"已批准，等待后台创建任务", "executing":"正在准备计算输入",
             "blocked":"已暂停，请在「我的后台计划」核对原因", "failed":"执行失败，未创建计算任务",
             "cancelled":"已中止", "canceled":"已中止"}.get(plan["state"], "尚无可查询的计算任务")
    return "计划 "+plan["plan_id"][:8]+" "+label+"。未重复提交计算。"


def result(service, project, anchor, arguments):
    from . import study_tools
    plan = resolve(service, project, anchor)
    receipt = plan["receipt"]
    if not plan["task_id"]:
        return dict(text=pending(plan))
    if "batch" in receipt or plan["recipe"]["runs"] != 1:
        return dict(text="这项计划包含多次计算，请选择要分析的具体运行。")
    task = service.get_task(plan["task_id"])
    if task["project_id"] != project or len(task["steps"]) != 1:
        raise AccessDenied("无法确认计划对应的单次计算。")
    step = task["steps"][0]
    if step["status"] != "completed":
        return dict(text="这项计算尚未成功完成，请先查询计算状态。未重新计算。")
    # A retry may have produced another result; never silently replace the approved run.
    ref = {key:receipt.get(key) for key in ("case_id","revision_id","run_id")}
    if not all(ref.values()) or ref != {key:(step.get("result") or {}).get(key) for key in ref}:
        raise storage.Conflict("结果与本次计划回执不一致，请明确选择要分析的运行。")
    # Reuse the result reader's version, manifest and permission checks.
    review = study_tools.inspect(service, dict(project=project, **ref), "study.trace", arguments)
    return dict(task_id=plan["task_id"], **ref, **review)


def previous_result(service, project, current, previous, *, compare):
    """Resolve both approved receipts independently. No fallback to a 'latest' run."""
    if current["case_id"]!=previous["case_id"] or current["plan_id"]==previous["plan_id"]:
        raise PlanError("请明确同一工况下两次不同的计算。")
    resolve(service,project,current)
    prior=result(service,project,previous,{})
    if not compare or not prior.get("run_id"):
        return dict(prior,text="前一次计算："+prior["text"])
    latest=result(service,project,current,{})
    if not latest.get("run_id"):
        return dict(latest,text="本次计算："+latest["text"]+" 尚无法比较。")
    if latest["run_id"]==prior["run_id"]:
        raise PlanError("两项计划指向同一运行，不能比较。")
    def reading(row):
        peak=row["evidence"]["peak"]
        return dict(run_id=row["run_id"],revision_id=row["revision_id"],
                    tension_N=peak["tension_N"],time_s=peak["time_s"])
    a,b=reading(prior),reading(latest)
    delta=b["tension_N"]-a["tension_N"]
    text="缆口张力峰值（各自全程保存帧）\n"
    for title,row in (("前一次",a),("本次",b)):
        text+=f'{title} · 运行 {row["run_id"][:8]}：{row["tension_N"]:.8g} N，{row["time_s"]:.8g} s\n'
    return dict(latest,text=text+f"本次减前一次：{delta:+.8g} N。",comparison=dict(previous=a,current=b,delta_N=delta))
