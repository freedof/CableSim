const state = {
  draft: null,
  origin: "workspace",
  projectCases: [],
  files: {},
  name: "未打开工况",
  panel: "geometry",
  tab: "check",
  draftDirty: false,
  history: [],
  redo: [],
  resultFrames: [],
  frame: 0,
  result: false,
};
state.initialDraft = state.draft;
const api = (path, data, method) =>
  WorkbenchClient.request(
    "/api/v2/" + path,
    data ? { method: method || "POST", body: JSON.stringify(data) } : {},
  );
const endpoint = () => "cases/" + state.caseId;
const encode = (bytes) => {
  let s = "";
  for (let i = 0; i < bytes.length; i += 32768) s += String.fromCharCode(...bytes.subarray(i, i + 32768));
  return btoa(s);
};
const json = (x) => JSON.stringify(x, null, 2),
  short = (id) => id?.slice(0, 8) || "未保存";
const at = (t) => t == null ? "时间未记录" : new Date(t * 1000).toLocaleString("zh-CN", { hour12: false });
function activeSceneConfig() {
  const c = state.result ? state.loadedResultConfig : state.draft;
  if (!c) return null;
  return { lineLength: geometryOf(c).length, seabedKind: sea(c) };
}
function toast(s, success = false) {
  $("toast").classList.toggle("success", success);
  $("toast").textContent = s;
  $("toast").hidden = false;
  clearTimeout(state.timer);
  state.timer = setTimeout(() => ($("toast").hidden = true), 4200);
}
function dialog(title, html) {
  $("dialogTitle").textContent = title;
  $("body").oninput = null;
  $("body").innerHTML = html;
  icons();
  if (!$("dialog").open) $("dialog").showModal();
}
function closeDialog() {
  $("dialog").close();
}
function snapshot() {
  return { draft: state.draft, modeling: state.modeling, materialRecipe:state.materialRecipe, files: state.files, plan: state.plan,
    materialSource:state.materialSource,materialCsv:state.materialCsv,draftSource:state.draftSource, geometryRef:state.geometryRef, remesh:state.remesh };
}
function solverChanges() {
  return inputChanges(state.saved, state.draft, state.savedFiles, state.files);
}
function draftChanges() {
  const rows = solverChanges();
  const material=MaterialEditor.snapshot(state.draft,state.materialRecipe,state.materialSource,state.materialCsv);
  if (changes(material || null,state.savedEditor?.material || null).length)
    rows.push({path:"材料定义",before:MaterialEditor.label(state.savedEditor?.material),after:MaterialEditor.label(material)});
  if (changes(state.plan ?? null,state.savedPlan ?? null).length)
    rows.push({path:"收放缆时序", before:state.savedPlan, after:state.plan});
  if (changes(state.remesh || null,state.savedRemesh || null).length)
    rows.push({path:"网格与载荷绑定", before:state.savedRemesh, after:state.remesh});
  if (changes(state.geometryRef || null,state.savedGeometry || null).length)
    rows.push({path:"工程几何", before:sourceLabel(state.savedGeometry), after:sourceLabel(state.geometryRef)});
  return rows;
}
function unsavedEdits() {
  return state.draftDirty && (state.saved != null || state.draft !== state.initialDraft ||
    state.origin === "copy" || state.origin === "import" ||
    (state.origin === "blank" && (state.name !== "未命名工况" || Object.keys(state.modeling.values).length > 0)));
}
function syncResultVersion() {
  if (state.record && state.loadedResultMeta)
    state.loadedResultMeta.stale = state.record.archive ? unsavedEdits() :
      state.draftDirty || state.record.revision_id !== state.revision_id;
}
// An edit followed by undo still invalidates a pending page approval.
let draftEpoch = 0;
function restore(x, keepBlank = false, fromServer = false) {
  ++draftEpoch;
  agentThreads.invalidate();
  Object.assign(state, x);
  state.blankReview = state.blankRequest = state.lineRequest = state.lineError = null;
  if (state.modeling) {
    state.origin = "blank";
    view.follow = false;
  }
  else if (state.origin === "blank") state.origin = "manual";
  state.draftDirty = !state.saved || draftChanges().length > 0;
  if (!fromServer) draftWorkspace.changed();
  syncResultVersion();
  render(keepBlank);
}
function commit(c, files = state.files, plan, geometryRef = state.geometryRef, remesh = retainMeshInfo(c), revision,
                materialRecipe=state.materialRecipe, materialSource=state.materialSource,materialCsv=state.materialCsv) {
  state.history.push(snapshot());
  if (state.history.length > 80) state.history.shift();
  state.redo = [];
  if (
    !revision && !plan &&
    JSON.stringify(get(c, V)) === JSON.stringify(get(state.draft, V)) &&
    speedOf(c) === speedOf(state.draft)
  )
    plan = state.plan;
  const material=revision?revision.editor.material:MaterialEditor.snapshot(c,materialRecipe,materialSource,materialCsv);
  restore({ draft: c, files, plan:revision ? revision.editor.plan : plan,
    materialRecipe:material?.recipe || null,materialSource:material?.source || null,materialCsv:MaterialEditor.csvOf(material),
    draftSource:revision ? revision.source : state.draftSource,
    geometryRef:isPolyline(c) ? geometryRef : null, remesh });
}
function diffRows(rows) {
  return (
    rows
      .map(
        (x) =>
          '<div class="item"><span>' +
          esc(x.path) +
          "<small>" +
          esc((json(x.before) ?? "省略") + " → " + (json(x.after) ?? "移除")) +
          "</small></span></div>",
      )
      .join("") || note("输入没有变化")
  );
}
function offer(c, title, extra = "", files = state.files, plan = null, geometryRef = state.geometryRef, remesh, revision) {
  const keep = title === "保持载荷编号，确认位置变化" && canRemesh(c);
  if (keep) remesh = keepNodeNumbers(c);
  state.pending = { c, files, plan, geometryRef, remesh, revision };
  const changes = inputChanges(state.draft, c, state.files, files);
  if (revision) {
    for (const [path,before,after] of [
      ["收放缆时序",state.plan,revision.editor.plan],
      ["材料定义",MaterialEditor.label({recipe:state.materialRecipe,source:state.materialSource}),
        MaterialEditor.label(revision.editor.material)],
      ["工程几何",state.geometryRef,geometryRef],
      ["网格与载荷绑定",state.remesh,remesh],
    ]) {
      if (json(before) !== json(after)) changes.push({path,before,after});
    }
  }
  render();
  dialog(
    title,
    (extra ? "<p>" + esc(extra) + "</p>" : "") +
      diffRows(changes) +
      '<div class="actions">' +
      btn("close", "取消") +
      (keep ? btn("reviewMesh", "按位置重新绑定", "Grid3x3","border") : "") +
      btn("confirm", keep ? "按原编号应用" : "应用变更", "Check", "primary") +
      "</div>",
  );
}
function checks(c = state.draft) {
  if (!c) return state.modeling
    ? state.blankCheck.issues
    : [{path:"case", message:"尚未打开工况", level:"fail"}];
  return inputChecks(c, state.files);
}
function showFrame() {
  const range=state.tab==="compare" ? view.comparison?.window : null;
  if (range) state.frame=Math.max(range.first,Math.min(range.last,state.frame));
  const pending=requiredWindows(state.frame);
  if (pending) {
    const frames=state.resultFrames, index=state.frame;
    pending.then(()=>{
      if (state.result && frames===state.resultFrames && index===state.frame) render();
    }).catch(e=>toast(e.message));
    return;
  }
  const frame = state.resultFrames[state.frame];
  $("seek").min = range?.first ?? 0;
  $("seek").max = range?.last ?? state.resultFrames.length-1;
  $("seek").value = state.resultFrames.target ?? state.frame;
  $("frameReadout").textContent =
    frame.time + " s | " + (state.frame + 1) + " / " + state.resultFrames.length;
  const nodeIds = nodeIdentitySummary(frame.nodes);
  $("readings").innerHTML = summary({
    "末端 Z": fmt(frame.nodes.at(-1).z) + " m",
    缆口张力: frame.fairlead == null ? "无数据" : fmt(frame.fairlead) + " N",
    ...(route(state.loadedResultConfig) === "line"
      ? { 最大边张力: frame.max == null ? "无数据" : fmt(frame.max) + " N" }
      : { 首跨平均张力: frame.mean == null ? "无数据" : fmt(frame.mean) + " N" }),
    ...(frame.releases != null ? { 释放次数: frame.releases } : {}),
    ...(frame.referenceLength != null ? { 在水参考长度: fmt(frame.referenceLength, 5) + " m" } : {}),
    ...(nodeIds ? { 节点数: frame.nodes.length } : {}),
    ...(frame.platform ? {
      "导缆口 Z": fmt(frame.platform.port.z, 5) + " m",
      "缆头与安装点间距": fmt(frame.platform.gap * 1000, 5) + " mm",
    } : {}),
  }) + (nodeIds ? '<div class="nodeIdentity"><span>节点 ID（缆口至末端）</span><strong>' + esc(nodeIds) + "</strong></div>" : "");
  const hadSelection = !!view.selection;
  updateInspection(frame);
  assistant.sync();
  openCodeChat.sync();
  if (hadSelection && !view.selection) renderDock();
  const cursor = $("cursor");
  if (cursor) cursor.setAttribute("transform", "translate(" +
    (frame.time - Number(cursor.dataset.start || 0)) * +cursor.dataset.scale + ",0)");
  syncHistory(frame);
  if (state.tab === "profile") syncProfile(frame);
  if (state.tab === "events") syncEventFrame();
  if (state.tab === "compare") syncComparison();
  draw();
  warmPlayback(state.resultFrames,state.frame);
}
const desktop = matchMedia("(min-width: 951px)");
const layoutKey = "cable-workbench.sidebar";
let preferCompact = true;
try {
  preferCompact = localStorage.getItem(layoutKey) !== "expanded";
} catch {
  // Storage can be unavailable in offline or private sessions.
}
function syncSidebar() {
  const compact = desktop.matches && preferCompact;
  document.querySelector("main").classList.toggle("compact", compact);
  const toggle = $("treeToggle");
  toggle.title = compact ? "展开工程树" : "收起工程树";
  toggle.setAttribute("aria-label", toggle.title);
  toggle.setAttribute("aria-expanded", !compact);
  // The rail has no group headings, so keep all actions reachable until the tree is restored.
  for (const group of $("tree").querySelectorAll("details")) {
    if (compact && !group.open) {
      group.dataset.folded = "";
      group.open = true;
    } else if (!compact && group.hasAttribute("data-folded")) {
      delete group.dataset.folded;
      group.open = false;
    }
  }
}
$("treeToggle").onclick = () => {
  preferCompact = !preferCompact;
  syncSidebar();
  try {
    localStorage.setItem(layoutKey, preferCompact ? "compact" : "expanded");
  } catch {
    // Keep the choice for this page even without persistent storage.
  }
};
desktop.addEventListener("change", syncSidebar);
function treeButton(action, [title, img, alias]) {
  return `<button data-do="${esc(action)}" title="${esc(title)}" data-short="${esc(alias)}">
    ${icon(img)}<span>${esc(title)}</span><small></small></button>`;
}
function projectLabel() {
  return state.projectId ? projectNames.get(state.projectId) || short(state.projectId) : "未选择工程";
}
function projectBranch() {
  const rows = state.projectCases || [];
  const current = state.origin !== "workspace";
  const others = rows.filter(item => item.case_id !== state.caseId && (item.revision_id || state.projectId === "legacy"));
  const picker = treeButton("projects", [state.projectId ? projectLabel() : "工程与工况", "FolderOpen", "工程"]);
  const branch = current
    ? treeButton("caseInfo", [state.name, "File", "工况"]) +
      (state.revision_id ? treeButton("versions", ["版本 " + short(state.revision_id), "History", "版本"]) :
        state.projectId === "legacy" ? treeButton("versions", ["旧结果与日志", "History", "归档"]) : "")
    : "";
  const siblings = others.length ? '<details data-section="cases"><summary>' + icon("ChevronDown") +
    (current ? "其他工况" : "已保存工况") + " · " + others.length + "</summary>" +
    others.map(item => treeButton("switchCase:" + item.case_id, [item.name, "File", short(item.case_id)])).join("") +
    "</details>" : "";
  const drafts = draftWorkspace.visible(state.projectId) ? treeButton("drafts",["我的草稿","File","草稿"]) : "";
  return '<div class="projectBranch">' + picker + drafts + branch + siblings + '</div>';
}
function emptyProperties() {
  if (state.modeling) return blankHeader();
  const info = state.projectId ? {工程: projectLabel(), 已保存工况: state.projectCases.length}
    : {当前用户: currentAccount?.display_name || "未登录", 可见工程: state.projects?.length ?? "未加载"};
  return block("工作区", summary(info) + '<div class="draftActions">' +
    btn("projectNew", "新建工程", "FolderPlus", "border") + "</div>");
}

