// Shared input checks use raw Cartesian coordinates, not a scene or camera.
const fmt = (x, d = 4) => (Number.isFinite(x) ? Number(x.toFixed(d)).toString() : "未确定");
const decode = (s) => Uint8Array.from(atob(s), (c) => c.charCodeAt(0));
function parseCsv(text) {
  const lines = text.trim().split(/\r?\n/).filter(Boolean);
  if (!lines.length) return [];
  const headers = lines[0].split(",").map((item) => item.trim());
  return lines.slice(1).map((line) => {
    const cells = line.split(",");
    const row = {};
    headers.forEach((header, index) => {
      row[header] = cells[index] === undefined ? "" : cells[index];
    });
    return row;
  });
}


function parseAsset(k, data) {
  if (!data) throw Error("未绑定资源");
  const text = new TextDecoder("utf-8", {fatal: true}).decode(decode(data)).replace(/^\uFEFF/, "");
  if (k.endsWith("csv")) {
    const rows = parseCsv(text),
      times = new Set();
    for (const row of rows) {
      const keys = ["time", "x", "y", "z"];
      for (const p of ["v", "a"])
        if (["x", "y", "z"].some((q) => p + q in row)) keys.push(p + "x", p + "y", p + "z");
      if (keys.some((a) => !row[a]?.trim() || !Number.isFinite(+row[a])) || times.has(+row.time))
        throw Error("检查轨迹列名、分量与重复时刻");
      times.add(+row.time);
    }
    if (!rows.length) throw Error("轨迹为空");
    const sorted = rows.some((r, i) => i && +r.time < +rows[i - 1].time);
    rows.sort((a, b) => a.time - b.time);
    return {
      rows,
      desc:
        rows.length +
        " 行 · " +
        rows[0].time +
        " 至 " +
        rows.at(-1).time +
        " s" +
        (sorted ? " · 已按时间排序" : ""),
    };
  }
  const [x, y, dx, dy, nx, ny, ...z] = text
    .replace(/#.*/g, "")
    .trim()
    .split(/[\s,]+/)
    .map(Number);
  if (
    ![x, y, dx, dy, nx, ny].every(Number.isFinite) ||
    !Number.isInteger(nx) ||
    !Number.isInteger(ny) ||
    Math.min(nx, ny) < 2 ||
    Math.min(dx, dy) <= 0 ||
    nx * ny !== z.length ||
    !z.every(Number.isFinite)
  )
    throw Error("地形表头或高程数量不符");
  return {
    x,
    y,
    dx,
    dy,
    nx,
    ny,
    z,
    desc:
      nx +
      " × " +
      ny +
      " · X " +
      x +
      " 至 " +
      fmt(x + dx * (nx - 1)) +
      " · Y " +
      y +
      " 至 " +
      fmt(y + dy * (ny - 1)) +
      " · Z " +
      z.reduce((a, b) => Math.min(a, b)) +
      " 至 " +
      z.reduce((a, b) => Math.max(a, b)) +
      " m",
  };
}
// Match RegularGridSeabedField, including points on the top and right boundaries.
function bedHeight(grid, x, y) {
  const { dx, dy, nx, ny, z } = grid;
  if (x < grid.x || x > grid.x + dx * (nx - 1) || y < grid.y || y > grid.y + dy * (ny - 1))
    return null;
  const gx = (x - grid.x) / dx, gy = (y - grid.y) / dy;
  const i = Math.min(Math.floor(gx), nx - 2), j = Math.min(Math.floor(gy), ny - 2);
  const u = Math.min(gx - i, 1), v = Math.min(gy - j, 1);
  const k = j * nx + i;
  return (1 - u) * (1 - v) * z[k] + u * (1 - v) * z[k + 1] +
    (1 - u) * v * z[k + nx] + u * v * z[k + nx + 1];
}

// Only the first pose is needed here. The full playback spline is a viewer concern.
function initialPositions(c, files) {
  if (route(c) === "dry") {
    const positions = c.geometry.initial.positions;
    return {count: positions.length - 1, at: i => positions[i]};
  }
  const geo = geometryOf(c), p = get(c, M, {});
  if (isPolyline(c)) {
    const {count, station, length} = geo, pts = c.geometry.initial.positions;
    const atDistance = s => {
      if (s <= 0) return pts[0];
      if (s >= length) return pts[count];
      let lo = 0, hi = count;
      while (hi - lo > 1) {
        const mid = Math.floor((lo + hi) / 2);
        if (station(mid) < s) lo = mid;
        else hi = mid;
      }
      const u = (s - station(lo)) / (station(hi) - station(lo));
      return pts[lo].map((x, k) => x + u * (pts[hi][k] - x));
    };
    return {count, station, length, atDistance, at:i => pts[i]};
  }
  let origin = get(c, "boundary.tow_point.position", vec0);
  if (motion(c) === "platform-pose") {
    const {position, rpy_rad: [roll, pitch, yaw]} = p.samples[0];
    const [x, y, z] = p.offset_body;
    const y1 = y * Math.cos(roll) - z * Math.sin(roll);
    const z1 = y * Math.sin(roll) + z * Math.cos(roll);
    const x2 = x * Math.cos(pitch) + z1 * Math.sin(pitch);
    origin = [position[0] + x2 * Math.cos(yaw) - y1 * Math.sin(yaw),
      position[1] + x2 * Math.sin(yaw) + y1 * Math.cos(yaw),
      position[2] - x * Math.sin(pitch) + z1 * Math.cos(pitch)];
  } else if (motion(c) === "sinusoidal") {
    origin = origin.map((v,i) => v + (p.amplitude || vec0)[i] * Math.sin(p.phase || 0));
  } else if (motion(c) === "csv") {
    const {rows} = parseAsset(M + ".csv", files[fileName(c, M + ".csv")]);
    const a = rows.find(v => +v.time === 0) || (rows[0].time > 0 ? rows[0] : rows.at(-1).time < 0 ? rows.at(-1) : null);
    if (!a) throw Error("轨迹跨越零时刻，请核对求解器插值初态");
    origin = [+a.x, +a.y, +a.z];
  }
  const delta = [...get(c, G + ".tip_offset", vec0)];
  if (val(c, G + ".kind") === "vertical-down") delta[2] -= geo.length;
  else delta[0] += geo.length;
  const count = geo.count;
  if (!Number.isSafeInteger(count) || count < 1) throw Error("请检查网格间距");
  const atDistance = s => origin.map((v,i) => v + delta[i] * (s / geo.length));
  return {count, station: geo.station, length: geo.length, atDistance, at: i => atDistance(geo.station(i))};
}
function checkBed(c, files, grid, items) {
  const path = bottom + (grid ? ".grid_path" : ".z");
  const mesh = initialPositions(c, files);
  // Do not turn a display limit or an extreme draft spacing into a false clearance check.
  const endpointsOnly = mesh.count > 1000000;
  if (endpointsOnly)
    items.push({ path, level: "warn", message: "超大网格仅检查初始两端，未检查内部节点" });
  let penetrated = false;
  for (let i = 0; i <= mesh.count; i += endpointsOnly ? mesh.count : 1) {
    const [x, y, z] = mesh.at(i);
    const height = grid ? bedHeight(grid, x, y) : c.environment.seabed.z;
    const label = endpointsOnly && i ? "初始缆末端" : "初始节点 #" + i;
    if (height == null) {
      items.push({ path, level: "fail", message: label + " 超出地形范围" });
      break;
    }
    if (!penetrated && z < height) {
      items.push({ path, level: "warn", message: label + " 低于海床 " + fmt(height - z, 6) + " m" });
      if (!grid) break;
      penetrated = true;
    }
  }
}
// F25: shared by browser preview, authenticated material conversion and headless checks.
// Only the returned equivalent SI values are part of a solver case.
function solidMaterial(data) {
  const {rho, diameter_mm, modulus_gpa, water_density, element, route:kind} = data;
  const dry = kind === "dry", rod = element === "quadratic-rod";
  if (!(rod ? dry || kind === "wet" : kind === "line" &&
      ["centerline-lumped", "der-axial", "der-axial-bending"].includes(element)))
    throw Error("单元与材料换算路线不匹配");
  const keys = ["rho","diameter_mm","modulus_gpa",...dry ? [] : ["water_density"]];
  if (Object.keys(data).some(k => !keys.includes(k) && k !== "element" && k !== "route") ||
      keys.some(k => !Number.isFinite(data[k]) || !(data[k] > 0)))
    throw Error("请填写正的材料密度、实心直径、弹性模量和适用的水密度");
  const d = diameter_mm / 1000, E = modulus_gpa * 1e9, area = Math.PI*d*d/4;
  const line = {mass_per_length:rho*area, EA:E*area};
  if (rod || element === "der-axial-bending") line.EI = E*Math.PI*d**4/64;
  if (!dry) Object.assign(line, {diameter:d, wet_weight_per_length:(rho-water_density)*9.81*area});
  if (Object.entries(line).some(([k,v]) => !Number.isFinite(v) || (k !== "wet_weight_per_length" && v <= 0)))
    throw Error("换算结果超出数值范围，请检查单位");
  return line;
}

// CSV and table cells are percentages. Case JSON is already normalized.
function axialTable(rows, offset=1) {
  const points=rows.map((row,i)=>{
    const error=()=>Error("第 "+(i+offset)+" 行：需要伸长率（%）、拉力（N）两列有限数值");
    if (row.length!==2) throw error();
    const [percent,force_N]=row.map(value=>{
      const token=String(value).replace(/^[ \t]+|[ \t]+$/g,"");
      if (!/^[+-]?(?:\d+\.?\d*|\.\d+)(?:e[+-]?\d+)?$/i.test(token) || !Number.isFinite(+token) ||
          (+token===0 && /[1-9]/.test(token.split(/e/i)[0]))) throw error();
      return +token;
    });
    if (percent!==0 && percent/100===0) throw error();
    return {strain:percent/100,force_N};
  });
  return checkAxialCurve({kind:"force-strain-table-v1",points},offset);
}
function parseAxialCsv(text) {
  if (typeof text!=="string" || text.length>65536) throw Error("曲线 CSV 最大 64 KiB");
  const lines=text.replace(/^\uFEFF/,"").split(/\r?\n/);
  if (lines.shift()!=="strain_percent,force_N") throw Error("CSV 表头必须为 strain_percent,force_N");
  if (lines.at(-1)==="") lines.pop();
  if (lines.length>256) throw Error("拉力表最多 256 个点");
  return axialTable(lines.map(line=>line.split(",")),2);
}
function sameCurve(a,b) {
  return isAxialCurve(a) && isAxialCurve(b) && a.points.length===b.points.length &&
    a.points.every((p,i)=>p.strain===b.points[i]?.strain && p.force_N===b.points[i]?.force_N);
}
function verifyAxialCsv(csv,ea) {
  if (!csv || typeof csv.name!=="string" || !/^[^\\/:*?"<>|\x00-\x1f]{1,120}\.csv$/i.test(csv.name) ||
      !/^[0-9a-f]{64}$/.test(csv.sha256) || Object.keys(csv).length!==3 ||
      !sameCurve(parseAxialCsv(csv.text),ea))
    throw Error("原始 CSV 与拉力曲线不匹配");
}
function strainAtForce(ea, force) {
  if (force<0 || !Number.isFinite(force)) return null;
  if (Number.isFinite(ea) && ea>0) return force/ea;
  if (!isAxialCurve(ea)) return null;
  const i=ea.points.findIndex(p=>p.force_N>=force);
  if (i<0) return null;
  if (!i) return 0;
  const a=ea.points[i-1], b=ea.points[i];
  return a.strain+(b.strain-a.strain)*((force-a.force_N)/(b.force_N-a.force_N));
}

// A library entry belongs to a cable, not a water body or a particular mesh.
function checkMaterialDefinition(def) {
  if (!def || typeof def!=="object" || Array.isArray(def)) throw Error("材料定义无效");
  if (def.mode==="solid") {
    const {mode,...body}=def;
    solidMaterial({...body,element:"der-axial-bending",route:"line",water_density:1000});
    if (Object.keys(body).length!==3) throw Error("基础材料只保存密度、直径与模量");
    return;
  }
  const curve=isAxialCurve(def.EA);
  if (curve) checkAxialCurve(def.EA);
  if (Object.hasOwn(def,"csv")) verifyAxialCsv(def.csv,def.EA);
  const keys=["mass_per_length","EA","EI","diameter","wet_weight_per_length"];
  if (def.mode!=="equivalent" || !(def.mass_per_length>0 && (curve || def.EA>0)) ||
      Object.hasOwn(def,"diameter")!==Object.hasOwn(def,"wet_weight_per_length") ||
      Object.keys(def).some(k=>k!=="mode" && !(curve && (k==="EA" || k==="csv")) && (!keys.includes(k) || !Number.isFinite(def[k]) ||
        (k==="EI" ? def[k]<0 : k!=="wet_weight_per_length" && def[k]<=0))))
    throw Error("请核对等效材料的每米质量、刚度、直径和湿重");
}

function materialTarget(c, def) {
  checkMaterialDefinition(def);
  const element=base(c), kind=route(c);
  if (def.mode==="solid") {
    const {rho,diameter_mm,modulus_gpa}=def;
    const recipe={element,route:kind,rho,diameter_mm,modulus_gpa};
    if (kind!=="dry") recipe.water_density=val(c,"environment.water.rho");
    return {recipe,line:solidMaterial(recipe)};
  }
  const line={mass_per_length:def.mass_per_length,EA:structuredClone(def.EA)};
  if (kind!=="dry") {
    if (def.diameter==null) throw Error("此材料缺少湿缆直径和湿重，请另选或补齐后发布新版");
    line.diameter=def.diameter;
    line.wet_weight_per_length=def.wet_weight_per_length;
  }
  if (kind!=="line" || element==="der-axial-bending") {
    if (def.EI==null) throw Error("此材料未提供弯曲刚度 EI，不能直接用于弯曲模型");
    line.EI=def.EI;
  }
  return {recipe:null,line};
}

function verifyMaterialSnapshot(c, snapshot) {
  const {recipe,source,csv}=snapshot;
  if (csv) {
    if (recipe || source) throw Error("请使用唯一的材料来源");
    verifyAxialCsv(csv,c.line?.EA);
  }
  const matches = line=>Object.entries(line).every(([k,v])=>val(c,"line."+k)===v ||
    (k==="EA" && sameCurve(v,c.line?.EA)));
  if (recipe && (recipe.route!==route(c) || recipe.element!==base(c) ||
      (recipe.route!=="dry" && recipe.water_density!==get(c,"environment.water.rho")) ||
      !matches(solidMaterial(recipe)))) throw Error("原始材料与工况等效参数不一致");
  if (source) {
    const expected=materialTarget(c,source.definition);
    if (!matches(expected.line) || !!recipe!==!!expected.recipe ||
        (recipe && Object.entries(expected.recipe).some(([k,v])=>recipe[k]!==v)))
      throw Error("材料版本与工况参数不一致，请重新选择或解除关联");
  }
}

function materialWarnings(line, length, dry = false, modulusGPa = null) {
  const m = line.mass_per_length, w = line.wet_weight_per_length, items = [];
  if (!Number.isFinite(m) || m <= 0) return items;
  const warn = (key,message) => items.push({level:"warn", path:"line."+key, message});
  if (m >= 1000) {
    const total = Number.isFinite(length*m) && length>0 ? "，整段质量约 "+Number((length*m).toPrecision(6))+" kg" : "";
    warn("mass_per_length", "每米质量为 "+m+" kg"+total+"。请核对 kg/m 与材料密度 kg/m³ 是否混用。");
  }
  // A hydrodynamic diameter need not be the displaced or load-bearing diameter.
  // For positive buoyancy the net downward force cannot exceed the dry weight.
  if (!dry && Number.isFinite(w) && w > 9.81*m*1.001)
    warn("wet_weight_per_length","湿重超过自重（约 "+Number((9.81*m).toPrecision(5))+" N/m）。请核对质量、单位或是否计入额外载荷。");
  // Screening only. A hydrodynamic diameter need not equal the load-bearing diameter.
  const modulus = modulusGPa ?? (!dry && line.diameter>0 && Number.isFinite(line.EA)
    ? line.EA / (Math.PI * line.diameter ** 2 / 4) / 1e9 : null);
  if (Number.isFinite(modulus) && modulus >= 1000) {
    const value = Number(modulus.toPrecision(8));
    warn("EA", modulusGPa != null
      ? "弹性模量 "+value+" GPa 偏高。若原值是 "+value+" MPa，请填写 "+Number((modulus/1000).toPrecision(8))+" GPa。"
      : "按实心圆截面估算，EA 对应约 "+value+" GPa。请核对刚度、直径及 MPa/GPa 单位；实际承载截面可能不同。");
  }
  return items;
}

// Pair each material with its own shortest reference span, not a deformed chord
// or the shortest span of a different material.
function timeStepSpans(c) {
  const g = geometryOf(c);
  if (!Number.isInteger(g.count) || g.count < 1 || g.count > 1e6) return [];
  const knots = route(c)==="dry" ? c.geometry.material_knots : null;
  const uniform = !knots && !isPolyline(c);
  const rows = c.line?.sections;
  if (rows || c.line?.materials) checkSections(c,g);
  const materials = new Map((c.line?.materials || []).map(p=>[p.name,p]));
  const spans = [];
  let i = 0;
  for (const row of rows || [{end:g.length}]) {
    let h = g.h;
    if (!uniform) {
      const station = knots ? j => knots[j]-knots[0] : g.station;
      h = Infinity;
      while (i < g.count) {
        const right = station(i+1);
        h = Math.min(h,right-station(i));
        ++i;
        if (i===g.count || right >= row.end || row.end-right <= Math.abs(station(i+1)-row.end)) break;
      }
    }
    // The speed guard in geometryOf depends on the *current* dt. Re-evaluate
    // its lower envelope so that a large input dt cannot hide a short edge.
    if (moving(c)) {
      const min = knots ? get(c,P+".min_first_edge_length") :
        geometryOf({...c,time:{...c.time,dt:0}}).min;
      if (min>0) h = Math.min(h,min);
    }
    spans.push({h, material:materials.get(row.material) || {}});
  }
  return spans;
}

// Resolution estimates for transient peaks, not a stability test or a solver setting.
function timeStepAdvice(c, partial=false) {
  const positive = x => Number.isFinite(x) && x>0;
  try {
    const end = partial ? c.time?.t_end : val(c,"time.t_end");
    const dt = partial ? c.time?.dt : val(c,"time.dt");
    if (!partial && (!positive(end) || !positive(dt))) return null;
    const dry = route(c)==="dry", m = c.model || {};
    const consistent = m.mass_discretization==="consistent" || m.consistent_mass_enabled ||
      (m.mass_discretization!=="lumped" && (get(c,P+".material_transport_enabled") || control(c)));
    const norm = v => Array.isArray(v) && v.length===3 ? Math.hypot(...v) : 0;
    const f = motion(c)==="sinusoidal" ? get(c,M+".frequency_hz",0) : 0;
    const tow = f ? 2*Math.PI*f*norm(get(c,M+".amplitude")) :
      norm(get(c,M+".velocity",c.boundary?.tow_point?.velocity));
    const speed = norm(val(c,"environment.water.current.velocity"))+tow;
    const limits = new Map();
    function consider(label, seconds, info={}) {
      if (positive(seconds) && (!limits.has(label) || seconds < limits.get(label).seconds))
        limits.set(label,{label,seconds,...info});
    }
    for (const {h,material} of timeStepSpans(c)) {
      const prop = key => material[key] ?? val(c,"line."+key);
      const mass = prop("mass_per_length"), ea = prop("EA"), ei = prop("EI");
      let stiffness = ea;
      if (isAxialCurve(ea)) {
        checkAxialCurve(ea);
        stiffness = Math.max(...ea.points.slice(1).map((p,i)=>
          (p.force_N-ea.points[i].force_N)/(p.strain-ea.points[i].strain)));
      }
      if (bilinear(c)) stiffness *= Math.max(1,m.compression_ratio);
      if (![h,mass,stiffness].every(positive)) return null;
      const waveSpeed = Math.sqrt(stiffness/mass);
      // Same material transit scale as the 0.35 event refinement default.
      // Consistent linear elements have a sqrt(3) faster highest mesh mode.
      const factor = consistent && route(c)==="line" ? 0.35/Math.sqrt(3) : 0.35;
      const span = {h,mass,name:material.name};
      const axial = factor*h/waveSpeed;
      if (!positive(axial)) return null;
      consider("轴向波",axial,{...span,stiffness,waveSpeed,factor,curve:isAxialCurve(ea)});
      if (positive(ei) && ["der-axial-bending","quadratic-rod"].includes(base(c)))
        consider("弯曲",0.25*h*h*Math.sqrt(mass/ei),{...span,ei});
      if (!dry) {
        // Linearize Morison drag at a reference speed; actual slip is unknown.
        const drag = val(c,"environment.water.rho")*prop("diameter")*speed*
          Math.max(prop("Cd_n"),Math.PI*prop("Cd_t"));
        consider("阻尼与水阻",0.2*mass/(prop("damping_per_length")+drag),{...span,speed});
      }
    }
    if (!limits.has("轴向波")) return null;
    if (f>0) consider("拖点周期",1/(40*f));
    const candidates = [...limits.values()].sort((a,b)=>a.seconds-b.seconds);
    const raw = candidates[0].seconds;
    const unit = 10**Math.floor(Math.log10(raw));
    const rounded = Number((unit*(raw>=5*unit ? 5 : raw>=2*unit ? 2 : 1)).toPrecision(12));
    if (!positive(rounded/2)) return null;
    const steps = positive(end) ? minimumMainSteps(end,rounded) : null;
    if (steps!==null && !Number.isFinite(steps)) return null;
    const recommended = steps && (dry || steps===1) ? end/steps : rounded;
    const stride = c.output?.history_interval ?? c.time?.history_interval ?? 0;
    return {recommended,half:recommended/2,steps,
      currentSteps:steps && positive(dt) ? minimumMainSteps(end,dt) : null,
      frames:steps && stride>0 ? Math.ceil(steps/stride)+1 : 0,ratio:positive(dt) ? dt/recommended : null,
      coarse:positive(dt) && Math.min(dt,steps ? end : Infinity)>raw*(1+1e-12),
      reason:steps && end<rounded ? "计算时长" : candidates[0].label,candidates};
  } catch {
    // An incomplete mesh or constitutive table is diagnosed by validateSolverCase.
    return null;
  }
}

function inputChecks(c, files) {
  const items = validateSolverCase(c);
  if (c?.line && !items.some(i => i.level === "fail" && i.path === "line.sections")) {
    const defaultsForLine = {mass_per_length:val(c,"line.mass_per_length"),
      EA:val(c,"line.EA"),diameter:val(c,"line.diameter"),
      wet_weight_per_length:val(c,"line.wet_weight_per_length")};
    if (Array.isArray(c.line.sections) && Array.isArray(c.line.materials)) {
      const used = new Set(c.line.sections.map(s => s?.material));
      for (const p of c.line.materials) if (p && used.has(p.name))
        for (const issue of materialWarnings({...defaultsForLine,...p},null))
          items.push({...issue,path:"line.sections",message:p.name+"："+issue.message});
    } else items.push(...materialWarnings(defaultsForLine,c.geometry?.line_length,route(c)==="dry"));
  }
  for (const k of fileKeys(c)) {
    try {
      const a = parseAsset(k, files[fileName(c, k)]);
      if (a.rows && (a.rows[0].time > 0 || +a.rows.at(-1).time < val(c, "time.t_end")))
        items.push({ path: k, level: "warn", message: "轨迹时间未覆盖全部计算时段" });
      if (a.z) checkBed(c, files, a, items);
    } catch (e) {
      items.push({ path: k, level: "fail", message: e.message });
    }
  }
  if (sea(c) === "plane" && Number.isFinite(c.environment.seabed.z)) {
    try {
      checkBed(c, files, null, items);
    } catch (e) {
      items.push({ path: bottom + ".z", level: "warn", message: "未检查初始穿透：" + e.message });
    }
  }
  const advice = timeStepAdvice(c);
  if (advice?.coarse) items.push({path:"time.dt",level:"warn",message:
    "主时间步偏大，可能失真或发散。按"+advice.reason+"估算，建议用 "+advice.recommended+
    " s 试算瞬态峰值，再用 "+advice.half+" s 复核；试算至少需 "+advice.steps+" 步。"});
  return items;
}
