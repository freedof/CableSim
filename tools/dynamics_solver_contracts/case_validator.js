const sectionKeys = Object.keys(defaults.line).filter(k=>k!=="added_mass_enabled");

function checkAxialCurve(curve, offset=1) {
  if (!isAxialCurve(curve) || Object.keys(curve).length!==2) throw Error("拉力表只接受 kind 和 points");
  const points=curve.points;
  if (points.length<2 || points.length>256) throw Error("拉力表需 2 至 256 个点");
  let area=0;
  for (const [i,p] of points.entries()) {
    const prefix="第 "+(i+offset)+" 行：";
    if (!Number.isFinite(p?.strain) || !Number.isFinite(p.force_N) || Object.keys(p).length!==2)
      throw Error(prefix+"请填写有限的伸长率和拉力");
    if (!i) {
      if (p.strain!==0 || p.force_N!==0) throw Error(prefix+"首点必须是 0%、0 N");
      continue;
    }
    const left=points[i-1], width=p.strain-left.strain;
    if (!(width>0)) throw Error(prefix+"伸长率必须严格递增");
    if (!(p.force_N>left.force_N)) throw Error(prefix+"拉力必须严格递增");
    const slope=(p.force_N-left.force_N)/width;
    area+=width*(.5*p.force_N+.5*left.force_N);
    if (!(slope>0 && area>0) || !Number.isFinite(slope) || !Number.isFinite(area))
      throw Error(prefix+"斜率或储能超出数值范围");
  }
  return curve;
}

function checkCurveModel(c, allowEnable=false) {
  if (bilinear(c) || val(c,"model.compression")!=="tension-only")
    throw Error("拉力曲线只适用于只受拉单元，不支持抗压分支。");
  if (moving(c) || control(c) || sea(c)!=="none" || enabled(c,F) || motion(c)!=="fixed" ||
      val(c,"boundary.kind")!=="fixed" || get(c,"tow_connection.kind","pinned")!=="pinned")
    throw Error("拉力曲线要求定长、固定铰接拖点且无海床接触或摩擦。");
  if (route(c)!=="line") {
    if (route(c)!=="wet" || c.model.axial_strain!=="pointwise" || c.line.sections ||
        c.environment?.water?.current?.velocity?.some(v=>v!==0))
      throw Error("二次杆拉力曲线仅支持静水定长、逐点应变 pointwise 和均匀材料。");
  } else if (val(c,"model.integrator")!=="imex-axial" || (!allowEnable && !c.model?.imex_axial_nonlinear_enabled))
    throw Error("直线单元拉力曲线要求 IMEX 和步末非线性迭代。");
}

function sectionSummary(c) {
  const profiles = new Map(c.line.materials.map(p=>[p.name,p]));
  let start=0, mass=0, weight=0;
  const ranges=c.line.sections.map(({end,material})=>{
    const p=profiles.get(material);
    const property = key => p[key] ?? val(c,"line."+key);
    const length=end-start;
    mass+=length*property("mass_per_length");
    weight+=length*property("wet_weight_per_length");
    const row={start,end,material,EA:property("EA"),wet:property("wet_weight_per_length")};
    start=end;
    return row;
  });
  return {ranges,mass,weight};
}

