"""Only the three typed workbench workflows have executable OpenCode adapters."""
from dynamics_solver_agent import (draft_skills, mesh_study, personal_skills, registry,
                                   skill_catalog, skill_planner, skill_runner)
from dynamics_solver_backend import mysql_plans

from . import compare_tools, page_tools
from .modeling import check
from .workbench_mcp import select, tool


HANDLE = dict(type="string", minLength=1, maxLength=64)
VALUE = dict(type="number", minimum=0)
TOOLS = [
    tool("list_skills", "列出工程助手内置技能和执行模式。仅在用户询问自己的技能时 include_personal=true。",
         include_personal=dict(type="boolean")),
    tool("read_skill", "读已登记技能的适用条件、步骤和检查项，不能执行。使用目录返回的 skill。",
         ["skill"], skill=HANDLE),
    tool("propose_mesh_review", "数值读数：返回两三档网格在指定保存时刻的各自数值和最细两档绝对差。"
         "只读，不画图、不重算。当前对比页全部可见运行用 use_visible=true，另选来源才填 sources，二选一。"
         "需要时刻和物理量，个人预设可沿用已有默认值。容差单位 N 或 m。",
         use_visible=dict(type="boolean",enum=[True],description="锁定当前可见的两三份运行和版本"),
         sources=dict(type="array",items=compare_tools.SOURCE,minItems=2,maxItems=3),
         skill=HANDLE, time_s=VALUE, tolerance=VALUE, quantity=dict(type="string",
             enum=["fairlead_tension","min_z","tip_z"],description="缆口张力、整缆最低点高度、缆末端高度，按此顺序对应")),
    tool("propose_page_skill_mesh", "技能 remesh-cable：均匀重划当前建模草稿并重绑载荷。"
         "指定段数 segments 或最大间距 max_ds_m 二选一，不保存、不计算。",
         segments=dict(type="integer",minimum=1,maximum=100000), max_ds_m=VALUE),
    tool("propose_mesh_study", "技能 mesh-study：用当前最新保存版本生成后台网格研究待审批计划。"
         "两三档间距 m，budget 是用户允许的新计算次数上限，tolerance_N 是可选缆口峰值差上限。"
         "必须在后台计划另行批准才计算。", ["sizes_m","budget"],
         sizes_m=dict(type="array",items=VALUE,minItems=2,maxItems=3),
         budget=dict(type="integer",minimum=2,maximum=3), tolerance_N=VALUE),
]
READS = {t.name for t in TOOLS[:2]}
PROPOSALS = {t.name for t in TOOLS[2:]}
for t in TOOLS[2:]:
    t.annotations.readOnlyHint = t.annotations.idempotentHint = False


def _catalog(bridge, personal):
    if personal:
        return personal_skills.catalog(bridge.batch_service.identity)["items"]
    return skill_catalog.discover()["items"]


def _skill(bridge, handle):
    entry = bridge.sources.refs.get(handle)
    if entry:
        check(entry["kind"] == "skill", "请使用技能目录中的引用。")
    rows = _catalog(bridge, bool(entry))
    for row in rows:
        if entry:
            if row["source"] != "personal" or entry["pin"] != select(row,"id","version","digest"):
                continue
        elif row["source"] != "builtin" or row["id"] != handle:
            continue
        check(row.get("preview") or row["mode"] == "description", "该技能当前不可执行。")
        bridge.sources.cite(dict(source="个人技能" if entry else "内置技能", **select(row,"title","version")))
        return row
    check(False, "技能不可用或版本已变化，请重新查看目录。")


def read(bridge, name, args):
    if name == "list_skills":
        rows = []
        for row in _catalog(bridge, args.get("include_personal") is True):
            item = select(row,"title","source","mode","version","preview")
            if row["source"] == "personal":
                entry = dict(kind="skill", pin=select(row,"id","version","digest"))
                item["skill"] = bridge.sources.pin("S",entry)
            else:
                item["skill"] = row["id"]
            rows.append(item)
        return dict(items=rows, limits="description 仅提供指引；read 核对历史；draft 修改草稿；background 需另行批准。")
    row = _skill(bridge, args["skill"])
    info = select(row,"title","source","mode","version","preview","defaults","inputs","limits")
    if row["source"] == "builtin":
        skill = next(r for r in registry.skill_index() if r["id"] == row["id"])
        info.update(select(registry._load_skill(skill),"content","checklist"))
    return info


def visible_runs(page):
    if page.get("display",{}).get("tab") != "compare":
        return []
    return [r for r in page.get("comparison",{}).get("items",[]) if r["visible"]]


