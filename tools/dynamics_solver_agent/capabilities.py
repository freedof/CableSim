"""Public capability statements. Not a grant, execution plan or access to project data."""
import re
import unicodedata

from dynamics_solver_contracts.project_actions import ACTIONS
from . import registry, tool_policy

VERSION = 1
ELEMENTS = ("centerline-lumped", "der-axial", "der-axial-bending", "quadratic-rod")
CONDITIONS = {"element": ELEMENTS, "water": ("still", "uniform"),
              "operation": ("fixed", "round-trip"), "bed": ("none", "flat", "grid")}

# An interface without an Agent binding is not a missing solver feature.
MANUAL = {
    "view.orbit": ("视图自由旋转与平移", "V03", "在三维视口手动旋转或平移。助手可切换预设视角。"),
}
FILES = {
    "import.grid": ("导入海床网格", "X02", "用户选文件，仅绑定当前草稿已配置的海床网格路径。"),
    "import.motion": ("导入轨迹附件", "X02", "用户选 CSV，仅绑定当前草稿已配置的拖点轨迹路径。"),
    "export.input": ("导出工况配置", "X03", "当前输入 JSON、带附件的 ZIP、导入原文或已打开的版本输入包。"),
    "export.curve": ("导出当前曲线", "X04", "确认当前曲线后下载 PNG、SVG 或 CSV。"),
    "export.report": ("导出单次计算报告", "X05", "单次或可见对比结果的中文 HTML；批量分析报告是另一项功能。"),
    "export.results": ("导出完整计算结果", "X05", "导出当前可见运行的完整 ZIP。不能代替用户选择本机保存位置。"),
}
UNSUPPORTED = {
    "solver.torsion": ("缆索截面扭转", "现有单元没有截面绕缆轴旋转自由度，不能用弯曲应力代替扭转应力。"),
    "solver.platform_feedback": ("缆力反馈求解平台运动", "可给定平台位姿及导缆口偏移，不反算平台运动。"),
    "solver.clamp": ("端部切线夹持", "固定端点位置不等于固定端部切线。"),
    "solver.waves": ("波浪水动力", "规定正弦外力不等于波浪载荷。"),
    "solver.nonuniform": ("时变或非均匀流场", "当前水流入口不能表达流速随时间或空间的分布。"),
    "solver.body": ("独立拖体动力学", "末端给定力不能计算拖体自身运动。"),
    "solver.self_contact": ("缆索自接触", "海床接触不处理缆与自身的碰撞。"),
    "solver.multiple": ("多缆相互作用", "单缆算例或批次不能求多缆间相互作用。"),
    "solver.cuda": ("CUDA 求解加速", "当前求解器没有 CUDA 计算入口。"),
    "solver.full_rod": ("完整截面姿态杆", "DerFull 和 CosseratRod 仍为预留类型。"),
}
# Short labels only. Do not expose planning instructions, credentials or session flags.
TOOL_LABELS = {
    "get_current_case": "读取当前草稿", "validate_case": "校验工况输入",
    "update_parameters": "修改已开放参数", "save_case": "保存草稿版本",
    "run_solver": "提交单次计算", "run_batch": "批量计算与参数扫描",
    "get_run_status": "查看当前运行状态", "cancel_run": "中止当前计算",
    "get_result": "读取当前帧结果", "get_run_input": "读取运行输入快照",
    "get_tension_history": "提取缆口张力时程", "set_view": "切换预设视角",
    "set_playback_time": "定位回放时刻", "set_cloud": "切换已接入的云图字段",
    "select_result": "按编号选择结果对象", "review_tension": "张力分析",
    "review_shape": "缆形对照", "review_displacement": "节点位移分析",
    "review_energy": "能量收支分析", "review_mesh": "网格收敛性分析",
}
PARITY = "界面与助手能力对照表"
PHYSICS = "架构设计与能力清单 · 当前求解范围"
BOUNDARY = "能力说明不是操作授权；执行时另查目标、权限和审批。"


def _record(key, title, source, limits, *, software="supported", agent="connected",
            compatibility="not_applicable", verification="not_assessed", permission=None):
    return dict(id=key, title=title, source=source, limits=limits, software=software, agent=agent,
                compatibility=compatibility, verification=verification, permission=permission)


