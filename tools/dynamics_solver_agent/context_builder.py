"""Assemble a small, inspectable model request from registered public data."""
import re
from . import edit_quantities, knowledge, knowledge_queries, operation_guard, registry, tool_policy
from .planner import PARAMETERS, PlanError, context_for, parameter_value, validate_plan

FLOW = "environment.water.current.velocity"


def _missing_direction(ctx):
    if ("update_parameters" not in ctx["available_tools"] or ctx["scope"] == "flow_x"
            or FLOW in ctx.get("quantity_targets", {})):
        return False
    params = ctx["parameters"]
    if params.get("environment.water.current.kind") != "still" and any(params.get(FLOW, [])):
        return False
    text = ctx["request"].lower()
    if re.search(r"[xyz]|向[东南西北上下左右]|分量|矢量|\[", text):
        return False
    if re.search(edit_quantities.WATER, text) and any(edit_quantities.speeds(text)):
        return True
    speed = re.search(r"(?:来流|水流|流速)(?:速度|速率|大小)?\s*(?:改成|改为|改到|设置为|设为|调为|调整为|调到|[=:：])?\s*"
                      r"([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:e[+-]?\d+)?)", text)
    return bool(speed and float(speed[1]) != 0)


def _parameters(cfg):
    params = {}
    for key in PARAMETERS:
        value = cfg
        for part in key.split("."):
            value = value.get(part) if isinstance(value,dict) else None
        if parameter_value(key,value):
            params[key] = value
    return params


def skill_basis(skills):
    return dict(skills=[dict(title=s["title"],checks=s["checklist"],method=s["content"]) for s in skills])


def _subject(question, directory, revisions, previous):
    numbers = tool_policy.ORDINAL.findall(question)
    if (not directory or not previous or previous["directory"]!=directory
            or previous["revisions"]!=revisions or len(numbers)!=1):
        return None
    n = numbers[0]
    index = int(n) if n.isdigit() else "一二三四五六七八九十".index(n)+1
    if 1 <= index <= len(previous["order"]):
        key = previous["order"][index-1]
        return next((dict(m,number=index) for m in directory["elements"] if m["id"]==key),None)


