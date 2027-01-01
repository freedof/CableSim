// Association follows the CSV, not the appearance of the polyline on screen.
function resultFields(rod) {
  const fields = [
    ["tension", "张力", "N", !rod],
    ["axial_force_N", "有符号轴力", "N", !rod],
    ["speed", "速度模长", "m/s"],
  ];
  if (rod) fields.push(["moment_Nm", "弯矩", "N·m"]);
  else fields.push(
    ["strain", "轴向应变", "1", true],
    ["length", "当前长度", "m", true],
    ["rest_length", "原长", "m", true],
    ["curvature", "曲率", "m⁻¹"],
    ["bending_force", "弯曲力", "N"],
    ["contact_force", "接触合力", "N"],
    ["contact_normal_force", "法向接触力", "N"],
    ["contact_friction_force", "摩擦力", "N"],
    ["contact_penetration", "穿透量", "m"],
    ["contact_tangent_speed", "切向速度", "m/s"],
    ["contact_tangent_drive_force", "切向驱动力", "N"],
    ["contact_friction_utilization", "摩擦利用率", "1"],
  );
  return fields.map(([key, label, unit, edge = false]) => ({key, label, unit, edge}));
}

function fieldRange(frames, field) {
  if (frames.remote) return frames.remote.ranges[field.edge ? "edges" : "nodes"][field.key] ?? null;
  let low = Infinity, high = -Infinity, missing = 0;
  for (const f of frames) {
    const values = field.edge ? f.edges : f.nodes;
    const size = f.nodes.length - (field.edge ? 1 : 0);
    for (let i = 0; i < size; ++i) {
      const value = values[i]?.[field.key];
      if (!Number.isFinite(value)) { missing++; continue; }
      low = Math.min(low, value);
      high = Math.max(high, value);
    }
  }
  return low === Infinity ? null : {low, high, missing};
}

const rampColors = [[77,122,255],[28,196,245],[61,221,166],[255,210,78],[255,85,64]];
const noReading = "#8c939d";
function rampColor(value, bounds) {
  if (!Number.isFinite(value) || !bounds) return noReading;
  const {low, high} = bounds;
  const ratio = high === low ? 0.5 : (value-low)/(high-low);
  const p = Math.max(0, Math.min(1, ratio)) * (rampColors.length-1);
  const i = Math.min(Math.floor(p), rampColors.length-2);
  return "rgb(" + rampColors[i].map((n,k) => Math.round(n+(p-i)*(rampColors[i+1][k]-n))).join(",") + ")";
}
function fieldNumber(value, unit = "") {
  if (!Number.isFinite(value)) return "未输出";
  return Number(value.toPrecision(6)) + (unit && unit !== "1" ? " " + unit : "");
}
function inspectionPanel() {
  const limits = prefix => ["low","high"].map(k => '<button id="' + prefix + k + '" title="在缆上定位"><span></span>' +
    '<strong></strong>' + icon("CircleDot") + '</button>').join("");
  return '<fieldset id="fieldLimits" hidden><h4 id="limitTitle"></h4>' + limits("limit-") +
    '<h4 id="runLimitTitle">全程 · 保存帧</h4>' + limits("runLimit-") + '</fieldset>' +
    '<fieldset id="inspector" hidden><div class="inspectHeader"><h4 id="inspectTitle"></h4>' +
    '<input id="inspectIndex" aria-label="当前帧编号" type="number" min="0" step="1">' +
    '<button id="clearInspect" title="取消选择">' + icon("X") +
    '</button></div><div id="inspectData"></div></fieldset>';
}