def catalog():
    """Read the actual binding registries, never the user's per-turn tool shortlist."""
    # Command handlers import the context builder, which itself uses this registry.
    from . import task_commands, view_commands

    entries = {}
    for name, spec in ACTIONS.items():
        manual = spec["effect"] == "interaction"
        entries[name] = _record(name, spec["label"], PARITY+" · "+spec["area"],
                                "需要用户在工作台确认或选择文件。" if manual else "通过工作台工程与建模操作。",
                                agent="interactive" if manual else "connected", permission=spec["permission"])
    for name, spec in tool_policy.TOOLS.items():
        key = "tool."+name
        entries[key] = _record(key, TOOL_LABELS[name], "工作台工具目录 · "+name,
                               "仅限已登记的字段、对象和输入范围。", permission=spec.permission)
    for name, label in task_commands.ACTIONS.items():
        key = "task."+name
        entries[key] = _record(key, label, "F20-10f 任务操作", "限可访问的任务，恢复查看不会重算。",
                               permission=task_commands.WRITES.get(name, "read"))
    for name, label in view_commands.FIELDS.items():
        key = "view."+name
        if name in view_commands.COMPARISON:
            entries[key] = _record(key, view_commands.view_comparison.TITLES[name], "F20-10g.4 多算例对比",
                                   "以当前完成结果为 A，最多加入本工程三个对照，比较已输出的数据，不发起新计算。", permission="view")
        elif name in view_commands.CURVES or name in view_commands.EVENTS:
            title, limits = {
                "trace": ("显示结果时程曲线", "缆口张力或选中对象的输出时程；按网格不变时段显示。"),
                "profile": ("显示沿缆分布曲线", "当前或指定保存帧，横轴为距导缆口的参考长度。"),
                "station_m": ("按参考距离定位沿缆读数", "节点取最近采样位置，单元按参考区间选取。"),
                "event": ("定位收放缆事件", "按事件类型和次数定位，合并记录不能还原单次拆合。"),
                "event_frame": ("切换事件前帧和定位帧", "相邻保存帧读数不等于事件瞬间读数。"),
                "window_s": ("调整收放事件张力窗口", "单侧宽度为 25、100、500 毫秒或 1、5 秒。"),
                "overlay": ("叠加前帧缆形", "需要事件的前一保存帧。"),
            }[name]
            entries[key] = _record(key, title, "F20-10g.3 结果曲线和事件", limits, permission="view")
        elif name in view_commands.INSPECTION:
            title, limits = {
                "cloud": ("切换结果云图", "仅使用当前结果已输出的物理量，张力与有符号轴力分开。"),
                "scale": ("调整云图色标范围", "本帧、全程或同单位的自定义上下限。只改变配色，不裁剪实际读数。"),
                "pick": ("选择结果节点或单元", "从 0 开始，按当前帧编号。二次曲线杆只选采样点。"),
                "extreme": ("定位云图极值", "默认本帧，可指定全程保存帧；并列取首帧最小编号，不推断未保存的峰值。")
            }[name]
            entries[key] = _record(key, title, "F20-10g.2 结果检查", limits, permission="view")
        else:
            entries[key] = _record(key, "视图与回放："+label, "F20-10g.1 三维视图与回放",
                                   "只影响当前页面，需要相应场景或运行数据。", permission="view")
    for key, (label, area, limits) in FILES.items():
        entries[key] = _record(key, label, PARITY+" · "+area, limits,
                               permission="write" if key.startswith("import.") or key=="export.report" else "read")
    for key, (label, area, manual) in MANUAL.items():
        entries[key] = _record(key, label, PARITY+" · "+area, manual, agent="not_connected")
    for key, (label, reason) in UNSUPPORTED.items():
        entries[key] = _record(key, label, PHYSICS, reason, software="unsupported", agent="not_applicable")
    return entries


def describe():
    entries = catalog()
    return dict(version=VERSION, generation=registry.fingerprint([VERSION, entries, CONDITIONS]),
                items=list(entries.values()), wet_conditions=CONDITIONS, notice=BOUNDARY)


