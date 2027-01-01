"""F20-12a: read-only, versioned inventory of the existing Agent adapters.

Nothing here dispatches a call. In particular, presence in a project catalogue
never replaces runtime binding, plan validation, permissions or user approval.
"""
from copy import deepcopy

from dynamics_solver_contracts.project_actions import ACTIONS, MODELING, VERSION as ACTION_VERSION

from . import (assessment, capabilities, draft_skills, execution, file_commands,
               knowledge_queries, mesh_study, model_diagnostics, personal_skills, planner,
               project_actions, registry, skill_catalog, skill_runner, task_commands,
               tool_policy, tool_schemas as schemas, view_commands, study_tools, editor_tools)


class InvalidBuiltinSkill(ValueError):
    """An installed skill failed validation, independently of the user's request."""


VERSION = 1
_PLAN_AREAS = {
    "get_current_case": "M01", "validate_case": "M02", "update_parameters": "M04 M05 M06 M07 M08 M12 M13 M15 M20 M21",
    "save_case": "P06", "run_solver": "T01", "run_batch": "T09 T10 T12", "get_run_status": "T02",
    "cancel_run": "T03", "get_result": "V09", "get_run_input": "V06", "get_tension_history": "V10",
    "set_view": "V02", "set_playback_time": "V07", "set_cloud": "V08", "select_result": "V09",
    "review_tension": "V16", "review_shape": "V16", "review_displacement": "V16",
    "review_energy": "V17", "review_mesh": "V17",
}
_TASK_AREAS = {"list": "T05 T11", "status": "T02 T05 T08", "track": "T04", "recover": "T06",
               "cancel": "T03 T08 T11", "retry": "T07", "reconcile": "T06 T07"}
_KNOWLEDGE = {"get_parameter_schema": "查参数字典与单位", "get_capabilities": "查能力与限制",
              "search_knowledge": "检索理论资料", "search_cases": "查参考工况",
              "search_validation": "查验证记录", "read_document": "按本轮检索引用读取资料",
              "get_case_details": "核对参考工况详情"}
_FILES = {
    "import_case": ("draft.import", "X01 X02"), "import_grid": ("import.grid", "M11 X01 X02"),
    "import_motion": ("import.motion", "M09 X01 X02"), "results_zip": ("export.results", "X05"),
    "report_html": ("export.report", "X05"),
    **{k: ("export.input", "X03") for k in ("input_json", "input_zip", "original", "revision_zip")},
    **{k: ("export.curve", "X04") for k in ("curve_csv", "curve_png", "curve_svg")},
}
# Effect and authority are deliberately independent of the human-readable description.
_PERMISSIONS = {"read": "read", "view": "view", "draft": "write", "save": "write",
                "submit": "run", "cancel": "cancel", "reconcile": "write", "project": "workspace",
                "open": "read", "import": "write", "download": "read", "report": "write"}
_AVOID = {"read": "不修改数据，不代替缺失的计算。", "view": "不改物理参数，不提交计算。",
          "draft": "不自动保存或重新求解。", "save": "不代替草稿修改或提交计算。",
          "submit": "已有结果、仅查询或未确认时不得提交。", "cancel": "不能和重试或其他动作合并。",
          "reconcile": "核对回执或补传，不重新求解。", "project": "不能代替建工况或成员授权。",
          "open": "不改变已保存的输入。", "import": "不接收文件路径，不代替用户选择文件。",
          "download": "不指定本机路径，不把下载提示当作文件落盘。",
          "report": "不用于批量报告，不重新求解。"}
_USE = {
    "get_current_case": "查看当前未保存的草稿；查运行快照用 get_run_input。",
    "get_run_input": "核对打开的历史运行实际使用的输入，而非当前草稿。",
    "get_tension_history": "读取全程保存帧的缆口张力与峰值，不是逐步采样。",
    "update_parameters": "只改本轮开放的物理参数，数值按标注单位填写。",
    "mesh.remesh": "重划物理网格并检查载荷重绑，不是显示视窗网格。",
    "run_batch": "提交锁定版本的工况批次或明确给定参数值的扫描。",
    "task.recover": "重新查看原任务，不产生新计算。", "task.retry": "按原输入重算一个失败步骤。",
    "file.report_html": "按页面当前单次或对照结果生成中文 HTML 报告。",
}


def _entry(handler):
    if not callable(handler):
        raise ValueError("缺少工具处理器")
    return handler.__module__.split(".")[-1] + "." + handler.__qualname__