function bindInspection() {
  const frames = state.resultFrames, rod = frames[0].rod;
  if (view.fieldFrames !== frames) {
    view.selection = null;
    view.fieldFrames = frames;
    view.fields = resultFields(rod).map(field => ({...field, range:fieldRange(frames,field)}));
    const groups = [true,false].map(edge => {
      const items = view.fields.filter(f => f.edge === edge && f.range);
      const name = edge ? "单元" : rod ? "采样点" : "节点";
      return items.length ? '<optgroup label="' + name + '">' +
        options(Object.fromEntries(items.map(f => [f.key, f.label + (f.unit === "1" ? "" : " · " + f.unit)]))) +
        '</optgroup>' : "";
    });
    view.fieldOptions = groups.join("");
    $("cloudField").innerHTML = '<option value="">原色</option>' + view.fieldOptions;
    $("cloudField").value = view.fields.find(f => f.range)?.key || "";
    view.profileKey = $("cloudField").value;
    setCloudScale("run");
    $("pickMode").innerHTML = options(rod ? {node:"选择采样点"} : {
      auto:"自动拾取",node:"选择节点",edge:"选择单元"
    });
    $("pickMode").disabled = rod;
  }
  const absent = view.fields.filter(f => !f.range).map(f => f.label);
  if (rod) absent.push("真实节点与单元连接", "单元长度与应变", "曲率与接触量");
  $("fieldCoverage").innerHTML = '<div class="note">' +
    (rod ? "曲线采样点，不代表控制点或单元。" : "编号以当前帧为准，拓扑改变时取消选中。") +
    '</div>' + (absent.length ? '<details><summary>本次未输出</summary>' + absent.join("、") + '</details>' : "");
  for (const k of ["low","high"]) {
    const b = $("limit-"+k);
    b.onclick = () => selectResult({edge:view.cloud.field.edge, i:Number(b.dataset.index)});
    $("runLimit-"+k).onclick = () => locateRunLimit(k).catch(e=>toast(e.message));
  }
  $("clearInspect").onclick = () => selectResult(null);
  $("inspectIndex").onchange = e => {
    const i = e.target.valueAsNumber;
    if (e.target.validity.valid && Number.isInteger(i)) selectResult({...view.selection, i});
    else e.target.value = view.selection.i;
  };
}

function inspectionEvents() {
  $("cloudField").onchange = () => setCloudField($("cloudField").value);
  $("cloudScope").onchange = () => {
    if ($("cloudScope").value==="edit") return editCloudScale();
    setCloudScale($("cloudScope").value);
    showFrame();
  };
  $("pickMode").onchange = () => selectResult(null);
}

function validScale(scale) {
  return scale==="frame" || scale==="run" || (Array.isArray(scale) && scale.length===2 &&
    scale.every(v=>Number.isFinite(v) && Math.abs(v)<=1e12) && scale[0]<scale[1]);
}
function setCloudScale(scale) {
  if (!validScale(scale)) throw Error("请按当前单位填写有限数值，下限必须小于上限");
  const fixed=Array.isArray(scale);
  view.fixedScale=fixed ? {key:$("cloudField").value, low:scale[0], high:scale[1]} : null;
  $("cloudScope").querySelector('[value="fixed"]').hidden=!fixed;
  $("cloudScope").value=fixed ? "fixed" : scale;
}
function editCloudScale() {
  const {field,bounds}=view.cloud;
  $("cloudScope").value=view.fixedScale ? "fixed" : bounds===field.range ? "run" : "frame";
  const range=bounds ?? field.range;
  const input=(key,title)=>'<label>'+title+'<input type="number" step="any" required id="'+key+'" value="'+range[key]+'"></label>';
  dialog(field.label+" · 色标范围（"+field.unit+"）",'<form id="scaleForm">'+
    input("low","下限")+input("high","上限")+'<div class="actions"><button class="primary">应用色标</button></div></form>');
  const high=$("high");
  $("scaleForm").oninput=()=>high.setCustomValidity("");
  $("scaleForm").onsubmit=e=>{
    e.preventDefault();
    if (view.cloud?.field!==field) return closeDialog();
    try { setCloudScale([$("low").valueAsNumber,high.valueAsNumber]); }
    catch (error) { high.setCustomValidity(error.message); high.reportValidity(); return; }
    closeDialog();
    showFrame();
  };
}

// Keep saved frame indices: two sides of an event may share a timestamp.
function runLimitFrame(frames,field,k) {
  if (frames.remote) return frames.remote.extrema?.[field.edge?"edges":"nodes"]?.[field.key]?.[k] ?? -1;
  return frames.findIndex(f=>(field.edge?f.edges:f.nodes).some(row=>row?.[field.key]===field.range[k]));
}
function limitHit(frame,field,k,value) {
  const rows=field.edge ? frame.edges : frame.nodes;
  const i=rows.findIndex(row=>row?.[field.key]===value);
  if (i<0 || !Number.isFinite(value)) throw Error("目标帧没有对应的极值读数");
  return {edge:field.edge,i};
}
async function locateRunLimit(k) {
  const frames=state.resultFrames, field=view.cloud.field;
  const index=runLimitFrame(frames,field,k);
  if (index<0) throw Error("此运行没有全程极值索引");
  await seekResult(index);
  if (state.result && state.resultFrames===frames && state.frame===index && view.cloud?.field===field)
    selectResult(limitHit(frames[index],field,k,field.range[k]));
}
function setCloudField(key) {
  $("cloudField").value = key;
  const hit = view.selection;
  if (key) view.profileKey = key;
  if (state.tab === "profile" && hit && key && view.fields.find(f=>f.key===key).edge !== hit.edge)
    return selectResult(null);
  const channel = hit?.channels.find(c=>c.key===key);
  if (channel) hit.channel = channel;
  showFrame();
  if (channel && state.tab==="trace") renderDock();
}