function prepareBlankEdit(changes, source, centerline = state.modeling.centerline) {
  return changeBlankFields(state.modeling, changes, source, state.blankCheck?.endpoint, centerline, blankValue);
}
function commitBlankEdit(edit, typing = false, materialRecipe=state.materialRecipe, materialSource=state.materialSource,materialCsv=state.materialCsv) {
  if (materialRecipe && !typing && !MaterialEditor.matches(MaterialEditor.blankConfig(edit.modeling.values),materialRecipe))
    materialRecipe=null;
  state.history.push(snapshot());
  if (state.history.length > 80) state.history.shift();
  state.redo = [];
  const material=MaterialEditor.snapshot(MaterialEditor.blankConfig(edit.modeling.values),materialRecipe,materialSource,materialCsv);
  const editingWater=typing && materialRecipe && !(edit.modeling.values["environment.water.rho"]>0);
  restore({modeling:edit.modeling,materialRecipe,materialCsv:MaterialEditor.csvOf(material),
    materialSource:editingWater?materialSource:material?.source || null}, typing);
  return true;
}
function editBlank(changes, source, typing = false, centerline = state.modeling?.centerline) {
  if (!state.modeling || state.busy) return;
  const edit=prepareBlankEdit(changes,source,centerline);
  if (edit.warnings.some(message=>!confirm(message))) {
    render();
    return;
  }
  let recipe=state.materialRecipe;
  if (recipe && Object.hasOwn(changes,"environment.water.rho")) {
    const next=MaterialEditor.withWater(recipe,changes["environment.water.rho"]);
    if (next) {
      recipe=next;
      edit.modeling.values["line.wet_weight_per_length"]=solidMaterial(next).wet_weight_per_length;
    }
  }
  return commitBlankEdit(edit,typing,recipe);
}

function newLoad(c,type) {
  const g=geometryOf(c), node=g.count ?? 0;
  if (type==="nodal_forces") return {node,force:vec0};
  if (type==="distributed_forces") return {reference:"fairlead",s0:0,s1:g.length,force_per_length:vec0};
  if (type==="spring_dampers") return {node,anchor:vec0,anchor_velocity:vec0,stiffness:0,damping:0,rest_length:0};
  throw Error("未知载荷类型");
}

function chooseCenterline() {
  if (!state.blankCheck?.imported || state.result) return;
  const request = state.lineRequest = {};
  const active = () => state.lineRequest === request && !state.busy && !state.result;
  pickCenterline(source => {
    if (!active()) return;
    if (state.modeling.centerline && !confirm("用 " + source.name + " 替换当前中心线？单位和方向沿用当前选择。")) {
      state.lineRequest = null;
      return;
    }
    editBlank({}, "file", false, source);
  }, message => {
    if (active()) {
      state.lineRequest = null;
      state.lineError = message;
      render();
    }
  });
}

function pickCenterline(accept, reject) {
  const input = document.createElement("input");
  input.type = "file";
  input.accept = ".csv,.txt";
  input.onchange = async () => {
    const file = input.files[0];
    if (!file) return;
    try {
      await accept(await Centerline.read(file));
    } catch (e) {
      reject(file.name + "：" + e.message);
    }
  };
  input.oncancel = () => reject("已取消选择文件，保留原草稿。");
  input.click();
}

async function validateBlankInput(config, files={}) {
  const reply = await api("inputs/describe", {source:{kind:"input", config,files}});
  if (!reply.valid || !reply.config || inputChanges(config, reply.config, files, files).length)
    throw Error(reply.issues?.find(i => i.level === "fail")?.message || "服务端校验结果与草稿不一致");
  return reply;
}
function applyBlankInput(config, extra={}) {
  state.history.push(snapshot());
  state.redo = [];
  state.panel = "geometry";
  restore({draft:config, modeling:null, geometryRef:draftGeometrySource(),...extra});
}
async function reviewBlank() {
  const config = state.blankCheck?.config;
  if (!config || state.blankRequest || state.result) return;
  const request = state.blankRequest = {};
  refreshBlank();
  try {
    const reply = await validateBlankInput(config);
    if (request !== state.blankRequest || $("dialog").open || state.result) return;
    state.blankReview = reply.config;
    dialog("核对建模输入 · 尚未保存", '<div class="blankReview">' + blankReviewRows() +
      (reply.issues || []).map(i => note(esc(i.message))).join("") +
      '<details><summary>求解器配置 JSON</summary><pre>' + esc(json(reply.config)) + '</pre></details></div>' +
      '<div class="draftActions">' + btn("close", "返回修改", "ArrowLeft", "border") +
      btn("applyBlank", "生成工况输入", "Check", "primary") + '</div>');
  } catch (error) {
    if (request === state.blankRequest && !$("dialog").open && !state.result) throw error;
  } finally {
    if (request === state.blankRequest) {
      state.blankRequest = null;
      if (!state.result) { refreshBlank(); icons(); }
    }
  }
}

function workspaceList() {
  if (!state.projectId) {
    const projects = state.projects || [];
    return projects.map(p => '<div class="item"><span>' + esc(p.name) + '<small>' + short(p.project_id) +
      '</small></span>' + btn("enter:" + p.project_id, "进入工程", "FolderOpen", "border") + '</div>').join("") ||
      note(state.projects ? "暂无工程" : "工程列表尚未加载");
  }
  return state.projectCases.map(item => '<div class="item"><span>' + esc(item.name) +
    '<small>' + (item.revision_id ? "版本 " + short(item.revision_id) : "旧版输入") +
    '</small></span>' + btn("switchCase:" + item.case_id, "打开", "FolderOpen", "border") + '</div>').join("") ||
    note("当前工程暂无已保存工况");
}
function renderTree(groups, hard) {
  const tree = $("tree");
  const sections = [
    ["模型", ["geometry", "material", "model"]],
    ["环境与边界", ["boundary", "water", "seabed"]],
    ["工况", ["payout", "loads", "time"]],
  ];
  // A field change fires between pointerdown and click: keep the navigation buttons alive.
  const layout = JSON.stringify([Object.keys(groups), state.record?.run_id, !!state.record?.archive, state.projectId,
    state.caseId, state.name, state.revision_id, state.origin, projectLabel(), draftWorkspace.visible(state.projectId)]);
  if (tree.dataset.layout !== layout) {
    const folded = new Set(
      Array.from(tree.querySelectorAll("details:not([open]), details[data-folded]"), (n) => n.dataset.section),
    );
    tree.innerHTML = projectBranch() + sections.map(([name, ids]) => {
      const buttons = ids.filter(k => Object.hasOwn(groups, k)).map(k => treeButton("panel:" + k, panels[k])).join("");
      if (!buttons) return "";
      return `<details data-section="${name}" ${folded.has(name) ? "" : "open"}>
        <summary>${icon("ChevronDown")}${name}</summary>${buttons}</details>`;
    }).join("") + (state.record
      ? '<div class="group">最近查看</div>' +
        treeButton("results", [state.record.archive ? "旧结果 · 只读" : "运行 " + short(state.record.run_id), "Activity", "结果"])
      : "");
    tree.dataset.layout = layout;
  }
  const current = state.result ? "results" : "panel:" + state.panel;
  for (const button of tree.querySelectorAll("button")) {
    const active = button.dataset.do === current;
    button.classList.toggle("on", active);
    if (active) {
      button.setAttribute("aria-current", "true");
      const group = button.closest("details");
      if (group) {
        group.open = true;
        delete group.dataset.folded;
      }
    } else button.removeAttribute("aria-current");
    const k = button.dataset.do.split(":")[1];
    const count = hard.filter((x) => panelFor(x.path) === k).length;
    const info = k === "loads"
      ? Object.values(state.draft?.loads || {}).reduce((n, a) => n + (Array.isArray(a) ? a.length : 0), 0)
      : "";
    const badge = button.querySelector("small");
    badge.toggleAttribute("data-incomplete",!!count);
    if (!state.draft && k && panels[k]) badge.textContent = count ? "待填" : "已填";
    else if (count) badge.innerHTML = '<span class="fail">' + count + " !</span>";
    else badge.textContent = info;
  }
  syncSidebar();
}
// View-only defaults must never reach blankCheck, the editor, or the solver.
function renderBlankScene(guideValues, guideCheck, guideSource) {
  const workspace=state.origin==="workspace";
  const values=guideValues || state.modeling?.values;
  const kind=values?.["geometry.initial.kind"];
  let preview=(guideCheck || state.blankCheck)?.preview, hint="";
  if (values && kind!=="xyz" && !guideCheck?.resolved && (guideValues || !preview)) {
    const position=blankSuggestions("boundary",values);
    const shape=kind || "horizontal-x";
    const mesh=inspectBlank({...values,...position,"geometry.initial.kind":shape}).preview;
    const assumed=[];
    if (!kind) assumed.push("暂按水平 +X");
    if (Object.keys(position).length) assumed.push("未填拖点坐标暂按 0");
    preview=assumed.length && !mesh?.count ? null : mesh;
    if (preview && (guideValues || assumed.length)) {
      if (kind) assumed.unshift(blankChoices["geometry.initial.kind"][kind]);
      hint=assumed.join(" · ");
    }
  }
  view.blankPreview=preview;
  syncCenterlineKey(preview?.points ? preview : null, guideSource?.file);
  $("sceneStart").hidden=!!preview || !!guideValues;
  $("sceneStart").innerHTML=preview ? "" : workspace ?
    btn("startCase", "新建工况", "Plus", "primary") + btn("projects", "打开工程", "FolderOpen", "border") :
    state.blankCheck?.imported ?
      (state.modeling.centerline ? btn("panel:geometry", "检查中心线设置", "Spline", "border") :
        btn("lineFile", "导入中心线", "Upload", "border")) :
      btn("caseInfo", "空白工况 · 尚未定义缆形", "Spline", "border");
  $("sceneMetaLines").innerHTML=hint ?
    "<strong>缆形示意 · 未确认</strong>"+esc(preview.length+" m · "+hint) :
    preview?.points ? "<strong>中心线预览"+(guideValues?" · 未确认":"")+"</strong>" + preview.points.length + " 点 · " +
        lineNumber(preview.length) + " m"
      : preview ? "<strong>" + (guideValues ? "引导预览 · 未确认" : preview.count ? "初始网格" : "初始中心线") + "</strong>" +
      esc(lineNumber(preview.length) + " m · " + blankChoices["geometry.initial.kind"][kind])
      : "<strong>坐标参考</strong>" + esc(projectLabel());
  $("stats").textContent=preview ? blankMeshStats(preview) : workspace ? "未建模" : "无缆索 · 无网格 · 无载荷";
}

