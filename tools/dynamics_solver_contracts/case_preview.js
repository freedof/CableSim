// Mutate a private candidate only. The form is responsible for accepting a review.
function prepareField(c, k, v, interactive = true) {
  const meshChange = interactive && ["geometry.ds", "geometry.line_length", A + ".enabled", A + ".near_ds",
    A + ".radius", P + ".initial_first_edge_length", P + ".min_first_edge_length"].includes(k) &&
    (c.loads?.nodal_forces?.length || c.loads?.spring_dampers?.length);
  const before = meshChange ? geometryOf(c) : null;
  const review = (config, title, detail) => ({ config, title, detail });
  if (k === "contact.normal.basis") {
    const normal = c.contact?.normal ?? {};
    if ((normal.basis ?? "per-node") === v) return {config:c};
    const remove = v === "per-reference-length" ? ["stiffness","damping"] : ["stiffness_per_length","damping_per_length"];
    for (const field of remove) delete normal[field];
    put(c, "contact.normal", {...normal, basis:v});
    return review(c, "更改接触参数基准", "刚度和阻尼的单位已改变，请按新单位重新填写。");
  }
  if (k==="initialization.mode" && v==="given") {
    delete c.initialization;
    return {config:c};
  }
  if (k === "route")
    return review(
      convertRoute(c, v),
      "切换计算路线",
      v === "dry" || route(c) === "dry"
        ? "无水载使用独立采样表。这次切换会用目标模板替换整个输入，建议先保存旧工况。"
        : "",
    );
  if (k === "sea") {
    if (v === sea(c)) return;
    put(
      c,
      bottom,
      v === "none"
        ? undefined
        : v === "plane"
          ? { enabled: true, z: get(c, bottom + ".z", -5) }
          : { enabled: true, grid_path: "seabed.txt" },
    );
    if (v === "none") delete c.contact;
    return review(c, "更改海床");
  }
  if (k === "bilinear") {
    put(c, "model.element", base(c) + (v === "yes" ? "-bilinear" : ""));
    put(c, "model.compression", undefined);
    put(c, "model.compression_ratio", undefined);
    return review(c, "更改受压模型");
  } else if (k === "model.element") {
    put(c, k, v + (bilinear(c) ? "-bilinear" : ""));
  } else if (k === M + ".kind") {
    const p = get(c, "boundary.tow_point.position", vec0);
    put(c, "boundary", {
      ...c.boundary,
      kind: v === "fixed" ? "fixed" : "prescribed-motion",
      tow_point: {
        ...(!["csv", "platform-pose"].includes(v) ? { position: p } : {}),
        motion: {
          kind: v,
          ...(v === "platform-pose"
            ? {
                offset_body: vec0,
                samples: [0, val(c, "time.t_end")].map((time) => ({ time, position: p, rpy_rad: vec0 })),
              }
            : v === "csv"
              ? { csv: "motion.csv" }
              : {}),
        },
      },
    });
    return review(c, "切换运动方式");
  } else if (k === "topology.kind") {
    c.topology = v === "fixed-length" ? { kind: v } : { kind: v, payout_retrieval: { speed: 0 } };
    return review(c, "切换收放方式");
  } else if (k === "regulation") {
    const p = get(c, P);
    delete p.speed;
    delete p.speed_time_function;
    delete p.tension_control;
    if (v === "t") p.tension_control = { enabled: true };
    else p.speed = 0;
    return review(c, "更改控制量");
  } else if (k.endsWith("time_function.kind")) {
    const fn = {
      constant: { scale: 1 },
      ramp: { t0: 0, t1: 1, start_scale: 0, end_scale: 1 },
      sinusoidal: { offset: 1, amplitude: 0.25, frequency_hz: 0.1, phase: 0 },
      "piecewise-linear": {
        points: [
          [0, 0],
          [val(c, "time.t_end"), 1],
        ],
      },
    };
    put(c, k.slice(0, -5), v ? { kind: v, ...fn[v] } : undefined);
    return review(c, "更改时间函数");
  } else {
    put(c, k, v);
    if (k.endsWith(".constant_scale") && get(c, k.replace("constant_scale", "scale")) !== undefined) {
      put(c, k.replace("constant_scale", "scale"), undefined);
      return review(c, "移除重复倍率");
    }
    if (k === H && get(c, "time.history_interval") !== undefined) {
      put(c, "time.history_interval", undefined);
      return review(c, "只保留当前历史间隔");
    }
    if (k === "time.relax_reversals" && !v) put(c, "time.reversal_weight", undefined);
    if (k === "tow_connection.kind" && v === "pinned") put(c, "tow_connection.applied_moment", undefined);
    if (k === water + ".kind" && v === "still" && get(c, water + ".velocity")?.some(Boolean)) {
      put(c, water + ".velocity", vec0);
      return review(c, "切换为静水");
    }
    if (before) {
      const after = geometryOf(c);
      if (after.count !== before.count || after.h !== before.h || before.first !== after.first ||
          before.graded !== after.graded || (after.graded && [A + ".near_ds", A + ".radius"].includes(k))) {
        const nodes = [
          ...new Set(
            [...(c.loads?.nodal_forces || []), ...(c.loads?.spring_dampers || [])].map((a) => a.node),
          ),
        ];
        const pos = (g, n) =>
          !g.station ? "待检查" : n > g.count ? "超出范围" : fmt(g.station(n), 6) + " m";
        return review(
          c,
          "保持载荷编号，确认位置变化",
          nodes.map((n) => "#" + n + " 距口 " + pos(before, n) + " → " + pos(after, n) +
            (n === before.count && n < after.count ? "（原末端，现为中间节点）" : "")).join("；"),
        );
      }
    }
  }
  return { config: c };
}