def wet_combination(query, card, validation, *, specific=False):
    """Distinguish a formal constraint from available evidence for this entire tuple."""
    model, op = query.get("element"), query.get("operation")
    water, bed = query.get("water"), query.get("bed")
    # Never infer an intersection by combining independent positive records.
    conflicts, missing = [], []
    entry, evidence = "未知", "未找到同条件验证"
    limits = "仅核对列出的组合；不是完整输入校验、精度保证或执行授权。"
    summary = ""
    if model == "quadratic-rod" and op == "round-trip":
        conflicts.append("二次杆正式湿缆入口只支持定长，不能用无水载恒速放缆入口完成湿缆往返。")
    if model == "quadratic-rod" and water == "uniform":
        conflicts.append("二次杆正式湿缆入口仅接受静水，不接受非零来流。")
    if bed in ("flat", "grid"):
        if model == "quadratic-rod":
            conflicts.append("二次杆正式湿缆入口不含海床。")
        if op == "round-trip":
            limits += "含一致方向附加质量的贴床输运需静水平床、纯轴向 DER、固定拖点、给定速度等条件；不能推断任意连续贴床拆合都通过。"
            if water == "uniform" or bed == "grid" or model in ("der-axial-bending", "centerline-lumped"):
                conflicts.append("该湿缆材料输运与接触组合不满足正式入口条件。")
    if conflicts:
        entry = "明确拒绝"
    if not model:
        missing.append("单元类型")
    if not op:
        missing.append("定长还是收放往返")
    if not water:
        missing.append("静水还是非零均匀流")
    if not bed:
        missing.append("是否有海床及海床类型")
    if model and op and bed in (None, "none"):
        record = card["wet_cycle" if op=="round-trip" else "wet_fixed"].get(model)
        if record:
            limits += record["limits"]
            if not conflicts:
                entry = "条件可用"
            tested = "still" if model=="quadratic-rod" else "uniform"
            if not specific and water in (None, tested):
                summary = record["verified"]
                evidence = record["entry"] + "，仅限所列条件"
                if record["entry"] == "专项验证":
                    entry = "仅专项"
    if op == "round-trip" and not model and not bed:
        limits += "贴床往返不可由开阔水域结果推断。请明确接触位置、床型、单元和来流。"
    source = card["title"]+"、工作台输入契约"
    if not missing and not conflicts and (op == "fixed" or specific) and not summary:
        # Extra qualifiers must match the same case; a broad entry is no longer evidence.
        matches = validation(query)
        if matches:
            first = matches[0]
            entry = "仅专项" if first["entry"] == "special" else "条件可用"
            evidence = "已复现登记输入的保存帧指标"
            source = first["source"]
            summary = first["title"]+"："+first["summary"]
    if not summary and not conflicts:
        missing.append("同条件验证记录")
    item = dict(alias="A1", title="湿缆组合核对", entry=entry, evidence=evidence, conditions=query,
                source=source, summary=summary or evidence, limits=limits)
    complete = all(k in query for k in CONDITIONS)
    # A test-only solver may have evidence even though the production entry refuses it.
    verification = ("special_only" if entry == "仅专项" else
                    "unverified" if not summary else "verified" if complete else "incomplete")
    compatibility = "incompatible" if conflicts else "conditional" if complete else "incomplete"
    item.update(id="solver.wet", software="conditional" if entry == "条件可用" or conflicts else "unknown",
                agent="not_applicable" if conflicts else "requires_input",
                compatibility=compatibility, verification=verification)
    return item, missing, conflicts