function showLimits(frame, field, range) {
  const type = hitName(frame,field);
  $("fieldLimits").hidden = false;
  $("limitTitle").textContent = "本帧" + field.label + " · " + (range ? type : "未输出");
  const frames=state.resultFrames;
  if (field.limitFrames==null)
    field.limitFrames={low:runLimitFrame(frames,field,"low"),high:runLimitFrame(frames,field,"high")};
  const global=frames.length>1 && field.limitFrames.low>=0 && field.limitFrames.high>=0;
  $("runLimitTitle").hidden=!global;
  for (const k of ["low","high"]) {
    const label=k==="low" ? "最小" : "最大";
    const g=$("runLimit-"+k), j=field.limitFrames[k];
    g.hidden=!global || k==="high" && field.range.low===field.range.high;
    if (!g.hidden) {
      g.querySelector("span").textContent=(field.range.low===field.range.high?"恒定":label)+" · "+fieldNumber(frames[j].time,"s");
      g.querySelector("strong").textContent=fieldNumber(field.range[k],field.unit);
      g.title="定位第 "+(j+1)+" 帧（同值取首帧、首个编号）";
    }
    const b = $("limit-"+k);
    b.hidden=!range || k==="high" && range.low===range.high;
    if (b.hidden) continue;
    const flat=range.low===range.high;
    const {i}=limitHit(frame,field,k,range[k]);
    b.dataset.index = i;
    b.querySelector("span").textContent = (flat ? "恒定" : label) + "  #" + i;
    b.querySelector("strong").textContent = fieldNumber(range[k],field.unit);
    b.title = "定位" + type + " #" + i + "（同值时取首个）";
  }
}

function updateInspection(frame) {
  if (state.tab==="compare") {
    if (view.selection?.epoch!==frame.epoch) view.selection=null;
    $("fieldLimits").hidden = $("inspector").hidden = $("pickReadout").hidden = true;
    view.cloud=null;
    return;
  }
  const field = view.fields.find(f => f.key === $("cloudField").value);
  if (view.fixedScale && view.fixedScale.key!==field?.key) setCloudScale("run");
  $("cloudScope").disabled = !field;
  $("cloudLegend").style.visibility = field ? "visible" : "hidden";
  view.cloud = null;
  $("fieldLimits").hidden = true;
  if (field) {
    const local = fieldRange([frame], field);
    const bounds = view.fixedScale || ($("cloudScope").value === "run" ? field.range : local);
    const rows = field.edge ? frame.edges : frame.nodes;
    const value = i => rows[i]?.[field.key];
    view.cloud = {field, bounds, value, color: i => rampColor(value(i), bounds)};
    showLimits(frame, field, local);
    const flat = bounds && bounds.low === bounds.high;
    $("cloudMin").textContent = local ? fieldNumber(bounds.low) : "本帧未输出";
    $("cloudMax").textContent = !local ? "" : flat ? "恒定" : fieldNumber(bounds.high);
    $("cloudRamp").style.background = !local ? noReading : flat ? rampColor(bounds.low,bounds) :
      "linear-gradient(to right," + rampColors.map(rgb => "rgb("+rgb+")").join(",") + ")";
    $("cloudLegend").title = (field.edge ? "单元" : frame.rod ? "采样点" : "节点") +
      " · " + field.label + "（" + field.unit + "）";
    $("cloudLegend").classList.toggle("partial", !!local?.missing);
  }
  const hit = view.selection;
  if (hit && hit.epoch !== frame.epoch) view.selection = null;
  $("inspector").hidden = !view.selection;
  $("pickReadout").hidden = !view.selection;
  if (!view.selection) return;
  $("inspectTitle").textContent = hitName(frame, hit) + " #";
  $("inspectIndex").max = frame.nodes.length - (hit.edge ? 2 : 1);
  if (document.activeElement !== $("inspectIndex")) $("inspectIndex").value = hit.i;
  $("inspectData").innerHTML = summary(inspectRows(frame, hit));
}

