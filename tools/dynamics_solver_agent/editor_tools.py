"""Typed proposals for the active tab. No raw config, expressions or arbitrary paths."""
from . import planner, tool_schemas as schema
from .planner import PlanError

SCHEDULE = {
    "wait":"s", "out":"m", "v1":"m/s", "a1":"s", "b1":"s", "hold":"s",
    "back":"m", "v2":"m/s", "a2":"s", "b2":"s", "rest":"s",
}
DEFAULT_FIELDS = (
    "line.mass_per_length", "line.wet_weight_per_length", "line.diameter", "line.EA", "line.EI",
    "line.Cd_n", "line.Cd_t", "line.damping_per_length", "line.Ca_n", "line.Ca_t",
    "time.dt", "time.t_end", "environment.water.rho", "contact.normal.stiffness",
    "contact.normal.damping", "contact.friction.regularization_velocity",
)
CONTACT = {
    "stiffness": "N/m", "damping": "N s/m", "static_coefficient": "1", "dynamic_coefficient": "1",
    "legacy_coefficient": "1", "tangential_damping": "N s/m", "regularization_velocity": "m/s",
}
CONTROLLER = {
    "target":"N", "kp":"m/(N s)", "ki":"m/(N s²)", "period":"s", "filter_time":"s", "deadband":"N",
    "max_speed":"m/s", "max_acceleration":"m/s²", "min_length":"m", "max_length":"m",
}
HELP = {
    "editor.solver": '【结构化】一并配置求解或输出，不启动计算。只填明确要求改变的字段。'
        'dt 主步长、t_end 结束时间（均换成秒），max_steps 总步数上限，history_interval 每几步输出一次（整数步，不是秒）。'
        'release_history_window_s 放缆释放后、retrieval_history_window_s 收缆回收后的加密输出窗口（秒），不支持事件前窗口。'
        'max_iterations 每步迭代上限，raw_tolerance_ms2 加速度残差门槛(m/s²)，max_retry_halvings 失败减半层数0至8，'
        'relax_reversals 反向松弛开关，reversal_weight 权重，trace_nominal_step 追踪主步号，'
        'material_bands 完整材料观测区间表[[起点,终点],...]米。不得把迭代数换成总步数、猜算每隔多少秒对应几步或改变单元。',
    "editor.seabed": '【结构化】切换海床、接触或摩擦开关及配套参数。kind 为 none 无海床、plane 平床（z 为有符号高程 m，水深 4 m 则 z=-4）、'
        'grid 网格（由用户选文件，禁止路径）。stiffness 法向刚度、damping 法向阻尼，friction 布尔开关；'
        'static_coefficient 静摩擦、dynamic_coefficient 动摩擦、legacy_coefficient 后备系数、tangential_damping 切向阻尼、'
        'regularization_velocity 正则速度。只填用户明确指定的键。只改已启用的系数优先 update_parameters。已切到网格后仅上传附件用 file.import_grid。',
    "editor.payout": '【结构化】收放模式、控制器、输运及拆合策略。mode 为 fixed 定长、speed 给定速度收放或 tension 目标张力控制。'
        'speed 为恒定速度 m/s，放正收负。张力模式给 target(N)、kp、ki、period、filter_time、deadband、max_speed、'
        'max_acceleration、min_length、max_length，使用 SI 单位。布尔开关 transport 材料输运、bidirectional 双向输运、'
        'water_events 湿缆跨点、substeps 事件子步；split 为 equal-tension 等张力或 load-balanced 按载荷；'
        'merge 为 direct 直接合边、direct-2deg 折角≤2°或 adaptive-arc 局部折线重构。'
        '省略未指定项，不能臆造控制器参数。分段时序编辑用 editor.schedule。',
    "editor.screen": '【结构化】切换当前页面：回建模草稿 target=build，切回已加载的结果回放 target=results。不查询或另选历史任务，不开始播放。',
    "editor.model": '【结构化】切换单元、积分器、结构质量或物理模型。只给明确要改的键：'
        'element 为 centerline-lumped 直线集中质量、der-axial 纯轴向、der-axial-bending 带弯曲 DER、quadratic-rod 二次杆；'
        'integrator 为 imex-axial 或 semi-implicit-euler；mass 为 consistent 一致、lumped 集中或 default 默认；'
        'compression 为 tension-only 只受拉、linear 线性或 bilinear 双线性（同时给 compression_ratio 压拉刚度比）。'
        'nonlinear 为 IMEX 非线性开关，added_mass 为方向附加质量开关，两者用布尔值。不要为切换单元自行增删其他条件。',
    "editor.history": '【结构化】仅撤销上一次草稿编辑 action=undo 或重做刚撤销的修改 action=redo。不是取消任务、删除版本或恢复默认值。',
    "editor.defaults": '【结构化】把一个明确指定的参数恢复为软件默认值。field 必须是以下之一：' + "、".join(DEFAULT_FIELDS),
    "editor.schedule": '【结构化】修改当前给定速度的收放时序、收放长度、停缆时间或变速曲线。'
        '直接填要修改的字段，未提及的键全部省略。wait 启动等待，out 放出长度，back 收回长度（m），'
        'v1 放缆速率，v2 收缆速率（均为正 m/s），a1/b1 放缆加速/减速，a2/b2 收缆加速/减速，'
        'hold 中间停缆，rest 结束保持（时间单位 s）。收放加减速都修改时四个键都给。'
        'curve 是 linear 线性或 smooth 平滑 S 形。不是来流、基准速度或单独修改总时长。',
}