def _page_handler(name, channel):
    # Static pointers for auditing only, never evaluated as code or a request path.
    if name in editor_tools.HELP:
        return "agent_editor.js:execute"
    if channel in ("file", "view", "draft_skill"):
        return {"file": "agent_files.js:execute", "view": "agent_view.js:execute",
                "draft_skill": "agent_remesh_skill.js:mount"}[channel]
    if name in ACTIONS:
        return "agent_modeling.js:apply" if name in MODELING else "agent_projects.js:apply"
    if name in tool_policy.PLANNABLE:
        return "agent.js:applyBatch" if name == "run_batch" else "agent.js:execute"
    raise ValueError("缺少页面处理器：" + name)


class _Catalog:
    def __init__(self):
        self.capabilities = capabilities.catalog()
        self.rows = {}

    def add(self, name, refs, area, title, inputs, evidence, permission, effect, approval,
            channel, preview, execute, verify, *, version=1, conditions=(), runs=0, retry="preview",
            personal=False, use=None, origin=None):
        if name in self.rows or not name or type(version) is not int or version < 1:
            raise ValueError("重复工具或无效版本：" + name)
        if effect not in _PERMISSIONS or _PERMISSIONS[effect] != permission or approval is not (effect != "read"):
            raise ValueError("操作影响、权限或审批不一致：" + name)
        if (not title or not evidence or not refs or not area or not verify
                or not set(inputs["required"]) <= inputs["properties"].keys()):
            raise ValueError("不完整的工具契约：" + name)
        if (type(runs) is not int or not 0 <= runs <= 32 or (runs > 0) != (effect == "submit")
                or retry not in ("preview", "request_id", "check_status")):
            raise ValueError("计算预算或重试方式无效：" + name)
        for ref in refs:
            if ref in self.capabilities:
                cap = self.capabilities[ref]
                valid = ("connected", "interactive") if channel in ("file", "page") else ("connected",)
                if cap["software"] != "supported" or cap["agent"] not in valid or cap["permission"] != permission:
                    raise ValueError("能力未接入或权限不一致：" + name)
            elif not (ref == "knowledge." + name and name in knowledge_queries.TOOLS):
                raise ValueError("缺少能力来源：" + name)
        page = channel in ("page", "file", "view", "draft_skill")
        grants = ["read"] if permission in ("read", "view") else ["read", permission]
        if channel == "background_skill":
            grants.append("write")
        requirements = dict(permissions=grants, approval=approval, requires_page=page,
                            conditions=list(conditions), runtime_recheck=True)
        if name == "run_batch":
            requirements["scan_permissions"] = ["read", "write", "run"]
        handler = _page_handler(name, channel) if page else _entry(execute)
        if channel == "plan":
            # Background-capable steps are not standalone backend commands.
            requirements["background_plan"] = dict(compile=_entry(execution.compile_plan),
                                                   verify=_entry(execution.verify),
                                                   conditions=["pool", "plans", "save_or_run"])
            requirements["page_alternative"] = _page_handler(name, channel)
        visibility = "owner" if personal else "workspace" if permission == "workspace" else "project"
        self.rows[name] = dict(
            id=name, version=version, capability_ref=sorted(refs), areas=area.split(),
            description=title, use_when=use or _USE.get(name, title), avoid_when=_AVOID[effect],
            input_schema=inputs, output_schema=dict(type="object", evidence=evidence),
            requirements=requirements, effects=[effect], channel=channel, retry=retry,
            preview=_entry(preview), execute=handler,
            verify=verify, cost=dict(max_new_runs=runs), visibility=visibility,
            disclosure="summary_and_refs", origin=origin or name,
            status="page_only" if page else "read_only" if effect == "read" else "executable")

    def plans(self):
        if {k for k, t in tool_policy.TOOLS.items() if t.background} != execution.OPERATIONS:
            raise ValueError("后台计划白名单不一致")
        for name, spec in tool_policy.TOOLS.items():
            ref = "tool." + name
            common = (name, [ref], _PLAN_AREAS[name], self.capabilities[ref]["title"],
                      schemas.plan(name, spec), spec.returns, spec.permission)
            if spec.channel == "evidence":
                self.add(*common, "read", False, "evidence", assessment.resolve, assessment.review,
                         "assessment", conditions=["bound_runs"], use=spec.description)
                continue
            if spec.channel != "plan" or tool_policy.PLANNABLE.get(name) != spec:
                raise ValueError("未知计划通道：" + name)
            effect = {"save_case": "save", "update_parameters": "draft", "run_batch": "submit",
                      "run_solver": "submit", "cancel_run": "cancel"}.get(name, spec.permission)
            conditions = ["bound_result"] if spec.result else []
            if name in ("run_batch", "run_solver"):
                conditions.append("saved_revision")
            if name == "get_tension_history":
                conditions.append("background_only_after_run")
            if name in ("cancel_run", "get_run_status"):
                conditions.append("active_run")
            if name == "run_batch":
                conditions.extend(("pinned_sources", "single_step"))
            if name == "cancel_run":
                conditions.append("single_step")
            self.add(*common, effect, effect != "read", "plan" if spec.background else "page",
                     planner.validate_plan, execution.advance if spec.background else None,
                     spec.returns, conditions=conditions, runs={"run_batch": 32, "run_solver": 1}.get(name, 0),
                     retry="check_status" if effect in ("save", "submit", "cancel") else "preview")

    def projects(self):
        for name, action in ACTIONS.items():
            if action["version"] != ACTION_VERSION:
                raise ValueError("旧工程命令版本与适配器不匹配：" + name)
            effect = {"read": "read", "page": "open" if action["permission"] == "read" else "draft",
                      "interaction": "draft" if name == "draft.review" else "import",
                      "write": "project" if name == "project.create" else "save"}[action["effect"]]
            page = action["requires_page"]
            if type(page) is not bool or (effect != "read" and not page):
                raise ValueError("工程操作缺失原页面确认：" + name)
            self.add(name, [name], action["area"], action["label"], schemas.project(name, action["arguments"]),
                     action["verify"], action["permission"], effect, action["approval"],
                     "page" if page else "query", project_actions.preview, None if page else project_actions.preview,
                     action["verify"], version=action["version"], retry=action["retry"])

    def tasks(self):
        commands = task_commands.TaskCommands
        for key, label in task_commands.ACTIONS.items():
            name = "task." + key
            effect = {"cancel": "cancel", "retry": "submit", "reconcile": "reconcile"}.get(key, "read")
            write = key in task_commands.WRITES
            conditions = ["task_scope" if key == "list" else "bound_task"]
            if key == "retry":
                conditions.extend(("pool", "original_submitter", "one_failed_or_timed_out_step"))
            elif key == "cancel":
                conditions.append("cancellable_steps")
            elif key == "reconcile":
                conditions.append("needs_review")
            self.add(name, [name], _TASK_AREAS[key], label, schemas.obj({}), "task",
                     task_commands.WRITES.get(key, "read"), effect, write, "task", commands.preview,
                     commands.confirm if write else commands.interpret, "task",
                     conditions=conditions,
                     runs=int(key == "retry"), retry="check_status" if write else "preview")

    def pages(self):
        for name, area, title in (
            ("editor.schedule","M14","编辑收放缆时序与加减速曲线"),
            ("editor.history","M03","撤销或重做草稿编辑"),
            ("editor.defaults","M03","恢复单个参数默认值"),
            ("editor.screen","P11","切换建模与已加载结果"),
            ("editor.model","M04 M05","切换单元、积分器与物理模型"),
            ("editor.seabed","M11 M12","切换海床、接触和摩擦"),
            ("editor.payout","M13 M15","切换收放模式、材料输运和节点策略"),
            ("editor.solver","M20 M21","设置求解与历史输出参数"),
        ):
            effect = "view" if name=="editor.screen" else "draft"
            ref = "tool.set_view" if effect=="view" else "tool.update_parameters"
            self.add(name, [ref], area, title, editor_tools.contract(name), "editor_preview",
                     _PERMISSIONS[effect], effect, True, "page", editor_tools.validate, None,
                     "agent_editor.js:prepare", conditions=["origin_page"])
        cmds = view_commands.ViewCommands
        groups = (("inspection", view_commands.INSPECTION, "云图、色标、选择与极值", "V08 V09"),
                  ("curves", view_commands.CURVES, "时程与沿缆分布", "V11"),
                  ("events", view_commands.EVENTS, "收放事件定位", "V12"),
                  ("comparison", view_commands.COMPARISON, "多算例对比", "V13 V14 V15"))
        scene = set(view_commands.FIELDS).difference(*(fields for _, fields, _, _ in groups))
        for key, fields, title, areas in groups + (("scene", scene, "三维场景与回放", "V02 V03 V04 V05 V06 V07"),):
            keys = set(fields)
            if key == "curves":
                keys.update(("pick", "time_s", "side", "frame"))
            elif key == "inspection":
                keys.update(scene)
            args = schemas.view(keys)
            if key != "comparison":
                args["properties"]["open"] = dict(type="boolean", const=True, contract="pinned_history")
            self.add("view." + key, ["view." + k for k in keys], areas, title, args,
                     "view", "view", "view", True, "view", cmds.preview, None, _entry(cmds.check),
                     conditions=["origin_page"] if key == "scene" else ["origin_page", "bound_result"],
                     origin="view-commands")
        files = file_commands.FileCommands
        for group in (file_commands.IMPORTS, file_commands.INPUTS, file_commands.RESULTS):
            for key, title in group.items():
                ref, areas = _FILES[key]
                effect = "import" if group is file_commands.IMPORTS else "report" if key == "report_html" else "download"
                self.add("file." + key, [ref], areas, title, schemas.obj({"file": schemas.choice([key])}, ["file"]),
                         "file_action", _PERMISSIONS[effect], effect, True, "file", files.preview,
                         None, _entry(files.check), conditions=["bound_result" if group is file_commands.RESULTS
                                                               else "origin_page"], origin=key)

    def lookups(self):
        interval = dict(type="array", minItems=2, maxItems=2, items=schemas.number("s", minimum=0))
        self.add("study.trace", ["tool.review_tension","tool.review_energy"], "V16 V17",
                 "张力变化与收放、外载、能量和事件核对", schemas.obj(dict(window_s=interval)), "evidence",
                 "read", "read", False, "evidence", study_tools.validate, study_tools.inspect,
                 "published_run", conditions=["bound_result"])
        self.add("study.report", ["tool.review_tension"], "T12 V17 X05", "解释多轮综合验证报告",
                 schemas.obj(dict(topic=schemas.choice(study_tools.TITLES))), "assessment",
                 "read", "read", False, "evidence", study_tools.validate, study_tools.inspect,
                 "verified_rounds", conditions=["bound_result","plans"])
        self.add("study.plan", ["tool.review_tension"], "T12 V16 V17 H08", "按证据规划验证，复用已有计划",
                 schemas.obj({}), "study_proposal", "read", "read", False, "evidence",
                 study_tools.validate, study_tools.inspect, "verified_rounds", conditions=["bound_result","plans"])
        self.add("study.history", ["tool.review_tension"], "H08", "当前运行的个人验证计划列表",
                 schemas.obj({}), "study_history", "read", "read", False, "evidence",
                 study_tools.validate, study_tools.inspect, "verified_rounds", conditions=["bound_result","plans"])
        for name, keys in knowledge_queries.TOOLS.items():
            self.add(name, ["knowledge." + name], "H03", _KNOWLEDGE[name], schemas.knowledge(name, keys),
                     "sources", "read", "read", False, "knowledge", knowledge_queries.query,
                     knowledge_queries.query, "generation")
        diagnostic = model_diagnostics.Diagnostics
        self.add("diagnose", ["tool.validate_case"], "M02", "诊断当前建模问题，只建议修正",
                 schemas.obj({}), "issues", "read", "read", False, "query", diagnostic.preview,
                 diagnostic.interpret, _entry(diagnostic.check), conditions=["draft"])

    def skills(self, items):
        descriptions, seen = [], set()
        for item in items:
            if item["id"] in seen or item["source"] not in ("personal", "builtin"):
                raise ValueError("重复技能或未知来源")
            seen.add(item["id"])
            personal = item["source"] == "personal"
            if not item["preview"]:
                if not personal and "reason" in item:
                    raise InvalidBuiltinSkill("内置技能版本不可验证：" + item["id"])
                if not personal:
                    descriptions.append(dict(id=item["id"], version=item["version"], title=item["title"]))
                continue
            mode = item["mode"]
            if mode == "read" and item["operation"] == "evidence.review_mesh":
                args = ("tool.review_mesh", "read", "read", "skill", skill_runner.Previews.prepare,
                        skill_runner.Previews.execute, "facts", 0)
            elif not personal and mode == "background" and item["operation"] == "scan.prepare":
                args = ("tool.run_batch", "run", "submit", "background_skill", mesh_study.preview,
                        mesh_study.advance, _entry(mesh_study.verify), 3)
            elif not personal and mode == "draft" and item["operation"] == "mesh.remesh":
                args = ("mesh.remesh", "write", "draft", "draft_skill", draft_skills.preview, None, "mesh", 0)
            else:
                raise ValueError("未登记的技能适配器")
            ref, permission, effect, channel, preview, execute, verify, runs = args
            if item["limits"]["new_runs"] != runs:
                raise ValueError("技能预算与实际操作不一致")
            self.add("skill." + item["id"], [ref], "H03", item["title"], schemas.skill(item["inputs"]),
                     "skill_receipt", permission, effect, mode != "read", channel, preview, execute, verify,
                     version=item["version"], runs=runs, personal=personal, origin=item["operation"],
                     conditions=["pinned_skill_version"], retry="check_status" if runs else "preview")
            self.rows["skill." + item["id"]]["source_digest"] = item["digest"]
        return descriptions