function render(keepBlank = false) {
  state.blankCheck = state.modeling ?
    inspectBlank(state.modeling.values, state.modeling.centerline, Centerline) : null;
  const c = state.draft,
    r = c && route(c),
    viewing = state.result,
    record = state.record;
  const oldScroll = $("props").scrollTop;
  if (!viewing) pause();
  const errors = checks(),
    hard = errors.filter((x) => x.level === "fail");
  let groups;
  try {
    groups = c ? editorGroups(c) : state.modeling ? blankPanels() : {};
  } catch (e) {
    groups = {
      geometry: block(
        "输入结构异常",
        note("在输入配置中修正 JSON，或导出原始配置。") + btn("json", "检查 JSON", "FileJson"),
      ),
    };
  }
  if (!groups[state.panel]) state.panel = "geometry";
  const set = state.panel;
  $("title").textContent = $("mobileTitle").textContent = state.name;
  renderAccount();
  renderTree(groups, hard);
  $("propTitle").innerHTML = viewing
    ? icon("Activity") + "计算结果"
    : !c ? icon("FolderOpen") + (state.origin === "blank" ? "空白工况" : "工程概览")
    : icon("SlidersHorizontal") + panels[set][0];
  if (keepBlank !== true) $("props").innerHTML = (!c && !viewing ? emptyProperties() : "") +
    Object.entries(groups)
      .map(([k, h]) => "<div " + (k === set && !viewing ? "" : "hidden") + ">" + h + "</div>")
      .join("") +
    (viewing
      ? '<div id="comparisonPanel" hidden></div><fieldset id="eventDetails" hidden></fieldset>' + inspectionPanel() +
        block(state.tab==="compare" ? "基准 A · 当前帧" : "当前帧", '<div id="readings"></div>') +
        block("输出字段", '<div id="fieldCoverage"></div>') +
        block(
          "运行来源",
          summary({
            运行: record.archive ? "无运行编号" : short(record.run_id),
            输入版本: record.archive ? "归档输入 · 无版本" : record.revision_id ? short(record.revision_id) : "旧版快照",
            计算状态: record.archive ? "历史归档 · 只读" : statuses[record.status] || "已完成",
            路线: routes[route(record.config)],
            初始长度: fmt(geometryOf(record.config).length) + " m",
          }) + (record.archive ? "" : btn("fromResult", "从本次输入建草稿", "Copy")),
        ) +
        block("计算文件", downloads(record))
      : state.modeling ? blankFooter() : "");
  if (state.modeling && !viewing) refreshBlank();
  if (!viewing && set==="material") MaterialEditor.bindManual();
  if (!viewing && set==="time" && c) EquilibriumView.bind($("props"),state.projectId,()=>state.draft,()=>{
    if (state.busy) throw Error("请等待当前操作完成。");
    const failure=checks().find(i=>i.level==="fail");
    if (failure) throw Error(failure.message);
  },()=>state.files);
  $("props").scrollTop = state.lastPanel === set && viewing === state.lastMode ? oldScroll : 0;
  state.lastPanel = set;
  state.lastMode = viewing;
  if (!viewing) {
    for (const input of $("props").querySelectorAll("[data-path]")) {
      const issue = errors.find((x) => x.path === input.dataset.path);
      if (!issue) continue;
      input.setAttribute("aria-invalid", issue.level === "fail");
      const parent = input.closest(".line");
      if (!parent.querySelector(".problem")) {
        const p = document.createElement("div");
        p.className = "problem " + issue.level;
        p.textContent = issue.message;
        parent.append(p);
      }
    }
  }
  const selector = (k) => document.querySelector('[data-do="' + k + '"]');
  updateRunButtons();
  selector("build").classList.toggle("on", !viewing);
  selector("results").classList.toggle("on", viewing);
  selector("undo").disabled = viewing || !state.history.length;
  selector("redo").disabled = viewing || !state.redo.length;
  selector("save").disabled = !c || viewing || state.busy || state.projectId === "legacy";
  selector("export").disabled = !c && !viewing;
  for (const button of document.querySelectorAll('[data-do="json"]')) button.disabled = !c && !viewing;
  $("batchOpen").disabled = !!state.busy;
  const exportTitle=viewing && record.archive ? "下载旧结果文件" : viewing ? "导出计算结果、曲线与报告" : "导出输入";
  selector("export").title=exportTitle;
  selector("export").setAttribute("aria-label",exportTitle);
  const g = c && geometryOf(c);
  const workspace = state.origin === "workspace";
  view.blankPreview=null;
  $("sceneStart").hidden=true;
  $("sceneStart").replaceChildren();
  if (!c && !viewing) renderBlankScene();
  else syncCenterlineKey(null);
  if (c || viewing) $("sceneMetaLines").innerHTML = viewing
    ? record.archive
      ? "<strong>旧结果 · 只读</strong>" + (record.archive.warning
        ? '<span class="fail">' + esc(record.archive.warning) + '</span>' : "无版本记录")
      : "<strong>计算结果 · " +
      (state.loadedResultMeta.stale
        ? "旧结果 STALE"
        : state.resultFrames.length === 1
          ? "仅终态"
          : "轨迹回放") +
      "</strong>运行 " +
      esc(record.run_id.slice(0, 12))
    : "<strong>初始构型</strong>" +
      esc(
        (r === "dry"
          ? "初始采样"
          : g.graded
            ? g.count ? "渐变 · " + (g.count + 1) + " 节点" : "渐变网格待检查"
            : r === "wet"
              ? "材料分界"
              : (isPolyline(c) ? "外部折线 · " : "") + (g.count + 1) + " 节点") +
          " · " +
          (isPolyline(c) ? "原长 " : "") + fmt(g.length) +
          " m · " +
          (sea(c) === "none" ? "开阔水域" : sea(c) === "plane" ? "平坦海床" : "网格海床"),
      );
  const version = viewing && record.archive ? "旧结果 · 只读" : workspace ? "未打开工况" : !c ? "空白草稿 · 未保存" : viewing
    ? (record.revision_id ? "运行输入版本 " + short(record.revision_id) : "旧版快照")
    : state.draftDirty
      ? (state.saved ? "草稿未保存 · " + draftChanges().length + " 项输入差异"
          : (state.sourceRevision ? "复制自 " + short(state.sourceRevision) : state.origin === "import" ? "配置导入"
            : state.origin === "template" ? "模板草稿" : "草稿") + " · 未保存")
      : "版本 " + short(state.revision_id);
  const versionStatus = draftWorkspace.visible(state.projectId) && !viewing ?
    version.replace("未保存", "未保存版本") : version;
  $("status").textContent = (state.monitor ? "运行 " + short(state.attempt.run_id) + " · " : state.busy ? "处理中 · " : "") + versionStatus;
  draftWorkspace.paint();
  renderMonitor();
  const active = viewing ? record.config : c;
  if (active) $("stats").textContent =
    (names[base(active)] || "未知") +
    "　·　Δt " +
    val(active, "time.dt") +
    " s　·　总时长 " +
    val(active, "time.t_end") +
    " s";
  $("playback").hidden = !viewing;
  const comparing = viewing && state.tab === "compare";
  $("resultTools").hidden = !viewing || comparing;
  $("compareTools").hidden = !comparing;
  if (comparing) renderCompareTools();
  else {
    $("compareTools").onclick = null;
    $("compareTools").replaceChildren();
  }
  if (viewing) bindInspection();
  else {
    view.selection = null;
    $("pickReadout").hidden = true;
    if (view.fieldFrames !== state.resultFrames) view.fieldFrames = view.cloud = null;
  }
  syncLoadPreview(active, viewing);
  if (viewing) {
    selector("play").disabled = state.resultFrames.length < 2;
    selector("play").innerHTML = icon(state.playing ? "Pause" : "Play");
    showFrame();
  } else {
    assistant.sync();
    openCodeChat.sync();
    draw();
  }
  renderDock(errors);
  icons();
}
function downloads(run) {
  if (run.archive) return [...run.archive.ids].map(([name, id]) =>
    '<div><a download href="/api/v2/files/' + encodeURIComponent(id) + '">' +
    esc(name) + '</a></div>').join("");
  return (run.files || [])
    .map(
      (f) =>
        '<div><a download href="/api/v2/cases/' +
        encodeURIComponent(run.case_id) +
        "/runs/" +
        encodeURIComponent(run.run_id) +
        "/download/" +
        encodeURIComponent(f) +
        '">' +
        esc(f) +
        "</a></div>",
    )
    .join("");
}
function renderDock(issues = checks(), guide = false) {
  const r = state.result,
    c = state.draft,
    trace = r && !!view.selection?.channel && state.resultFrames.length>1,
    keys = r
      ? { chart: "张力时程", ...(trace ? {trace:"选中时程"} : {}), profile:"沿缆分布",
          ...(view.events?.length ? {events:"收放事件"} : {}), ...(state.record.archive ? {} : {compare:"算例对比"}), log: "运行日志", input: "计算输入" }
      : !c ? {check: state.origin === "blank" ? (guide ? "引导预览检查 (" : "输入检查 (") + issues.length + ")" :
          state.projectId ? "工况列表" : "工程列表"} : {
          chart: view.poseChart ? "平台运动" : !view.series && moving(c) ? "收放时序" : "载荷时序",
          check: "输入检查" + (issues.length ? " (" + issues.length + ")" : ""),
          diff: "配置差异",
          log: "运行日志",
        };
  if (!keys[state.tab]) state.tab = Object.keys(keys)[0];
  const tabs = $("tabs");
  const mode = Object.keys(keys).join(" ");
  if (tabs.dataset.mode !== mode) {
    tabs.innerHTML = Object.keys(keys).map((k) => btn("tab:" + k, "")).join("");
    tabs.dataset.mode = mode;
  }
  const symbols = {
    chart: "Activity", trace:"CircleDot", profile:"Spline", compare:"Layers", events:"Timer", log: "List", diff: "Copy", input: "FileJson",
    check: state.origin === "workspace" ? "FolderOpen" : issues.length ? "CircleAlert" : "CheckCircle",
  };
  for (const button of tabs.children) {
    const k = button.dataset.do.split(":")[1];
    button.title = keys[k];
    button.classList.toggle("on", state.tab === k);
    if (button.textContent !== keys[k]) button.innerHTML = icon(symbols[k]) + esc(keys[k]);
  }
  const target = $("content");
  target.classList.toggle("localHistory",state.tab === "trace" || state.tab === "profile");
  target.classList.toggle("eventView",state.tab === "events");
  if ($("eventDetails")) $("eventDetails").hidden = state.tab !== "events";
  target.classList.toggle("compareView",state.tab === "compare");
  if (!c && !r && state.origin === "workspace") {
    target.innerHTML = workspaceList();
  } else if (state.tab === "compare") {
    renderComparison(target);
  } else if (state.tab === "events") {
    renderEventView(target);
  } else if (state.tab === "profile") {
    renderProfile(target);
  } else if (state.tab === "chart" || state.tab === "trace") {
    try {
      chart(target);
    } catch (e) {
      target.textContent = "请检查曲线输入：" + e.message;
    }
  } else if (state.tab === "diff")
    target.innerHTML = state.saved
      ? diffRows(draftChanges())
      : note("首次保存后可与已保存版本对照。");
  else if (state.tab === "check") {
    const mesh = guide ? view.blankPreview : state.blankCheck?.preview;
    const diagnostics = issues
        .map(
          (e, i) =>
            '<div class="item"><span class="' +
            (state.origin === "blank" ? "pendingInput" : e.level) +
            '">' +
            esc(e.message) +
            "<small>" +
            esc(state.origin === "blank" ? panels[panelFor(e.path)][0] : e.path) +
            "</small></span>" +
            (guide ? "" : btn("jump:" + i, "定位", "ArrowUpRight")) +
            "</div>",
        )
        .join("") || (guide ? note("引导预览 · 当前未发现输入冲突，尚未确认。") :
          mesh?.points ? note("外部网格检查通过 · 待核对建模输入") :
          state.modeling ? '<span class="good">六组输入已填写，等待校验确认</span>' :
          '<span class="good">未发现输入冲突</span>');
    target.innerHTML = (mesh?.nodes && Number.isFinite(mesh.loss) ? centerlineAudit(mesh) : "") + diagnostics;
  } else if (state.tab === "input") target.innerHTML = "<pre>" + esc(json(state.record.config)) + "</pre>";
  else {
    const item = r ? state.record : state.attempt;
    target.innerHTML = item
      ? (item.archive ? note("历史归档 · 无版本记录") : runFacts(item)) +
        "<pre>" + esc(item.log || item.error || item.stdout || "") + "</pre>" +
        downloads(item)
      : note("暂无运行记录");
    updateRates();
  }
  icons();
}
// Annotate only commanded velocity, never infer phases from measured tension.
function motionPhases(rows) {
  const segments = [];
  for (let i = 1; i < rows.length; i++) {
    const [a, v0] = rows[i - 1],
      [b, v1] = rows[i];
    if (!(b > a)) continue;
    const direction = Math.sign(v0 + v1);
    if (segments.at(-1)?.direction === direction) segments.at(-1).end = b;
    else segments.push({ start: a, end: b, direction });
  }
  return segments;
}

