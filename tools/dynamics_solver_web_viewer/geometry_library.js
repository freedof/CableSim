// The draft retains either a local File pending publication or a pinned project version.
function geometryBinding(row, transform = row.transform) {
  const {project_id, resource_id, version_id, version, name, sha256} = row;
  return {project_id, resource_id, version_id, version, name, sha256, transform};
}

function draftGeometrySource() {
  const {values, centerline} = state.modeling;
  if (!centerline) return null;
  const transform = Centerline.recipe(values, blankPosition.map(p => values[p]));
  return centerline.resource ? geometryBinding(centerline.resource, transform) :
    {name:centerline.name, file:centerline.file, transform};
}

function sourceLabel(ref) {
  if (!ref) return "无原件绑定";
  const label = ref.file ? (ref.base ? "待发布新版" : "待入库") : "V" + ref.version;
  return ref.name + " · " + label;
}

function geometryPath(project) {
  return "projects/" + project + "/geometries";
}

async function publishGeometry(project, ref) {
  if (!ref) return null;
  if ((ref.project_id || ref.base?.project_id || project) !== project)
    throw Error("工程几何不能跨工程引用，请在目标工程重新导入原文件");
  if (!ref.file) return ref;
  const row = await api(geometryPath(project), {
    name:ref.name, data:encode(new Uint8Array(await ref.file.arrayBuffer())), transform:ref.transform,
    resource_id:ref.base?.resource_id, base_version:ref.base?.version_id,
  });
  return geometryBinding(row);
}

function geometryFacts(t) {
  return summary({文件单位:t.unit, 缆口端:blankChoices["geometry.head"][t.head],
    坐标系:blankChoices["geometry.frame"][t.frame], 拖点:t.tow.join(", ")+" m",
    目标间距:t.ds+" m", 材料原长:t.rest_mode === "specified" ? t.rest_length+" m" : "各单元弦长"});
}

function geometryPanel() {
  if (!state.geometryLibrary) return note("当前后端仅支持网格快照，工程几何库未启用。");
  const ref = state.geometryRef;
  return '<div class="lineFile">' + (ref ?
    '<strong>' + esc(sourceLabel(ref)) + '</strong>' + geometryFacts(ref.transform) +
    (ref.version_id ? btn("geometryDownload:"+ref.version_id,"下载原文件","Download","border") : "") : note("此网格未绑定原文件")) +
    btn("geometryLibrary","工程几何库","Library","border") +
    (ref?.version_id ? btn("geometryUpdate","上传新版","FileUp","border") : "") + '</div>';
}

async function sourceFile(project, id) {
  const row = await api(geometryPath(project) + "/" + id);
  const file = new File([decode(row.data)], row.name, {type:"text/plain"});
  delete row.data;
  return {row, file};
}

async function openGeometryLibrary() {
  const project = state.projectId, draft = state.draft, modeling = state.modeling;
  if (state.result || !(state.blankCheck?.imported || draft && (isPolyline(draft) || canRemesh(draft)))) return;
  const {items} = await api(geometryPath(project));
  if (project !== state.projectId || draft !== state.draft || modeling !== state.modeling || state.result) return;
  const selected = state.geometryRef || state.modeling?.centerline?.resource;
  dialog("工程几何库 · " + projectLabel(), '<div id="geometryLibrary">' +
    (items.length ? items.map(row => {
      const bound = row.version_id === selected?.version_id;
      return '<section><div class="item"><span>' + esc(sourceLabel(row)) +
        (bound ? " · 当前引用" : "") + '<small>' +
        esc([row.points+" 点", row.transform.unit, "资源 "+short(row.resource_id), at(row.created)].join(" · ")) +
        '</small></span></div><details><summary>导入参数与文件摘要</summary>' +
        geometryFacts(row.transform) + '<code>SHA-256 ' + esc(row.sha256) + '</code></details>' +
        '<div class="draftActions">' + btn("geometryDownload:"+row.version_id,"下载原文件","Download","border") +
        (bound ? "" : btn("geometryUse:"+row.version_id, modeling ? "使用此版本" : "对比并切换","Check","primary")) +
        '</div></section>';
    }).join("") : note("本工程暂无几何。导入 CSV / TXT 并保存工况后，原文件会出现在这里。")) +
    '</div>');
}