def build(data, permissions, *, previous=None, pin=None, result_reference=False, knowledge_only=False):
    if set(data) - {"request","context","reference","project","scope","mode","stream","version"}:
        raise PlanError("存在未获准的上下文字段")
    ctx = context_for({k:data.get(k) for k in ("request","context")},knowledge_only=knowledge_only)
    if (data.get("mode") not in ("answer","plan") or type(data.get("stream")) is not bool
            or data.get("scope") not in ("normal","check","flow_x")):
        raise PlanError("请选择回复方式和任务范围")
    selected = data.get("reference")
    row = None
    if selected is not None:
        if (not isinstance(selected,dict) or set(selected)!={"id","digest","use"}
                or selected["use"] not in ("read","copy")):
            raise PlanError("参考来源无效")
        row = registry.reference(selected["id"])
        if not row.get("digest") or row["digest"] != selected["digest"]:
            raise PlanError("参考来源或附件已变更")
    question = ctx["request"]
    kind = "guide" if knowledge_only else tool_policy.intent(question)
    inquiry = kind is not None
    copy = bool(row and selected["use"] == "copy" and data["mode"]=="plan" and not inquiry)
    if copy:
        if not row["usable"] or ctx["running"] or "write" not in permissions:
            raise PlanError("当前不能以此来源建立副本")
        src = registry.source(row)
        if registry.fingerprint(src) != row["digest"]:
            raise PlanError("参考输入已变化")
        params = _parameters(src["config"])
        ctx.update(mode="model",route="line",dirty=True,parameters=params,units={k:PARAMETERS[k] for k in params})
        ctx.pop("focus",None)
        ctx.pop("output",None)
    scope = "check" if data["mode"]=="answer" or inquiry else data["scope"]
    if tool_policy.read_only(question):
        scope = "check"
    if copy and scope == "check":
        raise PlanError("只检查不创建副本，请改用仅参考")
    if scope == "normal" and re.search(r"(?:只|仅)(?:把|将|修改|调整|改|调).{0,8}(来流|流速)",question):
        scope = "flow_x" if re.search(r"[xX]\s*向|[xX]分量",question) else "flow"
    if scope in ("flow_x","flow") and FLOW not in ctx["parameters"]:
        raise PlanError("基准没有明确的来流矢量")
    ctx["scope"] = scope
    if knowledge_only:
        if data["mode"]!="answer" or data.get("context") is not None or row or result_reference:
            raise PlanError("资料工具只接受独立的只读问题")
        ctx = dict(request=question,scope="check",phase="问答",intent="guide",available_tools=[],allowed_actions=[])
        ctx["workbench_help"] = dict(
            project_selected=bool(data.get("project")),
            role="可解释缆索建模、协助准备与校验输入、提出计算计划、分析结果和生成报告。修改和提交计算需要权限和用户确认，本轮只讲解。",
            new_case="算例即工况，一个工程可以有多个工况。点「新建工况」，选择可写的「目标工程」或在旁边点「新建工程」并命名。"
                     "四选一：「空白工况」「从模板创建」「从已有工况复制」「从配置文件导入」。初次可从模板创建。"
                     "检查缆长、材料、边界、来流和计算时间等，校验输入，点「保存版本」，需要计算时再点「运行计算」。")
    else:
        tool_policy.bind(ctx,permissions,answer=data["mode"]=="answer",copy=copy)
    if "update_parameters" in ctx["available_tools"]:
        quantities = operation_guard.edit_targets(ctx)
        if quantities:
            ctx["quantity_targets"] = quantities
    ctx["software"], revisions = knowledge.software_snapshot()
    clarification = None
    if "requested_changes" in ctx and "output.history_interval" not in ctx["parameters"]:
        raise PlanError("当前输入没有可编辑的 output.history_interval，不能用时间步替代")
    if (not result_reference and not row and ctx.get("mode") == "model" and not ctx["running"]
            and re.search(r"(?:刚才|上次|上一次|之前|那次|最近一次|上一轮).{0,20}(?:峰值|最大张力|最大拉力|张力最大)", question)
            and not ctx["allowed_actions"]):
        clarification = "请先选中或 @ 引用要查的历史运行，并说明要看全程保存帧还是指定时间段的峰值。"
    elif _missing_direction(ctx):
        clarification = "原来是静水或没有可沿用的来流方向。请明确流向或给出三分量速度（m/s）。"
    elif kind=="ordinal":
        subject = _subject(question,ctx["software"],revisions,previous)
        if subject:
            ctx["subject"] = subject
            question = ("单元选型 "+subject["id"]+" "+subject["name"]+" "+question)[:2000]
        else:
            clarification = "无法从上一轮清单唯一确定所指的单元，请直接说出单元名称。"
    elif kind=="clarify":
        clarification = ("请用非负整数指定输出间隔的步数，例如 10 步；它不是时间步长。"
                         if re.search(tool_policy.INTERVAL,question,re.I) else "请明确要修改的参数、目标值和单位。")
    skills = [] if clarification or kind=="identity" else registry.match_skills(question,row,fallback=ctx["phase"]!="问答")
    if kind=="guide" and not row:
        skills = [s for s in skills if s.get("id")!="case-setup"]
    basis = skill_basis(skills)
    if row:
        basis["reference"] = dict(title=row["title"],status=row["status"],facts=row.get("facts"),
                                  baseline=copy,limits=row["note"])
        if row.get("evidence"):
            e = row["evidence"]
            basis["reference"]["saved_frame_peak"] = dict(force_N=e["peak_N"], time_s=e["peak_s"],
                                                           samples=e["frames"],window="全程保存帧，非逐步峰值")
    ctx["basis"] = basis
    if copy and "save_case" not in ctx["available_tools"]:
        raise PlanError("本轮不允许保存新副本，请改用仅参考")
    if ctx["phase"]=="问答":
        ctx["scope"]="check"
    notes = (knowledge.search(question, extensions=ctx["phase"]=="问答", pin=pin,
                              ranked=kind in ("guide","ordinal") and not row and ctx["phase"]=="问答")
             if not clarification else dict(items=[],unavailable=[]))
    if kind in ("guide","ordinal") and not clarification and not row and ctx["phase"]=="问答":
        card, unavailable = knowledge_queries.preview_card(question)
        notes["unavailable"].extend(unavailable)
        if card:
            if card["category"]=="组合核对":
                notes["items"].sort(key=lambda c: 0 if "wet_cycle" in c else 1 if c["category"]=="专项算例" else 2)
            # Keep the reviewed model list first for selection and ordinal follow-ups.
            index = 1 if notes["items"] and "wet_cycle" in notes["items"][0] else 0
            notes["items"].insert(index,card)
            notes["items"] = [dict(c,alias="资料 K"+str(i)) for i,c in enumerate(notes["items"][:3],1)]
    built = dict(outbound=ctx,skills=skills,reference=row,copy=copy,unavailable=notes["unavailable"],
                 catalog_revisions=revisions)
    if "generation" in notes:
        built["knowledge_generation"] = notes["generation"]
    if "search_mode" in notes:
        built["search_mode"] = notes["search_mode"]
    if notes["items"]:
        # Keep source revisions in the signed-off preview, not in the model's evidence.
        built["knowledge_revisions"] = {card["alias"]:card["version"] for card in notes["items"]}
        basis["knowledge"] = [{k:v for k,v in card.items() if k!="version"} for card in notes["items"]]
    if clarification:
        ctx.update(phase="问答", scope="check", available_tools=[], allowed_actions=[])
        built["clarification"] = clarification
    return built


