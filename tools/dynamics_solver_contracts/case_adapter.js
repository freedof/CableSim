function createCase(type = "line") {
  const common = {
    time: { dt: 0.00125, t_end: 70 },
    geometry: { line_length: 5, ds: 0.25, initial: { kind: "horizontal-x" } },
    model: { element: "der-axial", integrator: "imex-axial" },
    boundary: { kind: "fixed", tow_point: { position: [0, 0, 0], motion: { kind: "fixed" } } },
    environment: { water: { rho: 1025, current: { kind: "constant", velocity: [0.3, 0, 0] } } },
    line: {
      ...defaults.line,
      mass_per_length: 0.5,
      EA: 10000,
      damping_per_length: 2,
      added_mass_enabled: true,
      Ca_t: 0.25,
    },
    topology: {
      kind: "payout-retrieval",
      payout_retrieval: {
        speed: 0.25,
        speed_time_function: {
          kind: "piecewise-linear",
          points: [
            [0, 0],
            [0.5, 1],
            [4.5, 1],
            [5, 0],
            [35, 0],
            [35.5, -1],
            [39.5, -1],
            [40, 0],
            [70, 0],
          ],
        },
        min_first_edge_length: 0.1,
        material_transport_enabled: true,
        bidirectional_transport_enabled: true,
        event_substepping_enabled: true,
        water_collinear_events_enabled: true,
        retrieval_merge_policy: "direct-2deg",
      },
    },
    loads: {
      nodal_forces: [
        {
          node: 20,
          force: [25, 0, 0],
          time_function: { kind: "ramp", t0: 0, t1: 0.25, start_scale: 0, end_scale: 1 },
        },
      ],
    },
    output: { history_interval: 20 },
  };
  if (type === "dry")
    return {
      model: { element: "quadratic-rod" },
      line: { mass_per_length: 0.5, EA: 1000, EI: 0.01 },
      time: { dt: 0.0001, t_end: 0.5 },
      topology: { kind: "payout-retrieval", payout_retrieval: { speed: 0.1, min_first_edge_length: 0.1 } },
      geometry: {
        material_knots: [0, 0.5, 1],
        initial: {
          kind: "greville-samples",
          positions: [0, 0.25, 0.75, 1].map((x) => [x, 0, 0]),
          material_velocities: [0, 0.25, 0.75, 1].map(() => [0.1, 0, 0]),
        },
      },
      output: { history_interval: 50, material_bands: [[0, 0.5]] },
    };
  if (type === "wet") {
    delete common.boundary;
    common.topology = { kind: "fixed-length" };
    common.model = {
      element: "quadratic-rod-bilinear",
      compression_ratio: 0.1,
      mass_discretization: "consistent",
    };
    common.geometry = { line_length: 3, ds: 0.5, initial: { kind: "horizontal-x" } };
    common.line.EI = 0.1;
    common.time.dt = 0.000625;
    common.environment.water.current = { kind: "still", velocity: [0, 0, 0] };
    common.loads.nodal_forces[0].node = 6;
    common.loads.nodal_forces.push({
      node: 6,
      force: [-25, 0, 0],
      time_function: { kind: "ramp", t0: 5, t1: 10, start_scale: 0, end_scale: 1 },
    });
    common.output.history_interval = 40;
  }
  if (type === "platform") {
    const c = createCase("fixed");
    c.geometry.line_length = 3;
    c.time = {dt: 0.001, t_end: 6};
    c.environment = { water: {rho: 1025, current: {kind: "still", velocity: [0,0,0]}},
      seabed: {enabled:true, z:-3.5} };
    c.contact = {normal:{stiffness:2000, damping:10}};
    c.boundary = {tow_point: {motion: {
      kind: "platform-pose", offset_body: [-0.9,0,0.08],
      samples: [
        {time:0, position:[0,0,0], rpy_rad:[0,0,0]},
        {time:2, position:[0.5,0,0.1], rpy_rad:[0.02,-0.03,0.2]},
        {time:4, position:[1,0.2,-0.05], rpy_rad:[-0.02,0.03,0.5]},
        {time:6, position:[1.4,0.5,0], rpy_rad:[0,0,0.8]},
      ],
    }}};
    return c;
  }
  if (type === "fixed") {
    common.topology = { kind: "fixed-length" };
    common.time = { dt: 0.005, t_end: 20 };
    common.output.history_interval = 10;
    common.line.added_mass_enabled = false;
    common.geometry.initial.kind = "vertical-down";
    delete common.loads;
  }
  return common;
}
function parseInput(text, visit) {
  const doc = text.replace(/^\uFEFF/, "");
  const stack = [];
  visit(doc, {
    onObjectBegin() {
      stack.push(new Set());
    },
    onObjectProperty(k) {
      if (stack.at(-1).has(k)) throw Error("重复的 JSON 字段：" + k);
      stack.at(-1).add(k);
    },
    onObjectEnd() {
      stack.pop();
    },
  });
  const c = JSON.parse(doc);
  if (
    !c ||
    Array.isArray(c) ||
    typeof c !== "object" ||
    !Object.keys(c).some((k) => k in defaults || ["output", "loads", "tow_connection"].includes(k)) ||
    "element_model" in c ||
    "line_length" in c
  )
    throw Error("请导入嵌套建模输入，不是求解输出记录");
  return c;
}
function changes(a, b, path = "") {
  if (JSON.stringify(a) === JSON.stringify(b)) return [];
  if (a && b && typeof a === "object" && typeof b === "object" && Array.isArray(a) === Array.isArray(b)) {
    return [...new Set([...Object.keys(a), ...Object.keys(b)])].flatMap((k) =>
      changes(a[k], b[k], Array.isArray(a) ? path + "[" + k + "]" : path ? path + "." + k : k),
    );
  }
  return [{ path, before: a, after: b }];
}
function inputChanges(before, after, oldFiles = {}, newFiles = {}) {
  const rows = changes(before, after);
  // A revision only uses referenced files. Never put raw file data into the diff UI.
  for (const key of fileKeys(after)) {
    if (typeof get(after, key) !== "string" || typeof get(before, key) !== "string") continue;
    const name = fileName(after, key);
    if (name !== fileName(before, key) || oldFiles[name] === newFiles[name]) continue;
    rows.push({
      path: key + " · " + name,
      before: oldFiles[name] == null ? "未绑定" : "原文件",
      after: newFiles[name] == null ? "未绑定" : oldFiles[name] == null ? "已绑定" : "内容已更换",
    });
  }
  return rows;
}
function convertRoute(source, next) {
  const c = structuredClone(source),
    prev = route(c);
  if (prev === next) return c;
  if (next === "dry" || prev === "dry") return createCase(next === "line" ? "fixed" : next);
  if (next === "wet") {
    for (const [path, keys] of Object.entries(wetKeys)) {
      const obj = path ? get(c, path) : c;
      if (obj) for (const name of Object.keys(obj)) if (!keys.includes(name)) delete obj[name];
    }
    c.model = {
      element: "quadratic-rod" + (bilinear(source) ? "-bilinear" : ""),
      mass_discretization: "consistent",
      ...(bilinear(source) ? { compression_ratio: source.model.compression_ratio } : {}),
    };
    c.geometry = {
      line_length: val(source, "geometry.line_length"),
      ds: val(source, "geometry.ds"),
      initial: { kind: val(source, "geometry.initial.kind") },
    };
    c.topology = { kind: "fixed-length" };
    c.time ??= {};
    c.line ??= {};
    c.environment = {
      water: { rho: val(source, "environment.water.rho"), current: { kind: "still", velocity: [0, 0, 0] } },
    };
    c.output = { history_interval: source.output?.history_interval || source.time?.history_interval || 1 };
  } else {
    c.model = {
      element: "der-axial-bending" + (bilinear(source) ? "-bilinear" : ""),
      integrator: "imex-axial",
      mass_discretization: "consistent",
      ...(bilinear(source) ? { compression_ratio: source.model.compression_ratio } : {}),
    };
  }
  return c;
}
function factor(f, t) {
  if (!f) return 1;
  if (f.kind === "constant") return f.constant_scale ?? f.scale ?? 1;
  if (f.kind === "ramp")
    return (
      f.start_scale + (f.end_scale - f.start_scale) * Math.min(1, Math.max(0, (t - f.t0) / (f.t1 - f.t0)))
    );
  if (f.kind === "piecewise-linear") {
    const pts = f.points;
    if (!pts?.length) return 0;
    let i = pts.findIndex((p) => p[0] >= t);
    if (i <= 0) return pts.at(i)[1];
    const [x, y] = pts[i - 1];
    return y + ((pts[i][1] - y) * (t - x)) / (pts[i][0] - x);
  }
  return f.offset + f.amplitude * Math.sin(2 * Math.PI * f.frequency_hz * t + f.phase);
}
// The chart and the scene share the same input quantities, never simulated reactions.
function loadSeries(c) {
  const groups = new Map();
  for (const load of c.loads?.nodal_forces || []) {
    if (!groups.has(load.node)) groups.set(load.node, []);
    groups.get(load.node).push(load);
  }
  const result = [];
  for (const [node, items] of groups) {
    const vector = t => {
      const sum = [0, 0, 0];
      for (const item of items) {
        const k = factor(item.time_function, t);
        for (let i = 0; i < 3; ++i) sum[i] += item.force[i] * k;
      }
      return sum;
    };
    result.push({ key: "node:" + node, node, items, vector, value: t => Math.hypot(...vector(t)),
      title: "节点 #" + node + (items.length > 1 ? " 集中力合力" : " 集中力"), unit: "N" });
  }
  for (const [i, item] of (c.loads?.distributed_forces || []).entries()) {
    const vector = t => item.force_per_length.map(v => v * factor(item.time_function, t));
    const reference = item.reference === "material" ? "跟随材料" : "距口固定";
    result.push({ key: "density:" + i, items: [item], vector, value: t => Math.hypot(...vector(t)),
      title: "分布力 " + (i + 1) + " · " + reference, unit: "N/m" });
  }
  for (const [i, item] of (c.loads?.spring_dampers || []).entries()) {
    result.push({ key: "spring:" + i, number: i + 1, node: item.node, items: [item], value: t => factor(item.time_function, t),
      title: "弹簧 " + (i + 1) + " · 节点 #" + item.node, unit: "倍率" });
  }
  return result;
}
function previewTimes(end, functions, minimum = 0) {
  const times = new Set([0, end]);
  let steps = minimum;
  for (const f of functions) {
    if (f?.kind === "piecewise-linear") f.points?.forEach((p) => times.add(p[0]));
    if (f?.kind === "ramp") {
      times.add(f.t0);
      times.add(f.t1);
    }
    if (!["sine", "sinusoidal"].includes(f?.kind) || !(f.frequency_hz > 0)) continue;
    // Preserve phase-shifted extrema as well as resolving the fastest oscillation.
    const cycles = end * f.frequency_hz;
    steps = Math.max(steps, Math.ceil(24 * cycles));
    if (steps > 48000 || !Number.isFinite(steps))
      throw Error("正弦信号超过 2000 周期，已停止绘制预览，不影响求解输入");
    const phase = (f.phase / Math.PI) % 2;
    const first = 0.5 - phase + Math.ceil(phase - 0.5);
    for (let k = 0; first + k <= 2 * cycles; k++)
      times.add((first + k) / (2 * f.frequency_hz));
  }
  for (let i = 1; i < steps; i++) times.add((end * i) / steps);
  return [...times].filter((t) => t >= 0 && t <= end).sort((a, b) => a - b);
}
function commandCurve(c) {
  const end = val(c, "time.t_end"),
    f = get(c, P + ".speed_time_function");
  let length = geometryOf(c).length,
    out = 0,
    back = 0,
    prev;
  const data = [];
  for (const t of previewTimes(end, [f], ["sine", "sinusoidal"].includes(f?.kind) ? 500 : 0)) {
    const v = speedOf(c) * factor(f, t);
    if (prev) {
      const dt = t - prev.t;
      if (v * prev.v < 0) {
        const h = (dt * Math.abs(prev.v)) / (Math.abs(prev.v) + Math.abs(v)),
          a = (prev.v * h) / 2;
        length += a;
        out += Math.max(a, 0);
        back += Math.max(-a, 0);
        data.push({ t: prev.t + h, v: 0, length, out, back });
        prev = data.at(-1);
      }
      const ds = ((t - prev.t) * (prev.v + v)) / 2;
      length += ds;
      out += Math.max(ds, 0);
      back += Math.max(-ds, 0);
    }
    prev = { t, v, length, out, back };
    data.push(prev);
  }
  return data;
}
const defaultPlan = {
  wait: 0,
  out: 1.125,
  v1: 0.25,
  a1: 0.5,
  b1: 0.5,
  hold: 30,
  back: 1.125,
  v2: 0.25,
  a2: 0.5,
  b2: 0.5,
  rest: 30,
  curve: "linear",
};
function planSpeed(plan) {
  let t = 0,
    error = 0;
  let points = [[0, 0]];
  for (const [k, v] of Object.entries(plan))
    if (k !== "curve" && (!Number.isFinite(v) || v < 0)) throw Error("请输入非负有限数值");
  const speed = Math.max(plan.out ? plan.v1 : 0, plan.back ? plan.v2 : 0);
  function append(dt, v) {
    if (dt > 0) points.push([(t += dt), v]);
  }
  function ramp(time, start, end) {
    const smooth = (u) => u * u * (3 - 2 * u);
    let n = 1;
    if (plan.curve === "smooth") {
      n = 8;
      for (; ; n *= 2) {
        let e = 0;
        for (let i = 0; i < n; i++)
          e = Math.max(e, Math.abs(smooth((i + 0.5) / n) - (smooth(i / n) + smooth((i + 1) / n)) * 0.5));
        if (e <= 0.0001) {
          error = Math.max(error, e * speed);
          break;
        }
        if (n >= 1024) throw Error("S 形采样误差过大");
      }
    }
    for (let i = 1; i <= n; i++) append(time / n, start + (end - start) * smooth(i / n));
  }
  function segment(d, v, a, b, sign) {
    if (!d) return;
    if (!v || !a || !b) throw Error("有行程时目标速率和变速时间必须大于零");
    const plateau = d / v - (a + b) / 2;
    if (plateau < -1e-12)
      throw Error((sign > 0 ? "放缆" : "收缆") + "行程不足，至少 " + (v * (a + b)) / 2 + " m");
    ramp(a, 0, (sign * v) / speed);
    append(plateau, (sign * v) / speed);
    ramp(b, (sign * v) / speed, 0);
  }
  append(plan.wait, 0);
  segment(plan.out, plan.v1, plan.a1, plan.b1, 1);
  append(plan.hold, 0);
  segment(plan.back, plan.v2, plan.a2, plan.b2, -1);
  append(plan.rest, 0);
  if (!t) throw Error("总时间必须大于零");
  return {
    speed,
    time: t,
    fn: speed ? { kind: "piecewise-linear", points } : { kind: "constant", scale: 1 },
    error,
  };
}