# Only explicit operations have aliases. Generic nouns such as “网格” are not commands.
ALIASES = {
    "project.create": r"(?:新建|创建|建立|建)(?:一个|个)?(?:空白?|新的?)?(?:工程|项目)",
    "draft.blank": r"空白(?:工况|算例)|从零建模|(?:新建|创建)(?:一个|个)?(?:新的?)?(?:工况|算例)",
    "draft.import": r"导入.{0,8}(?:case\.json|json|zip|工况配置)",
    "draft.copy": r"复制(?:已有|现有)?(?:工况|算例|版本)",
    "load.point": r"(?:施加|设置|添加|增加).{0,6}集中力",
    "load.distributed": r"(?:施加|设置|添加|增加).{0,6}分布力",
    "load.spring": r"(?:设置|添加|增加).{0,6}弹簧阻尼",
    "geometry.import": r"(?:导入|加载).{0,9}(?:缆形|缆几何|中心线)|外部缆形导入",
    "material.sections": r"分段材料|分段.{0,8}(?:材料|材质)|不同(?:缆段|位置).{0,6}不同材料",
    "mesh.remesh": r"重划网格|网格重划|载荷重绑",
    "boundary.platform": r"给定平台(?:位姿|运动)|设置平台(?:位姿|运动)",
    "tool.run_solver": r"(?:运行|发起|提交|启动)单次(?:求解|计算)|运行求解器",
    "tool.validate_case": r"(?:校验|检查)(?:当前)?(?:工况输入|输入参数|草稿)",
    "tool.run_batch": r"批量计算|参数扫描|批量分析报告",
    "tool.get_tension_history": r"(?:提取|读取|查看)缆口张力时程",
    "task.track": r"跟踪(?:计算)?任务|追踪计算进度",
    "task.cancel": r"(?:中止|取消)(?:计算)?任务",
    "view.playing": r"暂停播放|播放结果|结果回放|回放控制",
    "view.angle": r"切换(?:到)?(?:预设视角|俯视图|正视图|等轴视图)",
    "view.vessel": r"显示潜艇|切换船型|船型换成潜艇",
    "view.surface": r"(?:显示|隐藏)水面",
    "view.floor": r"(?:显示|隐藏)海床",
    "view.grid": r"(?:显示|隐藏)视窗网格",
    "view.orbit": r"自由旋转|平移视角|平移视图|任意角度旋转",
    "view.scale": r"色标",
    "view.cloud": r"切换.{0,8}云图|显示.{0,8}云图|关闭云图",
    "view.pick": r"(?:选择|选中|高亮)(?:结果)?(?:节点|单元|采样点)",
    "view.extreme": r"(?:定位|找出|标出).{0,12}(?:极值|最大|最小)",
    "view.trace": r"(?:显示|查看|调出|绘制).{0,12}时程",
    "view.profile": r"沿缆.{0,8}分布",
    "view.event": r"定位.{0,8}(?:收放缆?事件|释放|回收|拆边|合边|停缆)",
    "view.window_s": r"事件.{0,6}窗口",
    "view.overlay": r"叠加前帧",
    "view.compare": r"多算例对比|算例对比|对比(?:不同)?(?:网格|单元类型|时间步)|偏差统计|缆形偏差",
    "import.grid": r"(?:导入|绑定|上传).{0,8}(?:海床|地形|海底)",
    "import.motion": r"(?:导入|绑定|上传).{0,8}(?:拖点)?轨迹",
    "export.results": r"(?:导出|下载|打包)(?:当前|完整|全部|的|本次|对比)*(?:计算)?结果(?!报告)",
    "export.curve": r"(?:导出|下载|另存).{0,12}(?:曲线|png|svg)|曲线.{0,8}(?:导出|png|svg|另存为)",
    "export.input": r"(?:导出|下载).{0,8}(?:工况配置|输入包|输入json|case\.json)",
    "export.report": r"(?:单次|单个|当前).{0,8}(?:计算报告|html报告)|导出(?:单次|当前)?(?:中文)?html报告",
    "solver.waves": r"波浪|规则波(?:载荷|工况)|海浪|波流耦合",
    "solver.nonuniform": r"(?:时变|非均匀|分层|剪切)(?:水流|海流|来流|流场|流速)|(?:来流|流速|水流)随(?:水深|深度|时间|空间)",
    "solver.body": r"拖体(?:自身|独立|的)?(?:运动|动力学|姿态|六自由度|6dof)|(?:独立|刚性|六自由度|6dof)拖体",
    "solver.self_contact": r"自接触|自碰撞",
    "solver.multiple": r"(?:多缆|多根缆|两根缆|双缆|缆间).{0,8}(?:耦合|碰撞|接触|相互作用)",
    "solver.cuda": r"cuda|(?:gpu|显卡)(?:加速求解|求解|计算)",
    "solver.full_rod": r"cosserat(?:rod|杆)|derfull",
    "solver.torsion": r"扭转|绕轴扭矩|抗扭刚度|扭矩沿缆|torsion|(?:缆口|拖点|端部|末端|缆索).{0,10}扭矩",
    "solver.platform_feedback": r"(?:平台|船体).{0,6}双向耦合|缆力反馈|缆力.{0,6}耦合.{0,4}(?:船体|平台)运动|反算(?:平台|船体)运动|(?:缆力|缆索张力).{0,8}(?:推算|反求|求解|计算)(?:平台|船体)运动",
    "solver.clamp": r"夹持(?:边界|端部|切线)|(?:切线|端部|缆口|末端|端点|拖点).{0,9}夹持|(?:改为|设置为|施加)夹持|固定(?:端部|末端|缆口)?切线|clampedtangent",
}


def match(text):
    text = unicodedata.normalize("NFKC", text).strip().lower()
    entries = catalog()
    if text in entries:
        return [entries[text]]
    text = re.sub(r"\s+", "", text)
    # Recognize the catalog's own labels as questions without matching words
    # like "海床" embedded inside an unrelated operating condition.
    subject = re.sub(r"^(?:目前|当前)?(?:软件|助手|智能助手)?(?:是否支持|支持|能否|可以|能不能|能)", "", text)
    subject = re.sub(r"[吗么?。!]+$", "", subject)
    exact = [row for row in entries.values()
             if re.sub(r"\s+", "", unicodedata.normalize("NFKC", row["title"]).lower()) in (text, subject)]
    if exact:
        return exact
    return [entries[key] for key, pattern in ALIASES.items() if re.search(pattern, text)]


def verdict(item):
    if item["software"] == "unsupported":
        return "软件尚不支持"
    if item["agent"] == "not_connected":
        return "助手尚未接入"
    if item["compatibility"] == "incompatible":
        return "组合不兼容"
    if item["compatibility"] == "incomplete":
        return "条件不完整"
    if item["verification"] == "unverified":
        return "同条件未验证"
    return "软件支持"


def statement(item):
    label = verdict(item)
    if item["agent"] == "not_connected":
        return "软件支持，助手尚未接入。"+item["limits"]
    if item["agent"] == "interactive":
        return "软件支持，助手可协助，仍需人工交互。"+item["limits"]
    if item["agent"] == "connected":
        return "软件支持，助手已接入。"+item["limits"]
    return label+"。"+item["limits"]