function chart(t) {
  const c = state.draft;
  const hit = state.result && state.tab==="trace" ? view.selection : null;
  let rows,
    labels,
    loadAt,
    txt = "";
  if (hit) {
    if (state.resultFrames.remote) {
      const trace=loadTrace(state.resultFrames,hit);
      if (!trace.rows) {
        t.innerHTML=historyBar(hit)+note(esc(trace.error || "正在读取选中时程…"));
        bindHistory(hit);
        return;
      }
    }
    rows = historyRows(state.resultFrames, hit);
    labels = [hit.channel.label];
    if (rows[0][0] === rows.at(-1)[0]) {
      t.innerHTML = historyBar(hit) + note("本段仅有一个输出时刻，无法绘制时程。");
      bindHistory(hit);
      syncHistory(state.resultFrames[state.frame]);
      return;
    }
  } else if (state.result) {
    const line = route(state.record.config) === "line";
    rows = state.resultFrames.map((f) => [f.time, f.fairlead, line ? f.max : f.mean]);
    if (rows.length === 1) {
      t.innerHTML = note("仅有终态记录，无法绘制时程。");
      return;
    }
    labels = ["缆口张力 (N)", line ? "最大边张力 (N)" : "首跨均值 (N)"];
  } else if (view.poseChart) {
    const input = get(c,M), at = platformTrajectory(input), end = val(c,"time.t_end");
    const times = new Set(previewTimes(end,[],400));
    for (const s of input.samples) if (s.time <= end) times.add(s.time);
    rows = [...times].sort((a,b)=>a-b).map(time=>{
      const pose = at(time);
      if (!pose) throw Error("平台位姿未覆盖计算时段");
      return [time,pose.port.z,pose.rotation.z*180/Math.PI];
    });
    labels = ["导缆口 Z (m)", "船体偏航角 (°)"];
    txt = "规定运动";
  } else if (view.series) {
    const series = view.series;
    loadAt = series.value;
    const times = previewTimes(val(c, "time.t_end"), series.items.map(item => item.time_function), 300);
    rows = times.map(time => [time, loadAt(time)]);
    labels = [series.title + (series.vector ? " · 大小 (" + series.unit + ")" : " · 倍率")];
  } else if (control(c)) {
    rows = [
      [0, get(c, C + ".target")],
      [val(c, "time.t_end"), get(c, C + ".target")],
    ];
    labels = ["目标张力 (N)"];
  } else if (moving(c)) {
    const q = commandCurve(c);
    rows = q.flatMap((a, i) => {
      const prev = q[i - 1];
      if (!prev || a.v === prev.v || q.length > 60) return [[a.t, a.v, a.length]];
      return Array.from({ length: 16 }, (_, j) => {
        const u = (j + 1) / 16,
          delta = u * (a.t - prev.t),
          v = prev.v + (a.v - prev.v) * u;
        return [prev.t + delta, v, prev.length + (delta * (prev.v + v)) / 2];
      });
    });
    labels = ["指令速度 (m/s)", "在水长度估算 (m)"];
    txt = "放出 " + fmt(q.at(-1).out) + " m　收回 " + fmt(q.at(-1).back) + " m";
  } else {
    t.innerHTML =
      '<div class="emptyChart">' +
      note("定长工况 · 未设置外部载荷") +
      btn("panel:loads", "配置外部载荷", "MoveDown", "border") +
      "</div>";
    return;
  }
  const colors = ["var(--accent)", "var(--secondary)"];
  const data = labels
    .map((label, i) => ({
      label,
      i: i + 1,
      color: colors[i],
      values: rows.map((a) => a[i + 1]).filter(Number.isFinite),
    }))
    .filter((s) => s.values.length);
  if (!data.length) {
    t.textContent = "无可用曲线数据";
    return;
  }
  const legend = data
    .map((a) => '<span><b style="background:' + a.color + '"></b>' + esc(a.label) + "</span>")
    .join("");
  t.innerHTML = (hit ? historyBar(hit) + '<div class="historyPlot"><span id="tip" hidden></span>' :
    '<div class="legend">' + legend + '<small id="tip">' + txt + '</small></div>') +
    '<svg id="chart"></svg>' + (hit ? '</div>' : '');
  if (hit) {
    bindHistory(hit);
    // Reserve the reading's second line on narrow screens before measuring the SVG.
    syncHistory(state.resultFrames[state.frame]);
  }
  const svg = $("chart"),
    w = svg.clientWidth,
    h = svg.clientHeight,
    // Reserve the sign and full tension ticks on both axes, including compressed lines.
    margin = state.result ? 65 : 40,
    l = hit ? 77 : margin,
    right = w - (hit ? 35 : margin),
    phases = !state.result && !view.poseChart && !loadAt && moving(c) && !control(c) && w > 415 && h >= 126 ? motionPhases(rows) : [],
    showPhases = phases.length > 1 && phases.length <= 10,
    top = showPhases ? 32 : state.result && !hit && view.events?.length ? 26 : 17,
    bottom = h - 23,
    start = hit ? rows[0][0] : 0,
    end = rows.at(-1)[0] || 1;
  const xs = (right - l) / (end-start);
  const xAt = t => l + (t-start)*xs;
  const strokeWidth = loadAt && rows.length > 2 * (right - l) ? 0.8 : 2.1;
  let result = "";
  const text = (x, y, s, anchor = "middle") =>
    '<text x="' + x + '" y="' + y + '" text-anchor="' + anchor + '">' + esc(s) + "</text>";
  const line = (x, y, a, b) => '<path d="M' + x + " " + y + "L" + a + " " + b + '" stroke="var(--grid)"/>';
  if (showPhases) {
    for (const [i, phase] of phases.entries()) {
      const start = l + phase.start * xs,
        width = (phase.end - phase.start) * xs;
      const label =
        phase.direction > 0
          ? "放缆"
          : phase.direction < 0
            ? "收缆"
            : i === phases.length - 1
              ? "保持"
              : i === 0
                ? "等待"
                : "停缆";
      const color = phase.direction > 0 ? "var(--selected)" : phase.direction < 0 ? "var(--retrieve)" : "var(--light)";
      result +=
        '<rect x="' +
        start +
        '" width="' +
        Math.max(0, width - 1) +
        '" y="5" height="19" rx="2" fill="' +
        color +
        '"/>';
      if (width > 30) result += text(start + width / 2, 19, label);
      if (i) result += '<path d="M' + start + " 26V" + bottom + '" stroke="var(--divider)" stroke-dasharray="3 3"/>';
    }
  }
  const n = hit ? Math.max(1, Math.min(7,Math.floor((right-l)/82))) : w < 480 ? 4 : 7;
  const timeDigits = Math.min(10, Math.max(3, Math.ceil(Math.log10(n / (end - start)))));
  for (let i = 0; i <= n; i++) {
    const x = l + (i * (right - l)) / n;
    const time = start + ((end-start) * i) / n;
    result += line(x, top, x, bottom) + text(x, h - 5, (hit ? fieldNumber(time) : fmt(time,timeDigits)) + (i === n ? " s" : ""));
  }
  const ticks = bottom - top > 80 ? 4 : 2;
  for (let j = 0; j <= ticks; j++)
    result += line(l, top + (j * (bottom - top)) / ticks, right, top + (j * (bottom - top)) / ticks);
  const all = data.flatMap((s) => s.values);
  let historyY;
  for (const [idx, s] of data.entries()) {
    const values = state.result ? all : s.values;
    let min = values.reduce((a, b) => Math.min(a, b)),
      max = values.reduce((a, b) => Math.max(a, b));
    if (min === max) {
      const pad = hit && min ? Math.abs(min)*0.05 : 1;
      max += pad;
      min -= pad;
    }
    const y = (x) => top + ((max - x) / (max - min)) * (bottom - top);
    if (hit) historyY = y;
    for (let j = 0; j <= ticks; j++)
      result += text(
        idx ? right + 6 : l - 6,
        top + 4 + (j * (bottom - top)) / ticks,
        hit ? fieldNumber(max - ((max-min)*j)/ticks) : fmt(max - ((max - min) * j) / ticks, 3),
        idx ? "start" : "end",
      );
    let d = "",
      move = true;
    for (const [i,a] of rows.entries()) {
      if (!Number.isFinite(a[s.i])) {
        move = true;
        continue;
      }
      if (hit && move && !Number.isFinite(rows[i+1]?.[s.i]))
        result += '<circle cx="'+xAt(a[0])+'" cy="'+y(a[s.i])+'" r="2.5" fill="'+s.color+'"/>';
      d += (move ? "M" : "L") + xAt(a[0]).toFixed(2) + " " + y(a[s.i]).toFixed(2);
      move = false;
    }
    if (!idx && !state.result && !control(c) && moving(c))
      result += '<path d="' + d + "L" + right + " " + y(0) + "L" + l + " " + y(0) + 'Z" fill="var(--accent)" fill-opacity=".09"/>';
    result +=
      '<path d="' +
      d +
      '" fill="none" stroke="' +
      s.color +
      '" stroke-width="' + strokeWidth + '" ' +
      (idx && state.result ? 'stroke-dasharray="6 4"' : "") +
      "/>";
  }
  const marker = (id) =>
    '<g id="' +
    id +
    '" data-start="' + start + '" data-scale="' +
    xs +
    '"><line x1="' +
    l +
    '" x2="' +
    l +
    '" y1="' +
    top +
    '" y2="' +
    bottom +
    '" stroke="var(--ink)" stroke-dasharray="3 2"/>' +
    (hit && id==="cursor" ? '<circle id="historyDot" cx="'+l+'" r="4" stroke="var(--field)" stroke-width="1.5" fill="var(--accent)"/>' : "") +
    '</g>';
  const preview = !$("loadSeek").hidden && !$("loadPreview").hidden;
  svg.innerHTML = result + (state.result || preview ? marker("cursor") : "") + marker("hover");
  if (state.result || preview) {
    const time = state.result ? state.resultFrames[state.frame].time : view.time;
    $("cursor").setAttribute("transform", "translate(" + (time-start) * xs + ",0)");
    if (hit) {
      $("historyDot").yAt = historyY;
      syncHistory(state.resultFrames[state.frame]);
    }
  }
  const reset = () => {
    $("hover").style.display = "none";
    if (hit) $("tip").hidden = true;
    $("tip").textContent = txt;
  };
  reset();
  svg.onpointerleave = reset;
  if (state.result) {
    bindResultChart(svg,rows,hit?.first ?? 0,start,l,xs,reset);
    if (!hit && view.events?.length) markEvents(svg,xAt,top,bottom);
    return;
  }
  if (preview)
    svg.onclick = (e) => setLoadTime((e.clientX - svg.getBoundingClientRect().left - l) / xs);
  svg.onpointermove = (e) => {
    const time = Math.max(0, Math.min(rows.at(-1)[0], (e.clientX - svg.getBoundingClientRect().left - l) / xs));
    let row = loadAt
      ? [time, loadAt(time)]
      : rows.reduce((a, b) => (Math.abs(a[0] - time) < Math.abs(b[0] - time) ? a : b));
    if (!loadAt && !state.result) {
      const j = rows.findIndex((a) => a[0] > time);
      if (j > 0) {
        const a = rows[j - 1],
          b = rows[j];
        row = b.map((v, i) => a[i] + ((v - a[i]) * (time - a[0])) / (b[0] - a[0]));
      }
    }
    $("hover").style.display = "";
    $("hover").setAttribute("transform", "translate(" + row[0] * xs + ",0)");
    $("tip").textContent = fmt(row[0], 4) + " s  ·  " + data.map((s) => fmt(row[s.i])).join(" / ");
    svg.setAttribute("aria-label", $("tip").textContent);
  };
}