function checkSections(c, geom, checkNodes=true) {
  const {sections,materials}=c.line || {};
  if (sections===undefined && materials===undefined) return;
  if (!canRemesh(c)) throw Error("分段材料仅支持固定拖点、定长直线单元");
  if (!Array.isArray(sections) || !sections.length || !Array.isArray(materials) || !materials.length)
    throw Error("材料表与分段表须同时提供且不能为空");
  const names=new Set();
  for (const p of materials) {
    if (typeof p?.name!=="string" || !p.name.trim() || /[\x00-\x1f]/.test(p.name) || names.has(p.name))
      throw Error("材料名称不能为空或重复");
    names.add(p.name);
    if (Object.keys(p).some(k=>k!=="name" && !sectionKeys.includes(k)))
      throw Error(p.name+" 含不支持的材料参数");
    for (const key of sectionKeys) {
      const value=Object.hasOwn(p,key)?p[key]:val(c,"line."+key);
      if (key==="EA" && typeof value==="object") {
        try { checkAxialCurve(value); } catch(e) { throw Error(p.name+"："+e.message); }
        continue;
      }
      if (!Number.isFinite(value) || (key!=="wet_weight_per_length" && value<0) ||
          (["EA","mass_per_length","diameter"].includes(key) && value<=0))
        throw Error(p.name+" 的"+info("line."+key)[0]+"无效");
      if (key==="EI" && value>0 && base(c)!=="der-axial-bending") throw Error("EI 大于零需要弯曲 DER 单元");
      if (key==="EA" && bilinear(c) && !Number.isFinite(value*c.model.compression_ratio)) throw Error("材料压缩刚度无效");
    }
  }
  let previous=0, node=0;
  const tol=Math.max(1e-12,geom.length*1e-10);
  for (const row of sections) {
    if (!Number.isFinite(row?.end) || row.end<=previous || row.end>geom.length+tol)
      throw Error("各段终点须从 0 开始依次递增且不超过材料总长");
    if (Object.keys(row).length!==2 || !names.has(row.material)) throw Error("分段须指定已定义的材料和终点");
    if (checkNodes) {
      node++;
      while (node<geom.count && geom.station(node)<row.end &&
             row.end-geom.station(node)>Math.abs(geom.station(node+1)-row.end)) node++;
      if (node>geom.count || Math.abs(geom.station(node)-row.end)>tol)
        throw Error("材料分界 "+row.end+" m 不在节点上，请重划网格");
    }
    previous=row.end;
  }
  if (Math.abs(previous-geom.length)>tol || (checkNodes && node!==geom.count))
    throw Error("最后一段须覆盖至缆末端");
}

function minimumMainSteps(end, dt) {
  const steps = end / dt;
  // Ignore binary roundoff near an integer. Event substeps can still need more.
  return end === 0 ? 0 : Math.max(1, Math.ceil(steps - 8 * Number.EPSILON * steps));
}