def check_plan(raw, built):
    ctx = built["outbound"]
    plan = validate_plan(raw,ctx)
    if "question" in plan:
        return plan
    tools = {s["tool"] for s in plan["steps"]}
    if ctx["scope"]=="check" and tools - tool_policy.READ_ONLY:
        raise PlanError("只检查的请求不能修改或执行")
    if (tools & tool_policy.PERMISSION.keys()) - set(ctx["allowed_actions"]):
        raise PlanError("当前工程没有对应操作权限")
    changes = plan["steps"][0]["arguments"].get("changes",{})
    if "engineering_study" in built and (tools != {"run_batch"} or
            plan["steps"][0]["arguments"]["axes"] != built["engineering_study"]["axes"]):
        raise PlanError("计算范围与对照任务不一致，请重新规划。")
    if "structured_changes" in built:
        if tools != {"update_parameters"} or changes != built["structured_changes"]:
            raise PlanError("本轮只允许预览已核对的草稿修改。")
    else:
        operation_guard.check_plan(ctx, changes, tools)
    if ctx["scope"] in ("flow","flow_x"):
        if "run_solver" in tools and not re.search(r"运行|求解|计算|跑|\brun\b", ctx["request"], re.I):
            raise PlanError("只修改来流时不能附带运行，请明确是否需要计算")
        if set(changes) != {FLOW}:
            raise PlanError("只允许改变指定来流，不能漏改或附带修改其他参数")
        before, after = ctx["parameters"][FLOW], changes[FLOW]
        if ctx["scope"]=="flow_x" and after[1:] != before[1:]:
            raise PlanError("只允许改变 X 向来流")
        requested = re.findall(r"([+-]?\d+(?:\.\d+)?)\s*(?:m/s|米/秒)",ctx["request"],re.I)
        if ctx["scope"]=="flow_x" and len(requested)==1 and after[0]!=float(requested[0]):
            raise PlanError("计划中的 X 向来流与指定值不一致")
        if before == after:
            raise PlanError("来流没有变化")
    if built["copy"]:
        if tools & {"cancel_run","get_run_status"}:
            raise PlanError("新副本没有历史运行")
        row = built["reference"]
        candidate = registry.preview(row["id"],row["digest"],changes)
        plan["candidate_digest"] = candidate["candidate_digest"]
    return plan


def recheck(plan, built):
    """Revalidate the exact server-side steps, including the implicit save of a copy."""
    if built.get("modeling"):
        from . import modeling_intent
        step = plan["steps"][0]
        proposal=step if built.get("structured") else dict(tool=step["tool"], **step["arguments"])
        if modeling_intent.check(proposal,built)!=plan:
            raise PlanError("建模提议已失效")
        return
    if not plan or "steps" not in plan or check_plan({"steps":plan["steps"]},built)!=plan:
        raise PlanError("已生成的计划与本轮授权不符，请重新规划")
    tools = {s["tool"] for s in plan["steps"]}
    if built["copy"] or ("run_solver" in tools and ("update_parameters" in tools or built["outbound"]["dirty"])):
        if "save_case" not in built["outbound"]["allowed_actions"]:
            raise PlanError("本轮没有授权运行前保存")