function openWorkspace(id, keepAssistant = false) {
  resetDraft(null, "未打开工况", {}, {project_id:id, origin:"workspace"}, null, keepAssistant);
}
let branchRequest = 0;
async function updateBranch(id) {
  const request = ++branchRequest;
  const rows = await api("projects/" + id + "/cases");
  if (request !== branchRequest || state.projectId !== id) return;
  state.projectCases = rows.items.filter(item => item.revision_id || id === "legacy");
  const branch = $("tree").querySelector(".projectBranch");
  const expanded = branch.querySelector("details")?.open;
  branch.outerHTML = projectBranch();
  const siblings = $("tree").querySelector(".projectBranch details");
  if (siblings && expanded) siblings.open = true;
  if (state.origin === "workspace" && !state.result) {
    $("props").innerHTML = emptyProperties();
    renderDock();
  }
  icons();
}
function resetDraft(c, name, files = {}, meta = {}, rev, keepAssistant = false) {
  agentThreads.invalidate();
  if (!keepAssistant) assistant.reset();
  $("toast").hidden = true;
  pause();
  view.comparison = null;
  view.follow = false;
  view.pinned = null;
  view.events = [];
  $("left").classList.remove("open");
  $("right").classList.remove("open");
  view.time = 0;
  $("previewSeries").replaceChildren();
  state.original = null;
  const project = Object.hasOwn(meta,"project_id") ? meta.project_id : state.projectId;
  Object.assign(state, {
    origin: meta.origin || (rev ? "saved" : "input"),
    materialRecipe:(rev?.editor?.material || meta.material)?.recipe || null,
    materialSource:(rev?.editor?.material || meta.material)?.source || null,
    materialCsv:MaterialEditor.csvOf(rev?.editor?.material || meta.material),
    modeling: meta.origin === "blank" ? meta.modeling || {values:{}, sources:{}} : null,
    blankReview:null, blankRequest:null, lineRequest:null, lineError:null,
    sourceRevision: meta.sourceRevision,
    draftSource: meta.sourceRevision ? {kind:"copy",case_id:meta.sourceCase,revision_id:meta.sourceRevision} :
      ["blank","template","import"].includes(meta.origin) ? {kind:meta.origin} : null,
    saveIntent: null,
    savedEditor: rev?.editor || {},
    projectCases: project === state.projectId ? state.projectCases : [],
    frame: 0, resultCaseId: null, loadedResultConfig: null, framesSource: null,
    bounds: null, pending: null,
    draft: c,
    initialDraft: c,
    files,
    name,
    caseId: meta.case_id,
    projectId: project,
    revision_id: meta.revision_id,
    saved: rev?.config,
    savedFiles: rev ? files : {},
    savedPlan: rev?.editor?.plan,
    savedGeometry: rev?.editor?.centerline || null,
    savedRemesh: rev?.editor?.remesh || null,
    remesh: rev?.editor?.remesh || meta.remesh || null,
    geometryRef: rev?.editor?.centerline || meta.geometryRef || null,
    plan: rev ? rev.editor?.plan : meta.plan,
    record: null,
    result: false,
    resultFrames: [],
    attempt: null,
    loadedResultMeta: null,
    draftDirty: !rev && meta.origin !== "workspace",
    history: [],
    redo: [],
    tab: "chart",
    panel: meta.panel || "geometry",
  });
  if (meta.personalDraft) {
    Object.assign(state,meta.restored);
    state.savedFiles=rev?.files || {};
    const source = meta.personalDraft.content.source;
    state.draftSource = ["blank","import","template","restore","copy"].includes(source?.kind) ?
      (source.kind === "template" ? {kind:"template"} : source) : null;
    state.sourceRevision = source?.kind === "copy" ? source.revision_id : null;
    state.draftDirty = !rev || draftChanges().length > 0;
  }
  draftWorkspace.reset(meta.personalDraft);
  resetVersionRuns();
  closeDialog();
  render();
  setAngle();
  if (project) safe(() => updateBranch(project));
}
async function discard() {
  return await draftWorkspace.leave() || confirm(uiText("离开工况并放弃未同步的修改？"));
}
async function confirmDraftReplacement(confirmChange,check) {
  if (await draftWorkspace.leave()) return true;
  const epoch=draftEpoch;
  if (!await confirmChange("离开当前工况","将放弃「"+state.name+"」未保存的修改。","放弃修改并继续")) return false;
  await check();
  if (state.busy || draftEpoch!==epoch) throw Error("草稿已变化，请重新核对。");
  return true;
}
function newDraft(template, project, name = templateNames[template], keepAssistant = false) {
  resetDraft(createCase(template), name, {}, {
    project_id: project === "legacy" ? null : project, origin: "template",
  }, null, keepAssistant);
}
function blankDraft(project, name = "未命名工况", keepAssistant = false, modeling) {
  resetDraft(null, name, {}, {project_id:project, origin:"blank", modeling}, null, keepAssistant);
}
function creationDialog(projects, target) {
  const id = projects.some(p => p.project_id === target) ? target : "";
  const choices = projects.map(p => '<option value="' + esc(p.project_id) + '"' +
    (p.project_id === id ? " selected" : "") + '>' + esc(p.name) + ' · ' + short(p.project_id) + '</option>').join("");
  dialog("新建工况",
    '<div class="creation"><label for="startProject">目标工程</label><div class="row">' +
    '<select id="startProject"><option value="">请选择工程</option>' + choices + '</select>' +
    btn("createTarget", "新建工程", "FolderPlus", "border") + '</div>' +
    '<div id="targetAccess" role="status"></div><fieldset id="origins" disabled>' +
    '<div class="startMethods">' +
    btn("blank", "空白工况", "File") + btn("chooseTemplate", "从模板创建", "Boxes") +
    btn("chooseCopy", "从已有工况复制", "Copy") + btn("importCase", "从配置文件导入", "Upload") +
    '</div><div id="startDetail"></div></fieldset></div>');
  const project = $("startProject");
  const origins = $("origins");
  project.onchange = () => safe(async () => {
    const target = project.value;
    origins.disabled = true;
    $("startDetail").replaceChildren();
    selectOrigin();
    $("targetAccess").textContent = target ? "正在核对工程权限…" : "";
    if (!target) return;
    const allowed = await writableProject(target);
    if (!project.isConnected || project.value !== target) return;
    $("targetAccess").textContent = allowed ? "" : "当前工程只读，请选择可写工程。";
    origins.disabled = !allowed;
  });
  project.onchange();
}
function selectOrigin(active) {
  for (const button of $("origins").querySelectorAll(".startMethods button"))
    button.classList.toggle("on", button.dataset.do === active);
}
async function writableProject(id) {
  if (!id || id === "legacy") return false;
  const access = await api("projects/" + id + "/access");
  return access.permissions.includes("write");
}
async function listProjects() {
  const {items} = await api("projects");
  for (const p of items) projectNames.set(p.project_id, p.name);
  state.projects = items;
  if (state.origin === "workspace" && !state.projectId && !state.result) {
    $("props").innerHTML = emptyProperties();
    renderDock();
    icons();
  }
  return items;
}
async function startCase(target) {
  creationDialog(await listProjects(), target);
}
function templateList() {
  selectOrigin("chooseTemplate");
  const items = Object.entries({
    fixed: "直线单元 · 定长悬垂",
    line: "直线单元 · 有流湿缆往返",
    platform: "平台转向 · 升沉与平坦海床",
    wet: "二次杆 · 静水定长卸载",
    dry: "二次杆 · 无水载恒速放缆",
  });
  $("startDetail").innerHTML = '<h4>选择模板</h4>' + items.map(([id,title]) => {
    const c = createCase(id);
    const current = c.environment?.water?.current;
    const flow = !current ? "无水载" : current.kind === "still" ? "静水" :
      "来流 " + fmt(Math.hypot(...current.velocity)) + " m/s";
    const facts = [fmt(geometryOf(c).length) + " m", flow, c.time.t_end + " s",
      (c.loads?.nodal_forces?.length || 0) + " 项点力"];
    return '<button class="startTemplate" data-do="template:' + id + '">' +
      icon("ChevronRight") + '<span>' + esc(title) + '<small>' + esc(facts.join(" · ")) + '</small></span></button>';
  }).join("");
  icons();
}
async function selectCopy() {
  selectOrigin("chooseCopy");
  const target = $("startProject").value;
  const detail = $("startDetail");
  detail.innerHTML = '<div id="copySource">正在读取工况…</div>';
  const box = $("copySource");
  const {items} = await api("projects/" + target + "/cases");
  const saved = items.filter(item => item.revision_id);
  if (!box.isConnected) return;
  if (!saved.length) {
    box.innerHTML = note("本工程暂无已保存版本。");
    return;
  }
  box.innerHTML = '<label>源工况<select id="copyCase"><option value="">请选择工况</option>' +
    options(Object.fromEntries(saved.map(item => [item.case_id,item.name + " · " + short(item.case_id)]))) +
    '</select></label><div id="copyVersions"></div>';
  $("copyCase").onchange = e => safe(async () => {
    const id = e.target.value;
    const versions = $("copyVersions");
    versions.replaceChildren();
    if (!id) return;
    const {items} = await api("cases/" + id + "/revisions");
    if (!versions.isConnected || e.target.value !== id) return;
    versions.innerHTML = '<label>源版本<select id="copyRevision"><option value="">请选择版本</option>' +
      options(Object.fromEntries(items.map(item => [item.revision_id, short(item.revision_id) + " · " + at(item.created)]))) +
      '</select></label>' + btn("copyVersion", "创建副本草稿", "Copy", "primary");
    icons();
    const submit = versions.querySelector("button");
    submit.disabled = true;
    $("copyRevision").onchange = e => { submit.disabled = !e.target.value; };
  });
}
async function copyVersion() {
  const target = $("startProject").value, id = $("copyCase").value, version = $("copyRevision");
  const rid = version.value;
  if (!rid || !id || !target) throw Error("请选择源工况和版本");
  const meta = await api("cases/" + id);
  if (meta.project_id !== target) throw Error("只能复制同工程的工况");
  const rev = await api("cases/" + id + "/revisions/" + rid);
  if (!version.isConnected || !$("dialog").open || version.value !== rid || !await discard()) return;
  copyDraft(meta,rev);
}
function copyDraft(meta, rev, name = meta.name + " 副本", keepAssistant = false) {
  requireEditable(rev.editor);
  resetDraft(rev.config, name, rev.files, {
    project_id:meta.project_id, origin:"copy", plan:rev.editor?.plan, sourceCase:meta.case_id,
    sourceRevision:rev.revision_id, geometryRef:rev.editor?.centerline,
    remesh:rev.editor?.remesh,material:rev.editor?.material,
  }, null, keepAssistant);
}
let currentAccount;
const projectNames = new Map();
function renderAccount() {
  if (!currentAccount) return;
  const name = projectLabel();
  $("projectAccount").textContent = currentAccount.display_name + " · " + name;
  $("project").title = $("projectAccount").textContent;
}
async function refreshAccount() {
  currentAccount = await api("me");
  renderAccount();
  if ($("accountName")) $("accountName").textContent = currentAccount.display_name;
}
async function library(select) {
  const [items] = await Promise.all([listProjects(), refreshAccount()]);
  const projects = [...items];
  const id = projects.find((p) => p.project_id === (select || state.projectId))?.project_id || projects[0]?.project_id;
  const [access, { items: cases }] = id ? await Promise.all([
    api("projects/" + id + "/access"), api("projects/" + id + "/cases"),
  ]) : [{}, { items: [] }];
  const role = !id ? "暂无工程" : access.role === "owner" ? "工程负责人" :
    access.role === "editor" ? "工程编辑者" : access.role === "viewer" ? "只读成员" :
    access.role === "member" ? "工程成员" : "旧工况 · 只读";
  const canWrite = id && access.permissions.includes("write");
  dialog(
    "工程与工况",
    '<div class="item accountRow"><span><b id="accountName">' + esc(currentAccount.display_name) +
      '</b><small>工作区 · ' + short(currentAccount.workspace_id) + '</small></span>' +
      '<button data-do="renameAccount" title="修改显示名">' + icon("Pencil") + '</button>' +
      '<strong id="projectRole">' + role + '</strong>' +
      '</div>' + accountPanel.controls(access.role) +
      '<div class="row projectActions"><select id="projectSelect" aria-label="工程">' +
      options(Object.fromEntries(projects.map((a) => [a.project_id, a.name])), id) +
      "</select>" +
      btn("projectNew", "新建工程", "FolderPlus") +
      (id ? btn("openProject", "进入工程", "FolderOpen", "border") : "") +
      (draftWorkspace.visible(id) ? btn("drafts:"+id, "我的草稿", "File", "border") : "") +
      (canWrite ? btn("new", "新建工况", "Plus") : "") +
      "</div><h4>工况</h4>" +
      cases
        .map(
          (a) =>
            '<div class="item"><span>' +
            esc(a.name) +
            "<small>" +
            (id === "legacy" ? "旧工况 · 只读" : short(a.revision_id)) +
            "</small></span>" +
            btn("open:" + a.case_id, "打开", "FolderOpen", "border") +
            "</div>",
        )
        .join("") +
      (cases.length || !id ? "" : note("此工程还没有已保存工况。")) +
      '<div class="actions">' +
      (state.revision_id && state.projectId === id && canWrite ? btn("rename", "重命名当前工况", "Pencil") : "") +
      (canWrite && state.draft ? btn("copy", "草稿另存为", "Copy") : "") +
      "</div>",
  );
  $("projectSelect").hidden = !id;
  accountPanel.bind(id);
  $("projectSelect").onchange = (e) => safe(() => library(e.target.value));
}
async function openCase(id, expected, keepAssistant = false) {
  if (!await discard()) return false;
  return loadSavedCase(id,expected,keepAssistant);
}
async function loadSavedCase(id, expected, keepAssistant, stillCurrent) {
  const meta = await api("cases/" + id);
  if (expected && (meta.project_id !== expected.project || meta.revision_id !== expected.head || meta.name !== expected.case_name))
    throw Error("工况已变更，请重新选择");
  if (!meta.revision_id && !meta.config) throw Error("尚无可打开的版本");
  const rev = meta.revision_id ? await api("cases/" + id + "/revisions/" + meta.revision_id) : null;
  if (stillCurrent && !stillCurrent()) return false;
  resetDraft(rev?.config || meta.config, meta.name, rev?.files, meta, rev, keepAssistant);
  if (!rev) toast("旧工况 · 可打开旧结果与日志，编辑后请另存为");
  return true;
}
async function archiveDialog() {
  const caseId = state.caseId;
  const manifest = await api(endpoint() + "/legacy-files");
  const run = await readArchive(caseId, manifest.items);
  if (caseId !== state.caseId || state.projectId !== "legacy") return;
  const {ready, failure} = run.archive;
  dialog("旧结果与日志 · 只读",
    "<h4>" + esc(state.name) + "</h4>" +
    (ready ? '<div class="item"><span>历史轨迹<small>无版本记录 · 使用归档输入</small></span>' +
        '<button class="primary" id="archivePlay">' + icon("Play") + '回放旧结果</button></div>'
      : failure ? '<p class="fail">计算失败 · 无可回放结果</p><pre>' + esc(failure) + '</pre>'
      : note("缺少完整轨迹，无法回放")) +
    "<h4>归档文件</h4>" + downloads(run));
  const button = $("archivePlay");
  if (button) button.onclick = () => safe(() => locked(async () => {
    const frames = await readArchiveFrames(run);
    if (!$("dialog").open || button !== $("archivePlay") || state.caseId !== caseId) return;
    if (run.archive.warning && !confirm(run.archive.warning + "。仍要只读查看原始轨迹吗？")) return;
    closeDialog();
    pause();
    state.attempt = run;
    displayFrames(run, frames);
  }));
}
function canOpenSavedResult() {
  return !!(state.projectId && state.projectId !== "legacy" && state.caseId && state.revision_id && !state.monitor);
}