function previewInput(source, changes, files = {}) {
  const valid = {
    enum: (v, spec) => typeof v === "string" && Object.hasOwn(spec.choices, v),
    boolean: v => typeof v === "boolean",
    vector3: v => Array.isArray(v) && v.length === 3 && [0,1,2].every(i => Number.isFinite(v[i])),
    integer: Number.isSafeInteger,
    number: Number.isFinite,
  };
  const invalid = message => { throw Object.assign(Error(message), {code:"invalid_arguments"}); };
  if (!Array.isArray(changes) || changes.length > 128) invalid("changes 需要不超过 128 条的有序修改列表");
  let c = structuredClone(source);
  const reviews = [];
  for (const row of changes) {
    if (!row || typeof row.path !== "string" || !Object.hasOwn(row, "value") || Object.keys(row).length !== 2)
      invalid("修改项只能包含 path 和 value");
    const {path, value} = row;
    // Re-enumerate after each edit: a previous selection can add or remove a field.
    const spec = inputParameters(c).get(path);
    if (path==="line.EA" && isAxialCurve(c.line?.EA))
      invalid("当前使用拉力曲线，请在材料面板确认更换，不能用数值 EA 覆盖。");
    if (!spec) invalid("当前工况没有可编辑字段：" + path);
    if (!valid[spec.type](value, spec)) invalid(path + " 需要 " + spec.type + " 类型的有效值");
    const change = prepareField(c, path, value === "" ? undefined : value);
    if (!change) continue;
    c = change.config;
    if (change.title) reviews.push({path, title:change.title, detail:change.detail});
  }
  const issues = inputChecks(c, files);
  return {config:c, changes:inputChanges(source, c, files, files), reviews, issues,
    valid:!issues.some(i => i.level === "fail")};
}

// Blank modeling is an intent, not a solver input. Do not use val() to fill gaps.
const blankPosition = [0,1,2].map(i => "boundary.tow_point.position." + i);
const blankEnd = [0,1,2].map(i => "geometry.end." + i);
const lengthMode = "geometry.length_mode";
const blankCurrent = [0,1,2].map(i => "environment.water.current.velocity." + i);
const blankAdded = ["line.Ca_n", "line.Ca_t"];
const blankLineLabels = {
  "geometry.file":"中心线文件", "geometry.unit":"文件单位", "geometry.frame":"坐标系",
  "geometry.head":"缆口端", "geometry.rest_mode":"初始应变", "geometry.rest_length":"材料原长",
};
const blankChoices = {
  "geometry.initial.kind": {...enums["geometry.initial.kind"], endpoints:"指定两端坐标", xyz:"外部中心线 · CSV / TXT"},
  [lengthMode]: {auto:"自动 · 等于两端距离", specified:"手动指定原长"},
  "geometry.unit": {m:"米 (m)", mm:"毫米 (mm)"},
  "geometry.frame": {global:"全局坐标", tow:"相对拖点 · 平移对齐缆口"},
  "geometry.head": {first:"文件首点", last:"文件末点"},
  "geometry.rest_mode": {unstrained:"无初始应变", specified:"指定材料原长"},
  "model.element": {"der-axial": "定长 · 纯轴向 DER · IMEX"},
  "boundary.kind": {fixed: "固定拖点 · 自由末端"},
  "environment.water.current.kind": enums["environment.water.current.kind"],
  "line.added_mass_enabled": {false: "关闭", true: "开启"},
};
const blankPositive = new Set(["geometry.line_length", "geometry.ds", "geometry.rest_length", "line.mass_per_length",
  "line.diameter", "line.EA", "environment.water.rho", "time.dt", "time.t_end"]);

// Resource bytes and pinned definitions are resolved by the authenticated service.
// A preview never changes the input revision or publishes an uploaded file.
function composeDraft(input) {
  const {blank, geometry, definition, files={}, editor={}, changes=[]}=input;
  const source=geometry ? Centerline.parse(input.text) : null;
  let c, target, reviews=[];
  if (blank) {
    if (definition) {
      const baseConfig={model:{element:blank["model.element"] || "der-axial",integrator:"imex-axial"}};
      put(baseConfig,"environment.water.rho",blank["environment.water.rho"]);
      target=materialTarget(baseConfig,definition);
      for (const [k,v] of Object.entries(target.line)) blank["line."+k]=v;
    }
    if (geometry) {
      blank["geometry.initial.kind"]="xyz";
      for (const k of ["unit","frame","head","rest_mode","rest_length"])
        blank["geometry."+k]=geometry.transform[k];
    }
    const check=inspectBlank(blank,source,Centerline);
    if (!check.config) return {valid:false,issues:check.issues,problems:check.problems};
    c=check.config;
    if (geometry) editor.centerline={...geometry,transform:Centerline.recipe(blank,c.boundary.tow_point.position)};
  } else {
    c=input.config;
    if (Object.hasOwn(input,"template")) {
      if (typeof input.template!=="string" || !Object.hasOwn(templateNames,input.template)) throw Error("未知工况模板");
      c=createCase(input.template);
    }
    if (!Array.isArray(changes)) throw Error("请提供有序修改列表");
    if (changes.length) {
      if ((editor.remesh || editor.centerline || meshPointLoads(c).length || c.line?.sections) &&
          changes.some(x=>x.path.startsWith("geometry.")))
        throw Error("已有几何、材料或载荷绑定，请单独核对网格重划");
      const edit=previewInput(c,changes,files);
      c=edit.config;
      reviews=edit.reviews;
    }
    if (geometry) {
      if (!canRemesh(c)) throw Error("外部缆形要求固定拖点的定长直线单元");
      const t={...geometry.transform,tow:c.boundary?.tow_point?.position || [0,0,0],ds:val(c,"geometry.ds")};
      delete t.mesh;
      if (isPolyline(c)) {
        t.rest_mode=c.geometry.initial.rest_mode;
        if (t.rest_mode==="specified") t.rest_length=c.geometry.line_length;
        else delete t.rest_length;
      }
      if (editor.remesh || c.line?.sections || Object.values(c.loads || {}).some(v=>v?.length)) {
        const policy=editor.remesh?.policy || {kind:"uniform"};
        const plan=planRemesh(c,t.ds,policy,editor.remesh?.bindings || {},source,t);
        c=plan.config;
        editor.remesh={policy,bindings:plan.bindings};
        Object.assign(t,plan.recipe);
      } else c.geometry=Centerline.reproduce(source,t);
      editor.centerline={...geometry,transform:t};
    }
    if (definition) {
      target=materialTarget(c,definition);
      if (isAxialCurve(target.line.EA)) {
        checkCurveModel(c,true);
        if (route(c)==="line") c.model.imex_axial_nonlinear_enabled=true;
      }
      Object.assign(c.line,target.line);
    }
  }
  if (target) {
    editor.material={};
    if (target.recipe) editor.material.recipe=target.recipe;
    if (input.material) editor.material.source=input.material;
  }
  if (editor.remesh) verifyMeshInfo(c,editor.remesh);
  for (const [kind,item] of Object.entries(input.attachments || {})) {
    const grid=kind==="seabed";
    if (grid ? sea(c)!=="grid" : motion(c)!=="csv") {
      const edit=prepareField(c,grid?"sea":M+".kind",grid?"grid":"csv");
      c=edit.config;
      reviews.push({title:edit.title});
    }
    const path=grid?bottom+".grid_path":M+".csv",name=fileName(c,path);
    if (!name || !Object.hasOwn(item,"data") || Object.hasOwn(files,name) ||
        name===fileName(c,grid?M+".csv":bottom+".grid_path"))
      throw Error("资源路径缺失或与已有附件冲突，请核对绑定");
    const asset=parseAsset(path,item.data);
    if (!grid && (+asset.rows[0].time>0 || +asset.rows.at(-1).time<val(c,"time.t_end")))
      throw Error("轨迹未覆盖完整计算时段。");
    files[name]=item.data;
  }
  const issues=inputChecks(c,files);
  if (issues.some(i=>i.level==="fail")) return {valid:false,issues,reviews};
  return {valid:true,config:c,editor,issues,reviews};
}