function hitName(frame, hit) {
  return hit.edge ? "单元" : frame.rod ? "采样点" : "节点";
}
function nodeIdentitySummary(nodes) {
  if (nodes[0]?.node_id == null) return "";
  return nodes.length <= 12 ? nodes.map(n => n.node_id).join(" · ")
    : nodes.slice(0, 3).map(n => n.node_id).join(" · ") + " … " + nodes.at(-1).node_id;
}

function inspectRows(frame, hit) {
  const {i, edge} = hit, row = edge ? frame.edges[i] : frame.nodes[i];
  const rows = {};
  if (edge) {
    rows["连接节点"] = "#" + i + " → #" + (i+1);
    if (frame.nodes[i].node_id != null)
      rows["端点 ID"] = frame.nodes[i].node_id + " → " + frame.nodes[i+1].node_id;
    if (!row) return {...rows, "单元数据":"未输出"};
    if ("s_mid" in row) rows["中点坐标 s"] = fieldNumber(row.s_mid,"m");
  } else {
    if (row.node_id != null) rows["节点 ID"] = row.node_id;
    if ("s" in row) rows["参考坐标 s"] = fieldNumber(row.s,"m");
    if ("material" in row) rows["材料坐标"] = fieldNumber(row.material,"m");
    for (const a of ["x","y","z"]) rows[a.toUpperCase()] = fieldNumber(row[a],"m");
    for (const a of ["vx","vy","vz"]) if (a in row) rows[a] = fieldNumber(row[a],"m/s");
    if (!frame.rod) for (const j of [i-1,i]) {
      if (j >= 0 && j+1 < frame.nodes.length) rows["单元 #" + j + " 张力"] = fieldNumber(frame.edges[j]?.tension,"N");
    }
  }
  for (const f of view.fields) if (f.edge === edge && f.range) rows[f.label] = fieldNumber(row[f.key], f.unit);
  if (row.contact_sticking != null && row.contact_slipping != null)
    rows["摩擦状态"] = row.contact_sticking ? "粘着" : row.contact_slipping ? "滑移" : "未激活";
  const vectors = edge ? [["中点","", "_mid"]] :
    [["弯曲力","bending_f"], ["接触合力","contact_f"], ["摩擦力","contact_friction_f"]];
  for (const [name,prefix,suffix=""] of vectors) {
    const values = ["x","y","z"].map(axis=>row[prefix+axis+suffix]);
    if (values.every(Number.isFinite))
      rows[name+" XYZ"] = values.map(v=>fieldNumber(v)).join(", ") + (edge ? " m" : " N");
  }
  return rows;
}

function paintField(ctx, pts, cloud, radius, offset = 0) {
  ctx.save();
  ctx.lineCap = "round";
  ctx.lineWidth = 2*radius;
  for (let i=0; i+1<pts.length; ++i) {
    const a = pts[i], b = pts[i+1], j = i+offset, color = cloud.color(j);
    ctx.strokeStyle = color;
    if (!cloud.field.edge) {
      const next = cloud.color(j+1);
      if (color === noReading || next === noReading) ctx.strokeStyle = noReading;
      else if (color !== next) {
        const gradient = ctx.createLinearGradient(...a, ...b);
        gradient.addColorStop(0,color);
        // Cross intermediate legend stops instead of mixing blue and red into purple.
        const {low,high} = cloud.bounds, start = cloud.value(j), end = cloud.value(j+1);
        for (let k=1; k<rampColors.length-1; k++) {
          const t = (low+(high-low)*k/(rampColors.length-1)-start)/(end-start);
          if (t>0 && t<1) gradient.addColorStop(t, "rgb("+rampColors[k]+")");
        }
        gradient.addColorStop(1,next);
        ctx.strokeStyle = gradient;
      }
    }
    ctx.beginPath();
    ctx.moveTo(...a);
    ctx.lineTo(...b);
    ctx.stroke();
  }
  ctx.restore();
}