// Availability belongs to the saved input, not to whichever playback happens to be in memory.
let versionRuns = null;
let runRefreshTimer;
function currentRun(run) {
  return !!(run && state.revision_id && run.case_id===state.caseId && run.revision_id===state.revision_id);
}
function savedRunBlock() {
  return versionRuns?.pending ? "运行状态待核对，恢复连接后请查看原运行，勿重复提交。"
    : versionRuns?.completed || currentRun(state.record) ? "当前版本已计算完成，请切换到结果。"
    : versionRuns?.active ? "当前版本已有计算任务，请查看运行记录。"
    : versionRuns?.checking ? "正在核对运行记录" : "";
}
function updateRunButtons() {
  const replay=document.querySelector('#mode [data-do="results"]'), run=$("mockRun");
  const reason=savedRunBlock();
  // Editor provenance can be dirty while the solver input and all referenced files are unchanged.
  const runEdited=!!(reason && state.draft && state.draftDirty && solverChanges().length);
  replay.disabled=!!state.busy || !(state.record || versionRuns?.completed);
  run.disabled=!state.draft || !!state.busy || state.projectId==="legacy" ||
    (state.result && !!state.revision_id) || (!runEdited && !!reason);
  run.querySelector("span").textContent=uiText(state.busy ? "处理中" : runEdited && !state.result ? "保存并运行" : "运行计算");
  run.title=uiText(runEdited && !state.result ? "保存为新版本后计算" : reason);
  const saved=$("runChoice").querySelector('[value="saved"]');
  saved.disabled=!!reason;
  saved.title=uiText(reason);
}
function resetVersionRuns() {
  clearTimeout(runRefreshTimer);
  versionRuns=null;
  if (canOpenSavedResult()) refreshVersionRuns();
}
// Once foreground monitoring times out, unlock editing but keep the saved version protected.
function deferRunCheck(run,denied) {
  clearTimeout(runRefreshTimer);
  versionRuns={pending:run.run_id,denied};
  if (!denied) runRefreshTimer=setTimeout(refreshVersionRuns,5000);
}
function rememberVersionRuns(runs) {
  clearTimeout(runRefreshTimer);
  const rows=runs.filter(currentRun);
  const pending=versionRuns?.pending;
  const recovered=pending && rows.find(r=>r.run_id===pending);
  if (recovered && state.attempt?.run_id===pending) {
    state.attempt=recovered;
    if (!inFlight(recovered)) rememberRun(null);
    if (state.tab==="log" && !state.result) renderDock();
  }
  versionRuns={completed:rows.some(r=>r.status==="completed"),active:rows.some(inFlight),
    pending:recovered && !inFlight(recovered) ? null : pending};
  updateRunButtons();
  if (versionRuns.active || versionRuns.pending) runRefreshTimer=setTimeout(refreshVersionRuns,5000);
}
async function refreshVersionRuns() {
  if (!canOpenSavedResult()) return;
  clearTimeout(runRefreshTimer);
  const request=versionRuns={...versionRuns,checking:true};
  updateRunButtons();
  try {
    const runs=(await api(endpoint()+"/runs")).items;
    // Opening a different case or finishing a run supersedes this request.
    if (versionRuns===request) rememberVersionRuns(runs);
  } catch (error) {
    if (versionRuns!==request) return;
    request.checking=false;
    if (request.pending || request.active) {
      request.denied=[401,403,404].includes(error.httpStatus);
      if (!request.denied) runRefreshTimer=setTimeout(refreshVersionRuns,5000);
      updateRunButtons();
      return;
    }
    updateRunButtons();
    toast("未能核对运行状态，请查看版本与运行记录。");
  }
}
window.addEventListener("focus",()=>{ if (!state.busy && !state.result && !versionRuns?.denied) refreshVersionRuns(); });
window.addEventListener("online",()=>{
  if ($("authUnavailable").open) health();
  if (!state.monitor && !versionRuns?.denied && (versionRuns?.pending || versionRuns?.active))
    refreshVersionRuns();
});

// Manual and approved assistant opens both pin the saved version, never the latest run of another version.
async function openSavedResult(expectedRunId) {
  const {projectId,caseId,revision_id:revision,draft}=state;
  const path=endpoint()+"/runs";
  const check=()=>{
    if (!canOpenSavedResult() || state.result || state.projectId!==projectId || state.caseId!==caseId ||
        state.revision_id!==revision || state.draft!==draft)
      throw Error("页面已变化，请重新打开结果。");
  };
  check();
  const runs=(await api(path)).items;
  check();
  rememberVersionRuns(runs);
  const matches=runs.filter(r=>currentRun(r) && r.status==="completed");
  if (matches.length!==1) {
    const message=matches.length ? "当前版本有多次已完成的运行，请选择要查看的结果。" : "当前版本还没有已完成的结果。";
    if (expectedRunId) throw Error(message);
    return historyDialog(message,runs);
  }
  const id=matches[0].run_id;
  if (!id || (expectedRunId && id!==expectedRunId)) throw Error("运行记录已变化，请重新核对。");
  const run=await api(path+"/"+encodeURIComponent(id));
  check();
  if (run.case_id!==caseId || run.revision_id!==revision || run.run_id!==id || run.status!=="completed")
    throw Error("运行与当前版本不匹配，未打开结果。");
  const frames=await loadRunFrames(run);
  check();
  await loadRecord(run,frames);
  return frames.length;
}

async function historyDialog(message="",knownRuns) {
  if (!state.caseId) return library();
  const path = endpoint();
  const runs = knownRuns ?? (await api(path + "/runs")).items;
  if (path !== endpoint()) return;
  if (canOpenSavedResult()) rememberVersionRuns(runs);
  if (!runs.length && state.projectId === "legacy" && !state.revision_id) return archiveDialog();
  const revs = (await api(path + "/revisions")).items;
  if (path !== endpoint()) return;
  dialog(
    "版本与运行记录",
    (message ? note(message) : "") + "<h4>运行</h4>" +
      runs
        .map(
          (a) =>
            '<div class="item"><span>' +
            at(a.created) +
            " · " +
            statuses[a.status] +
            (a.progress ? esc(" " + runPercent(a) + " · " + elapsed(a.progress.elapsed_s)) : "") +
            "<small>运行 " +
            short(a.run_id) +
            " · 版本 " +
            short(a.revision_id) +
            "</small></span>" +
            (a.status === "publish_pending"
              ? btn("retryPublish:" + a.run_id, "补传结果", "RotateCcw")
              : btn("runOpen:" + a.run_id, inFlight(a) ? "监控" : "查看", "Activity")) +
            "</div>",
        )
        .join("") +
      (runs.length ? "" : note("暂无运行")) +
      "<h4>输入版本</h4>" +
      revs
        .map(
          (a) =>
            '<div class="item"><span>' +
            at(a.created) +
            " · " +
            short(a.revision_id) +
            "<small>" +
            esc(revisionLabel(a)) +
            "</small></span>" +
            btn("rerun:" + a.revision_id, "复算此版", "Play", "border") +
            btn("restore:" + a.revision_id, "恢复为草稿", "RotateCcw") +
            '<a href="/api/v2/' +
            path +
            "/revisions/" +
            a.revision_id +
            '/export" download="case.zip">下载 ZIP</a></div>',
        )
        .join(""),
  );
}
function ensureValid(config = state.draft) {
  const problem = checks(config).find((q) => q.level === "fail");
  if (problem) {
    state.tab = "check";
    state.result = false;
    closeDialog();
    render();
    throw Error(problem.message);
  }
}
async function save(asCopy = false, suppliedName, targetProject, keepAssistant = false, config = state.draft) {
  if (config!==state.draft && !asCopy) throw Error("候选配置只能另存为新工况");
  ensureValid(config);
  requireEditable(state.savedEditor);
  let base = state.revision_id,
    project = targetProject ?? state.projectId,
    name = state.name;
  const creating = asCopy || !state.caseId || project === "legacy";
  if (creating) {
    name = (suppliedName ?? prompt(uiText("工况名称"), state.name + (asCopy ? uiText(" 副本") : "")))?.trim();
    if (!name) return false;
    if (asCopy && $("dialog").open && $("projectSelect")) project = $("projectSelect").value;
    if (!await writableProject(project)) throw Error("请在工程与工况中选择可写工程并另存为");
  }
  if (state.geometryRef?.file && state.geometryLibrary === false &&
      !confirm("当前后端不支持工程几何库，只能保存重采样网格，不会保存原文件。仍要保存吗？")) return false;
  const subject = !asCopy && agentThreads.subject();
  const personal = !asCopy && draftWorkspace.canPublish(project);
  const rev = personal ? await draftWorkspace.publish(name) : await saveVersion(project,name,creating,base || null,config);
  agentThreads.invalidate();
  if (config!==state.draft) {
    state.draft=config;
    ++draftEpoch;
  }
  const centerline = rev.editor?.centerline || null;
  state.history = state.history.filter(x => !x.modeling);
  Object.assign(state, {
    origin: "saved",
    sourceRevision: null,
    draftSource: null,
    savedEditor:rev.editor || {},
    materialRecipe:rev.editor?.material?.recipe || null,
    materialSource:rev.editor?.material?.source || null,
    materialCsv:MaterialEditor.csvOf(rev.editor?.material),
    name,
    caseId: rev.case_id,
    projectId: project,
    revision_id: rev.revision_id,
    saved: rev.config,
    savedFiles: state.files,
    savedPlan: state.plan,
    geometryRef: centerline,
    savedGeometry: centerline,
    savedRemesh: state.remesh,
    draftDirty: false,
  });
  if (!personal) draftWorkspace.reset();
  if (asCopy) {
    if (!keepAssistant) assistant.reset();
    view.comparison = null;
    Object.assign(state, { record: null, resultFrames: [], result: false, attempt: null });
  }
  if (creating || rev.revision_id!==base) rememberVersionRuns([]);
  else resetVersionRuns();
  syncResultVersion();
  closeDialog();
  safe(() => updateBranch(project));
  toast("已保存版本 " + short(state.revision_id), true);
  if (subject) agentThreads.rememberSubject(subject.fields,subject.section);
  if (subject || keepAssistant) await agentThreads.checkpoint();
  return true;
}
function choice() {
  return new Promise((resolve) => {
    const d = $("runChoice");
    d.returnValue = "cancel";
    d.onclose = () => resolve(d.returnValue);
    d.showModal();
  });
}
async function loadRecord(run,loadedFrames) {
  state.attempt = run;
  if (currentRun(run)) {
    if (run.status==="completed") rememberVersionRuns([run]);
    else resetVersionRuns();
  }
  pause();
  if (run.status !== "completed") {
    if (state.loadedResultMeta) state.loadedResultMeta.stale = true;
    state.tab = "log";
    state.result = false;
    render();
    if (run.status === "cancelled") return toast("已中止本次计算" + (state.record ? "，可切回上次结果" : ""));
    throw Error(solverFailureText(run.error) || "本次计算未完成");
  }
  state.tab = "log";
  state.result = false;
  if (state.loadedResultMeta) state.loadedResultMeta.stale = true;
  displayFrames(run, loadedFrames ?? await loadRunFrames(run));
}
function displayFrames(run, frames) {
  if (!run.config) throw Error("缺少本次输入快照");
  pause();
  view.follow = false;
  view.events = runEvents(frames,run.config);
  view.comparison = null;
  view.eventIndex = Math.max(0,view.events.findIndex(e=>e.mesh));
  view.eventWindow = 0.1;
  view.eventOverlay = false;
  Object.assign(state, {
    record: run,
    resultCaseId: run.case_id,
    loadedResultMeta: { runId: run.run_id, stale: run.archive ? unsavedEdits() : state.draftDirty || run.revision_id !== state.revision_id },
    loadedResultConfig: run.config,
    resultFrames: frames,
    frame: frames.length - 1,
    bounds: null,
    result: true,
    framesSource: "solver",
    tab: "chart",
  });
  render();
  setAngle();
  toast("计算结果已读取 · " + frames.length + " 帧", true);
}
async function runCurrentCase() {
  const legacy = state.caseId && !state.revision_id && state.projectId !== "legacy";
  const pick = state.caseId && state.draftDirty && state.projectId !== "legacy" ? await choice() : "save";
  if (pick === "cancel") return;
  if (pick === "save" && savedRunBlock() && !solverChanges().length) return toast(savedRunBlock());
  if (legacy) {
    let out;
    try {
      if (pick === "save") {
        await WorkbenchClient.saveCase(state.caseId, state.draft);
        state.draftDirty = false;
      }
      out = await WorkbenchClient.runCase(state.caseId);
      out.status = "completed";
      await loadRecord(out);
    } catch (e) {
      out = e.run || out || {};
      out.error = e.message;
      out.previous_result = state.record?.run_id;
      if (state.loadedResultMeta) state.loadedResultMeta.stale = true;
    }
    $("casePreview").textContent = json(out);
    $("exportDialog").showModal();
    return;
  }
  if (pick === "save" && (state.draftDirty || !state.revision_id) && !(await save())) return;
  // A different tab may have submitted this revision since the editor was opened.
  const {caseId,revision_id}=state;
  const runs=(await api(endpoint()+"/runs")).items;
  if (caseId!==state.caseId || revision_id!==state.revision_id) throw Error("工况已变更，请重新选择");
  rememberVersionRuns(runs);
  if (savedRunBlock()) return toast(savedRunBlock());
  return runSavedVersion();
}
async function runSavedVersion(requestId, revisionId = state.revision_id) {
  const path = endpoint() + "/runs";
  const command = await submitComputation(path, { revision_id: revisionId }, requestId);
  if (command.case_id !== state.caseId || command.revision_id !== revisionId)
    throw Error("计算回执与指定工况版本不符，请核对运行记录");
  // A replayed request can return a finished run summary without its input snapshot.
  await watchRun(command);
}
function pause() {
  state.playing = false;
  state.resultFrames.request=null;
  if (state.resultFrames.target!=null || !$("seekStatus").hidden) seekTarget(null);
  cancelAnimationFrame(state.tick);
}
function play() {
  if (state.playing) {
    pause();
    render();
    return;
  }
  if (state.resultFrames.target!=null) pause();
  const range = () => state.tab==="trace" ? view.selection :
    state.tab==="compare" ? view.comparison?.window : null;
  const frames=state.resultFrames, request=frames.request=Symbol();
  let target=state.frame === (range()?.last ?? frames.length-1) ? range()?.first ?? 0 : state.frame;
  let t = frames[target].time,
    last = performance.now();
  state.playing = true;
  render();
  async function advance(now) {
    if (!state.playing || frames!==state.resultFrames || frames.request!==request) return;
    t += ((now - last) / 1000) * +$("rate").value;
    last = now;
    const end = range()?.last ?? frames.length-1;
    while (target < end && frames[target + 1].time <= t) target++;
    const pending=requiredWindows(target);
    if (pending) {
      seekTarget(target);
      try { await pending; }
      catch (e) {
        if (frames.request===request) { pause(); render(); toast(e.message); }
        return;
      }
      if (!state.playing || frames!==state.resultFrames || frames.request!==request) return;
      seekTarget(null);
      last=performance.now();
    }
    state.frame=target;
    showFrame();
    // Spatial charts refer to one exact frame. Do not starve their request on fast playback.
    const projection=state.tab==="compare" && view.comparison?.projection;
    if (projection?.pending && !projection.rows) {
      await projection.pending;
      if (!state.playing || frames!==state.resultFrames || frames.request!==request) return;
      if (projection===view.comparison?.projection && !projection.rows && state.tab==="compare") {
        pause();
        return;
      }
      last=performance.now();
    }
    if (state.frame === end) {
      pause();
      render();
    } else state.tick = requestAnimationFrame(advance);
  }
  state.tick = requestAnimationFrame(advance);
}
function inputPackage(c,files) {
  const list = {"case.json": WorkbenchLib.strToU8(json(c))};
  for (const k of fileKeys(c)) {
    const name = fileName(c,k);
    if (name.toLowerCase()==="case.json" || !Object.hasOwn(files,name) || !files[name] ||
        /[:\\]/.test(name) || name.split("/").some(p=>!p || p===".." || p==="." || p==="__proto__"))
      throw Error("资源未绑定或路径不安全");
    list[name]=decode(files[name]);
  }
  return list;
}
function downloadFile(name,blob) {
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 30000);
}
function download(bundle, original = false) {
  const c = state.result ? state.record.config : state.draft,
    files = state.result ? state.record.resources || {} : state.files;
  const data=bundle ? WorkbenchLib.zipSync(inputPackage(c,files)) : original ? state.original : json(c);
  const name=bundle ? "case.zip" : "case.json";
  const blob=new Blob([data],{type:bundle ? "application/zip" : "application/json"});
  downloadFile(name,blob);
  closeDialog();
  return {name,bytes:blob.size};
}
function upload(k, project = state.projectId, completed, validate, options) {
  const input = $("upload");
  const draft = state.draft;
  const chooser = $("dialog").open && !k ? $("startProject") : null;
  input.value = "";
  input.accept = options?.accept || (k ? ".txt,.csv,.dat,.grid" : ".json,.zip");
  const read = async () => {
      const file = input.files[0];
      if (!file) return false;
      if (options && !input.accept.split(",").some(ext=>file.name.toLowerCase().endsWith(ext)))
        throw Error("文件类型与已确认的操作不符，应为 "+input.accept);
      if (file.size > 16 * 1024 * 1024) throw Error("文件超过 16 MiB");
      const bytes = new Uint8Array(await file.arrayBuffer());
      if ((completed || options) && !await writableProject(project)) throw Error("目标工程已不可写");
      validate?.();
      if (draft !== state.draft || state.busy ||
          (chooser && (!chooser.isConnected || !$("dialog").open || chooser.value !== project))) return;
      if (options?.previewOnly) return {name:file.name, data:encode(bytes)};
      if (k) return uploadTo(structuredClone(state.draft), k, encode(bytes), file.name);
      let total = 0;
      const seen = new Set();
      const list = /\.zip$/i.test(file.name)
        ? WorkbenchLib.unzipSync(bytes, {
            filter(entry) {
              const name = entry.name.toLowerCase();
              if (
                seen.size >= 64 ||
                seen.has(name) ||
                name.split("/").some(p=>p==="__proto__" || p==="." || p==="constructor" || p==="prototype") ||
                name.includes("..") ||
                /[:\\]|^\//.test(name) ||
                (total += entry.originalSize) > 32 * 1024 * 1024
              )
                throw Error("压缩包含重复、不安全或过大的文件");
              seen.add(name);
              return true;
            },
          })
        : { "case.json": bytes };
      if (!list["case.json"]) throw Error("压缩包根目录应包含 case.json");
      const c = parseInput(WorkbenchLib.strFromU8(list["case.json"]), WorkbenchLib.visit);
      const files = Object.fromEntries(
        Object.entries(list)
          .filter(([k]) => k !== "case.json")
          .map(([a, b]) => [a, encode(b)]),
      );
      if (options && /\.zip$/i.test(file.name)) {
        const used=inputPackage(c,files);
        if (Object.keys(files).some(name=>!Object.hasOwn(used,name)))
          throw Error("压缩包中含有工况未引用的文件");
        for (const key of fileKeys(c)) parseAsset(key,files[fileName(c,key)]);
      }
      const approve=options?.confirmChange || (completed && assistant.confirmAction);
      if (approve ? await confirmDraftReplacement(approve,async()=>{
        if (!await writableProject(project)) throw Error("目标工程已不可写");
        validate?.();
      }) : await discard()) {
        resetDraft(c, file.name.replace(/\.\w+$/, ""), files, { project_id: project, origin: "import" }, null, !!(completed || options));
        state.original = list["case.json"];
        completed?.();
        return true;
      }
      return false;
  };
  input.oncancel = ()=>options?.finish(false);
  input.onchange = () => options
    ? read().then(options.finish,options.fail)
    : safe(read);
  input.click();
}
async function safe(action) {
  try {
    await action();
  } catch (e) {
    console.error(e);
    if ($("dialog").open) {
      const p = document.createElement("p");
      p.className = "fail";
      p.textContent = e.message;
      $("body").prepend(p);
      $("body").scrollTop = 0;
    } else toast(e.message);
  }
}
async function locked(action) {
  if (state.busy) return;
  state.busy = true;
  render();
  $("props").inert = true;
  try {
    return await action();
  } finally {
    state.busy = false;
    $("props").inert = false;
    render();
  }
}

