// Binding intentions belong to the editable revision, not to a solver node number.
const bindingNames = {tip:"缆末端",head:"拖点",material:"材料位置",node:"固定编号"};
function bindingLabel(key,c) {
  const b = state.remesh?.bindings?.[key];
  return canRemesh(c) ? note(b && b.node === get(c,key+".node") ?
    "绑定："+bindingNames[b.kind]+(b.kind==="material" ? " "+fmt(b.s,8)+" m" : "") : "仅有节点编号，重划时需复核") : "";
}

function retainMeshInfo(c) {
  if (!state.remesh || !canRemesh(c)) return null;
  const same = JSON.stringify(c.geometry) === JSON.stringify(state.draft?.geometry);
  if (!same) return null;
  return {...state.remesh,bindings:meshBindings(c,state.remesh.bindings)};
}

function commitTipBinding(c,key) {
  const g = geometryOf(c);
  commit(c,state.files,null,state.geometryRef,{...state.remesh,bindings:{
    ...meshBindings(c,state.remesh?.bindings),[key]:{kind:"tip",node:g.count,s:g.length}
  }});
}

function commitRemovedBinding(c,path,index) {
  commit(c,state.files,null,state.geometryRef,removedBinding(c,path,index));
}

function removedBinding(c,path,index) {
  const bindings = {...state.remesh.bindings};
  for (let i=index; i<get(c,path).length; i++) {
    const key = path+"."+i, next = bindings[path+"."+(i+1)];
    if (next) bindings[key] = next;
    else delete bindings[key];
  }
  delete bindings[path+"."+get(c,path).length];
  return {...state.remesh,bindings};
}

function reviewMeshField(c,k,v) {
  if (!["geometry.ds","geometry.line_length"].includes(k) || !canRemesh(c) || v === val(c,k)) return false;
  const previous = state.remesh;
  const count = geometryOf({...c,geometry:{...c.geometry,[k.split(".")[1]]:v}}).count;
  return c.line?.sections || previous?.policy || Object.values(previous?.bindings || {}).some(b => b.kind !== "node") ||
    c.loads?.distributed_forces?.length || meshPointLoads(c).some(({node}) => node > count);
}

function keepNodeNumbers(c) {
  const g = geometryOf(c);
  return {bindings:Object.fromEntries(meshPointLoads(c).map(({key,node}) => [key,{kind:"node",node,s:g.station(node)}]))};
}

let meshReview;
async function openRemesh({source,ref=state.geometryRef,ds,newLength,candidate}={}) {
  const baseDraft = state.draft, original = candidate || baseDraft;
  if (state.meshRebinding === false) throw Error("当前服务尚未启用网格重划，请使用更新后的工作台服务");
  if (state.result || !canRemesh(original)) throw Error("重划仅支持固定拖点、定长直线单元");
  if (ref && !source) {
    const file = ref.file || (await sourceFile(ref.project_id,ref.version_id)).file;
    source = await Centerline.read(file);
    if (baseDraft !== state.draft || state.result || ref !== state.geometryRef) return;
  }
  const before = geometryOf(original), loads = meshPointLoads(original);
  const prev = state.remesh?.policy || {}, bindings = meshBindings(original,state.remesh?.bindings);
  const L = newLength ?? before.length;
  const number = (id,label,value) => '<label>'+label+'<input type="number" min="0" step="any" id="'+id+'" value="'+esc(value)+'"></label>';
  const kind = prev.kind || "uniform", h = ds ?? val(original,"geometry.ds");
  const label = ref ? sourceLabel(ref) : isPolyline(original) ? "当前折线快照" : "预设缆形";
  const rows = loads.map(({key,type,i,node},j) => {
    const b = bindings[key], s = node <= before.count ? before.station(node) : null;
    const title = type==="nodal_forces" ? "集中力 "+(i+1)+" · "+fmt(Math.hypot(...get(original,key+".force")),7)+" N 基值" : "弹簧阻尼 "+(i+1);
    return '<div class="bindRow"><div>'+esc(title)+'<small>#'+node+' · '+(s==null?"越界":fmt(s,8)+" m")+'</small></div>'+
      '<select aria-label="'+esc(title)+'绑定" id="bind'+j+'">'+options({"":"请选择绑定方式",...bindingNames},b?.kind || "")+'</select>'+
      '<div><input id="station'+j+'" aria-label="材料位置 (m)" type="number" min="0" step="any" value="'+esc(b?.s ?? s ?? "")+'">'+
      '<small id="newNode'+j+'"></small></div></div>';
  });
  const bands = (original.loads?.distributed_forces || []).map((b,i) =>
    '<div class="bandReview">分布力 '+(i+1)+' · '+(b.reference==="material"?"材料固定":"距口固定")+
    ' · '+fmt(b.s0,8)+' 至 '+fmt(b.s1,8)+' m · 基准合力 '+fmt(Math.hypot(...b.force_per_length)*(b.s1-b.s0),7)+' N</div>');
  dialog("重划网格与载荷绑定",'<section id="remeshPanel"><div class="meshSource">'+esc(label)+' · 原网格 '+before.count+' 单元 · '+fmt(before.length,8)+' m</div>'+
    '<div class="meshFields"><label>划分方式<select id="meshKind">'+options({uniform:"均匀划分",local:"区间加密",graded:"缆口渐变",curvature:"初始曲率加密"},kind)+'</select></label>'+
    number("meshDs","最大间距 (m)",h)+
    number("meshFine","加密间距 (m)",prev.fine ?? h/3)+
    number("meshStart","区间起点 (m)",prev.start ?? 0)+
    number("meshEnd","加密终点 (m)",prev.end ?? L/3)+
    number("meshThreshold","曲率阈值 (1/m)",prev.threshold ?? 1)+
    '<label class="meshBreaks">额外保留分界 (m，逗号分隔)<input id="meshBreaks" placeholder="无" value="'+esc((prev.breaks||[]).join(", "))+'"></label></div>'+
    (original.line?.sections ? '<div class="bandReview">材料分段 · '+esc(original.line.sections.map(x=>x.material+" 至 "+fmt(x.end,8)+" m").join(" / "))+'</div>' : "")+
    (rows.length || bands.length ? '<h4>载荷复核 · 从拖点量起的材料原长</h4>'+rows.join("")+bands.join("") : "")+
    '<div id="meshStatus" aria-live="polite"></div><div class="draftActions">'+btn("close","取消","X","border")+
    btn("applyMesh","应用到草稿","Check","primary")+'</div></section>');
  meshReview = {baseDraft,original,ref,source,loads,newLength};
  $("remeshPanel").oninput = previewRemesh;
  $("remeshPanel").onchange = previewRemesh;
  previewRemesh();
}