function blankLabel(path) {
  if (path===lengthMode) return "缆长设置";
  if (blankEnd.includes(path)) return "末端 " + "XYZ"[blankEnd.indexOf(path)];
  if (Object.hasOwn(blankLineLabels, path)) return blankLineLabels[path];
  if (blankPosition.includes(path)) return "拖点 " + "XYZ"[blankPosition.indexOf(path)];
  if (blankCurrent.includes(path)) return "流速 " + "XYZ"[blankCurrent.indexOf(path)];
  return fields[path][0];
}

function blankUnit(path) {
  if (path===lengthMode) return "";
  if (blankEnd.includes(path)) return "m";
  if (path === "geometry.rest_length") return "m";
  if (blankCurrent.includes(path)) return "m/s";
  if (blankPosition.includes(path)) return "m";
  return fields[path][1];
}

// The card retains the exact typed text. Conversion belongs to explicit review only.
function blankCardValue(path,raw) {
  return blankChoices[path] ? (path==="line.added_mass_enabled"?raw==="true":raw) : Number(raw);
}

function blankCardStep(base,card,submit=false,centerline,geometry) {
  const {step,fields:entries}=card, edits={}, suggested=new Set();
  const check=inspectBlank(base,centerline,geometry);
  const current=Object.keys(check.groups).find(key=>check.groups[key].some(k=>Object.hasOwn(check.problems,k)));
  if (!current || current!==step || !entries || !Object.keys(entries).length) throw Error("卡片步骤与当前草稿不一致");
  for (const [k,item] of Object.entries(entries)) {
    if (!item || Object.keys(item).sort().join(",")!=="raw,source,unit" ||
        !Object.hasOwn(blankChoices,k) && !Object.hasOwn(fields,k) && ![...blankCurrent,...blankPosition,...blankEnd].includes(k))
      throw Error("未登记的暂存字段");
    const {raw,unit,source}=item, opts=blankChoices[k];
    if (typeof raw!=="string" || raw.length>64 || unit!==(opts?"":blankUnit(k)) ||
        !["default","user"].includes(source) || (opts ? raw==="xyz" || !Object.hasOwn(opts,raw)
          : !/^[+-]?(?:(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[Ee][+-]?[0-9]*)?|\.?)$/.test(raw)))
      throw Error("请核对卡片选项、单位和原始数值");
    const value=blankCardValue(k,raw);
    if (submit && !opts && (!raw || !Number.isFinite(value))) throw Error(blankLabel(k)+"需要有效数字。");
    edits[k]=value;
    if (source==="default") suggested.add(k);
  }
  const values={...base,...edits}, paths=inspectBlank(values,centerline,geometry).groups[current];
  if (Object.keys(edits).some(k=>!paths.includes(k))) throw Error("不能跨步骤暂存");
  const defaultsForStep=blankSuggestions(current,base);
  if (values["line.added_mass_enabled"]===true)
    Object.assign(defaultsForStep,blankSuggestions(current,{...base,"line.added_mass_enabled":true}));
  for (const k of suggested)
    if (defaultsForStep[k]!==edits[k]) throw Error("建议值来源与当前草稿不符");
  if (!submit) return {};
  const useDefaults=suggested.size>0 && Object.keys(blankSuggestions(current,values)).length===0 &&
    (current!=="water" || paths.every(k=>!(k in edits) || suggested.has(k) ||
      blankCurrent.includes(k) || k==="environment.water.current.kind"));
  const changes={};
  for (const k of paths) {
    if (!Object.hasOwn(edits,k) || edits[k]===base[k]) continue;
    const arr=[blankPosition,blankEnd,blankCurrent].find(a=>a.includes(k)), path=arr?k.slice(0,-2):k;
    if (useDefaults && (arr ? arr.every(p=>suggested.has(p)) : suggested.has(k))) continue;
    const v=arr?arr.map(p=>edits[p]??base[p]):edits[k];
    if (arr && !v.every(Number.isFinite)) throw Error("请补齐 XYZ 三个分量。");
    changes[path]=v;
  }
  if (!Object.keys(changes).length && !useDefaults) throw Error("尚未填写新值。");
  return {fields:changes,...(useDefaults?{suggestions:true,suggest_for:current}:{})};
}

function blankSuggestions(key, values) {
  const paths = {
    material: ["line.damping_per_length"],
    boundary: blankPosition,
    water: ["environment.water.rho", "line.Cd_n", "line.Cd_t", "line.added_mass_enabled",
      ...(values["line.added_mass_enabled"] === true ? blankAdded : [])],
  }[key] || [];
  return Object.fromEntries(paths.filter(p => !Object.hasOwn(values, p)).map(p => [p, get(defaults, p)]));
}

// End coordinates are initial geometry, never a second kinematic constraint.
// The solver interpolates the tip correction in material coordinates from +X.
function endpointLine(start,end,mode,rest,ds) {
  const delta=end.map((v,i)=>v-start[i]);
  const distance=Math.hypot(...delta);
  const length=mode==="auto"?distance:rest;
  const result={distance,length};
  const fail=(path,message)=>({...result,error:{path,message}});
  if (!Number.isFinite(distance) || distance===0)
    return fail(blankEnd[0],"两端坐标必须不同，且距离须为有限值。");
  if (!["auto","specified"].includes(mode)) return fail(lengthMode,"请选择缆长设置。");
  if (!Number.isFinite(length) || length<=0) return fail("geometry.line_length","标称缆长须大于 0。");
  if (length>distance && length-distance>1e-12*length)
    return fail("geometry.line_length","标称缆长超过两端距离。两点无法确定松弛缆形，请缩短原长或导入弯曲中心线。");
  const count=Number.isFinite(ds) && ds>0 ? Math.max(1,Math.ceil(length/ds)) : 0;
  if (count>1e6) return fail("geometry.ds","超过 100 万单元，请检查间距和单位");
  const strain=(distance-length)/length;
  if (!Number.isFinite(strain)) return fail("geometry.line_length","初始应变超出数值范围。");
  const offset=[delta[0]-length,delta[1],delta[2]];
  if (!offset.every(Number.isFinite) || (count>0 && start.every((v,i)=>v+delta[i]/count===v)))
    return fail("geometry.ds","坐标与网格间距数量级不匹配。");
  const initial={kind:"horizontal-x"};
  if (offset.some(Boolean)) initial.tip_offset=offset;
  return {...result,strain,initial,preview:{start,end,length,count,h:count?length/count:null}};
}

