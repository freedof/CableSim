// A draft's source and its optimistic write base may be different revisions.
function requireEditable(editor = {}) {
  if (Object.keys(editor).some(k => !["plan","remesh","centerline","material"].includes(k)))
    throw Error("版本含当前工作台不识别的编辑信息，请查看或导出原版，不可覆盖。");
}

function revisionLabel(row) {
  const source = row.draft_source;
  const parts = [row.route];
  if (row.revision_id === state.revision_id) parts.unshift("当前基版");
  if (row.base_revision) parts.push("基版 " + short(row.base_revision));
  if (source?.kind === "restore") parts.push("恢复自 " + short(source.revision_id));
  if (source?.kind === "copy") parts.push("复制自工况 " + short(source.case_id) + " / " + short(source.revision_id));
  const name = {blank:"空白建模",template:"模板创建",import:"配置导入"}[source?.kind];
  if (name) parts.push(name);
  return parts.join(" · ");
}

function offerRevision(rev, title) {
  const editor = rev.editor || {};
  requireEditable(editor);
  const source = rev.revision_id && rev.case_id === state.caseId && rev.revision_id !== state.revision_id
    ? {kind:"restore",case_id:rev.case_id,revision_id:rev.revision_id} : null;
  const text = "来源版本 " + short(rev.revision_id) + "。只替换草稿，保存后才会追加有变化的版本。";
  offer(rev.config, title, text, rev.files, editor.plan, editor.centerline || null,
    editor.remesh || null, {editor,source});
}

function revisionSource(creating, project) {
  if (!creating) return state.draftSource?.kind === "restore" ? state.draftSource : null;
  if (project !== state.projectId) return null;
  const source = state.draftSource;
  if (source?.revision_id) return {...source,kind:"copy"};
  if (state.revision_id) return {kind:"copy",case_id:state.caseId,revision_id:state.revision_id};
  return source;
}

// A lost write response is not permission to submit a second write or run.
async function writeVersionStep(intent, path, input, action) {
  const project = action === "create_project";
  const creating = action === "create_case";
  const previous = intent.pending;
  if (previous && (previous.path !== path || previous.input !== JSON.stringify(input)))
    throw Error("上次保存尚未确认，请先核对工况和版本记录。");
  const id = previous?.id || crypto.randomUUID();
  if (!previous) {
    try {
      const result = await api(path,{...input,request_id:id});
      if (project ? result.project_id : creating ? result.case_id : result.revision_id && result.config) return result;
    } catch (error) {
      if (error.httpStatus && error.httpStatus < 500) throw error;
    }
    intent.pending = {id,path,input:JSON.stringify(input)};
  }
  const receipt = await api("operations/" + id).catch(() => null);
  if (receipt?.request_id === id && receipt.action === action && receipt.status === "rejected") {
    intent.pending = null;
    throw Error(receipt.error || "保存请求已被拒绝");
  }
  if (receipt?.request_id !== id || receipt.action !== action || receipt.status !== "completed")
    throw Error("未能确认保存，未发起计算。请核对记录或再次保存相同输入以查询回执：" + id);
  const result = receipt.result;
  if (project ? !result.project_id || result.name !== input.name :
      creating ? result.project_id !== intent.project || !result.case_id :
      result.case_id !== intent.caseId || !result.revision_id)
    throw Error("保存回执与目标工况不符");
  const saved = project || creating ? result : await api(path + "/" + result.revision_id);
  intent.pending = null;
  return saved;
}

const pendingProjects = new Map();
async function createWorkspaceProject(name) {
  const key = JSON.stringify([currentAccount?.workspace_id,currentAccount?.user_id,name]);
  const intent = pendingProjects.get(key) || {};
  if (intent.busy) throw Error("该工程正在创建，请勿重复提交");
  pendingProjects.set(key,intent);
  intent.busy = true;
  try {
    const row = await writeVersionStep(intent,"projects",{name},"create_project");
    if (!row.project_id || row.name !== name) throw Error("创建工程的回执不匹配");
    return row;
  } finally {
    intent.busy = false;
    if (!intent.pending) pendingProjects.delete(key);
  }
}

async function renameCurrentCase(name, expected) {
  const path = endpoint();
  const result = await api(path,{name,expected},"PATCH");
  if (path !== endpoint() || result.name !== name || result.case_id !== state.caseId)
    throw Error("工况已切换，请核对名称");
  state.name = result.name;
  render();
  closeDialog();
  await updateBranch(state.projectId);
}

async function saveVersion(project, name, creating, base, config = state.draft) {
  const draft_source = revisionSource(creating,project);
  const material=MaterialEditor.snapshot(config,state.materialRecipe,state.materialSource,state.materialCsv);
  if (material?.source && material.source.project_id!==project)
    throw Error("材料属于其他工程，请先解除材料库关联再另存。");
  let intent = state.saveIntent;
  if (!intent || intent.project !== project || intent.name !== name || intent.creating !== creating) {
    if (intent?.pending) throw Error("上次保存尚未确认，请先核对工况和版本记录。");
    state.saveIntent = intent = {project,name,creating,caseId:creating ? null : state.caseId};
  }
  if (intent.pending && (intent.geometry !== state.geometryRef || intent.files !== state.files))
    throw Error("附件或几何已变化，请先核对上次保存的版本。");
  intent.files = state.files;
  if (intent.geometry !== state.geometryRef || !("centerline" in intent)) {
    intent.centerline = state.geometryLibrary === false && state.geometryRef?.file ?
      null : await publishGeometry(project,state.geometryRef);
    intent.geometry = state.geometryRef;
  }
  if (!intent.caseId) {
    const row = await writeVersionStep(intent,"projects/" + project + "/cases",{name},"create_case");
    intent.caseId = row.case_id;
  }
  const path = "cases/" + intent.caseId;
  const assets = intent.pending ? intent.assets : {};
  intent.assets = assets;
  for (const k of fileKeys(config)) {
    const p = fileName(config,k);
    if (intent.pending) continue;
    try {
      assets[p] = (await api(path + "/assets",{data:state.files[p]})).id;
    } catch (error) {
      if (!creating) throw error;
      throw Error("工况 " + short(intent.caseId) + " 已建，尚无可运行版本。请用原名称补传附件：" + error.message);
    }
  }
  const editor = {plan:state.plan};
  if (material || state.savedEditor?.material || draft_source?.revision_id) editor.material=material;
  if (intent.centerline) editor.centerline = intent.centerline;
  if (state.remesh) editor.remesh = state.remesh;
  const saved = await writeVersionStep(intent, path + "/revisions", {
    base_revision:creating ? null : base, config, assets, editor, draft_source,
  }, "save_revision");
  if (saved.case_id !== intent.caseId) throw Error("返回的版本不属于当前工况");
  state.saveIntent = null;
  return saved;
}