function previewRemesh() {
  const {original,ref,source,loads,newLength} = meshReview;
  const kind = $("meshKind").value, ds = $("meshDs").valueAsNumber;
  const policy = {kind,breaks:$("meshBreaks").value.trim().split(/[，,;；\s]+/).filter(Boolean).map(Number)};
  for (const [key,id,show] of [["fine","meshFine",kind!=="uniform"],["start","meshStart",kind==="local"],
    ["end","meshEnd",["graded","local"].includes(kind)],["threshold","meshThreshold",kind==="curvature"]]) {
    $(id).parentElement.hidden = !show;
    if (show) policy[key] = $(id).valueAsNumber;
  }
  const choices = {};
  loads.forEach(({key},j) => {
    const kind = $("bind"+j).value, field = $("station"+j);
    field.hidden = kind !== "material";
    $("newNode"+j).textContent = "";
    choices[key] = {kind,s:field.valueAsNumber};
  });
  const apply = $("remeshPanel").querySelector('[data-do="applyMesh"]');
  apply.disabled = true;
  const status = $("meshStatus");
  try {
    const plan = planRemesh(original,ds,policy,choices,source,ref?.transform,newLength);
    const {config,bindings,before,after} = plan;
    const failure = inputChecks(config,state.files).find(x=>x.level==="fail");
    if (failure) throw Error(failure.message);
    loads.forEach(({key},j) => {
      const node = bindings[key].node;
      $("newNode"+j).textContent = "→ #"+node+" · "+fmt(after.station(node),8)+" m";
    });
    const changed = Math.abs(after.length-before.length)>before.length*1e-10;
    status.innerHTML = summary({新网格:after.count+" 单元 · "+(after.count+1)+" 节点",材料总长:fmt(after.length,9)+" m",
      最短单元:fmt(isPolyline(config)?after.min:after.h,8)+" m",最长单元:fmt(after.max??after.h,8)+" m"})+
      (changed ? note("材料总长变化："+fmt(before.length,9)+" → "+fmt(after.length,9)+" m，请核对。") : "");
    apply.disabled = false;
    return {...plan,policy};
  } catch (error) {
    status.innerHTML = '<div role="alert">'+esc(error.message)+'</div>';
  }
}

function applyRemesh() {
  if (!meshReview || meshReview.baseDraft !== state.draft || state.result) throw Error("草稿已变更，请重新核对");
  const plan = previewRemesh();
  if (!plan) return;
  const ref = meshReview.ref;
  closeDialog();
  commit(plan.config,state.files,null,ref ? {...ref,transform:plan.recipe} : null,
    {policy:plan.policy,bindings:plan.bindings});
  meshReview = null;
  toast("网格及载荷已更新到草稿");
}