const initialCenterlineFields = {"geometry.unit":"m", "geometry.frame":"global", "geometry.head":"first"};
function changeBlankFields(model, changes, source, endpoint, centerline, format = (_, v) => String(v)) {
  const warnings = [];
  // Snapshots share the immutable file, never the derived mesh or a copy per keystroke.
  const values = {...model.values}, sources = {...model.sources};
  for (const [path, value] of Object.entries(changes)) {
    if (path==="geometry.initial.kind" && value!==values[path]) {
      if (value==="endpoints") {
        values[lengthMode]=values["geometry.line_length"]!=null?"specified":"auto";
        sources[lengthMode]="default";
      } else if (values[path]==="endpoints") {
        if (values[lengthMode]==="auto" && endpoint?.length>0) {
          values["geometry.line_length"]=state.blankCheck.endpoint.length;
          sources["geometry.line_length"]="default";
        }
        for (const k of [...blankEnd,lengthMode]) { delete values[k]; delete sources[k]; }
      }
    }
    if (path === "geometry.initial.kind" && values[path] === "xyz" && value !== "xyz") {
      if (centerline || values["geometry.rest_mode"])
        warnings.push("切回预设将移除外部中心线和材料原长设置，保留目标网格间距。继续？");
      for (const k of Object.keys(blankLineLabels)) { delete values[k]; delete sources[k]; }
      centerline = null;
    }
    const dependent = path === "line.added_mass_enabled" && value !== true ? blankAdded :
      path === "geometry.initial.kind" && value === "xyz" ? ["geometry.line_length"] :
      path === "geometry.rest_mode" && value !== "specified" ? ["geometry.rest_length"] :
      path === "environment.water.current.kind" && value !== "constant" ? blankCurrent : [];
    const removed = dependent.filter(k => Object.hasOwn(values,k));
    if (removed.length) warnings.push("切换后将移除：" +
        removed.map(k => blankLabel(k) + " " + format(k, values[k])).join("，") + "。继续？");
    for (const k of removed) { delete values[k]; delete sources[k]; }
    if (path === "geometry.initial.kind" && value === "xyz") {
      Object.assign(values, initialCenterlineFields);
    }
    if (value === "") { delete values[path]; delete sources[path]; }
    else { values[path] = value; sources[path] = source; }
  }
  return {warnings, modeling:{values, sources, centerline}};
}

function proposedBlankFields(model, args, endpoint, format) {
  const previous=model?.values || {};
  function invalid(message,reviewTitle="参数校验未通过") {
    throw Object.assign(Error(message),{reviewTitle});
  }
  const values={...args.fields}, kind="geometry.initial.kind", length="geometry.line_length";
  const shape=values[kind] ?? previous[kind];
  if (previous[kind]==="xyz" && (kind in values || length in values))
    invalid("外部缆形的原长由导入设置确定，请在几何页核对。","此处不支持修改缆形");
  if (shape==="endpoints") {
    if (length in values && values[lengthMode]==="auto") invalid("自动端距与指定原长不能同时设置。");
    if (length in values) values[lengthMode]="specified";
    else if (!previous[lengthMode] && !values[lengthMode]) values[lengthMode]=previous[length]?"specified":"auto";
  } else if (blankEnd.some(k=>k in values)) {
    invalid("指定末端坐标时，初始形态请选择两端坐标。");
  } else if (lengthMode in values) {
    if (values[lengthMode]!=="specified" || !(length in values))
      invalid("预设方向只需要标称缆长，不使用端距模式。");
    delete values[lengthMode];
  }
  if (isAxialCurve(previous["line.EA"]) && "line.EA" in values)
    invalid("当前材料使用拉力曲线。请先在材料页切换为线性刚度，再填写 EA。","不支持直接覆盖拉力曲线");
  const edit=!model ? {warnings:[],modeling:{values,sources:Object.fromEntries(Object.keys(values).map(k=>[k,"user"]))}}
    : changeBlankFields(model, values, "user", endpoint, model.centerline, format);
  const next=edit.modeling.values;
  const groups=["material","boundary","water"];
  if (args.suggestions && args.suggest_for!=="all" && !groups.includes(args.suggest_for))
    invalid("请先明确需要建议值的分组。");
  if (args.suggestions) for (const group of args.suggest_for==="all"?groups:[args.suggest_for]) {
    for (const [key,value] of Object.entries(blankSuggestions(group,next))) {
      next[key]=value;
      edit.modeling.sources[key]="default";
    }
  }
  if (blankCurrent.some(k=>k in values) && next["environment.water.current.kind"]!=="constant")
    invalid("静水不能同时指定流速分量。请删除流速分量，或将来流改为定常来流。");
  if (blankAdded.some(k=>k in values) && !next["line.added_mass_enabled"])
    invalid("需开启附加质量后才能指定系数。");
  return {edit,values,next};
}