def review_sources(bridge, page, args):
    check(("sources" in args) != ("use_visible" in args), "请在可见运行与指定来源中二选一。")
    if "sources" in args:
        check(isinstance(args["sources"],list) and 2 <= len(args["sources"]) <= 3, "请指定两三份运行。")
        return compare_tools._additions(bridge,page,[],args["sources"])
    # compare_tools.resolve has checked the project, publication, revision and distinct run IDs.
    rows = visible_runs(page)
    check(args["use_visible"] is True and 2 <= len(rows) <= 3, "请在对比页显示两三份运行或明确指定来源。")
    return [dict(name=r["name"],ref=select(r,*compare_tools.IDS)) for r in rows]


def prepare(bridge, name, args):
    page = bridge.page or {}
    check(page.get("project_id"), "请打开目标工程。")
    pid, service = page["project_id"], bridge.batch_service
    mode, handle, permission = {
        "propose_mesh_review": ("read",args.get("skill","review-mesh"),"read"),
        "propose_page_skill_mesh": ("draft","remesh-cable","write"),
        "propose_mesh_study": ("background","mesh-study","run")
    }[name]
    grant = bridge._access(pid,permission)
    row = _skill(bridge,handle)
    check(row["mode"] == mode and row["preview"], "该技能不支持此操作，请核对目录。")
    data = dict(project=pid, **select(row,"id","version","workflow_version","digest"))
    skill = select(row,"title","source","version","mode")
    view = dict(project=dict(project_id=pid, name=page["project_name"]),skill=skill)
    plan = dict(action=name,grant=grant,page_binding=bridge.binding,preview=view,data=data)
    base = dict(case_id=page.get("case_id"), revision_id=page.get("revision_id"))
    if mode == "draft":
        editor = page.get("editor") or {}
        check(editor.get("length_m"), "请打开已生成网格的建模草稿。")
        data.update(**base, length_m=editor["length_m"],target=args)
        result = draft_skills.preview(service,data)
        mesh = dict(ds=result["action"]["args"]["ds"], policy=dict(kind="uniform"))
        plan = page_tools.prepare(bridge,"propose_page_mesh",mesh)
        plan.update(action=name,data=data)
        plan["preview"].update(skill=skill,target=args)
    elif mode == "read":
        check(set(args) <= {"sources","use_visible","skill","quantity","tolerance","time_s"}, "请检查只读核对参数。")
        sources = review_sources(bridge,page,args)
        data["inputs"] = dict(runs=[dict(kind="run",**s["ref"]) for s in sources],
                              **select(args,"quantity","time_s","tolerance"))
        result = skill_planner.preview(service,data)
        check(result["status"] == "preview", "请补全两三档已完成运行、核对物理量和保存时刻（秒）。")
        plan["plan_digest"] = result["plan_digest"]
        names = {s["ref"]["run_id"]: s["name"] for s in sources}
        view["runs"] = [dict(name=names[r["ref"]["run_id"]],ds_m=r["ds_m"],**r["ref"])
                        for r in result["plan"]["runs"]]
        view.update(select(result["plan"],"query","quantity_label","unit","effects"))
    else:
        check(base["revision_id"] and "unsaved_parameters" not in page and "base" not in args,
              "请先打开并保存基准版本，不能使用未保存输入。")
        bridge._access(pid,"write")
        data["inputs"] = dict(base=base,**args)
        # Keep the exact verified spec private. Only the original plan UI can approve execution.
        spec = mesh_study.preflight(service,data)
        plan["study"] = select(spec,"grant","candidate_digest","solver_build","steps","run_limit")
        view.update(case=dict(case_id=base["case_id"],name=spec["name"]),base_revision=base["revision_id"],
                    sizes_m=spec["axes"][0]["values"],**select(spec,"grids","budget","tolerance_N"))
    return plan


def commit(bridge, plan, owner):
    service, data, view = bridge.batch_service, plan["data"], plan["preview"]
    if "page_command" in view:
        return dict(page_command=view["page_command"])
    if "study" in plan:
        spec = mesh_study.preflight(service,data)
        check(select(spec,*plan["study"]) == plan["study"] and spec["grids"] == view["grids"],
              "网格研究输入已变化，请重新核对。")
        row = mysql_plans.save(service.identity,spec)
        return dict(study_id=row["plan_id"])
    tickets = skill_runner.Previews()
    preview = tickets.prepare(owner,service,data)
    check(preview.get("plan_digest") == plan["plan_digest"], "核对来源已变化。")
    result = tickets.execute(owner,service,dict(project=data["project"],**select(preview,"plan_digest","preview_id")))
    facts = result["facts"]
    runs = [dict(name=source["name"],run_id=source["run_id"],ds_m=source["ds_m"],**select(r,"value","delta"))
            for source,r in zip(view["runs"],facts["runs"])]
    return dict(mesh_review=dict(runs=runs,checks=facts["checks"],
                                 **select(view,"query","quantity_label","unit"),
                                 **select(result["receipt"],"finest_abs_delta","writes","new_runs")))
