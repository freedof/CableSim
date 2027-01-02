// The editor, commands and headless preview enumerate the same conditional fields.
// Slots are non-editable annotations/actions supplied only by a renderer.
const vec0 = [0, 0, 0],
  water = "environment.water.current",
  bottom = "environment.seabed",
  G = "geometry.initial",
  H = "output.history_interval",
  V = P + ".speed_time_function";
const routes = { line: "直线单元", wet: "二次杆 · 固定湿缆", dry: "二次杆 · 无水载放缆" };

const templateNames = {
  fixed: "定长悬垂", line: "有流湿缆往返", platform: "平台转向与升沉", wet: "静水定长卸载", dry: "无水载放缆",
};

function inputGroups(c) {
  const groups = {};
  function add(panel, title, ...items) {
    (groups[panel] ??= []).push({title, items: items.flat().filter(Boolean)});
  }
  const r = route(c), line = r === "line", dry = r === "dry", wet = r === "wet";
  const graded = enabled(c, A), ctrl = control(c), m = motion(c);
  const f = (path, opts = {}) => ({path, ...opts});
  const slot = (name, data) => ({slot: name, data});
  const many = (prefix, names) => names.split(" ").map(key => f(prefix + "." + key));
  function clock(k) {
    const fn = get(c, k) || {}, kind = fn.kind === "sine" ? "sinusoidal" : fn.kind || "";
    const options = {"": "恒定 × 1", ...kinds};
    if (k !== V) delete options["piecewise-linear"];
    const sub = {
      constant: fn.constant_scale != null ? "constant_scale" : "scale",
      ramp: "t0 t1 start_scale end_scale",
      sinusoidal: "offset amplitude frequency_hz phase",
      "piecewise-linear": "points",
    };
    return [f(k + ".kind", {label: k === V ? "速度曲线" : "时间函数", selected: kind, options}),
      ...(Object.hasOwn(sub, kind) ? many(k, sub[kind]) : [])];
  }
  if (!isPolyline(c)) add("geometry", "初始几何", dry ? [slot("greville"), ...many("geometry", "material_knots initial.positions initial.material_velocities")]
    : [f("geometry.line_length", {id: "lineLength"}), f(G + ".kind"),
       line && f(G + ".tip_offset", {fallback: vec0})]);
  add("geometry", "网格划分", !dry && !isPolyline(c) && f("geometry.ds"), slot("mesh"));
  add("geometry", "模型概况", slot("overview"));
  if (canRemesh(c) || c.line?.sections) add("material", "沿缆分段", slot("sections"));
  add("material", c.line?.sections ? "基础属性 · 未覆盖时使用" : "基本属性", f("line.mass_per_length"),
    !dry && many("line", "wet_weight_per_length diameter damping_per_length"));
  add("material", c.line?.sections ? "基础刚度" : "材料刚度", many("line", "EA EI"), slot("stiffness"));
  add("model", "模型路线",
    !isPolyline(c) && f("route", {label: "计算路线", selected: r, options: routes, wide: true}),
    line && f("model.element", {options: Object.fromEntries(Object.entries(names).slice(0, 3)), selected: base(c), wide: true}),
    line && f("model.integrator"),
    f("bilinear", {label: "受压行为", selected: bilinear(c) ? "yes" : "no",
      options: {no: line ? "常规" : "只受拉", yes: "双线性"}}),
    bilinear(c) ? f("model.compression_ratio") : line && f("model.compression"));
  if (!dry) {
    add("model", "结构惯性", f("model.mass_discretization", {options: {
      "": "求解器默认", ...(base(c) === "centerline-lumped" ? {lumped: "集中质量"} : {}), consistent: "一致质量",
    }}), get(c, "model.consistent_mass_enabled") != null &&
      [f("model.consistent_mass_enabled"), slot("legacyMass")]);
  }
  if (line) add("model", "积分设置", f("model.imex_axial_nonlinear_enabled"));
  else add("model", "应变与弯曲", f("model.axial_strain", {fallback: "two-point-linear"}),
    dry ? [f("model.bending_quadrature", {fallback: "gauss5"}),
           f("model.bending_coordinates", {fallback: "absolute"})] : slot("wet"));
  if (!dry) {
    add("water", "环境", f("environment.water.rho"), f(water + ".kind", {fallback: "constant"}), f(water + ".velocity"));
    add("water", "水阻力", many("line", "Cd_n Cd_t"));
    add("water", "方向附加质量", f("line.added_mass_enabled"), c.line?.added_mass_enabled && many("line", "Ca_n Ca_t"));
  }
  if (line) {
    if (isPolyline(c)) add("boundary", "固定拖点", slot("polylineTow"));
    else add("boundary", "拖点运动", f(M + ".kind", {selected: m}),
      m === "platform-pose" ? [f(M + ".offset_body"), slot("pose"), f(M + ".samples", {label: "平台位姿", table: true})]
      : m === "csv" ? [f(M + ".csv"), slot("asset", M + ".csv")]
      : [f("boundary.tow_point.position"),
        m === "constant-velocity" && f(M + ".velocity", {fallback: get(c, "boundary.tow_point.velocity", vec0)}),
        ...(m === "sinusoidal" ? many(M, "amplitude frequency_hz phase") : [])]);
    add("boundary", "缆口连接", f("tow_connection.kind", {fallback: "pinned"}),
      c.tow_connection?.kind === "applied-bending-moment" && f("tow_connection.applied_moment"));
    const s = sea(c);
    add("seabed", "海床形态", f("sea", {id: "seabedKind", label: "地形",
      options: {none: "无海床", plane: "平坦海床", grid: "网格地形"}, selected: s}),
      s === "grid" ? [f(bottom + ".grid_path"), slot("asset", bottom + ".grid_path")] : s === "plane" && f(bottom + ".z"));
    if (s !== "none") {
      add("seabed", "法向接触", f("contact.normal.geometry", {fallback:"centerline"}),
        f("contact.normal.basis", {fallback:"per-node"}),
        many("contact.normal", c.contact?.normal?.basis === "per-reference-length"
          ? "stiffness_per_length damping_per_length" : "stiffness damping"));
      add("seabed", "切向摩擦", f(F + ".enabled"), get(c, F + ".enabled") &&
        [...many(F, "legacy_coefficient static_coefficient dynamic_coefficient tangential_damping regularization_velocity"),
         slot("friction")]);
    }
  }
  if (dry) add("payout", "恒速放缆", many(P, "speed min_first_edge_length"));
  if (line) {
    add("payout", "运动控制", f("topology.kind", {label: "方式",
      options: isPolyline(c) ? {"fixed-length":"固定长度"} : {"fixed-length": "固定长度", "payout-retrieval": "收放缆"},
      selected: moving(c) ? "payout-retrieval" : "fixed-length"}));
    if (moving(c)) {
      add("payout", "控制指令", f("regulation", {label: "控制模式", options: {v: "给定速度", t: "目标张力"},
        selected: ctrl ? "t" : "v"}), ctrl ?
        many(C, "target kp ki period filter_time deadband max_speed max_acceleration min_length max_length")
        : [slot("plan"), f(P + ".speed"), ...clock(V)]);
      add("payout", "材料输运", ctrl ? slot("control") : many(P, "material_transport_enabled bidirectional_transport_enabled"),
        many(P, "initial_first_edge_length min_first_edge_length"), slot("transport"));
      add("payout", "缆口加密", f(A + ".enabled", {fallback: graded}), graded && many(A, "near_ds radius"));
      add("payout", "节点拆合", many(P, "release_split_policy retrieval_merge_policy water_collinear_events_enabled"),
        get(c, P + ".water_bent_release_enabled") != null && f(P + ".water_bent_release_enabled"),
        base(c) === "der-axial-bending" && f(P + ".event_bending_energy_limit_j"),
        f(W + ".enabled", {fallback: enabled(c, W)}),
        enabled(c, W) && many(W, "max_relative_tension_change max_kinetic_energy_change_j"));
      add("payout", "事件步长与修正",
        many(P, "event_substepping_enabled event_step_safety_factor event_refinement_wave_periods event_residual_smoothing_enabled event_residual_smoothing_periods release_strain_rate_mapping_enabled"),
        slot("substep"));
    }
  }
  if (!dry) {
    for (const [type, title] of Object.entries(loadNames)) {
      if (wet && type !== "nodal_forces") continue;
      const path = "loads." + type, distributed = type === "distributed_forces";
      const items = [];
      for (const [i, a] of (get(c, path) || []).entries()) {
        const k = path + "." + i;
        items.push(slot("remove", {k, i}));
        if (distributed) items.push(f(k + ".reference", {fallback: "fairlead"}), ...many(k, "s0 s1 force_per_length"));
        else items.push(f(k + ".node"), slot("tip", k),
          ...many(k, type === "nodal_forces" ? "force" : "anchor anchor_velocity stiffness damping"));
        if (type === "spring_dampers") items.push(f(k + ".rest_length", {fallback: 0}));
        items.push(...clock(k + ".time_function"));
        if (distributed && Number.isFinite(a.s0 + a.s1)) items.push(slot("material", a));
      }
      add("loads", title, items, slot("add", {path, title}));
    }
  }
  if (!dry) add("time", "初始状态", f("initialization.mode", {wide: true}),
    isStaticStart(c.initialization?.mode) && many("initialization","max_iterations force_tolerance_N position_tolerance_m"));
  add("time", "时间推进", f("time.dt"), f("time.t_end", {id: "tEnd"}),
    dry ? many("time", "max_iterations raw_tolerance_ms2 max_retry_halvings relax_reversals") : f("time.max_steps"),
    dry && c.time?.relax_reversals && f("time.reversal_weight"), slot("steps"));
  add("time", "历史输出",
    f(c.output?.history_interval == null && c.time?.history_interval != null ? "time.history_interval" : H,
      {id: "historyInterval", label: "输出间隔"}),
    line ? many("output", "release_history_window_s retrieval_history_window_s directory")
      : dry && many("output", "material_bands trace_nominal_step"));
  return groups;
}

function inputParameters(c) {
  const entries = new Map();
  for (const panel of Object.values(inputGroups(c))) {
    for (const {items} of panel) for (const opts of items) {
      if (opts.slot) continue;
      const {path} = opts, [label, unit] = info(path);
      if (path==="line.EA" && isAxialCurve(c.line?.EA)) continue;
      const choices = opts.options || enums[fieldKey(path)];
      if (path === "output.directory" || unit === "文件选择" || path === V + ".points" ||
          opts.table || unit.includes("表")) continue;
      const type = choices ? "enum" : ["开关","兼容"].includes(unit) ? "boolean" :
        unit.startsWith("三维 ") ? "vector3" : ["整数", "步"].includes(unit) ? "integer" : "number";
      entries.set(path, {path, label:opts.label || label, type, unit, choices,
        value:opts.selected ?? val(c, path, opts.fallback) ?? null});
    }
  }
  return entries;
}
