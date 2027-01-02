const P = "topology.payout_retrieval",
  M = "boundary.tow_point.motion",
  F = "contact.friction",
  C = P + ".tension_control",
  A = P + ".fairlead_mesh",
  W = P + ".water_retrieval_trial";
const names = {
  "centerline-lumped": "直线 · 集中质量",
  "der-axial": "DER · 纯轴向",
  "der-axial-bending": "DER · 轴向与弯曲",
  "quadratic-rod": "三维二次杆",
};
const kinds = { constant: "恒定", ramp: "线性变化", sinusoidal: "正弦", "piecewise-linear": "分段线性" };
const loadNames = {
  nodal_forces: "节点集中力",
  distributed_forces: "弧长分布力",
  spring_dampers: "弹簧阻尼",
};
const panels = {
  geometry: ["缆索与网格", "Spline", "几何"],
  material: ["材料与截面", "Layers", "材料"],
  model: ["单元与算法", "Boxes", "单元"],
  boundary: ["拖点与平台", "Anchor", "边界"],
  water: ["水动力", "Waves", "水域"],
  seabed: ["海床与接触", "Mountain", "海床"],
  payout: ["收放缆", "Cable", "收放缆"],
  loads: ["外部载荷", "MoveDown", "载荷"],
  time: ["求解与输出", "Timer", "求解"],
};
const defaults = {
  initialization: {mode:"given", max_iterations:100, force_tolerance_N:1e-7, position_tolerance_m:1e-9},
  time: { dt: 0.01, t_end: 100 },
  model: { element: "centerline-lumped", integrator: "semi-implicit-euler", compression: "tension-only" },
  geometry: { line_length: 5, ds: 1, initial: { kind: "horizontal-x" } },
  line: {
    mass_per_length: 1,
    wet_weight_per_length: 1,
    diameter: 0.05,
    EA: 1000,
    EI: 0,
    Cd_n: 1.2,
    Cd_t: 0.05,
    damping_per_length: 0.1,
    added_mass_enabled: false,
    Ca_n: 1,
    Ca_t: 0,
  },
  boundary: {
    kind: "fixed",
    tow_point: { position: [0, 0, 0], motion: { kind: "fixed", frequency_hz: 0, phase: 0 } },
  },
  environment: { water: { rho: 1025, current: { velocity: [0, 0, 0] } } },
  contact: { normal: { geometry: "centerline", basis: "per-node", stiffness: 0, damping: 0, damping_per_length: 0 }, friction: { regularization_velocity: 0.01 } },
  topology: {
    kind: "fixed-length",
    payout_retrieval: {
      speed: 0,
      event_step_safety_factor: 0.35,
      event_refinement_wave_periods: 50,
      event_residual_smoothing_periods: 2,
      release_split_policy: "equal-tension",
      retrieval_merge_policy: "direct",
    },
  },
  output: { history_interval: 0 },
};
function get(obj, path, fallback) {
  const value = path.split(".").reduce((a, k) => (a != null && Object.hasOwn(a, k) ? a[k] : undefined), obj);
  return value === undefined ? fallback : value;
}
function put(obj, path, v) {
  const parts = path.split("."),
    last = parts.pop();
  for (const k of parts) {
    if (["__proto__", "constructor", "prototype"].includes(k)) throw Error("无效路径");
    if (obj[k] == null) {
      if (v === undefined) return;
      obj[k] = {};
    }
    obj = obj[k];
  }
  if (v === undefined) delete obj[last];
  else obj[last] = v;
}
function val(c, k, otherwise) {
  return get(c, k, get(defaults, k, otherwise));
}
function base(c) {
  return String(val(c, "model.element")).replace(/-bilinear$/, "");
}
function route(c) {
  return base(c) !== "quadratic-rod" ? "line" : c.topology?.kind === "fixed-length" ? "wet" : "dry";
}
function isStaticStart(mode) {
  return mode === "static" || mode === "static-still-water";
}
function bilinear(c) {
  return String(c.model?.element).endsWith("-bilinear");
}
function isAxialCurve(value) {
  return value?.kind==="force-strain-table-v1" && Array.isArray(value.points);
}
function hasAxialCurve(c) {
  return isAxialCurve(c.line?.EA) || (Array.isArray(c.line?.materials) && c.line.materials.some(p=>isAxialCurve(p?.EA)));
}
function axialLabel(ea) {
  return isAxialCurve(ea) ? "拉力曲线 · "+ea.points.length+" 点" : ea+" N";
}
function enabled(c, path) {
  return !!get(c, path) && get(c, path + ".enabled", true) === true;
}
function control(c) {
  return enabled(c, C);
}
function moving(c) {
  const p = get(c, P, {});
  return (
    c.topology?.kind === "payout-retrieval" ||
    !!(
      p.speed ||
      p.initial_first_edge_length ||
      p.min_first_edge_length ||
      p.event_substepping_enabled ||
      p.event_residual_smoothing_enabled ||
      p.release_strain_rate_mapping_enabled ||
      p.material_transport_enabled ||
      control(c)
    )
  );
}
function sea(c) {
  const b = c.environment?.seabed;
  return b?.grid_path ? "grid" : b?.enabled ? "plane" : "none";
}
function motion(c) {
  return get(c, M + ".csv") != null ? "csv" : get(c, M + ".kind", "fixed").replace(/^table$/, "csv");
}
function speedOf(c) {
  return get(c, P + ".speed", 0);
}
// Same near-field stations as model/fairlead_mesh.h. Keep the uniform tail implicit.
function fairleadStations(c, count, H, first) {
  const { near_ds: h, radius: R } = get(c, A);
  if (!(h > 0 && h < H && R >= 2 * H && R <= val(c, "geometry.line_length"))) return null;
  const patch = Math.min(count, Math.ceil(R / H)), end = patch * H;
  const slope = (H - h) / (R - h), ramp = Math.log1p((H - h) / h) / slope;
  const units = ramp + (end - R) / H;
  const least = Math.ceil((end - h) / H - 1e-12), most = Math.floor((end - h) / h + 1e-12);
  const bins = Math.max(least, Math.min(most, Math.round(units)));
  if (least > most || !(bins >= 1 && bins + 1 + count - patch <= 1e6)) return null;
  const stations = new Float64Array(bins + 2);
  let previous = h, residual = end - h;
  for (let i = 1; i <= bins; ++i) {
    const u = units * i / bins;
    const s = i === bins ? end : u <= ramp ? h + h * Math.expm1(slope * u) / slope : R + (u - ramp) * H;
    stations[i + 1] = Math.max(h, Math.min(H, s - previous));
    residual -= stations[i + 1];
    previous = s;
  }
  // Restore the patch length after clipping. Only then replace the first rest length.
  for (let i = bins + 1; i > 1 && residual > 0; --i) {
    const d = Math.min(residual, H - stations[i]);
    stations[i] += d;
    residual -= d;
  }
  for (let i = 2; i <= bins + 1 && residual < 0; ++i) {
    const d = Math.min(-residual, stations[i] - h);
    stations[i] -= d;
    residual += d;
  }
  stations[1] = first;
  for (let i = 2; i <= bins + 1; ++i) stations[i] += stations[i - 1];
  return {
    count: bins + 1 + count - patch,
    station: i => i <= bins + 1 ? stations[i] : stations[bins + 1] + (i - bins - 1) * H,
  };
}
function isPolyline(c) {
  return c.geometry?.initial?.kind === "polyline";
}
function geometryOf(c) {
  let length = val(c, "geometry.line_length"),
    ds = val(c, "geometry.ds"),
    count = Math.max(1, Math.ceil(length / ds));
  if (route(c) === "dry") {
    const ks = c.geometry?.material_knots || [];
    return { count: ks.length - 1, length: ks.at(-1) - ks[0], h: ks[1] - ks[0], first: ks[1] - ks[0] };
  }
  if (isPolyline(c)) {
    const {positions, rest_mode, rest_lengths} = c.geometry.initial;
    if (!Array.isArray(positions) || positions.length < 2 || positions.length > 100001)
      throw Error("外部网格需要 2 至 100001 个节点");
    count = positions.length - 1;
    const stations = [0], h = length / count;
    let min = Infinity, max = 0, meshLength = 0;
    for (let i = 1; i <= count; i++) {
      const chord = Math.hypot(...positions[i].map((x,k) => x - positions[i-1][k]));
      min = Math.min(min, chord);
      max = Math.max(max, chord);
      meshLength += chord;
      stations.push(rest_mode === "unstrained" ? stations[i-1] + chord :
        rest_lengths ? stations[i-1] + rest_lengths[i-1] : i*h);
    }
    return {count, length, h, min, max, meshLength, first:stations[1], station:i => stations[i]};
  }
  const graded = enabled(c, A),
    h = length / count,
    nominal = graded ? get(c, A + ".near_ds") : h;
  const guard = 5 * (control(c) ? get(c, C + ".max_speed") : Math.abs(speedOf(c))) * val(c, "time.dt");
  const min = Math.min(nominal, get(c, P + ".min_first_edge_length") || Math.max(0.2 * nominal, guard, 0.05));
  const first = Math.max(min, Math.min(nominal, get(c, P + ".initial_first_edge_length") || nominal));
  const grid = graded ? fairleadStations(c, count, h, first) :
    { count, station: i => i ? first + (i - 1) * h : 0 };
  return { ...grid, h, min, first, graded, length: length + (moving(c) ? first - nominal : 0) };
}
const dryKeys = {
  "": ["model", "line", "time", "topology", "geometry", "output"],
  model: ["element", "axial_strain", "compression_ratio", "bending_coordinates", "bending_quadrature"],
  line: ["mass_per_length", "EA", "EI"],
  time: [
    "dt",
    "t_end",
    "max_iterations",
    "max_retry_halvings",
    "raw_tolerance_ms2",
    "relax_reversals",
    "reversal_weight",
  ],
  topology: ["kind", "payout_retrieval"],
  [P]: ["speed", "min_first_edge_length"],
  geometry: ["material_knots", "initial"],
  "geometry.initial": ["kind", "positions", "material_velocities"],
  output: ["history_interval", "material_bands", "trace_nominal_step"],
};
const wetKeys = {
  "": ["model", "line", "time", "topology", "geometry", "output", "environment", "loads", "initialization"],
  model: ["element", "axial_strain", "compression_ratio", "mass_discretization"],
  line: Object.keys(defaults.line),
  time: ["dt", "t_end", "max_steps"],
  topology: ["kind"],
  geometry: ["line_length", "ds", "initial"],
  "geometry.initial": ["kind"],
  environment: ["water"],
  "environment.water": ["rho", "current"],
  "environment.water.current": ["kind", "velocity"],
  output: ["history_interval"],
  loads: ["nodal_forces"],
};
const fields = {
  "model.element": [
    "单元类型",
    "选项",
    "直湿干",
    "直：默认 centerline-lumped，另有 der-axial、der-axial-bending；湿/干必须为 quadratic-rod。四种均可加 -bilinear 后缀；旧表单仅有前三种原型。",
  ],
  "model.integrator": [
    "时间积分",
    "选项",
    "直",
    "默认 semi-implicit-euler；另有 imex-axial。二次杆内部积分不可选。",
  ],
  "model.compression": [
    "压缩模型",
    "选项",
    "直",
    "非双线性。默认 tension-only；linear 同时受拉和受压，兼容 linear-compression。旧表单预选 linear，不是求解器默认。",
  ],
  "model.compression_ratio": [
    "压拉刚度比",
    "数值",
    "直湿干",
    "仅双线性必填；≥0 且与 EA 的乘积有限。与 compression 互斥。0.1 是试算值，不能默认套用。",
  ],
  "model.mass_discretization": [
    "质量离散",
    "选项",
    "直湿",
    "直：省略沿用旧逻辑，显式 lumped 或 consistent 受单元限制。湿：只允许 consistent 或省略。干不写。",
  ],
  "model.consistent_mass_enabled": [
    "旧版一致质量",
    "兼容",
    "直",
    "默认关；与上一项按字段是否出现互斥，显式 false 也不能并存。旧逻辑下材料输运会启用一致质量。",
  ],
  "model.imex_axial_nonlinear_enabled": [
    "步末非线性迭代",
    "开关",
    "直",
    "默认关。DER 或定长集中质量线采用 IMEX 时可开启；直线单元使用拉力曲线时必须开启。",
  ],
  "model.axial_strain": [
    "轴向应变",
    "选项",
    "湿干",
    "默认 two-point-linear，另有 pointwise、linear-projection。干路线非零速度禁止线性投影。",
  ],
  "model.bending_quadrature": [
    "弯曲积分",
    "选项",
    "干",
    "默认 gauss5；局部加密 local-gauss5。湿路线内部采用后者，不写此键。",
  ],
  "model.bending_coordinates": [
    "切线计算",
    "选项",
    "干",
    "默认 absolute；相邻点坐标差 neighbor-differences。湿路线内部采用后者，不写此键。",
  ],
  "geometry.line_length": [
    "标称缆长",
    "m",
    "直湿",
    "默认 5，界面要求 >0；直线收放指定了不同首边长度时，初始水中参考长可能不同。",
  ],
  "geometry.ds": [
    "目标最大间距",
    "m",
    "直湿",
    "默认 1，>0。预设缆形按 ds 划分；外部折线按 positions 建网，ds 为最大目标间距。",
  ],
  "geometry.initial.kind": [
    "初始形态",
    "选项",
    "直湿干",
    "直/湿：默认 horizontal-x 或 vertical-down。定长直线单元另支持 polyline 外部网格。干：必须 greville-samples。",
  ],
  "geometry.initial.tip_offset": [
    "末端偏移",
    "三维 m",
    "直",
    "默认零向量；沿缆按比例施加，水平与竖直均可。旧版仅导出竖直时的偏移。",
  ],
  "geometry.material_knots": [
    "材料分界",
    "数表 m",
    "干",
    "必填，至少 2 个有限严格递增值；速度 >0 时至少 3 个。不是重复端结点的完整样条结向量。",
  ],
  "geometry.initial.positions": [
    "初始位置",
    "三维表 m",
    "直干",
    "polyline：从固定拖点到末端的全局网格节点。干二次杆：K 个分界对应 K+1 行采样位置，非控制点。",
  ],
  "geometry.initial.rest_mode": ["原长分配", "选项", "直", "外部折线按弦长无伸长，或指定材料总长。"],
  "geometry.initial.rest_lengths": ["逐段原长", "数表 m", "直", "指定总长时各段材料长度，省略则均分。"],
  "geometry.initial.material_velocities": [
    "材料速度",
    "三维表 m/s",
    "干",
    "必填，与位置逐行对应。空间缆口固定不代表经过缆口的材料速度为零。",
  ],
  "line.materials": ["材料与截面", "属性表", "直", "固定拖点定长缆。按 name 复用，未指定属性继承 line；附加质量按全缆开关启用。与 line.sections 配对。"],
  "line.sections": ["沿缆分段", "区间表 m", "直", "固定拖点定长缆。从拖点按原长依次指定各段终点 end 和材料名称 material，终点须在节点上并覆盖全缆。"],
  "line.mass_per_length": [
    "结构线密度",
    "kg/m",
    "直湿干",
    "直/湿默认 1，干必填，>0。不是湿重除以重力加速度。",
  ],
  "line.wet_weight_per_length": ["单位长度湿重", "N/m", "直湿", "默认 1，正值向下、负值向上；0 表示中性。"],
  "line.diameter": ["直径", "m", "直湿", "默认 0.05，界面要求 >0。"],
  "line.EA": [
    "拉伸刚度",
    "N",
    "直湿干",
    "常数 EA 单位 N。另可用定长只受拉的分段线性拉力表，伸长率输入为百分数，保存为无量纲应变。",
  ],
  "line.EI": [
    "弯曲刚度",
    "N·m²",
    "直湿干",
    "直/湿默认 0，干必填，≥0。只有弯曲 DER 和二次杆计算弯曲；纯轴向模型不因填 EI 就具备弯曲能力。",
  ],
  "line.damping_per_length": ["单位长度线性阻尼", "N·s/m²", "直湿", "默认 0.1，≥0；不等于水阻或弹簧阻尼。"],
  "line.Cd_n": ["法向阻力系数", "", "直湿", "默认 1.2，≥0。"],
  "line.Cd_t": ["切向阻力系数", "", "直湿", "默认 0.05，≥0。"],
  "line.added_mass_enabled": [
    "附加质量",
    "开关",
    "直湿",
    "默认关。开启后展开 Ca；与结构质量离散是两个选择。",
  ],
  "line.Ca_n": ["法向附加质量系数", "", "直湿", "默认 1，≥0。"],
  "line.Ca_t": ["切向附加质量系数", "", "直湿", "默认 0，≥0。"],
  "boundary.kind": [
    "约束类型",
    "选项",
    "直",
    "默认 fixed，另有 prescribed-motion。非固定运动会触发规定运动；不让两个下拉框打架。",
  ],
  "boundary.tow_point.position": [
    "拖点基准位置",
    "三维 m",
    "直",
    "默认零向量；简谐时是中心位置，不保证等于首帧。平台模式禁填。",
  ],
  "boundary.tow_point.velocity": [
    "旧版拖点速度",
    "三维 m/s",
    "直",
    "默认零向量。与 M.velocity 写入同一变量，后者优先。仅填速度不会自动把固定点变成匀速点。",
  ],
  "boundary.tow_point.motion.kind": [
    "运动形式",
    "选项",
    "直",
    "默认 fixed；constant-velocity、sinusoidal、csv（别名 table）、platform-pose。后两类需新控件。",
  ],
  "boundary.tow_point.motion.velocity": ["匀速速度", "三维 m/s", "直", "默认零向量；新建匀速统一写此处。"],
  "boundary.tow_point.motion.amplitude": ["简谐幅值", "三维 m", "直", "默认零向量，三个方向共用频率和相位。"],
  "boundary.tow_point.motion.frequency_hz": ["频率", "Hz", "直", "默认 0，≥0。"],
  "boundary.tow_point.motion.phase": ["初相位", "rad", "直", "默认 0。可用度显示，提交前只转换一次。"],
  "boundary.tow_point.motion.csv": [
    "轨迹文件",
    "文件选择",
    "直",
    "轨迹模式必填；出现此字段会切换到表格轨迹，不保留在其他模式的生效输入。",
  ],
  "boundary.tow_point.motion.offset_body": [
    "船上安装偏移",
    "三维 m",
    "直",
    "平台必填，相对平台参考点，在船体坐标系下给出。",
  ],
  "boundary.tow_point.motion.samples[].time": [
    "平台时间",
    "s",
    "直",
    "平台表至少 2 行，从 0 开始，严格递增，覆盖至 t_end。",
  ],
  "boundary.tow_point.motion.samples[].position": [
    "平台参考点",
    "三维 m",
    "直",
    "每行必填，世界坐标；不是缆口位置。",
  ],
  "boundary.tow_point.motion.samples[].rpy_rad": [
    "横摇、纵摇、艏摇",
    "三维 rad",
    "直",
    "每行必填，角度展开后相邻各分量变化绝对值 <π；旋转顺序 Rz·Ry·Rx。",
  ],
  "tow_connection.kind": [
    "缆口连接",
    "选项",
    "直",
    "默认 pinned；applied-bending-moment 要求弯曲 DER + IMEX。",
  ],
  "tow_connection.applied_moment": [
    "施加弯矩",
    "三维 N·m",
    "直",
    "默认零向量。铰接不能有非零弯矩；仅垂直于首边的分量形成有效弯矩，不是绕缆扭矩。",
  ],
  "environment.water.rho": ["水密度", "kg/m³", "直湿", "默认 1025，>0。"],
  "environment.water.current.kind": [
    "来流",
    "选项",
    "直湿",
    "still 或 constant。省略不清空速度；C++ 以向量为准。still 配非零速度要求用户消除矛盾。",
  ],
  "environment.water.current.velocity": [
    "流速",
    "三维 m/s",
    "直湿",
    "默认零向量；湿仅允许零向量，constant 配零向量也合法。",
  ],
  "environment.seabed.enabled": [
    "启用海床",
    "开关",
    "直",
    "默认关；非空 grid_path 会强制开启，关闭时同步移出路径。",
  ],
  "environment.seabed.z": ["平床高程", "m", "直", "缺省无有限床面，也接受 null；使用平床时界面要求有限值。"],
  "environment.seabed.grid_path": [
    "规则地形",
    "文件选择",
    "直",
    "默认空，非空优先于 z。路径相对输入 JSON，不能用示意曲面代替缺失文件。",
  ],
  "contact.normal.geometry": ["接触位置", "选项", "直", "中心线按竖向深度。外表面以缆径的一半为接触半径，按床面法向间隙计算；异径交界取较大半径。"],
  "contact.normal.basis": ["参数基准", "选项", "直", "按节点沿用原算法；按单位参考长度时按左右相邻单元各一半分配。切换后需重新填写系数。"],
  "contact.normal.stiffness_per_length": ["单位长度法向刚度", "N/m²", "直", "每米未伸长缆的法向刚度，须大于 0。"],
  "contact.normal.damping_per_length": ["单位长度法向阻尼", "N·s/m²", "直", "每米未伸长缆的法向阻尼，默认 0，非负。"],
  "contact.normal.stiffness": ["法向刚度", "N/m", "直", "默认 0，≥0；预期支撑时提示必须 >0，F08 要求 >0。"],
  "contact.normal.damping": ["法向阻尼", "N·s/m", "直", "默认 0，≥0。"],
  "contact.friction.enabled": ["摩擦", "开关", "直", "默认关；JSON 单填系数不等同于开启。"],
  "contact.friction.legacy_coefficient": [
    "后备摩擦系数",
    "",
    "直",
    "默认 0；启用且三个系数全部省略时后备值为 0.3。显式填 0 与省略不同。",
  ],
  "contact.friction.static_coefficient": [
    "静摩擦系数",
    "",
    "直",
    "默认 0，≥0；显示原值和有效值，不强制写回回退值。",
  ],
  "contact.friction.dynamic_coefficient": [
    "动摩擦系数",
    "",
    "直",
    "默认 0，≥0；有效静摩擦系数小于动摩擦系数时提示。",
  ],
  "contact.friction.tangential_damping": ["切向阻尼", "N·s/m", "直", "默认 0，≥0；F08 耦合摩擦要求 0。"],
  "contact.friction.regularization_velocity": [
    "粘滑速度阈值",
    "m/s",
    "直",
    "默认 0.01，>0；不是额外来流速度。",
  ],
  "loads.nodal_forces[].node": [
    "集中力作用点",
    "整数",
    "直湿",
    "必填，初始节点 ID ≥0。湿只能选末端材料分界，其编号等于跨数，不是二次控制点数。",
  ],
  "loads.nodal_forces[].force": [
    "集中力",
    "三维 N",
    "直湿",
    "必填。同一节点可有多条力，各自乘时间函数再叠加。",
  ],
  "loads.nodal_forces[].time_function": ["集中力时间函数", "", "直湿", "可省略，见公共时间函数表。"],
  "loads.distributed_forces[].reference": [
    "区间基准",
    "选项",
    "直",
    "默认 fairlead：从当前缆口量；material：相对初始缆口的材料坐标。",
  ],
  "loads.distributed_forces[].s0": [
    "起点",
    "m",
    "直",
    "必填。fairlead 必须 ≥0；material 可为负，对应初始尚未放出的材料。",
  ],
  "loads.distributed_forces[].s1": [
    "终点",
    "m",
    "直",
    "必填且 >s0；超出当前在水范围时提示未覆盖部分，不自动截短输入。",
  ],
  "loads.distributed_forces[].force_per_length": ["分布力", "三维 N/m", "直", "必填；不是区间合力。"],
  "loads.distributed_forces[].time_function": ["分布力时间函数", "", "直", "可省略，见公共时间函数表。"],
  "loads.spring_dampers[].node": ["弹簧作用点", "整数", "直", "必填，初始节点 ID ≥0。"],
  "loads.spring_dampers[].anchor": ["锚点位置", "三维 m", "直", "必填，空间固定点，不默认等于拖点。"],
  "loads.spring_dampers[].anchor_velocity": [
    "阻尼参考速度",
    "三维 m/s",
    "直",
    "默认零。非零只影响阻尼，不会自动移动锚点；明确提示此限制。",
  ],
  "loads.spring_dampers[].rest_length": ["弹簧自由长度", "m", "直", "原长，默认 0 m。距离等于原长时弹力为零，超过时拉伸，短于时受压。"],
  "loads.spring_dampers[].stiffness": ["弹簧刚度", "N/m", "直", "必填，≥0。"],
  "loads.spring_dampers[].damping": ["弹簧阻尼", "N·s/m", "直", "必填，≥0。"],
  "loads.spring_dampers[].time_function": ["弹簧阻尼时间函数", "", "直", "可省略，见公共时间函数表。"],
  "topology.kind": [
    "拓扑",
    "选项",
    "直湿干",
    "直默认 fixed-length，收放用 payout-retrieval；湿必须显式 fixed-length，干必须显式 payout-retrieval。",
  ],
  "topology.payout_retrieval.speed": [
    "基准速度",
    "m/s",
    "直干",
    "直默认 0，正放负收，乘时间倍率；干必填且 ≥0，仅恒速，0 表示不放。",
  ],
  "topology.payout_retrieval.speed_time_function": [
    "给定速度曲线",
    "函数/表",
    "直",
    "默认恒定倍率 1。仅速度支持分段线性表；与反馈模式互斥。",
  ],
  "topology.payout_retrieval.initial_first_edge_length": [
    "首边初长",
    "m",
    "直",
    "默认 0 即标称长度；≥0。显示请求值与限制后的实际值。",
  ],
  "topology.payout_retrieval.min_first_edge_length": [
    "首边最小长度",
    "m",
    "直干",
    "直默认 0 即自动，≥0。干必填且 >0，是拆分后保留的首跨参考长。",
  ],
  "topology.payout_retrieval.material_transport_enabled": [
    "材料输运",
    "开关",
    "直",
    "默认关；开时隐含事件子步。按规则核对质量离散。",
  ],
  "topology.payout_retrieval.bidirectional_transport_enabled": [
    "允许双向输运",
    "开关",
    "直",
    "默认关，依赖材料输运。往返速度表先打开此项。",
  ],
  "topology.payout_retrieval.release_split_policy": [
    "释放拆分",
    "选项",
    "直",
    "默认 equal-tension；load-balanced 要求材料输运，不能用于湿缆跨点。",
  ],
  "topology.payout_retrieval.retrieval_merge_policy": [
    "回收合并",
    "选项",
    "直",
    "默认 direct；另有 adaptive-arc、direct-2deg。2° 是准入条件，不是精度指标。",
  ],
  "topology.payout_retrieval.water_collinear_events_enabled": [
    "允许湿缆跨点",
    "开关",
    "直",
    "默认关，需附加质量和材料输运。旧字段名含共线，但释放并不一律要求相邻边共线。",
  ],
  "topology.payout_retrieval.water_bent_release_enabled": [
    "旧版折角释放",
    "兼容",
    "直",
    "默认关；若为真仍需湿缆跨点。只保留旧值，不作为新工况允许折角的必要开关。",
  ],
  "topology.payout_retrieval.event_bending_energy_limit_j": [
    "事件弯曲能变化限值",
    "J",
    "直",
    "默认不设；≥0，仅 EI>0 的弯曲 DER 材料输运，0 是明确限值。",
  ],
  "topology.payout_retrieval.event_substepping_enabled": [
    "事件局部子步",
    "开关",
    "直",
    "默认关；材料输运、残差平滑或应变率映射任一开启会强制启用。",
  ],
  "topology.payout_retrieval.event_step_safety_factor": ["局部步长安全系数", "", "直", "默认 0.35，>0。"],
  "topology.payout_retrieval.event_refinement_wave_periods": ["加密窗口", "波周期数", "直", "默认 50，≥0。"],
  "topology.payout_retrieval.event_residual_smoothing_enabled": [
    "残差平滑",
    "开关",
    "直",
    "默认关，不与一致惯性或材料输运叠加。",
  ],
  "topology.payout_retrieval.event_residual_smoothing_periods": [
    "平滑时长",
    "波周期数",
    "直",
    "默认 2，≥0，仅对平滑有效。",
  ],
  "topology.payout_retrieval.release_strain_rate_mapping_enabled": [
    "释放应变率映射",
    "开关",
    "直",
    "默认关，实验项；开启联动局部子步。",
  ],
  "topology.payout_retrieval.fairlead_mesh.enabled": [
    "缆口渐变网格",
    "开关",
    "直",
    "依赖材料输运、局部子步、等张力释放和直接类回收。不是任意弯段自适应加密。",
  ],
  "topology.payout_retrieval.fairlead_mesh.near_ds": [
    "缆口间距",
    "m",
    "直",
    "开启必填。大于实际首边最小值，小于实际远端间距 H。非零首边初长须在最小值与 near_ds 之间。",
  ],
  "topology.payout_retrieval.fairlead_mesh.radius": [
    "加密范围",
    "m",
    "直",
    "开启必填。沿参考缆长计，2H ≤ 范围 ≤ 标称缆长；过渡过陡仍可能被求解器拒绝。",
  ],
  "topology.payout_retrieval.water_retrieval_trial.enabled": [
    "湿缆回收试算",
    "开关",
    "直",
    "仅湿缆双向跨点 + direct。与 direct-2deg 互斥；不是正式的 2° 判定开关。",
  ],
  "topology.payout_retrieval.water_retrieval_trial.max_relative_tension_change": [
    "相对张力变化限值",
    "",
    "直",
    "开启必填，严格在 0 与 1 之间。界面若用百分数，导出恢复比例。",
  ],
  "topology.payout_retrieval.water_retrieval_trial.max_kinetic_energy_change_j": [
    "单事件动能变化限值",
    "J",
    "直",
    "开启必填，>0，分别约束结构和附加水动能。",
  ],
  "topology.payout_retrieval.tension_control.enabled": [
    "反馈控制",
    "开关",
    "直",
    "切换时移出规定速度指令；非零 speed 或非常量速度函数不能与反馈并用。",
  ],
  "topology.payout_retrieval.tension_control.target": ["目标张力", "N", "直", "必填，>0。"],
  "topology.payout_retrieval.tension_control.kp": [
    "比例增益",
    "m/(N·s)",
    "直",
    "默认 0，≥0。与 ki 至少一个正值。",
  ],
  "topology.payout_retrieval.tension_control.ki": ["积分增益", "m/(N·s²)", "直", "默认 0，≥0。"],
  "topology.payout_retrieval.tension_control.period": [
    "控制周期",
    "s",
    "直",
    "默认 0.05，>1e-12；不是力学时间步。",
  ],
  "topology.payout_retrieval.tension_control.filter_time": ["滤波时间", "s", "直", "默认 0，≥0；0 不滤波。"],
  "topology.payout_retrieval.tension_control.deadband": ["张力死区", "N", "直", "默认 0，≥0。"],
  "topology.payout_retrieval.tension_control.max_speed": ["速度上限", "m/s", "直", "必填，>0。"],
  "topology.payout_retrieval.tension_control.max_acceleration": ["加速度上限", "m/s²", "直", "必填，>0。"],
  "topology.payout_retrieval.tension_control.min_length": [
    "最短在水参考长",
    "m",
    "直",
    "必填，不小于实际最小首边长度。",
  ],
  "topology.payout_retrieval.tension_control.max_length": [
    "最长在水参考长",
    "m",
    "直",
    "必填，>min_length。实际初始在水参考长须处于两限之间。",
  ],
  "T.kind": [
    "函数类型",
    "选项",
    "直湿",
    "整个函数缺失或 null 表示常量 1；对象内必填 constant、ramp、sinusoidal（兼容 sine）或仅速度的 piecewise-linear。",
  ],
  "T.scale": ["常量倍率", "", "直湿", "constant 默认 1，可为 0。"],
  "T.constant_scale": ["旧版常量倍率", "", "直湿", "与 scale 并存时本项优先；不显示两个独立倍率输入框。"],
  "T.t0": ["变化开始", "s", "直湿", "ramp 必填。"],
  "T.t1": ["变化结束", "s", "直湿", "ramp 必填，要求 t1 > t0。"],
  "T.start_scale": ["起始倍率", "", "直湿", "ramp 必填，之前保持此值。"],
  "T.end_scale": ["结束倍率", "", "直湿", "ramp 必填，之后保持此值。卸载至 0 必须原样保存。"],
  "T.offset": ["平均倍率", "", "直湿", "sinusoidal 必填，允许 0。"],
  "T.amplitude": ["倍率振幅", "", "直湿", "sinusoidal 必填，不是力或长度。"],
  "T.frequency_hz": ["频率", "Hz", "直湿", "sinusoidal 必填，≥0。"],
  "T.phase": ["初相位", "rad", "直湿", "sinusoidal 必填。"],
  "T.points": [
    "分段线性表",
    "[s, 倍率]",
    "直",
    "仅 P.speed_time_function，至少两对有限数，时间严格递增；区间外维持首末倍率。外载荷不接受此类型。",
  ],
  "initialization.mode": ["起算方式", "选项", "直湿", "默认使用给定缆形。静水平衡只在求初态时忽略来流，动力计算从第 0 秒施加设定来流。工况平衡则从开始就计入来流。两者均限定长缆、导缆口从静止起动。网格海床限无摩擦；平床摩擦以初始触床点为粘着位置，超出静摩擦上限时不启动。湿二次杆限固定拖点、静水、无海床。"],
  "initialization.max_iterations": ["静力迭代上限", "整数", "直湿", "仅静力平衡，默认 100，允许 1 至 10000。不是每个时间步的迭代上限。"],
  "initialization.force_tolerance_N": ["残力容差", "N", "直湿", "仅静力平衡，默认 1e-7 N，须为正。限制自由点最大不平衡力与全缆合力误差。"],
  "initialization.position_tolerance_m": ["位移容差", "m", "直湿", "仅静力平衡，默认 1e-9 m，须为正。限制最后一轮最大位置改变量。"],
  "time.dt": ["主时间步", "s", "直湿干", "直/湿默认 0.01，干必填，>0。保留 0.00015625 等实际精度。"],
  "time.t_end": ["结束时间", "s", "直湿干", "直默认 100，≥0；湿默认 100，>0；干必填，≥dt，需整步到达。"],
  "time.max_steps": [
    "最大步数",
    "整数",
    "直湿",
    "省略或 null 为自动；手填正整数，至少覆盖结束时间除以主时间步后向上取整的步数。事件和控制可能需要额外步数。0 不表示自动。",
  ],
  "time.max_iterations": ["每步迭代上限", "整数", "干", "默认 100，≥1；湿路线的内部上限不是可写输入。"],
  "time.raw_tolerance_ms2": [
    "加速度残差门槛",
    "m/s²",
    "干",
    "默认 1e-7，>0；不是毫秒平方，也不是所有单元共用的力误差。",
  ],
  "time.relax_reversals": ["方向反复时松弛", "开关", "干", "默认关。"],
  "time.reversal_weight": ["反向修正权重", "", "干", "仅开启松弛时可写，默认 0.5，>0 且 ≤1。"],
  "time.max_retry_halvings": [
    "失败减半层数",
    "整数",
    "干",
    "默认 0，允许 0 至 8。不表示直线或湿路线有相同重试能力。",
  ],
  "time.history_interval": [
    "兼容输出间隔",
    "步",
    "直",
    "旧表单写这里。与 output.history_interval 并存时后者优先。",
  ],
  "output.history_interval": [
    "历史输出间隔",
    "步",
    "直湿干",
    "直默认 0，≥0；湿、干必须正整数。新建统一写这里。不是秒。",
  ],
  "output.release_history_window_s": [
    "释放后加密输出",
    "s",
    "直",
    "默认 0，≥0。不是事件前窗口，也不改变积分步长。",
  ],
  "output.retrieval_history_window_s": [
    "回收后加密输出",
    "s",
    "直",
    "默认 0，≥0。任一后窗为正时，即使间隔为 0 也开启历史输出。",
  ],
  "output.directory": [
    "输出目录",
    "只读/导出",
    "直",
    "CLI 默认 run_output；服务运行由 --output 指定，沿用导入值仅供导出。两套二次杆禁止写此键。",
  ],
  "output.material_bands": [
    "材料观测区间",
    "表 m",
    "干",
    "必填数组，可空。各行 [下界, 上界]，上下界递增且位于初始材料范围内。",
  ],
  "output.trace_nominal_step": ["迭代追踪步号", "整数", "干", "默认省略；从 1 到总主步数，非内部重试编号。"],
};
const enums = {
  "contact.normal.geometry": {centerline:"中心线（兼容）",surface:"缆索外表面（计入半径）"},
  "contact.normal.basis": {"per-node":"按节点（兼容）","per-reference-length":"按单位参考长度"},
  "initialization.mode": {given:"按给定缆形启动", static:"按工况来流求静力平衡", "static-still-water":"先求静水平衡，再施加来流"},
  "model.integrator": { "semi-implicit-euler": "半隐式 Euler", "imex-axial": "IMEX 轴向" },
  "model.compression": { "tension-only": "只受拉", linear: "线性受压" },
  "model.mass_discretization": { lumped: "集中质量", consistent: "一致质量" },
  "model.axial_strain": {
    "two-point-linear": "两点线性拟合",
    pointwise: "逐点计算",
    "linear-projection": "线性投影",
  },
  "model.bending_quadrature": { gauss5: "五点积分", "local-gauss5": "局部加密积分" },
  "model.bending_coordinates": { absolute: "绝对坐标", "neighbor-differences": "相邻坐标差" },
  "geometry.initial.kind": { "horizontal-x": "水平向右 (+X)", "vertical-down": "竖直向下 (−Z)" },
  "geometry.initial.rest_mode": {unstrained:"无初始伸长", specified:"指定材料总长"},
  "boundary.kind": { fixed: "固定", "prescribed-motion": "规定运动" },
  [M + ".kind"]: {
    fixed: "固定",
    "constant-velocity": "匀速",
    sinusoidal: "简谐",
    csv: "轨迹 CSV",
    "platform-pose": "平台位姿",
  },
  "tow_connection.kind": { pinned: "铰接", "applied-bending-moment": "给定弯矩" },
  "environment.water.current.kind": { still: "静水", constant: "均匀来流" },
  "loads.distributed_forces[].reference": { fairlead: "距口固定", material: "跟随材料" },
  [P + ".release_split_policy"]: { "equal-tension": "等张力", "load-balanced": "按载荷分配" },
  [P + ".retrieval_merge_policy"]: {
    direct: "直接合边",
    "direct-2deg": "折角 ≤ 2°",
    "adaptive-arc": "局部折线重构",
  },
};
function fieldKey(path) {
  return path.replace(/.*time_function\./, "T.").replace(/\.\d+(?=\.|$)/g, "[]");
}
function info(path) {
  return fields[fieldKey(path)] || [path, "", "直湿干", ""];
}
function fileKeys(c) {
  return [M + ".csv", "environment.seabed.grid_path"].filter((k) => get(c, k));
}
function fileName(c, k) {
  return get(c, k, "").replaceAll("\\", "/");
}
function friction(c) {
  const q = get(c, F, {}),
    s = q.static_coefficient,
    d = q.dynamic_coefficient,
    b = q.legacy_coefficient ?? (s == null && d == null && q.enabled?.valueOf() ? 0.3 : 0);
  const source = (n, a, p) =>
    n > 0 ? [n, "指定"] : b > 0 ? [b, q.legacy_coefficient == null ? "默认" : "后备"] : [a || 0, p];
  return [source(s, d, "动摩擦"), source(d, s, "静摩擦")];
}
