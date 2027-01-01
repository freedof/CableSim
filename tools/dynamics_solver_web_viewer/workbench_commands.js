// Local, page-scoped command boundary. No arbitrary object paths, DOM events or script execution.
window.CableWorkbench = (() => {
  function reject(code, message, details) {
    throw Object.assign(new Error(message), {code, details});
  }
  const invalid = message => reject("invalid_arguments", message);
  const object = value => value !== null && typeof value === "object" && !Array.isArray(value);
  function keys(value, allowed) {
    if (!object(value)) invalid("需要 JSON 对象");
    for (const k of Object.keys(value)) if (!allowed.includes(k)) invalid("未知参数：" + k);
  }
  function id(value) {
    if (typeof value !== "string" || !/^[a-zA-Z0-9][a-zA-Z0-9._-]{0,79}$/.test(value) || value.endsWith("."))
      invalid("需要有效的完整 ID");
    return value;
  }
  function requireConfirmation(args, message, details) {
    if (args.confirmed !== true) reject("confirmation_required", message, details);
  }
  function draftInfo() {
    return {name:state.name, project_id:state.projectId ?? null, case_id:state.caseId ?? null,
      revision_id:state.revision_id ?? null, dirty:state.draftDirty, mode:state.result ? "result" : "model"};
  }
  function runInfo(run) {
    if (!run) return null;
    const {case_id,revision_id,run_id,status,progress,error} = run;
    return {case_id,revision_id,run_id,status,progress,error};
  }
  function runStatus() {
    return {run:runInfo(state.attempt), monitoring:!!state.monitor,
      loaded_run_id:state.record?.run_id ?? null, displayed:state.result};
  }
  function checkDraft() {
    if (unsavedEdits()) reject("unsaved_changes", "请先保存草稿，指令不会丢弃未保存的修改");
  }
  function requireModel() {
    if (!state.draft) reject("incomplete_case", "请先建立完整工况");
    if (state.result) reject("wrong_mode", "请先切回建模，结果输入为只读快照");
  }

  function update(args) {
    if (!state.draft || !args.preview) requireModel();
    if (!object(args.changes) || !Object.keys(args.changes).length) invalid("changes 不能为空");
    const edits = Object.entries(args.changes).map(([path, value]) => ({path, value}));
    const {config, changes, reviews, issues} = previewInput(state.draft, edits, state.files);
    const result = {changes, reviews, issues, applied:false};
    const failure = issues.find(item => item.level === "fail");
    if (failure) reject("validation_failed", failure.message, result);
    if (args.preview || !changes.length) return result;
    if (edits.some(row=>row.path.startsWith("initialization.")))
      requireConfirmation(args, "确认更改初始平衡设置？", result);
    if (reviews.length) requireConfirmation(args, reviews[0].title, result);
    commit(config);
    return {...result, applied:true};
  }

  function currentFrame(args) {
    if (!state.result || !state.resultFrames[state.frame] || state.record?.status !== "completed")
      reject("no_result", "请先打开已完成的运行");
    if (args.run_id !== undefined && args.run_id !== state.record.run_id)
      reject("run_mismatch", "当前显示的不是指定运行");
    return state.resultFrames[state.frame];
  }
  function frameInfo(args) {
    const f = currentFrame(args);
    const hit = view.selection;
    return {run:runInfo(state.record), stale:state.loadedResultMeta.stale, index:state.frame,
      frames:state.resultFrames.length, time_s:f.time, fairlead_N:f.fairlead ?? null, tip:f.nodes.at(-1),
      angle:$("angle").value, field:$("cloudField").value, tab:state.tab,
      selection:hit ? {kind:hit.edge ? "edge" : f.rod ? "sample" : "node", index:hit.i,
        values:(hit.edge ? f.edges : f.nodes)[hit.i]} : null};
  }
  async function seek(args) {
    currentFrame(args);
    const frames = state.resultFrames, time = args.time_s;
    const range = state.tab === "compare" ? view.comparison?.window : null;
    const first = range?.first ?? 0, last = range?.last ?? frames.length-1;
    if (!Number.isFinite(time) || time < frames[first].time || time > frames[last].time)
      invalid("时间超出当前输出范围（秒）");
    const index = nearestTime(frames.map(f => [f.time]),time);
    const target=Math.max(first,Math.min(last,index));
    await seekResult(target);
    if (frames!==state.resultFrames || state.frame!==target) reject("run_mismatch","回放定位未完成");
    return frameInfo(args);
  }
  function runRef(run) {
    return {case_id:run.case_id, run_id:run.run_id};
  }
  function stillDisplayed(run) {
    if (!state.result || state.record !== run) reject("run_mismatch","查询期间已切换结果");
  }
  async function tension(args) {
    currentFrame(args);
    const run = state.record, rows = [];
    const query = {quantity:"fairlead_tension", sampling:"saved_frames"};
    if (run.files.includes("line.csv") && !run.files.includes("nodes_history.csv") && !run.files.includes("shape.csv"))
      reject("missing_output","仅有终态，无法读取张力时程");
    if (!state.resultFrames.some(f => Number.isFinite(f.fairlead)))
      reject("missing_output","本次运行没有输出缆口张力");
    let offset = 0;
    do {
      const page = await WorkbenchClient.query("read_series", {...runRef(run), query:{...query,offset}});
      stillDisplayed(run);
      for (const row of page.items) rows.push([row.time_s,row.value]);
      offset = page.next_offset;
    } while (offset != null);
    const metric = await WorkbenchClient.query("metrics", {...runRef(run),query:{...query,operation:"max"}});
    stillDisplayed(run);
    if (!metric.at) reject("missing_output", "本次运行没有输出缆口张力");
    const peak = {time_s:metric.at.time_s,value_N:metric.value};
    return {run:runInfo(run), columns:["time_s","fairlead_N"], peak, rows};
  }

  // Examples are evaluated against this tab, never against an inferred latest run.
  const tool = (label, fields, call, example = () => ({})) => ({label,fields,call,example});
  const tools = {
    get_current_case: tool("当前建模输入", [], () => ({...draftInfo(), config:state.draft})),
    list_parameters: tool("可编辑参数", [], () => state.draft ? [...inputParameters(state.draft).values()] : []),
    validate_case: tool("检查工况", [], () => {
      const issues = checks();
      if (state.modeling && state.blankCheck.config)
        return {valid:false, issues:[...issues, {level:"fail",path:"case",message:"请先校验并确认建模输入"}]};
      return {valid:!issues.some(i => i.level === "fail"), issues};
    }),
    new_case: tool("新建工况", ["template"], async a => {
      checkDraft();
      if (typeof a.template !== "string" || !Object.hasOwn(templateNames,a.template)) invalid("未知工况模板");
      await locked(async () => {
        if (!await writableProject(state.projectId)) reject("project_required", "请先进入可写工程");
        newDraft(a.template,state.projectId);
      });
      return draftInfo();
    }, () => ({template:"fixed"})),
    list_projects: tool("工程列表", [], () => WorkbenchClient.query("list_projects")),
    list_cases: tool("工况列表", ["project_id"], a => WorkbenchClient.query("list_cases",{project_id:id(a.project_id)}),
      () => ({project_id:state.projectId || ""})),
    open_case: tool("打开工况", ["case_id"], async a => {
      checkDraft();
      await locked(() => openCase(id(a.case_id)));
      return draftInfo();
    }, () => ({case_id:state.caseId || ""})),
    update_parameters: tool("修改参数", ["changes","preview","confirmed"], update,
      () => ({changes:state.draft ? {"time.t_end":val(state.draft,"time.t_end")} : {}, preview:true})),
    undo: tool("撤销编辑", [], async () => { requireModel(); await act("undo"); return draftInfo(); }),
    redo: tool("重做编辑", [], async () => { requireModel(); await act("redo"); return draftInfo(); }),
    save_case: tool("保存版本", ["name","as_copy","confirmed"], async a => {
      requireModel();
      const needsName = !state.caseId || state.projectId === "legacy" || a.as_copy;
      if (needsName && (typeof a.name !== "string" || !a.name.trim() || a.name.trim().length > 80))
        invalid("新工况名称应为 1 至 80 个字符");
      if (!needsName && a.name !== undefined) invalid("另存为请指定 as_copy");
      requireConfirmation(a, "确认保存当前草稿");
      await locked(() => save(!!a.as_copy,a.name));
      return draftInfo();
    }, () => ({...(!state.caseId || state.projectId === "legacy" ? {name:state.name} : {}),confirmed:true})),
    run_solver: tool("运行已保存版本", ["revision_id","request_id","confirmed"], async a => {
      requireModel();
      if (state.draftDirty || !state.revision_id || state.revision_id !== a.revision_id)
        reject("revision_mismatch", "请先保存草稿，并指定当前完整版本 ID");
      requireConfirmation(a, "确认运行该输入版本");
      const request = a.request_id === undefined ? crypto.randomUUID() : id(a.request_id);
      try {
        await locked(() => runSavedVersion(request));
      } catch (error) {
        const attempt = state.attempt;
        if (attempt?.request_id === request && attempt.revision_id === a.revision_id && attempt.status !== "completed")
          reject("run_" + attempt.status,error.message,runStatus());
        throw error;
      }
      // The UI handles cancellation with a toast, not an exception.
      if (state.attempt?.status !== "completed" || !state.result || state.record?.run_id !== state.attempt.run_id)
        reject("run_" + (state.attempt?.status || "unknown"), state.attempt?.error || "未读取到本次结果", runStatus());
      return runStatus();
    }, () => ({revision_id:state.revision_id || "", confirmed:true})),
    get_run_status: tool("查询运行状态", [], runStatus),
    cancel_run: tool("中止当前运行", ["run_id","confirmed"], async a => {
      if (!state.monitorEnabled || !state.monitor || state.attempt.run_id !== a.run_id)
        reject("run_mismatch","没有匹配的活动运行");
      requireConfirmation(a,"确认中止指定运行");
      if (!await cancelRun(true)) reject("not_running","运行已结束或正在中止");
      return {requested:true,run_id:a.run_id};
    }, () => ({run_id:state.attempt?.run_id || "",confirmed:false})),
    list_runs: tool("运行记录", [], async () => {
      if (!state.caseId) reject("no_case","当前工况尚未保存");
      return (await WorkbenchClient.query("list_runs",{case_id:state.caseId})).map(runInfo);
    }),
    load_result: tool("打开历史结果", ["run_id"], async a => {
      if (!state.caseId) reject("no_case","当前工况尚未保存");
      await locked(async () => {
        const run = await WorkbenchClient.query("get_run",{case_id:state.caseId,run_id:id(a.run_id)});
        if (run.status !== "completed") reject("not_completed","该运行未成功完成",runInfo(run));
        await loadRecord(run);
      });
      return frameInfo(a);
    }, () => ({run_id:state.record?.run_id || ""})),
    show_model: tool("预览建模草稿", [], async () => { await act("build"); return draftInfo(); }),
    set_viewport: tool("三维视图与回放", viewportCommands.fields, viewportCommands.apply,
      () => ({angle:"xz",grid:true})),
    set_view: tool("切换视角", ["angle"], a => {
      if (!["iso","xz","xy"].includes(a.angle)) invalid("视角应为 iso、xz 或 xy");
      setAngle(a.angle);
      return {angle:$("angle").value};
    }, () => ({angle:"xz"})),
    get_result: tool("当前帧读数", ["run_id"], frameInfo),
    get_run_input: tool("结果输入快照", ["run_id"], async a => {
      currentFrame(a);
      const run = state.record;
      const input = await WorkbenchClient.query("get_run_input",runRef(run));
      stillDisplayed(run);
      return {run:runInfo(run), stale:state.loadedResultMeta.stale, config:input.config};
    }),
    get_tension_history: tool("缆口张力时程", ["run_id"], tension),
    set_playback: tool("播放或暂停", ["playing","run_id"], a => {
      currentFrame(a);
      if (typeof a.playing !== "boolean" || (a.playing && state.resultFrames.length < 2))
        invalid("需要布尔值 playing，播放至少需要两帧");
      if (!!state.playing !== a.playing) play();
      return {playing:!!state.playing, run_id:state.record.run_id};
    }, () => ({playing:!state.playing})),
    set_playback_time: tool("定位回放时间", ["time_s","run_id"], seek,
      () => ({time_s:state.resultFrames[0]?.time ?? 0})),
    set_cloud: tool("切换云图", ["field","run_id"], a => {
      currentFrame(a);
      if (state.tab === "compare" || (a.field !== "" && !view.fields.some(f => f.range && f.key === a.field)))
        invalid("当前视图不支持该云图");
      setCloudField(a.field);
      return frameInfo(a);
    }, () => ({field:"tension"})),
    select_result: tool("检查节点或单元", ["kind","index","run_id"], a => {
      const f = currentFrame(a), edge = a.kind === "edge";
      if (state.tab === "compare" || !(f.rod ? ["sample"] : ["node","edge"]).includes(a.kind) ||
          !Number.isSafeInteger(a.index) || a.index < 0 || a.index >= f.nodes.length - Number(edge))
        invalid("检查对象类型或当前帧编号无效");
      selectResult({i:a.index,edge});
      return frameInfo(a);
    }, () => ({kind:state.resultFrames[0]?.rod ? "sample" : "node",index:0})),
    export_result: tool("导出结果", ["format","run_id"], async a => {
      currentFrame(a);
      if (!["html","csv","png","svg","zip"].includes(a.format)) invalid("未知导出格式");
      seekResult(state.frame);
      const data = resultExportData();
      if (!data.svg && !["html","zip"].includes(a.format)) reject("missing_output","当前视图没有可导出的曲线");
      const file = await exportArtifact(data,a.format,() => {});
      const name = exportName(data,a.format);
      downloadFile(name,file);
      return {name,bytes:file.size,run_id:data.base.run.run_id};
    }, () => ({format:"html"})),
  };
  async function execute(input) {
    let toolName;
    try {
      const command = structuredClone(input);
      keys(command,["tool","arguments"]);
      toolName = command.tool;
      if (typeof toolName !== "string" || !Object.hasOwn(tools,toolName)) reject("unknown_tool","未知操作");
      const spec = tools[toolName], args = command.arguments === undefined ? {} : command.arguments;
      keys(args,spec.fields);
      for (const k of ["preview","confirmed","as_copy"])
        if (Object.hasOwn(args,k) && typeof args[k] !== "boolean") invalid(k + " 需要布尔值");
      if ((state.busy || document.querySelector("dialog[open]:not(#commandPanel)")) &&
          !["get_current_case","get_run_status","validate_case","list_parameters","cancel_run"].includes(toolName))
        reject("busy","请先完成当前操作");
      const data = await spec.call(args);
      return {ok:true, tool:toolName, data:structuredClone(data)};
    } catch (e) {
      const error = {code:typeof e.code === "string" ? e.code : "operation_failed", message:e.message};
      if (e.details) error.details = structuredClone(e.details);
      return {ok:false, tool:typeof toolName === "string" ? toolName : null, error};
    }
  }
  function list() {
    return Object.entries(tools).map(([name,t]) => ({
      name, label:t.label, fields:[...t.fields], example:{tool:name,arguments:t.example()},
    }));
  }
  return Object.freeze({version:1,execute,list});
})();