def contract(tool):
    if tool=="editor.solver":
        integer = dict(type="integer",minimum=1,maximum=2147483647)
        pair = dict(type="array",items=schema.number("m"),minItems=2,maxItems=2)
        return dict(schema.obj({
            "dt":schema.number("s",exclusiveMinimum=0), "t_end":schema.number("s",minimum=0),
            "max_steps":integer, "max_iterations":integer, "max_retry_halvings":dict(integer,minimum=0,maximum=8),
            "raw_tolerance_ms2":schema.number("m/s²",exclusiveMinimum=0),
            "relax_reversals":{"type":"boolean"}, "reversal_weight":schema.number("1",exclusiveMinimum=0,maximum=1),
            "history_interval":dict(integer,minimum=0,unit="步"),
            "release_history_window_s":schema.number("s",minimum=0),
            "retrieval_history_window_s":schema.number("s",minimum=0),
            "trace_nominal_step":integer, "material_bands":dict(type="array",items=pair,maxItems=32),
        }),minProperties=1)
    if tool == "editor.seabed":
        return dict(schema.obj({
            "kind":schema.choice(["none","plane","grid"]), "z":schema.number("m"), "friction":{"type":"boolean"},
            **{k:schema.number(u,minimum=0) for k,u in CONTACT.items()},
        }),minProperties=1)
    if tool == "editor.payout":
        return dict(schema.obj({
            "mode":schema.choice(["fixed","speed","tension"]), "speed":schema.number("m/s"),
            "split":schema.choice(["equal-tension","load-balanced"]),
            "merge":schema.choice(["direct","direct-2deg","adaptive-arc"]),
            **{k:{"type":"boolean"} for k in ("transport","bidirectional","water_events","substeps")},
            **{k:schema.number(u,minimum=0) for k,u in CONTROLLER.items()},
        }),minProperties=1)
    if tool == "editor.screen":
        return schema.obj({"target":schema.choice(["build","results"])}, ["target"])
    if tool == "editor.model":
        return dict(schema.obj({
            "element":schema.choice(["centerline-lumped","der-axial","der-axial-bending","quadratic-rod"]),
            "integrator":schema.choice(["imex-axial","semi-implicit-euler"]),
            "mass":schema.choice(["consistent","lumped","default"]),
            "nonlinear":{"type":"boolean"}, "added_mass":{"type":"boolean"},
            "compression":schema.choice(["linear","tension-only","bilinear"]),
            "compression_ratio":schema.number("1",minimum=0),
        }),minProperties=1)
    if tool == "editor.history":
        return schema.obj({"action":schema.choice(["undo","redo"])},["action"])
    if tool == "editor.defaults":
        return schema.obj({"field":schema.choice(DEFAULT_FIELDS)},["field"])
    if tool == "editor.schedule":
        fields = {key:schema.number(unit, minimum=0) for key,unit in SCHEDULE.items()}
        fields["curve"] = schema.choice(["linear","smooth"])
        return dict(schema.obj(fields), minProperties=1)
    raise PlanError("没有该编辑工具")


def validate(tool, args):
    spec = contract(tool)
    fields = spec["properties"]
    if (not isinstance(args,dict) or not args or set(args)-fields.keys()
            or not set(spec["required"]) <= args.keys()):
        raise PlanError("请明确要修改的选项，只能提交当前操作允许的字段。")
    for key,value in args.items():
        rules = fields[key]
        if rules["type"] in ("number","integer"):
            if (not planner.number(value) or (rules["type"]=="integer" and type(value) is not int)
                    or ("minimum" in rules and value < rules["minimum"])
                    or ("exclusiveMinimum" in rules and value <= rules["exclusiveMinimum"])
                    or ("maximum" in rules and value > rules["maximum"])):
                raise PlanError("请检查数值范围、正负号和单位。")
        elif key=="material_bands":
            if (not isinstance(value,list) or len(value)>rules["maxItems"] or
                    not all(isinstance(pair,list) and len(pair)==2 and all(map(planner.number,pair))
                            and pair[0]<pair[1] for pair in value)):
                raise PlanError("观测区间应为最多 32 对递增的材料坐标，单位为米。")
        elif rules["type"]=="boolean":
            if type(value) is not bool:
                raise PlanError("开关必须明确开启或关闭。")
        elif not isinstance(value,str) or value not in rules["enum"]:
            raise PlanError("不支持该选项，请核对当前工作台可选值。")
    if tool=="editor.solver":
        if args.get("relax_reversals") is False and "reversal_weight" in args:
            raise PlanError("不能同时关闭反向松弛和设置权重。")
        if "max_steps" in args and args.keys() - {"max_steps","dt","t_end","history_interval",
                                                "release_history_window_s","retrieval_history_window_s"}:
            raise PlanError("总步数和无水载二次杆迭代设置不属于同一求解路线。")
    if tool=="editor.model" and "compression" in args:
        if (args["compression"]=="bilinear") != ("compression_ratio" in args):
            raise PlanError("切换双线性模型时需要压拉刚度比；其他模型不能指定该参数。")
    if tool=="editor.seabed":
        if args.get("kind")=="none" and len(args)>1 or args.get("kind")=="grid" and "z" in args:
            raise PlanError("无海床不接受接触参数，网格海床不能同时指定平床高程。")
        if args.get("friction") is False and args.keys() & (CONTACT.keys()-{"stiffness","damping"}):
            raise PlanError("请分开关闭摩擦和修改摩擦参数。")
    if tool=="editor.payout":
        mode = args.get("mode")
        if mode=="fixed" and len(args)>1:
            raise PlanError("定长模式不能同时指定收放参数。")
        if (mode=="tension" or args.keys() & CONTROLLER.keys()) and (mode=="speed" or "speed" in args):
            raise PlanError("目标张力与给定速度不能同时控制收放缆。")