def _build(items):
    try:
        return _compile(items)
    except (KeyError, AttributeError, TypeError) as exc:
        raise ValueError("缺少已登记的字段、操作影响或处理器") from exc


def _compile(items):
    catalog = _Catalog()
    catalog.plans()
    catalog.projects()
    catalog.tasks()
    catalog.pages()
    catalog.lookups()
    descriptions = catalog.skills(items)
    gaps = [v for v in catalog.capabilities.values() if v["agent"] in ("not_connected", "not_applicable")]
    covered = {ref for row in catalog.rows.values() for ref in row["capability_ref"]}
    if set(catalog.capabilities) - covered - {v["id"] for v in gaps}:
        raise ValueError("存在未映射的已接入能力")
    return catalog.rows, descriptions, gaps


def _snapshot(rows):
    tools = deepcopy(sorted(rows, key=lambda r: r["id"]))
    return dict(version=VERSION, generation=registry.fingerprint([VERSION, tools]), tools=tools)


def inventory():
    """Offline inventory only. No identity, personal skills, service or project I/O."""
    rows, guides, gaps = _build(skill_catalog.discover()["items"])
    return dict(_snapshot(rows.values()), guides=guides, gaps=gaps)


def workspace_creation():
    """Separate from project grants: any signed-in account may own a new project."""
    catalog = _Catalog()
    catalog.projects()
    row = catalog.rows["project.create"]
    if row["visibility"] != "workspace" or not row["requirements"]["approval"]:
        raise ValueError("工程创建必须在工作区范围内确认")
    return row