// Hit test in the same projected CSS pixels as the renderer (including zoom).
function hitResult(e) {
  if (!view.samples?.frame) return null;
  const {pts,frame} = view.samples, mode = state.tab==="compare" ? "auto" : $("pickMode").value;
  const x = e.offsetX, y = e.offsetY, radius = e.pointerType === "touch" ? 18 : 10;
  let node, edge, dn = radius, de = radius;
  for (let i=0; i<pts.length; ++i) {
    const [ax,ay] = pts[i], dx = x-ax, dy = y-ay;
    const d = Math.hypot(dx,dy);
    if (d < dn) { node = {i,edge:false}; dn = d; }
    if (frame.rod || mode === "node" || i+1 === pts.length || !frame.edges[i]) continue;
    const u = pts[i+1][0]-ax, v = pts[i+1][1]-ay;
    const t = Math.max(0,Math.min(1,(dx*u+dy*v)/(u*u+v*v || 1)));
    const dist = Math.hypot(dx-u*t,dy-v*t);
    if (dist < de) { edge = {i,edge:true}; de = dist; }
  }
  if (mode === "edge") return edge;
  if (!node || !edge) return node || edge;
  const [x0,y0] = pts[edge.i], [x1,y1] = pts[edge.i+1];
  return dn <= de + Math.min(radius/2,Math.hypot(x1-x0,y1-y0)*0.28) ? node : edge;
}
function selectResult(hit) {
  selectPreparedResult(hit ? makeSelection(hit) : null);
}
function selectPreparedResult(hit) {
  if (hit) {
    pause();
    const canvas = $("scene");
    const outside = ([x,y]) => x<0 || y<0 || x>canvas.clientWidth || y>canvas.clientHeight;
    const pts = view.samples?.pts;
    if (pts && (outside(pts[hit.i]) || (hit.edge && outside(pts[hit.i+1])))) {
      view.follow = false;
      view.zoom = 1;
    }
  }
  view.selection = hit;
  if (state.tab === "profile") matchProfileSelection();
  else if (state.tab !== "events" && view.selection?.channel && state.resultFrames.length>1) state.tab = "trace";
  render();
  $("props").scrollTop = 0;
}
function previewResult(hit) {
  if (!hit) { $("pointLabel").hidden = true; return; }
  const {pts,frame} = view.samples, {edge,i} = hit, field = view.cloud?.field;
  const row = edge ? frame.edges[i] : frame.nodes[i];
  const [x,y] = edge ? pts[i].map((v,k) => (v+pts[i+1][k])/2) : pts[i];
  const lines = [hitName(frame,hit) + " #" + i];
  if (!edge && row.node_id != null) lines[0] += "  ·  ID " + row.node_id;
  if (field && edge === field.edge)
    lines[0] += "   " + field.label + "  " + fieldNumber(row?.[field.key],field.unit);
  else if (edge || frame.rod) lines[0] += "   张力  " + fieldNumber(row?.tension,"N");
  else if (view.selection && $("scene").clientWidth <= 685) lines[0] += "   Z  " + fieldNumber(row.z,"m");
  if (view.selection) $("pickReadout").textContent = lines[0];
  if (x<0 || y<0 || x>$("scene").clientWidth || y>$("scene").clientHeight) return;
  if (edge) lines.push("节点 #" + i + " → #" + (i+1) + "   长度 " + fieldNumber(row?.length,"m"));
  else {
    lines.push(["x","y","z"].map(k=>k.toUpperCase()+" "+fieldNumber(row[k])).join("   ") + " m");
    const {env} = view.samples;
    if (env.bed !== "none") {
      const z = env.terrain ? bedHeight(env.terrain,row.x,row.y) : env.level;
      lines.push(z == null ? "超出地形范围" : "竖向离床 " + fieldNumber(row.z-z,"m"));
    }
  }
  showPointLabel(x,y,lines);
}
function paintSelection({ctx,pts,tint,stroke}) {
  const {i,edge} = view.selection, a = pts[i];
  const ink = tint("#172735","#ffffff");
  ctx.save();
  if (edge) {
    const b = pts[i+1];
    ctx.lineCap = "round";
    stroke(a,b,ink,11);
    if (view.cloud) paintField(ctx,[a,b],view.cloud,3.5,i);
    else stroke(a,b,"#08b79a",7);
  } else {
    ctx.beginPath();
    ctx.arc(...a,9,0,2*Math.PI);
    ctx.strokeStyle = ink;
    ctx.lineWidth = 2;
    ctx.stroke();
  }
  ctx.restore();
  previewResult(view.selection);
}