function validateSolverCase(c, unsupportedFields = null) {
  const checks = [];
  function err(path, message, level = "fail") {
    checks.push({ path, message, level });
  }
  function warn(k, m) {
    err(k, m, "warn");
  }
  // File-format markers are preserved, not editable solver parameters. The solver
  // picks the bed from grid_path and enabled, never from the legacy kind label.
  function marker(path, valid, message) {
    if (valid) return;
    if (unsupportedFields) unsupportedFields.push(path);
    err(path, message);
  }
  const num = Number.isFinite,
    vec = (a) => Array.isArray(a) && a.length === 3 && a.every(num),
    int = (n) => Number.isInteger(n) && n >= 0 && n <= 2147483647;
  const kf = P + ".speed_time_function";
  function inspect(v, k) {
    if (k==="line.EA" && typeof v==="object") {
      try { checkAxialCurve(v); } catch(e) { err(k,e.message); }
      return;
    }
    const key = fieldKey(k),
      [label, type] = info(k),
      end = k.split(".").at(-1);
    if (v === null && (k === "time.max_steps" || k === "environment.seabed.z" || k.endsWith("time_function")))
      return;
    if (
      enums[key] &&
      !(key === "geometry.initial.kind" && v === "polyline") &&
      !Object.hasOwn(enums[key], v) &&
      !["table", "linear-compression", "greville-samples"].includes(v)
    )
      err(k, "不支持该选项");
    if (type.startsWith("三维 ") && !vec(v)) return err(k, label + " 必须有三个有限分量");
    if (type === "开关" || type === "兼容") {
      if (typeof v !== "boolean") err(k, "需要布尔值");
      return;
    }
    if (type === "整数" || type === "步") {
      if (!int(v)) err(k, "请输入非负整数");
      return;
    }
    if (
      [
        "samples",
        "material_knots",
        "material_bands",
        "positions",
        "rest_lengths",
        "materials",
        "sections",
        "material_velocities",
        "points",
        ...Object.keys(loadNames),
      ].includes(end)
    ) {
      if (!Array.isArray(v)) return err(k, "请输入数组");
      if (end === "samples" || Object.hasOwn(loadNames, end))
        v.forEach((row, i) => inspect(row, k + "." + i));
      return;
    }
    if (k.endsWith("time_function")) {
      if (!v || typeof v !== "object") return err(k, "需要时间函数对象");
      const req = {
        constant: [],
        ramp: ["t0", "t1", "start_scale", "end_scale"],
        sinusoidal: ["offset", "amplitude", "frequency_hz", "phase"],
        "piecewise-linear": [],
      };
      const kind = v.kind === "sine" ? "sinusoidal" : v.kind;
      if (!Object.hasOwn(req, kind)) err(k + ".kind", "未知函数类型");
      else
        for (const item of req[kind])
          if (!num(v[item])) err(k + "." + item, "请填写" + info(k + "." + item)[0]);
      if (kind === "ramp" && !(v.t1 > v.t0)) err(k + ".t1", "结束必须晚于开始");
      if (kind === "piecewise-linear") {
        if (k !== kf) err(k, "仅给定速度可用分段表");
        if (
          !Array.isArray(v.points) ||
          v.points.length < 2 ||
          v.points.some(
            (a, i) =>
              !Array.isArray(a) || a.length !== 2 || !a.every(num) || (i && a[0] <= v.points[i - 1][0]),
          )
        )
          err(k + ".points", "至少两行 [时间,倍率]，时间须严格递增");
      }
    }
    if (type.startsWith("三维 ")) return;
    if (["kind", "element", "csv", "grid_path", "directory"].includes(end) || enums[key]) {
      if (typeof v !== "string") err(k, "需要文本或选项");
      return;
    }
    if (fields[key] && !k.endsWith("time_function")) {
      if (!num(v)) err(k, label + " 必须为有限数");
      else if (
        /^(EI|EA|damping_per_length|C[ad]_[nt]|frequency_hz|stiffness|rest_length|damping|compression_ratio|.*_coefficient|tangential_damping|kp|ki|filter_time|deadband|initial_first_edge_length|min_first_edge_length|event_.*periods|event_bending_energy_limit_j|.*history_window_s)$/.test(
          end,
        ) &&
        v < 0
      )
        err(k, "不得为负");
      return;
    }
    if (!v || typeof v !== "object" || Array.isArray(v)) return err(k, "需要配置对象");
    if (!k && !Object.keys(v).some((a) => a in defaults || ["loads", "tow_connection"].includes(a)))
      err("case.json", "未识别嵌套输入");
    for (const [a, b] of Object.entries(v)) {
      const child = k ? k + "." + a : a;
      if (["__proto__", "prototype", "constructor"].includes(a) || a.includes(".")) err(child, "字段名非法");
      else if (child === "version") marker(child, b === 1, "仅支持数值 1 的配置文件版本");
      else if (child === "environment.seabed.kind") {
        const grid = b === "grid" && typeof v.grid_path === "string" && v.grid_path.trim() !== "";
        const flat = b === "flat" && sea(c) === "plane";
        marker(child, grid || flat, "grid 需要地形文件路径；flat 需要启用平床且无网格路径");
      }
      else if (
        !fields[fieldKey(child)] &&
        !Object.keys(fields).some(
          (p) => p.startsWith(fieldKey(child) + ".") || p.startsWith(fieldKey(child) + "[]"),
        )
      ) {
        if (unsupportedFields) unsupportedFields.push(child);
        warn(child, "未识别的字段，原样保留，求解器可能忽略");
      } else inspect(b, child);
    }
  }
  try {
    inspect(c, "");
    if (checks.some((x) => x.level === "fail")) return checks;
    const r = route(c),
      dry = r === "dry",
      wet = r === "wet",
      m = c.model || {},
      b = base(c),
      l = c.line || {},
      dt = val(c, "time.dt"),
      end = val(c, "time.t_end"),
      p = get(c, P, {}),
      ctl = control(c),
      f = get(c, kf),
      tr = p.material_transport_enabled || ctl,
      bi = p.bidirectional_transport_enabled || ctl,
      wa = p.water_collinear_events_enabled,
      imex = val(c, "model.integrator") === "imex-axial",
      mass = m.mass_discretization,
      cons = mass === "consistent" || m.consistent_mass_enabled || (tr && mass !== "lumped"),
      bend = b === "der-axial-bending" && l.EI > 0,
      center = b === "centerline-lumped",
      arc = p.retrieval_merge_policy === "adaptive-arc",
      two = p.retrieval_merge_policy === "direct-2deg",
      balanced = p.release_split_policy === "load-balanced",
      trial = enabled(c, W),
      graded = enabled(c, A),
      current = c.environment?.water?.current || {},
      flow = current.velocity?.some((x) => x !== 0),
      bd = motion(c),
      bed = sea(c);
    const need = (k, ok, message) => {
      if (!ok) err(k, message);
    };
    if (!Object.hasOwn(names, b)) err("model.element", "未知单元类型");
    const normal = c.contact?.normal ?? {};
    const density = normal.basis === "per-reference-length";
    const stiffnessKey = density ? "stiffness_per_length" : "stiffness";
    const normalK = normal[stiffnessKey];
    const surface = normal.geometry === "surface";
    need("contact.normal.geometry", normal.geometry === undefined || surface || normal.geometry === "centerline", "未知海床接触位置");
    if (surface) {
      need("line.diameter", num(l.diameter) && l.diameter > 0, "外表面接触须明确给出有效缆径");
      if (bed !== "none" && !density) need("contact.normal.stiffness", normalK > 0, "外表面接触需要正法向刚度");
    }
    need("contact.normal.basis", density || normal.basis === undefined || normal.basis === "per-node", "未知接触参数基准");
    const incompatible = density ? ["stiffness","damping"] : ["stiffness_per_length","damping_per_length"];
    need("contact.normal.basis", !incompatible.some(k => Object.hasOwn(normal, k)), "不能混用按节点和按单位参考长度的接触参数");
    if (density) need("contact.normal.stiffness_per_length", normalK > 0, "单位长度法向刚度必须大于 0");
    if (Object.hasOwn(c,"initialization")) {
      const init=c.initialization, key="initialization.mode";
      const equilibrium=isStaticStart(init.mode);
      need(key, init.mode==="given" || equilibrium, "请选择起算方式");
      for (const name of Object.keys(init)) {
        if (name!=="mode" && (!equilibrium || !Object.hasOwn(defaults.initialization,name)))
          err("initialization."+name,"不支持此初始化参数或未选择静力平衡");
      }
      if (equilibrium) {
        const limit=val(c,"initialization.max_iterations");
        need("initialization.max_iterations",limit>=1 && limit<=10000,"静力迭代上限应为 1 至 10000");
        for (const name of ["force_tolerance_N","position_tolerance_m"])
          need("initialization."+name,val(c,"initialization."+name)>0,"静力容差必须大于零");
        need(key,!moving(c) && !dry,"收放缆暂不支持静力平衡，请改用给定缆形启动");
        const tow=c.boundary?.tow_point, trajectory=tow?.motion || {};
        if (wet)
          need(key,bd==="fixed" && val(c,"boundary.kind")==="fixed" && get(c,"tow_connection.kind","pinned")==="pinned",
            "二次杆静力平衡要求固定铰接拖点");
        if (bd==="constant-velocity" || bd==="sinusoidal") {
          const v=bd==="constant-velocity" ? trajectory.velocity ?? tow?.velocity ?? vec0 : trajectory.amplitude ?? vec0;
          const factor=bd==="constant-velocity" ? 1 : 2*Math.PI*(trajectory.frequency_hz || 0)*Math.abs(Math.cos(trajectory.phase || 0));
          const speed=vec(v) ? Math.hypot(...v)*factor : NaN;
          need(key,speed<=1e-12,"静力平衡要求导缆口初速度为零，暂不支持稳态拖曳");
        }
        if (get(c,"tow_connection.kind")==="applied-bending-moment")
          need(key,bend && imex,"静力施矩需要弯曲 DER、正弯曲刚度和 IMEX");
        need(key,bed==="none" || normalK>0,"海床静力平衡要求正法向刚度");
        need(key,!enabled(c,F) || bed==="plane","初始静摩擦仅支持平面海床上已接触的节点");
        need(key,!c.loads?.spring_dampers?.some(s=>s.anchor_velocity?.some(Boolean)),"静力平衡要求弹簧锚点静止");
      }
    }
    if (hasAxialCurve(c)) {
      try { checkCurveModel(c); } catch(e) { err("line.EA",e.message); }
    }
    if (!["fixed-length", "payout-retrieval"].includes(val(c, "topology.kind")))
      err("topology.kind", "未知拓扑");
    if (bilinear(c))
      need(
        "model.compression_ratio",
        !m.compression && num(m.compression_ratio * val(c, "line.EA")),
        "双线性单元需给出刚度比，并移除 compression",
      );
    else if (m.compression_ratio != null) err("model.compression_ratio", "仅双线性单元可写刚度比");
    if (mass && m.consistent_mass_enabled !== undefined)
      err("model.mass_discretization", "不能与旧版一致质量选项同时出现");
    if (r === "line") {
      for (const [path, entry] of Object.entries(fields)) {
        if (!entry[2].includes("直") && get(c, path) !== undefined) err(path, "直线单元不接受二次杆专用设置");
      }
    } else {
      for (const key of [
        "model",
        "topology",
        "line",
        "time",
        "geometry.initial",
        "output",
        ...(wet ? ["environment.water"] : [P]),
      ])
        need(key, !!get(c, key), "缺少必需的二次杆配置段");
      for (const [k, allow] of Object.entries(wet ? wetKeys : dryKeys)) {
        const obj = k ? get(c, k) : c;
        for (const a of Object.keys(obj || {}))
          if (!allow.includes(a)) err(k ? k + "." + a : a, "该二次杆路线不接受此字段");
      }
      need(
        "topology.kind",
        c.topology?.kind === (wet ? "fixed-length" : "payout-retrieval"),
        "二次杆需指定拓扑",
      );
      need("output.history_interval", c.output?.history_interval > 0, "二次杆需正整数历史间隔");
      need("line.EA", isAxialCurve(l.EA) || val(c, "line.EA") > 0, "二次杆要求正刚度或有效拉力表");
    }
    for (const k of [
      "time.dt",
      "line.mass_per_length",
      ...(dry ? [] : ["geometry.line_length", "geometry.ds", "line.diameter", "environment.water.rho"]),
    ]) {
      need(k, val(c, k) > 0, "必须大于零");
    }
    need("time.t_end", r === "line" ? end >= 0 : end > 0, "计算时间超出范围");
    if (c.time?.max_steps != null && c.time.max_steps < 1) err("time.max_steps", "最大步数至少为 1");
    if (!dry && dt > 0 && end >= 0) {
      const minimum = minimumMainSteps(end,dt), limit = c.time?.max_steps;
      if (!Number.isFinite(minimum) || minimum > 2147483647 || limit > 2147483647)
        err("time.max_steps", "计算步数超出支持范围（最多 2147483647 步）");
      else if (limit > 0 && limit < minimum)
        err("time.max_steps", "最大步数不足："+limit+" 步最多计算到 "+Number((limit*dt).toPrecision(12))+
          " s。按 "+dt+" s 的主时间步计算到 "+end+" s 至少需要 "+minimum+" 步，可清空上限使用自动设置。");
    }
    if (current.kind === "still" && flow) err("environment.water.current.velocity", "静水不能指定非零流速");
    if (dry) {
      const g = c.geometry || {},
        ks = g.material_knots || [],
        n = end / dt,
        t = c.time || {};
      for (const key of [
        "line.EA",
        "line.EI",
        "line.mass_per_length",
        "time.dt",
        "time.t_end",
        P + ".speed",
        P + ".min_first_edge_length",
      ])
        need(key, num(get(c, key)), "必须填写");
      need("geometry.initial.kind", g.initial?.kind === "greville-samples", "须使用材料采样表");
      need(
        "geometry.material_knots",
        ks.length >= (p.speed ? 3 : 2) && ks.every((x, i) => num(x) && (!i || x > ks[i - 1])),
        "分界数不足或不递增",
      );
      for (const key of ["positions", "material_velocities"]) {
        const a = g.initial?.[key];
        need(
          "geometry.initial." + key,
          a?.length === ks.length + 1 && a.every(vec),
          "分界数 K 需要 K+1 行三维向量",
        );
      }
      need(
        P + ".speed",
        p.speed >= 0 && !(p.speed && m.axial_strain === "linear-projection"),
        "仅允许非负恒速，放缆不支持线性投影",
      );
      need(
        P + ".min_first_edge_length",
        p.min_first_edge_length > 0 && (!p.speed || ks[1] - ks[0] <= ks[2] - ks[1] + p.min_first_edge_length),
        "检查首跨与最短长度",
      );
      need(
        "output.material_bands",
        c.output?.material_bands?.every(
          (a) =>
            Array.isArray(a) &&
            a.length === 2 &&
            a.every(num) &&
            ks[0] <= a[0] &&
            a[1] > a[0] &&
            a[1] <= ks.at(-1),
        ),
        "观测区间应在材料范围内",
      );
      need(
        "time.t_end",
        n >= 1 && n <= 1e8 && Math.abs(n - Math.round(n)) < 1e-7,
        "需整步到达，步数不超过一亿",
      );
      if (c.output?.trace_nominal_step != null)
        need(
          "output.trace_nominal_step",
          c.output.trace_nominal_step >= 1 && c.output.trace_nominal_step <= Math.round(n),
          "仅可跟踪已有步号",
        );
      if (t.reversal_weight != null)
        need(
          "time.reversal_weight",
          t.relax_reversals && t.reversal_weight > 0 && t.reversal_weight <= 1,
          "先开启反向松弛，权重应在 (0,1]",
        );
      if (
        t.max_iterations === 0 ||
        t.raw_tolerance_ms2 <= 0 ||
        t.max_retry_halvings > 8 ||
        c.output?.history_interval > 1e8
      )
        err("time", "迭代、残差、输出间隔或重试范围有误");
      return checks;
    }
    const initial = c.geometry?.initial;
    if (isPolyline(c)) {
      const pts = initial.positions;
      need(G + ".kind", r === "line" && !moving(c) && !graded, "外部折线仅支持定长直线单元");
      need("boundary.kind", bd === "fixed" && (c.boundary?.kind ?? "fixed") === "fixed", "外部折线需要固定拖点");
      need(G + ".tip_offset", initial.tip_offset === undefined, "导入节点不能再叠加末端偏移");
      need(G + ".rest_mode", ["unstrained","specified"].includes(initial.rest_mode), "请选择材料原长分配方式");
      if (!Array.isArray(pts) || pts.length < 2 || pts.length > 100001 || !pts.every(vec)) {
        err(G + ".positions", "需要 2 至 100001 个有限的 XYZ 网格节点");
        return checks;
      }
      if (initial.rest_lengths !== undefined) {
        const lengths = initial.rest_lengths;
        need(G + ".rest_lengths", initial.rest_mode === "specified" && Array.isArray(lengths) &&
          lengths.length === pts.length-1 && lengths.every(x => num(x) && x > 1e-12),
          "逐段原长只能用于指定总长，每个单元须有一个正原长");
      }
      const anchor = get(c, "boundary.tow_point.position", vec0);
      need(G + ".positions", vec(anchor) && pts[0].every((x,k) => x === anchor[k]), "首节点必须与拖点重合");
    } else if (initial?.positions !== undefined || initial?.rest_mode !== undefined || initial?.rest_lengths !== undefined) {
      err(G + ".kind", "仅外部折线可指定网格位置和原长分配");
    }
    const geom = geometryOf(c);
    try { checkSections(c,geom); } catch (error) { err("line.sections",error.message); }
    if (isPolyline(c)) {
      const {ds, line_length:length} = c.geometry;
      need("geometry.ds", num(ds) && geom.min > 1e-12 && geom.max <= ds*(1+1e-10),
        "外部网格存在重复节点或单元长度超过目标间距");
      need("geometry.line_length", num(length) && geom.h > 1e-12 &&
        Math.abs(geom.station(geom.count) - length) <= 1e-10*length, "材料总长与原长分配不符");
    }
    if (geom.count > 1e6 || (wet && geom.count >= 1e6)) err("geometry.ds", "网格过密，检查单位");
    if (val(c, "geometry.initial.kind") === "greville-samples")
      err("geometry.initial.kind", "当前路线仅支持水平与竖直");
    for (const [type, keys] of Object.entries({
      nodal_forces: ["node", "force"],
      distributed_forces: ["s0", "s1", "force_per_length"],
      spring_dampers: ["node", "anchor", "stiffness", "damping"],
    })) {
      (c.loads?.[type] || []).forEach((a, i) => {
        const k = "loads." + type + "." + i;
        for (const h of keys) if (a[h] == null) err(k + "." + h, "此项必填");
        if (a.node != null && (wet ? a.node !== geom.count : a.node > geom.count))
          err(k + ".node", wet ? "湿缆二次杆只允许末端力" : "超过初始末端编号");
        if (type === "distributed_forces") {
          if (!(a.s1 > a.s0) || (a.reference !== "material" && a.s0 < 0))
            err(k + ".s0", "检查区间基准与起止顺序");
          if (a.s1 > geom.length || a.s0 < 0) warn(k + ".s1", "区间超出初始在水缆段，预览仅显示重叠部分");
        }
      });
    }
    if (wet) {
      if (flow || mass === "lumped") err("model", "湿缆二次杆仅限静水、一致质量");
      return checks;
    }
    if (b !== "der-axial-bending" && l.EI > 0) err("line.EI", "计算弯曲请改用弯曲 DER");
    if (!center && mass === "lumped") err("model.mass_discretization", "DER 使用旧集总行为请省略质量枚举");
    if (cons && !imex) err("model.integrator", "一致质量要求 IMEX");
    if (m.imex_axial_nonlinear_enabled && (!imex || (center && moving(c))))
      err("model.imex_axial_nonlinear_enabled", "需 DER 或定长集中质量线和 IMEX");
    if (
      c.tow_connection?.kind === "applied-bending-moment"
        ? !imex || b !== "der-axial-bending"
        : c.tow_connection?.applied_moment?.some(Boolean)
    )
      err("tow_connection.kind", "非零端弯矩需弯曲 DER、IMEX 及施矩连接");
    if (bd === "csv" && !get(c, M + ".csv")) err(M + ".csv", "绑定轨迹 CSV");
    if (get(c, M + ".kind") === "platform-pose") {
      const q = get(c, M),
        rows = q.samples || [];
      if (
        ["velocity", "amplitude", "frequency_hz", "phase", "csv"].some((k) => k in q) ||
        c.boundary.tow_point.position ||
        c.boundary.tow_point.velocity
      )
        err(M, "平台模式不同时指定拖点运动");
      if (!vec(q.offset_body) || rows.length < 2 || rows[0]?.time !== 0 || rows.at(-1)?.time < end)
        err(M + ".samples", "需安装偏移及从 0 覆盖至 " + end + " s 的位姿表");
      rows.forEach((a, i) => {
        if (
          !num(a.time) ||
          !vec(a.rpy_rad) ||
          !vec(a.position) ||
          (i &&
            (a.time <= rows[i - 1].time ||
              a.rpy_rad.some((x, j) => Math.abs(x - rows[i - 1].rpy_rad[j]) >= Math.PI)))
        )
          err(M + ".samples." + i, "检查时刻、三维位置及相邻角差 < π");
      });
    }
    if (bed === "plane" && !num(c.environment.seabed.z)) err("environment.seabed.z", "需指定平床高程");
    if (bed !== "none" && !density && !surface && !normalK)
      warn("contact.normal.stiffness", "法向刚度为零，不能提供支撑");
    if (get(c, F + ".enabled")) {
      const [s, d] = friction(c);
      if (s[0] < d[0]) warn(F, "静摩擦小于动摩擦");
      if (val(c, F + ".regularization_velocity") <= 0) err(F + ".regularization_velocity", "必须为正");
    }

    const pk = P + ".material_transport_enabled",
      rk = P + ".retrieval_merge_policy";
    if (tr && c.topology?.kind !== "payout-retrieval") err("topology.kind", "材料输运需启用收放缆");
    if ((bi || balanced || graded || f?.kind === "piecewise-linear") && !tr)
      err(pk, "双向、按载荷拆分、渐变或分段速度需要材料输运");
    if ((tr || cons) && p.event_residual_smoothing_enabled)
      err(P + ".event_residual_smoothing_enabled", "残差平滑与一致质量或材料输运冲突");
    if ((wa && (!tr || !l.added_mass_enabled || balanced || arc)) || (p.water_bent_release_enabled && !wa))
      err(P + ".water_collinear_events_enabled", "湿缆跨点要求附加质量、材料输运、等张力及直接类回收");
    if (
      (two && (!wa || !bi || trial)) ||
      (arc && (!bi || graded || bilinear(c) || val(c, "model.compression") !== "tension-only"))
    )
      err(rk, "检查双向输运、跨点、回收试算及压缩模型");
    if (
      tr &&
      (bend || center) &&
      (bed !== "none" ||
        graded ||
        trial ||
        ctl ||
        balanced ||
        (wa && !two) ||
        (center && (!mass || bd !== "fixed")) ||
        (bend && !l.added_mass_enabled))
    )
      err(pk, "该单元输运需开阔水域、等张力、给定速度；检查质量与回收策略");
    if ((tr || cons) && l.added_mass_enabled && flow && (!tr || ctl || (wa && (!two || graded))))
      err("environment.water.current.kind", "有流一致湿缆需给定输运，跨点用 2° 策略且无渐变");
    if (
      (tr || cons) &&
      bed !== "none" &&
      (flow ||
        bed === "grid" ||
        bd !== "fixed" ||
        !tr ||
        !l.added_mass_enabled ||
        ctl ||
        graded ||
        !normalK ||
        get(c, "boundary.tow_point.position", [0, 0, 0])[2] <= c.environment.seabed.z + (surface ? l.diameter/2 : 0) ||
        (wa && !two) ||
        (get(c, F + ".enabled") && get(c, F + ".tangential_damping")))
    )
      err("environment.seabed.enabled", "一致惯性接触需静水平床、固定拖点高于海床、正刚度及湿缆规定输运");
    if (graded)
      need(
        A,
        p.fairlead_mesh.near_ds > geom.min &&
          p.fairlead_mesh.near_ds < geom.h &&
          p.fairlead_mesh.radius >= 2 * geom.h &&
          p.fairlead_mesh.radius <= val(c, "geometry.line_length") &&
          geom.station != null && !balanced,
        "请检查渐变范围、间距与等张力释放；网格应能划分且不超过 100 万条边",
      );
    if (trial) {
      const q = p.water_retrieval_trial;
      need(
        W,
        wa &&
          bi &&
          !two &&
          !arc &&
          q.max_relative_tension_change > 0 &&
          q.max_relative_tension_change < 1 &&
          q.max_kinetic_energy_change_j > 0,
        "需双向湿缆直接回收，张力变化在 (0,1)，动能限值为正",
      );
    }
    if (p.event_bending_energy_limit_j != null && !(bend && tr))
      err(P + ".event_bending_energy_limit_j", "仅 EI > 0 的弯曲输运可用");
    if (p.event_step_safety_factor <= 0) err(P + ".event_step_safety_factor", "安全系数必须大于零");
    if (ctl) {
      const q = p.tension_control;
      if (p.speed || (f && f.kind !== "constant")) err(kf, "目标张力与规定速度冲突");
      for (const k of ["target", "max_speed", "max_acceleration"]) need(C + "." + k, q[k] > 0, "必须大于零");
      if (
        !(q.kp || q.ki) ||
        (q.period ?? 0.05) <= 1e-12 ||
        !(
          q.min_length >= geom.min &&
          q.min_length <= geom.length &&
          q.max_length >= geom.length &&
          q.max_length > q.min_length
        )
      )
        err(C, "核对增益、周期及在水长度限制");
    } else if (tr && bi && ["sine", "sinusoidal"].includes(f?.kind)) err(kf, "双向输运不支持正弦速度");
    else if (tr && !bi) {
      const scales = !f
        ? [1]
        : f.kind === "constant"
          ? [f.constant_scale ?? f.scale ?? 1]
          : f.kind === "ramp"
            ? [f.start_scale, f.end_scale]
            : f.points
              ? f.points.map((a) => a[1])
              : [f.offset - Math.abs(f.amplitude), f.offset + Math.abs(f.amplitude)];
      if (scales.some((s) => s * speedOf(c) < 0)) err(kf, "回收需要开启双向输运");
    }
    if (tr && l.added_mass_enabled && !wa)
      warn(P + ".water_collinear_events_enabled", "连续变长可算，跨点会被拒绝");
  } catch (e) {
    err("case.json", "输入结构不完整：" + e.message);
  }
  return checks;
}