def workspace_case_guide():
    """Routing hint only. Project selection and all edits are explicit page actions."""
    return dict(id="case.guide", visibility="workspace", channel="guide", effects=["read"],
                description="引导用户新建算例或工况。即使没有名称、工程、创建方式或参数也可开始。"
                "先在页面选择或新建工程，再选空白、模板、复制或导入。不执行写入，不代替用户确认。")


def workspace_knowledge():
    """The signed-in start screen may consult public help, not project data."""
    catalog = _Catalog()
    catalog.lookups()
    row = catalog.rows["search_knowledge"]
    if row["channel"] != "knowledge" or row["effects"] != ["read"] or row["requirements"]["approval"]:
        raise ValueError("工作区问答只能查询公开资料")
    return row


def for_project(service, project, *, read_only=False, page=False):
    """Server-side metadata ceiling; the caller cannot supply roles or a skill owner."""
    grants = set(service.project_access(project)["permissions"])
    if "read" not in grants:
        return _snapshot([])
    from dynamics_solver_backend import mysql_plans
    background = bool(service.pool and mysql_plans.enabled())
    rows, _, _ = _build(personal_skills.catalog(service.identity)["items"])
    visible = []
    for row in rows.values():
        req = row["requirements"]
        if row["visibility"] == "workspace" or not grants.issuperset(req["permissions"]):
            continue
        if (read_only and row["effects"] != ["read"]) or (req["requires_page"] and not page):
            continue
        if "pool" in req["conditions"] and not service.pool:
            continue
        if "plans" in req["conditions"] and not mysql_plans.enabled():
            continue
        if row["id"] == "run_batch" and not grants.issuperset(req["scan_permissions"]):
            row["input_schema"] = schemas.obj({"axes": dict(type="array", maxItems=0)}, ["axes"])
            req["conditions"].append("saved_cases_only")
            row["use_when"] = "仅提交已保存的工况批次，不可参数扫描。"
        if not background and row["channel"] == "background_skill":
            continue
        if not background and row["channel"] == "plan":
            if not page:
                continue
            req["requires_page"] = True
            del req["background_plan"]
            row.update(status="page_only", channel="page", execute=req.pop("page_alternative"))
        visible.append(row)
    return _snapshot(visible)


def descriptions(snapshot):
    """Minimal untrusted descriptions, never a dispatch table or a transport grant."""
    keys = ("id", "version", "description", "use_when", "avoid_when", "input_schema",
            "output_schema", "effects", "cost")
    result = []
    for tool in snapshot["tools"]:
        if tool["visibility"] != "project":
            continue
        row = deepcopy({k: tool[k] for k in keys})
        row.update({k: tool["requirements"][k] for k in ("approval", "requires_page")})
        result.append(row)
    return result