function restoreDraftStep(op) {
  const from = op === "undo" ? state.history : state.redo,
    to = op === "undo" ? state.redo : state.history;
  if (!from.length) return;
  to.push(snapshot());
  restore(from.pop());
}

async function act(action) {
  const [op, key] = action.split(":");
  if (["save","run","blankReview"].includes(op) && $("props").querySelector('.matLibraryBody[aria-busy="true"]'))
    throw Error("请等待材料库操作完成。");
  if (["save","run","blankReview"].includes(op) && $("props").querySelector('.materialMode[data-pending="true"]'))
    return toast("请先应用换算结果或拉力曲线，或撤销预览。");
  if (op === "cancelRun") return cancelRun();
  if (state.busy && !["tab", "in", "out", "grid", "fit", "full", "close", "commands", "tasks"].includes(op)) return;
  if (!state.draft && (["save","copy","run","applyJSON"].includes(op) ||
      (!state.result && ["json","export","download"].includes(op))))
    throw Error("请先补齐工况输入");
  if (["blank","template","importCase","copyVersion"].includes(op) &&
      (!$("dialog").open || !$("startProject")?.value || $("origins").disabled)) return;
  const c = structuredClone(state.draft);
  const panel = (k) => {
    assistant.close();
    state.result = false;
    state.panel = k;
    state.tab = "chart";
    $("left").classList.remove("open");
    $("right").classList.toggle("open", innerWidth <= 730);
    render();
    draftWorkspace.moved();
  };
  switch (op) {
    case "drafts":
      return draftWorkspace.list(key || state.projectId);
    case "syncDraft":
      return draftWorkspace.resolve();
    case "endpoints":
      return editEndpoints();
    case "lineFile":
      return chooseCenterline();
    case "geometryLibrary":
      return openGeometryLibrary();
    case "geometryUse":
      return useGeometry(key);
    case "geometryUpdate":
      return uploadGeometryVersion();
    case "geometryDownload": {
      const {file} = await sourceFile(state.projectId, key);
      return downloadFile(file.name, file);
    }
    case "lineSource":
    case "lineMesh":
      return toggleCenterlineLayer(op);
    case "lineTow": {
      const start = state.blankCheck?.preview?.start;
      if (!start || !state.blankCheck.imported || state.result) return;
      if (blankPosition.some((p,i) => Object.hasOwn(state.modeling.values,p) && state.modeling.values[p] !== start[i]) &&
          !confirm("将当前拖点改为缆口坐标 (" + start.join(", ") + ") m？")) return;
      editBlank(Object.fromEntries(blankPosition.map((p,i) => [p,start[i]])), "file");
      return;
    }
    case "blankDefaults":
      if (state.modeling && key === state.panel)
        editBlank(blankPanelSuggestions(key, state.modeling.values), "default");
      return;
    case "blankReview":
      return reviewBlank();
    case "applyBlank":
      if (!state.modeling || !state.blankReview || !$("dialog").open || !$("body").querySelector(".blankReview")) return;
      closeDialog();
      applyBlankInput(state.blankReview);
      return;
    case "panel":
      return panel(key);
    case "jump": {
      const path = checks()[key].path;
      panel(panelFor(path));
      const target = [...$("props").querySelectorAll("[data-path],[data-blank]")]
        .find(x => (x.dataset.path || x.dataset.blank) === path);
      const details = target?.closest("details");
      if (details) details.open = true;
      target?.focus();
      return;
    }
    case "left":
    case "right":
      if (innerWidth <= 730) assistant.close();
      $(op === "left" ? "right" : "left").classList.remove("open");
      $(op).classList.toggle("open");
      return;
    case "build":
    case "results":
      $("left").classList.remove("open");
      if (op==="results" && !state.result && (!state.record || (versionRuns?.completed && !currentRun(state.record)))) {
        if (canOpenSavedResult()) return locked(()=>openSavedResult());
        return;
      }
      state.result = op === "results";
      state.tab = "chart";
      render();
      return;
    case "tab": {
      if (key === "events") return chooseEvent(view.eventIndex);
      if (key === "compare" || state.tab === "compare") {
        pause();
        state.tab = key;
        render();
        $("props").scrollTop = 0;
        return;
      }
      const wasEvent = state.tab === "events";
      state.tab = key;
      if (wasEvent) draw();
      if (key === "profile") {
        matchProfileSelection();
        showFrame();
      }
      renderDock();
      return;
    }
    case "compareAdd":
      return comparisonDialog();
    case "remesh":
      return openRemesh();
    case "materials":
      return editSections();
    case "useSections":
      return saveSections();
    case "uniformLine":
      return saveSections(true);
    case "reviewMesh":
      return openRemesh({ds:val(state.pending.c,"geometry.ds"),newLength:val(state.pending.c,"geometry.line_length")});
    case "applyMesh":
      return applyRemesh();
    case "close":
      closeDialog();
      return;
    case "confirm": {
      const a = state.pending;
      closeDialog();
      state.result = false;
      commit(a.c, a.files, a.plan, a.geometryRef, a.remesh, a.revision);
      return;
    }
    case "theme":
      $("viewport").classList.toggle("dark");
      draw();
      return;
    case "grid":
      view.grid = !view.grid;
      draw();
      return;
    case "fit":
      followFairlead(false);
      return;
    case "full":
      $("viewport").classList.toggle("large");
      return;
    case "in":
    case "out":
      zoom(op === "in" ? 1.25 : 0.8);
      return;
    case "undo":
    case "redo": return restoreDraftStep(op);
    case "projects":
      return library();
    case "commands":
      return openCommandPanel();
    case "projectNew": {
      const name = prompt(uiText("工程名称"))?.trim();
      if (name) return library((await createWorkspaceProject(name)).project_id);
      return;
    }
    case "renameAccount": {
      const name = prompt(uiText("显示名（1 至 40 个字符）"), currentAccount.display_name);
      if (name === null) return;
      await api("me", { display_name: name }, "PATCH");
      return refreshAccount();
    }
    case "rename": {
      const name = prompt(uiText("工况名称"), state.name)?.trim();
      if (name) await renameCurrentCase(name);
      return;
    }
    case "open":
    case "switchCase":
      return locked(() => openCase(key));
    case "openProject": {
      const id = $("projectSelect").value;
      if (id && await discard()) openWorkspace(id);
      return;
    }
    case "enter":
      if (await discard()) openWorkspace(key);
      return;
    case "caseInfo":
      if (state.origin === "blank") {
        panel("geometry");
        $("blankName").focus();
      } else if (state.caseId) return historyDialog();
      else panel("geometry");
      return;
    case "versions":
      return historyDialog();
    case "leaveBlank":
      if (await discard()) openWorkspace(state.projectId);
      return;
    case "new":
    case "startCase":
      return startCase($("dialog").open ? $("projectSelect")?.value : state.projectId);
    case "createTarget": {
      const name = prompt(uiText("新建工程名称"))?.trim();
      if (!name) return;
      const project = await createWorkspaceProject(name);
      return startCase(project.project_id);
    }
    case "blank":
      if (await discard()) blankDraft($("startProject").value);
      return;
    case "chooseTemplate":
      return templateList();
    case "chooseCopy":
      return selectCopy();
    case "copyVersion":
      return copyVersion();
    case "importCase":
      return upload(null, $("startProject").value);
    case "template":
      if (await discard()) newDraft(key, $("startProject").value);
      return;
    case "copy":
    case "save":
      return locked(() => save(op === "copy"));
    case "run":
      if ($("mockRun").disabled) return;
      return locked(runCurrentCase);
    case "batch":
      return openBatch();
    case "tasks":
      return openTaskHistory();
    case "history":
      return historyDialog();
    case "retryPublish": {
      const runPath = endpoint() + "/runs/" + key;
      return locked(async () => {
        await api(runPath + "/publish", {});
        closeDialog();
        await watchRun(await api(runPath));
      });
    }
    case "runOpen":
      closeDialog();
      return locked(async () => watchRun(await api(endpoint() + "/runs/" + key)));
    case "rerun":
      if (!confirm(uiText("复算「") + state.name + uiText("」版本 ") + short(key) +
          uiText("？将按该版输入和附件新建一次运行，不保存或替换当前草稿。"))) return;
      closeDialog();
      return locked(() => runSavedVersion(undefined,key));
    case "restore": {
      const path = endpoint();
      const rev = await api(path + "/revisions/" + key);
      if (!$("dialog").open || path !== endpoint()) return;
      return offerRevision(rev, "恢复为草稿");
    }
    case "fromResult": {
      const record = state.record;
      if (record.archive) throw Error("旧结果没有可恢复的运行版本");
      const editor = await runGeometryEditor(record);
      requireEditable(editor);
      const geometryRef = editor.centerline || null, remesh = editor.remesh || null;
      if (state.record !== record || !state.result) return;
      if (!state.draft) {
        const run = state.record;
        const meta = await api("cases/" + run.case_id);
        if (!await writableProject(meta.project_id)) throw Error("运行所属工程只读，请导出输入后另行导入");
        if (state.record !== run || !state.result || !await discard()) return;
        const target = projectNames.get(meta.project_id) || short(meta.project_id);
        if (confirm(uiText("用本次运行输入在「") + target + uiText("」中新建副本草稿？")))
          resetDraft(run.config, meta.name + " 副本", run.resources || {}, {
            project_id:meta.project_id, origin:"copy", sourceCase:run.case_id, sourceRevision:run.revision_id,
            plan:editor.plan, geometryRef, material:editor.material,
            remesh,
          });
        return;
      }
      return offerRevision({...record,files:record.resources || {},editor}, "从本次输入建立草稿");
    }
    case "play":
      return play();
    case "file":
    case "import":
      if (!key && !await writableProject(state.projectId)) return startCase();
      return upload(key);
    case "export":
      if (state.result && state.record.archive) return dialog("下载旧结果 · 只读", downloads(state.record));
      if (state.result) return openResultExport();
      dialog(
        "导出输入",
        '<p>仅配置不含外部文件。带地形或轨迹的工况请使用 ZIP。</p><div class="row">' +
          btn("download", "输入 JSON", "FileJson", "border") +
          btn("download:zip", "含资源 ZIP", "Archive", "primary") +
          (!state.result && state.original ? btn("download:raw", "导入原文", "FileJson") : "") +
          "</div>",
      );
      return;
    case "download":
      return download(key === "zip", key === "raw");
    case "json":
      dialog(
        state.result ? "本次运行输入 · 只读" : "输入配置 · case.json",
        '<textarea spellcheck="false" id="raw" ' +
          (state.result ? "readonly" : "") +
          ">" +
          esc(json(state.result ? state.record.config : c)) +
          '</textarea><div class="actions">' +
          btn("download", "导出 JSON", "Download") +
          (state.result ? "" : btn("applyJSON", "检查变更", "Check", "primary")) +
          "</div>",
      );
      return;
    case "applyJSON":
      return offer(parseInput($("raw").value, WorkbenchLib.visit), "应用配置变更");
    case "plan":
      planDialog();
      return;
    case "applyPlan": {
      const item = previewPlan();
      if (!item) return;
      const { a, plan } = item;
      applySpeedPlan(c, a);
      return offer(c, "应用收放时序", "只更新速度和总时间。请核对材料输运与双向开关。", state.files, plan);
    }
    case "omit":
      put(c, key, undefined);
      break;
    case "add": {
      const type = key.split(".").at(-1);
      put(c, key, [...get(c, key, []), newLoad(c,type)]);
      break;
    }
    case "remove": {
      const idx = key.lastIndexOf(".");
      get(c, key.slice(0, idx)).splice(+key.slice(idx + 1), 1);
      if (state.remesh && /^loads\.(nodal_forces|spring_dampers)\./.test(key))
        return commitRemovedBinding(c, key.slice(0,idx), +key.slice(idx+1));
      break;
    }
    case "tip":
      put(c, key + ".node", geometryOf(c).count);
      if (canRemesh(c)) return commitTipBinding(c,key);
      break;
    default:
      return;
  }
  commit(c);
}
document.addEventListener("click", (e) => {
  const btn = e.target.closest("[data-do]");
  if (btn) safe(() => act(btn.dataset.do));
  else if (e.target === $("scene")) for (const s of ["left", "right"]) $(s).classList.remove("open");
});
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape" && !e.defaultPrevented && !document.querySelector("dialog[open]")) {
    assistant.close();
    for (const id of ["viewport", "left", "right"]) $(id).classList.remove("large", "open");
  }
});
function handleField(e) {
  if (!e.target.dataset.path || state.busy) return;
  try {
    updateField(e.target, e.type === "change");
  } catch (error) {
    toast(error.message);
    render();
  }
}
$("props").addEventListener("change", e => {
  const path = e.target.dataset.blank;
  if (!path || !blankChoices[path]) return;
  const raw = e.target.value;
  editBlank({[path]:path === "line.added_mass_enabled" && raw ? raw === "true" : raw}, "user");
});
$("props").addEventListener("input", e => {
  const path = e.target.dataset.blank;
  if (path && !blankChoices[path]) {
    const raw = e.target.value.trim();
    const numeric = /^[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?$/.test(raw) && Number.isFinite(+raw);
    editBlank({[path]:numeric ? Number(raw) : raw}, "user", true);
    return;
  }
  if (e.target.id !== "blankName") return;
  state.name = e.target.value.trim() || "未命名工况";
  draftWorkspace.changed();
  $("title").textContent = $("mobileTitle").textContent = state.name;
  const current = $("tree").querySelector('[data-do="caseInfo"]');
  current.title = current.querySelector("span").textContent = state.name;
});
$("props").addEventListener("change", handleField);
$("props").addEventListener(
  "input",
  (e) => {
    if (e.target.dataset.path) EquilibriumView.invalidate($("props"));
    if (!e.isTrusted && !e.bubbles) handleField(e);
  },
  true,
);
$("seek").oninput = (e) => seekResult(+e.target.value,false,true);
window.onbeforeunload = (e) => {
  if (draftWorkspace.warn()) {
    e.preventDefault();
    e.returnValue = true;
  }
};
let runtimeRequest = 0;
async function refreshAssistantRuntime() {
  // In split deployments /api/health belongs to the business API, not the assistant.
  const request = ++runtimeRequest, tag = WorkbenchClient.tag;
  const current = () => request === runtimeRequest && tag === WorkbenchClient.tag;
  for (let attempt = 0; current(); attempt++) {
    let runtime;
    try {
      runtime = await WorkbenchClient.request("/api/v2/agent/runtime", {signal:AbortSignal.timeout(4000)});
      if (typeof runtime.opencode_enabled !== "boolean") throw Error("助手状态不可用");
    } catch (error) {
      if (!current()) return;
      if (error.httpStatus >= 400 && error.httpStatus < 500) {
        if ([401,403,404].includes(error.httpStatus)) applyAssistantRuntime({opencode_enabled:false});
        throw error;
      }
      if (attempt) throw error;
      await new Promise(resolve => setTimeout(resolve, 350));
      continue;
    }
    if (current()) applyAssistantRuntime(runtime);
    return;
  }
}
function applyAssistantRuntime(h) {
  const disabled = h.agent_enabled === false || h.opencode_enabled !== true;
  const changed = WorkbenchClient.modelVersion && h.version && WorkbenchClient.modelVersion !== h.version;
  WorkbenchClient.modelVersion = h.version;
  $("ocStatus").dataset.model = $("ocStatus").title = h.model || "";
  if (changed && !$("openCodePanel").hidden) openCodeChat.switchModel();
  if (!disabled)
    openCodeChat.enable(h.opencode_fields,h.opencode_page_tools,h.opencode_result_tools,h.opencode_comparison,
      h.opencode_task_tools===true,h.opencode_recovery===true,h.opencode_blank_fields);
  $("assistantToggle").hidden = $("agentMode").hidden = disabled;
  if (disabled && !$("agentBody").hidden) assistant.close();
}
async function health() {
  const dot = $("connection");
  try {
    const h = await WorkbenchClient.health();
    if (h.login_required !== true) throw new Error("服务不支持统一登录");
    state.monitorEnabled = !!h.run_monitor;
    state.batchEnabled = !!h.batch_runs;
    state.geometryLibrary = h.geometry_library === true;
    state.meshRebinding = h.mesh_rebinding === true;
    state.remotePlayback = h.result_playback === true;
    $("taskOpen").hidden = !h.task_history;
    state.taskHistory = !!h.task_history;
    dot.className = h.solver_exists ? "ok" : "warn";
    dot.textContent = h.solver_exists ? "求解器在线" : "未找到求解器";
    if (!await accountPanel.session()) return;
    // A temporary outage must not close an open conversation or block draft recovery.
    const runtime = refreshAssistantRuntime().catch(() => {});
    try {
      await refreshAccount();
      await listProjects();
      await draftWorkspace.start();
      accountPanel.ready();
      await runtime;
    } catch {
      accountPanel.unavailable();
      currentAccount = null;
      $("projectAccount").textContent = "工作区身份不可用";
      $("project").removeAttribute("title");
    }
  } catch {
    dot.className = "warn";
    dot.textContent = "服务不可用";
    accountPanel.unavailable();
  }
}
function setupDock() {
  const bar = $("resize"),
    dock = bar.parentElement,
    limit = () => Math.max(118, Math.floor(innerHeight * 0.54));
  const resize = (n) => (dock.style.height = Math.max(116, Math.min(limit(), n)) + "px");
  bar.onpointerdown = (e) => {
    bar.setPointerCapture(e.pointerId);
  };
  bar.onpointermove = (e) => {
    if (bar.hasPointerCapture(e.pointerId)) resize(dock.getBoundingClientRect().bottom - e.clientY);
  };
  bar.onkeydown = (e) => {
    if (e.key === "ArrowUp" || e.key === "ArrowDown")
      resize(dock.clientHeight + (e.key === "ArrowUp" ? 24 : -24));
  };
  bar.ondblclick = () => (dock.style.height = "");
  window.addEventListener("resize", () => {
    if (dock.style.height) resize(dock.clientHeight);
  });
}
assistant.setup();
render();
sceneEvents();
inspectionEvents();
setupDock();
health().then(() => {
  if (!WorkbenchClient.tag || document.body.inert) return;
  resumeMonitor();
  assistant.resume();
});
setInterval(health, 30000);