async function useGeometry(id) {
  const project = state.projectId, list = $("geometryLibrary"), draft = state.draft, modeling = state.modeling;
  if (!list || !$("dialog").open || state.result) return;
  if (!modeling && draft && !isPolyline(draft)) {
    const result=await composeResourceDraft(project,{geometry_version:id});
    if (list!==$("geometryLibrary") || !$("dialog").open) return;
    const ref=result.editor.centerline;
    showGeometryChange(draft,result.config,ref,result.editor.remesh);
    return;
  }
  const {row, file} = await sourceFile(project, id);
  const source = await Centerline.read(file);
  if (project !== state.projectId || list !== $("geometryLibrary") || !$("dialog").open ||
      state.result || draft !== state.draft || modeling !== state.modeling) return;
  if (!modeling) return compareGeometry(source, geometryBinding(row));
  const changes = geometryFields(row,modeling);
  closeDialog();
  editBlank(changes, "resource", false, {...source, resource:row});
}

async function composeResourceDraft(project,options) {
  const epoch=draftEpoch, draft=state.draft;
  const editor=state.remesh ? {remesh:state.remesh} : {};
  const result=await api("projects/"+project+"/drafts/preview",
    {config:draft,editor,files:state.files,...options});
  if (state.projectId!==project || draft!==state.draft || epoch!==draftEpoch || state.result)
    throw Error("工程或草稿已变化，请重新预览。");
  if (!result.valid) throw Error(result.issues.find(i=>i.level==="fail")?.message || "草稿校验失败。");
  return result;
}

function geometryFields(row, modeling) {
  const t = row.transform;
  const changes = {"geometry.unit":t.unit, "geometry.frame":t.frame, "geometry.head":t.head,
    "geometry.ds":t.ds, "geometry.rest_mode":t.rest_mode};
  if (t.rest_mode === "specified") changes["geometry.rest_length"] = t.rest_length;
  if (blankPosition.every(p => modeling.values[p] == null))
    blankPosition.forEach((p,i) => changes[p] = t.tow[i]);
  return changes;
}

function compareGeometry(source, ref) {
  const c = state.draft;
  if (!c || !isPolyline(c) || state.result) return;
  // Switching a file must not silently move the fairlead or change material settings.
  const {method, unit, frame, head} = ref.transform;
  const {ds, initial, line_length} = c.geometry;
  const t = {method, unit, frame, head, tow:c.boundary?.tow_point?.position || [0,0,0],
    ds, rest_mode:initial.rest_mode, ...(initial.rest_mode === "specified" ? {rest_length:line_length} : {})};
  const next = Centerline.reproduce(source, t);
  if (state.remesh || c.line?.sections || Object.values(c.loads || {}).some(v => v?.length))
    return openRemesh({source, ref:{...ref,transform:t}});
  const config = {...c, geometry:next};
  const failure = inputChecks(config, state.files).find(i => i.level === "fail");
  if (failure) throw Error(failure.message);
  showGeometryChange(c,config,{...ref,transform:t});
}

function showGeometryChange(c,config,ref,remesh) {
  const before = geometryOf(c), after = geometryOf(config);
  state.pending = {c:config, files:state.files, plan:state.plan, geometryRef:ref,remesh};
  const mesh = g => g.count+" 单元 · 折线长 "+fmt(g.meshLength,7)+" m · 原长 "+fmt(g.length,7)+" m";
  dialog("核对几何变更", summary({当前来源:sourceLabel(state.geometryRef), 当前网格:mesh(before),
    新来源:sourceLabel(ref), 变更后:mesh(after)}) + geometryFacts(ref.transform) +
    (remesh ? summary(Object.fromEntries(Object.entries(remesh.bindings).map(([k,v])=>[k,"节点 "+v.node+" · "+v.s+" m"]))) : "") +
    note("仅修改当前草稿。保存版本后生效，旧工况和历史结果保持不变。") +
    '<div class="draftActions">' + btn("close","取消","X","border") + btn("confirm","应用到草稿","Check","primary") + '</div>');
}

function uploadGeometryVersion() {
  const base = state.geometryRef, draft = state.draft;
  if (!base?.version_id || !draft || state.result) return;
  const input = document.createElement("input");
  input.type = "file";
  input.accept = ".csv,.txt";
  input.onchange = () => safe(async () => {
    if (!input.files.length) return;
    const source = await Centerline.read(input.files[0]);
    if (draft !== state.draft || base !== state.geometryRef || state.result) return;
    compareGeometry(source, {base, name:source.name, file:source.file, transform:base.transform});
  });
  input.click();
}

async function runGeometryEditor(run) {
  if (!run.revision_id || !run.config) return {};
  const rev = await api("cases/"+run.case_id+"/revisions/"+run.revision_id);
  return rev.editor || {};
}