function inspectBlank(values, source = null, centerline = null) {
  const v = values, added = v["line.added_mass_enabled"] === true;
  const flow = v["environment.water.current.kind"] === "constant";
  const imported = v["geometry.initial.kind"] === "xyz";
  const endpoints = v["geometry.initial.kind"] === "endpoints";
  const groups = {
    geometry: imported ? ["geometry.initial.kind", "geometry.file", "geometry.unit", "geometry.head",
      "geometry.frame", "geometry.ds", "geometry.rest_mode",
      ...(v["geometry.rest_mode"] === "specified" ? ["geometry.rest_length"] : [])] :
      endpoints ? ["geometry.initial.kind",...blankEnd,lengthMode,
        ...(v[lengthMode]==="specified"?["geometry.line_length"]:[]),"geometry.ds"] :
      ["geometry.initial.kind", "geometry.line_length", "geometry.ds"],
    material: ["line.mass_per_length", "line.wet_weight_per_length", "line.diameter", "line.EA", "line.damping_per_length"],
    model: ["model.element"],
    boundary: ["boundary.kind", ...blankPosition],
    water: ["environment.water.current.kind", ...(flow ? blankCurrent : []), "environment.water.rho",
      "line.Cd_n", "line.Cd_t", "line.added_mass_enabled", ...(added ? blankAdded : [])],
    time: ["time.dt", "time.t_end", "output.history_interval"],
  };
  const problems = {};
  for (const path of Object.values(groups).flat()) {
    if (path === "geometry.file") continue;
    const value = v[path], choices = blankChoices[path];
    if (value == null || value === "") problems[path] = choices ? "请选择" : "未填写";
    else if (choices) {
      if (!Object.hasOwn(choices, value) ||
          typeof value !== (path === "line.added_mass_enabled" ? "boolean" : "string"))
        problems[path] = "无效选项";
    } else if (path==="line.EA" && typeof value==="object") {
      try { checkAxialCurve(value); } catch(e) { problems[path]=e.message; }
    } else if (!Number.isFinite(value)) problems[path] = "请输入有限数值";
    else if (blankPositive.has(path) && value <= 0) problems[path] = "必须大于 0";
    else if (path === "output.history_interval" && (!Number.isSafeInteger(value) || value < 0))
      problems[path] = "必须为非负整数";
    else if (/^line\.(C[ad]_|damping)/.test(path) && value < 0) problems[path] = "不能为负数";
  }
  const length = v["geometry.line_length"], ds = v["geometry.ds"], kind = v["geometry.initial.kind"];
  if (!imported && !endpoints && !problems["geometry.line_length"] && !problems["geometry.ds"] && Math.ceil(length / ds) > 1e6)
    problems["geometry.ds"] = "超过 100 万单元，请检查间距和单位";
  if (!problems["time.dt"] && !problems["time.t_end"] && !Number.isFinite(v["time.t_end"] / v["time.dt"]))
    problems["time.dt"] = "请检查步长和总时长";

  const position = blankPosition.map(p => v[p]);
  let preview = null, line = null;
  if (imported) {
    if (!source || !centerline) problems["geometry.file"] = "请选择 CSV 或 TXT 文件";
    else preview = centerline.inspect(source, v, position, problems);
  } else if (endpoints) {
    if (![...blankPosition,...blankEnd,lengthMode].some(p=>problems[p])) {
      line=endpointLine(position,blankEnd.map(p=>v[p]),v[lengthMode],length,ds);
      if (line.error) problems[line.error.path]=line.error.message;
      else preview=line.preview;
    }
  } else if (!["geometry.initial.kind", "geometry.line_length", ...blankPosition].some(p => problems[p])) {
    const count = problems["geometry.ds"] ? 0 : Math.max(1, Math.ceil(length / ds));
    const end = [...position], axis = kind === "vertical-down" ? 2 : 0;
    end[axis] += axis === 2 ? -length : length;
    if (!Number.isFinite(end[axis]) || end[axis] === position[axis])
      problems["geometry.line_length"] = "长度与拖点坐标数量级不匹配";
    else preview = {start:position, end, length, count, h:count ? length / count : null};
  }
  const issues = [];
  for (const paths of Object.values(groups)) {
    const bad = paths.filter(p => problems[p]);
    if (!bad.length) continue;
    const path = bad[0];
    issues.push({level:"fail", path, message:blankLabel(path) + "：" + problems[path] +
      (bad.length > 1 ? "（共 " + bad.length + " 项待补）" : "")});
  }
  const result = {groups, preview, issues, problems, imported, config:null};
  if (endpoints) result.endpoint=line;
  if (imported) {
    for (const message of preview?.warnings || []) issues.push({level:"warn", path:"geometry.file", message});
  }
  if (issues.some(i => i.level === "fail" && !groups.time.includes(i.path))) return result;

  const config = {
    time:{dt:v["time.dt"], t_end:v["time.t_end"]},
    output:{history_interval:v["output.history_interval"]},
    geometry:imported ? {line_length:preview.restLength, ds, initial:{
      kind:"polyline", rest_mode:v["geometry.rest_mode"], positions:preview.nodes,
    }} : endpoints ? {line_length:line.length,ds,initial:line.initial} : {line_length:length, ds, initial:{kind}},
    model:{element:v["model.element"], integrator:"imex-axial", compression:"tension-only"},
    topology:{kind:"fixed-length"},
    line:{EI:0},
    boundary:{kind:v["boundary.kind"], tow_point:{position, motion:{kind:"fixed"}}},
    environment:{water:{rho:v["environment.water.rho"], current:{
      kind:v["environment.water.current.kind"], velocity:flow ? blankCurrent.map(p => v[p]) : [0,0,0],
    }}, seabed:{enabled:false}},
  };
  for (const path of [...groups.material, ...groups.water])
    if (path.startsWith("line.")) put(config, path, v[path]);
  if (isAxialCurve(config.line.EA)) config.model.imex_axial_nonlinear_enabled=true;
  // Preview the physical scales before the user enters dt; never promote
  // a partially filled form to a runnable case.
  if (issues.some(i => i.level === "fail")) {
    result.stepAdvice = timeStepAdvice(config,true);
    return result;
  }
  issues.push(...inputChecks(config, {}));
  if (!issues.some(i => i.level === "fail")) result.config = config;
  return result;
}

// Read-only modeling geometry. File rows, material coordinates and mesh nodes are distinct.
const Centerline = (() => {
  const maxBytes = 4 * 1024 * 1024, maxRows = 50000, maxEdges = 100000;
  const number = /^[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?$/;
  const distance = (a,b) => Math.hypot(a[0]-b[0], a[1]-b[1], a[2]-b[2]);

  function parse(text) {
    const points = [], rows = [], seen = new Map();
    let header = false;
    for (const [i, raw] of text.split(/\r\n?|\n/).entries()) {
      const line = raw.trim();
      if (!line || line.startsWith("#")) continue;
      const cells = (line.includes(",") ? line.split(",") : line.split(/\s+/))
        .map(s => s.trim().replace(/^"([^"]*)"$/, "$1").trim());
      if (cells.length !== 3) throw Error("第 " + (i+1) + " 行：需要 X、Y、Z 三列");
      if (!header && !points.length && cells.join(",").toLowerCase() === "x,y,z") {
        header = true;
        continue;
      }
      const point = cells.map((value,j) => {
        if (!number.test(value) || !Number.isFinite(+value))
          throw Error("第 " + (i+1) + " 行：" + "XYZ"[j] + " 不是有效数值");
        return Number(value);
      });
      const key = point.join(",");
      if (seen.has(key)) throw Error("第 " + (i+1) + " 行与第 " + seen.get(key) + " 行坐标重复");
      if (points.length >= maxRows) throw Error("中心线最多支持 " + maxRows + " 个点");
      seen.set(key, i+1);
      points.push(point);
      rows.push(i+1);
    }
    if (points.length < 2) throw Error("至少需要两个不同的 XYZ 点");
    return {points, rows};
  }

  async function read(file) {
    if (!/\.(csv|txt)$/i.test(file.name)) throw Error("请选择 CSV 或 TXT 文件");
    if (file.size > maxBytes) throw Error("中心线文件超过 4 MiB");
    const bytes = await file.arrayBuffer();
    let text;
    try { text = new TextDecoder("utf-8", {fatal:true}).decode(bytes); }
    catch { throw Error("文件不是 UTF-8 文本"); }
    return {...parse(text), name:file.name, file};
  }

  function transform(source, unit, head, offset) {
    const scale = unit === "mm" ? 0.001 : 1;
    const n = source.points.length;
    const index = i => head === "last" ? n-1-i : i;
    const anchor = source.points[index(0)];
    const points = [], stations = [0], warnings = [];
    for (let i=0; i<n; i++) {
      const j = index(i), row = source.rows[j];
      const point = source.points[j].map((x,k) => offset ? offset[k] + (x-anchor[k])*scale : x*scale);
      if (!point.every(Number.isFinite)) throw Error("第 " + row + " 行：坐标转换超出范围");
      if (i) {
        const previous = points[i-1], ds = distance(previous, point), next = stations[i-1] + ds;
        if (!Number.isFinite(next) || !(next > stations[i-1]))
          throw Error("第 " + row + " 行：点间距离无效，请检查单位与坐标精度");
        stations.push(next);
        if (i > 1 && !warnings.length) {
          const h = stations[i-1] - stations[i-2];
          const cosine = point.reduce((s,x,k) => s + ((x-previous[k])/ds)*((previous[k]-points[i-2][k])/h), 0);
          if (cosine < Math.cos(150*Math.PI/180))
            warnings.push("第 " + source.rows[index(i-1)] + " 行附近转向超过 150°，请核对点序");
        }
      }
      points.push(point);
    }
    return {points, stations, length:stations.at(-1), start:points[0], end:points.at(-1), warnings, count:0};
  }

  // Each station lies on the source polyline. A straight edge can cut across a corner.
  function resample(curve, ds) {
    const {length, points, stations} = curve;
    const count = Math.max(1, Math.ceil(length / ds));
    if (!(ds > 0 && Number.isFinite(ds)) || !Number.isSafeInteger(count) || count > maxEdges)
      throw Error("请使用正间距，预览上限为 " + maxEdges + " 个单元");
    const h = length/count, nodes = [points[0]], edges = [];
    let meshLength = 0, min = Infinity, max = 0, j = 1;
    for (let i=1; i<=count; i++) {
      const s = i === count ? length : i*h;
      while (j < points.length-1 && stations[j] < s) j++;
      const t = (s-stations[j-1]) / (stations[j]-stations[j-1]);
      const p = s === stations[j] ? points[j] :
        points[j-1].map((x,k) => x + (points[j][k]-x)*t);
      const chord = distance(nodes[i-1], p);
      if (!(chord > 0 && Number.isFinite(chord)))
        throw Error("第 " + i + " 个单元端点重合或无效，请减小间距或核对点序");
      nodes.push(p);
      edges.push(chord);
      meshLength += chord;
      min = Math.min(min, chord);
      max = Math.max(max, chord);
    }
    return {nodes, edges, count, h, meshLength, min, max, loss:Math.max(0, length-meshLength)};
  }

  function material(mesh, mode, rest) {
    if (mode === "unstrained") return {
      restLength:mesh.meshLength, restEdges:mesh.edges.slice(), minStrain:0, maxStrain:0,
    };
    // Equal source-arc intervals get equal shares of the specified original length.
    const h0 = rest/mesh.count;
    if (mode !== "specified" || !(h0 > 0 && Number.isFinite(h0) && Number.isFinite(mesh.max/h0)))
      throw Error("请检查材料原长及单位");
    return {restLength:rest, restEdges:Array(mesh.count).fill(h0),
      minStrain:mesh.min/h0-1, maxStrain:mesh.max/h0-1};
  }

  function inspect(source, values, position, problems) {
    if (["geometry.unit","geometry.frame","geometry.head"].some(p => problems[p])) return null;
    const relative = values["geometry.frame"] === "tow", hasTow = position.every(Number.isFinite);
    if (relative && !hasTow) {
      problems["geometry.frame"] = "相对坐标需要完整拖点位置";
      return null;
    }
    let curve;
    try {
      curve = transform(source, values["geometry.unit"], values["geometry.head"], relative ? position : null);
    } catch (e) {
      problems["geometry.file"] = e.message;
      return null;
    }
    if (hasTow) {
      curve.gap = distance(curve.start, position);
      if (curve.gap > 0)
        problems["geometry.frame"] = "缆口与拖点相差 " + Number(curve.gap.toPrecision(6)) + " m";
    }
    if (problems["geometry.ds"]) return curve;
    try {
      Object.assign(curve, resample(curve, values["geometry.ds"]));
    } catch (e) {
      problems["geometry.ds"] = e.message;
      return curve;
    }
    if (!problems["geometry.rest_mode"] && !problems["geometry.rest_length"]) {
      try {
        Object.assign(curve, material(curve, values["geometry.rest_mode"], values["geometry.rest_length"]));
      } catch (e) {
        problems["geometry.rest_length"] = e.message;
      }
    }
    return curve;
  }

  // A version pins the bytes. Each case may discretize those same bytes differently.
  function recipe(values, tow) {
    const v = key => values["geometry." + key];
    return {method:"arc-chord-v1", unit:v("unit"), head:v("head"), frame:v("frame"), tow,
      ds:v("ds"), rest_mode:v("rest_mode"),
      ...(v("rest_mode") === "specified" ? {rest_length:v("rest_length")} : {})};
  }
  function reproduce(source, settings) {
    const {unit, head, frame, tow, ds, rest_mode, rest_length, method} = settings || {};
    if (method !== "arc-chord-v1" || !["m","mm"].includes(unit) || !["first","last"].includes(head) ||
        !["global","tow"].includes(frame) || !Array.isArray(tow) || tow.length !== 3 || !tow.every(Number.isFinite) ||
        !Number.isFinite(ds) || !["unstrained","specified"].includes(rest_mode) ||
        (rest_mode === "specified" ? !Number.isFinite(rest_length) : rest_length !== undefined))
      throw Error("几何转换参数不完整或不支持");
    const curve = transform(source, unit, head, frame === "tow" ? tow : null);
    if (distance(curve.start, tow) !== 0) throw Error("原文件缆口与拖点不一致");
    if (settings.mesh !== undefined)
      return remeshCurve(curve, ds, rest_mode, rest_length, settings.mesh);
    const mesh = resample(curve, ds);
    const {restLength} = material(mesh, rest_mode, rest_length);
    return {line_length:restLength, ds, initial:{kind:"polyline", rest_mode, positions:mesh.nodes}};
  }
  return {parse, read, transform, resample, material, inspect, recipe, reproduce};
})();

// Static line meshes only. A material station is measured on the unstretched line.
function canRemesh(c) {
  return c && route(c) === "line" && !moving(c) && !enabled(c,A) &&
    (c.boundary?.kind ?? "fixed") === "fixed" && motion(c) === "fixed";
}

function remeshCurve(curve, ds, mode, rest, policy) {
  const {points, stations, length} = curve;
  const {kind, fine, start, end, threshold, pins} = policy || {};
  const unstrained = mode === "unstrained";
  const total = unstrained ? length : rest;
  const valid = x => Number.isFinite(x) && x > 1e-12;
  const limit = 100000;
  if (!valid(ds) || !valid(total) || !valid(length) || !Array.isArray(pins) || pins.length > limit ||
      !["uniform","local","graded","curvature"].includes(kind))
    throw Error("请检查重划模式、网格间距和材料长度");
  if (kind !== "uniform" && (!valid(fine) || fine > ds))
    throw Error("加密间距应为正数且不大于全局间距");
  if (kind === "local" && !(Number.isFinite(start) && start >= 0 && end > start && end <= total))
    throw Error("局部加密区间应在缆长范围内，终点须大于起点");
  if (kind === "graded" && (!valid(end) || end > total)) throw Error("渐变长度应在缆长范围内");
  if (kind === "curvature" && !valid(threshold)) throw Error("请输入正的曲率阈值");
  const tol = Math.max(1e-12, total * 1e-12);
  const sorted = list => list.sort((a,b) => a-b).filter((x,i,a) => !i || x-a[i-1] > tol);
  const knots = [0,total], windows = [];
  if (kind === "local") windows.push([start,end]);
  if (kind === "graded") knots.push(end);
  // For a JSON-only mesh the given stations can have different local stretch.
  // Preserve changes in slope of x(s), but do not retain redundant collinear nodes.
  for (let i=1; i<points.length-1; ++i) {
    const a = stations[i]-stations[i-1], b = stations[i+1]-stations[i];
    const left = points[i].map((x,k) => (x-points[i-1][k])/a);
    const right = points[i].map((x,k) => (points[i+1][k]-x)/b);
    const s = total * (stations[i]/length);
    if (curve.fromMesh && Math.hypot(...left.map((v,j)=>v-right[j])) > 1e-10) knots.push(s);
    if (kind !== "curvature") continue;
    const h1 = Math.hypot(...left), h2 = Math.hypot(...right);
    const turn = Math.hypot(...left.map((x,k)=>x/h1-right[k]/h2));
    if (2*turn/(a*h1+b*h2) < threshold) continue;
    const lo = Math.max(0,s-ds), hi = Math.min(total,s+ds);
    const last = windows.at(-1);
    if (last && last[1] >= lo) last[1] = hi;
    else windows.push([lo,hi]);
    knots.push(s);
  }
  for (const [lo,hi] of windows) knots.push(lo,hi);
  // In specified mode these are exact source stations. For an unstrained
  // polyline, insert them on the final chord chain instead (see below).
  if (!unstrained) knots.push(...pins);
  if (!pins.every(x => Number.isFinite(x) && x >= 0 && x <= total + tol))
    throw Error("受保护的材料位置超出新缆长，请检查载荷和分界");
  const cuts = sorted(knots.filter(x => x < total-tol));
  cuts.push(total);
  let zone = 0;
  const at = s => {
    if (s >= total) return points.at(-1);
    const u = (s/total)*length;
    let lo = 0, j = points.length-1;
    while (j-lo > 1) {
      const m = Math.floor((j+lo)/2);
      if (stations[m] < u) lo = m; else j = m;
    }
    const f = (u-stations[j-1])/(stations[j]-stations[j-1]);
    return points[j-1].map((v,k) => v + (points[j][k]-v)*f);
  };
  const distance = (p,q) => Math.hypot(...p.map((v,k)=>v-q[k]));
  const nodes = [points[0]], lengths = [], cumulative = [0];
  for (let i=1; i<cuts.length; i++) {
    const lo = cuts[i-1], hi = cuts[i], mid = (lo+hi)/2;
    while (zone < windows.length && windows[zone][1] < mid) zone++;
    const h = zone < windows.length && windows[zone][0] <= mid ? fine : ds;
    const gradient = kind === "graded" && hi <= end && fine < ds;
    // Integrate 1/h(s) and invert it for a linearly growing target spacing.
    const slope = gradient ? (ds-fine)/end : 0;
    const weight = gradient ? Math.log1p(slope*(hi-lo)/(fine+slope*lo))/slope : (hi-lo)/h;
    const scale = curve.fromMesh ? distance(nodes.at(-1),at(hi))/(hi-lo) : length/total;
    const n = Math.max(1,Math.ceil(weight*Math.max(1,scale)-1e-11));
    if (!Number.isSafeInteger(n) || lengths.length+n > limit) throw Error("重划上限为 100000 个单元");
    let prev = lo;
    for (let k=1; k<=n; ++k) {
      const s = k===n ? hi : gradient ?
        lo+(fine+slope*lo)*Math.expm1(slope*weight*k/n)/slope : lo+(hi-lo)*k/n;
      const p = at(s), chord = distance(nodes.at(-1),p);
      if (!valid(chord) || !valid(s-prev) || chord > ds*(1+1e-10))
        throw Error("单元重合或过长，请检查几何或调整间距");
      nodes.push(p);
      lengths.push(s-prev);
      cumulative.push(cumulative.at(-1)+chord);
      prev = s;
    }
  }
  const initial = {kind:"polyline",rest_mode:mode,positions:nodes};
  if (!unstrained) initial.rest_lengths = lengths;
  else if (pins.length) {
    const targets = sorted(pins.slice()), split = [nodes[0]];
    if (targets.at(-1) > cumulative.at(-1)+tol) throw Error("重采样后折线过短，不能保留材料位置，请减小间距");
    let m = 0;
    for (let i=1; i<nodes.length; i++) {
      while (m<targets.length && targets[m]<cumulative[i]-tol) {
        const s = targets[m++];
        if (s <= cumulative[i-1]+tol) continue;
        const t = (s-cumulative[i-1])/(cumulative[i]-cumulative[i-1]);
        split.push(nodes[i-1].map((x,k)=>x+t*(nodes[i][k]-x)));
      }
      split.push(nodes[i]);
      if (split.length > limit+1) throw Error("含保护点后超过 100000 个单元");
    }
    initial.positions = split;
  }
  return {line_length:unstrained ? cumulative.at(-1) : total, ds, initial};
}

function meshPointLoads(c) {
  return ["nodal_forces","spring_dampers"].flatMap(type => (c.loads?.[type] || []).map((item,i) =>
    ({key:"loads."+type+"."+i, type, i, node:item.node})));
}

function meshBindings(c, previous) {
  const result = {};
  for (const {key,node} of meshPointLoads(c)) {
    const b = previous?.[key];
    if (b && b.node === node) result[key] = b;
  }
  return result;
}

function verifyMeshInfo(c, info) {
  const g = geometryOf(c), tol = Math.max(1e-12,g.length*1e-10);
  if (!canRemesh(c) || !info?.bindings || Array.isArray(info.bindings) || typeof info.bindings !== "object")
    throw Error("网格绑定信息无效");
  const items = new Map(meshPointLoads(c).map(x=>[x.key,x.node]));
  for (const [key,b] of Object.entries(info.bindings)) {
    if (!Number.isSafeInteger(b?.node) || items.get(key)!==b.node || b.node<0 || b.node>g.count ||
        !["tip","head","material","node"].includes(b.kind) ||
        (b.kind==="tip" && b.node!==g.count) || (b.kind==="head" && b.node!==0) ||
        !Number.isFinite(b.s) || Math.abs(b.s-g.station(b.node))>tol)
      throw Error("载荷绑定与实际网格不符，请重新复核："+key);
  }
  if (!info.policy) return;
  const {kind,breaks} = info.policy;
  if (!["uniform","local","graded","curvature"].includes(kind) || !Array.isArray(breaks))
    throw Error("网格划分方案无效");
  for (const s of breaks) {
    let lo = 0, hi = g.count;
    while (hi-lo>1) {
      const mid = Math.floor((lo+hi)/2);
      if (g.station(mid)<s) lo=mid; else hi=mid;
    }
    if (!Number.isFinite(s) || Math.min(Math.abs(g.station(lo)-s), Math.abs(g.station(hi)-s))>tol)
      throw Error("网格未保留材料分界");
  }
}

function planRemesh(c, ds, policy, choices, source, transform, newLength) {
  if (!canRemesh(c)) throw Error("重划仅支持固定拖点、定长直线单元");
  const before = geometryOf(c), candidate = structuredClone(c);
  const pins = [...(policy.breaks || [])];
  if (c.line?.sections) {
    checkSections(c,before,false);
    for (const row of c.line.sections.slice(0,-1)) pins.push(row.end);
  }
  const loads = meshPointLoads(c);
  for (const {key,node} of loads) {
    const kind = choices[key]?.kind;
    if (!["tip","head","material","node"].includes(kind)) throw Error("请逐项确认旧节点载荷的绑定方式");
    if (kind === "material") pins.push(choices[key].s);
    if (kind === "node" && node > before.count) throw Error("旧载荷编号无效");
  }
  for (const {s0,s1} of c.loads?.distributed_forces || []) {
    if (!(s0 >= 0 && s0 < s1 && s1 <= before.length+1e-12)) throw Error("分布力超出原材料范围，请先核对区间");
    pins.push(s0,s1);
  }
  const mesh = {...policy, pins:[...new Set(pins)].sort((a,b)=>a-b)};
  let recipe = null;
  if (source) {
    recipe = {...transform, ds, mesh};
    candidate.geometry = Centerline.reproduce(source, recipe);
  } else {
    const imported = isPolyline(c);
    const original = initialPositions(c,{});
    const target = newLength ?? original.length;
    const positions = imported ? c.geometry.initial.positions : [original.at(0),original.at(original.count)];
    if (!imported && target !== original.length) {
      const scaled = structuredClone(c);
      put(scaled,"geometry.line_length",target);
      const updated = initialPositions(scaled,{});
      positions[1] = updated.at(updated.count);
    }
    const curve = {points:positions, length:target, fromMesh:true,
      stations:imported ? positions.map((_,i)=>original.station(i)) : [0,target]};
    candidate.geometry = remeshCurve(curve, ds, imported ? c.geometry.initial.rest_mode : "specified", target, mesh);
    // Retain the compact preset representation for an unchanged uniform spacing.
    if (!imported && policy.kind === "uniform") {
      const preset = structuredClone(c);
      put(preset,"geometry.ds",ds);
      put(preset,"geometry.line_length",target);
      const g = geometryOf(preset), pts = candidate.geometry.initial.positions;
      const uniform = initialPositions(preset,{});
      if (g.count === pts.length-1 && pts.every((p,i)=>p.every((x,k)=>Math.abs(x-uniform.at(i)[k]) < 1e-11)))
        candidate.geometry = preset.geometry;
    }
  }
  const after = geometryOf(candidate), bindings = {}, tol = Math.max(1e-12,after.length*1e-10);
  if (candidate.line?.sections) {
    candidate.line.sections.at(-1).end=after.length;
    checkSections(candidate,after);
  }
  for (const {key,node} of loads) {
    const {kind,s} = choices[key];
    let next = kind === "tip" ? after.count : kind === "head" ? 0 : node;
    if (kind === "material") {
      let l=0, r=after.count;
      while (r-l>1) {
        const m = Math.floor((l+r)/2);
        if (after.station(m)<s) l=m; else r=m;
      }
      next = Math.abs(after.station(l)-s)<Math.abs(after.station(r)-s) ? l : r;
      if (Math.abs(after.station(next)-s)>tol) throw Error("无法定位材料载荷，请核对分点");
    }
    if (!Number.isSafeInteger(next) || next < 0 || next>after.count) throw Error("新网格没有节点 #"+next+"，请重新选择绑定方式");
    put(candidate,key+".node",next);
    bindings[key] = {kind,node:next,s:kind==="material" ? s : after.station(next)};
  }
  verifyMeshInfo(candidate,{bindings,policy});
  return {config:candidate, bindings, recipe, before, after};
}
