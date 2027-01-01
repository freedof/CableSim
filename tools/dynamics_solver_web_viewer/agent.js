// One proposal per tab. The model sees no file, case, revision or run identifiers.
const assistant = (() => {
  const commands = window.CableWorkbench;
  const labels = new Map();
  const kinds = {edge:"单元",node:"节点",sample:"采样点"};
  const read = async (tool, args = {}) => {
    const response = await commands.execute({tool, arguments:args});
    if (!response.ok) throw Error(response.error.message);
    return response.data;
  };
  const resultTools = new Set(["get_result","get_run_input","get_tension_history","set_cloud","set_playback_time","select_result"]);
  let proposal, settings, generation = 0, pending = false;
  let cancelDecision, replyToQuestion, followUp;
  let undo, live, sentContext, memory = conversationDigest();
  let followReply = true;
  let unfinishedReview;
  const turnKey="workbench.publicTurn";
  function savedTurn(id) {
    try {
      if (id===undefined) return sessionStorage.getItem(turnKey);
      if (id) sessionStorage.setItem(turnKey,id);
      else sessionStorage.removeItem(turnKey);
    } catch { /* Tab-only recovery is optional. */ }
  }

  function identity() {
    return [state.draft, state.files, state.name, state.projectId, state.caseId, state.revision_id, state.result, state.record?.run_id,
      state.modeling, state.plan, state.geometryRef, state.remesh, state.draftSource, state.materialRecipe, state.materialSource,state.materialCsv,
      state.attempt?.run_id, !!state.monitor, state.frame, view.selection?.edge, view.selection?.i];
  }
  function checkIdentity(saved) {
    if (identity().some((x,i) => x !== saved[i])) throw Error("工况或运行已变更，或已切换帧和选中对象，请重新生成计划");
  }
  // A question is local to this thread and draft. Never restore it as an approval or a new turn.
  function clearFollowUp() {
    const prior=followUp;
    followUp=null;
    $("agentEndQuestion").hidden=true;
    return prior;
  }
  function focus() {
    if (!state.result) return;
    const frame = state.resultFrames[state.frame], hit = view.selection;
    return {frame:state.frame, time_s:frame.time, stale:!!state.loadedResultMeta.stale,
      fairlead_N:frame.fairlead ?? null, kind:hit ? (hit.edge ? "edge" : frame.rod ? "sample" : "node") : null,
      index:hit?.i ?? null};
  }
  async function context() {
    if (!state.draft && !state.result) throw Error("尚无完整工况输入，请先打开工况或选择模板。");
    const fields = await read("list_parameters");
    const parameters = Object.fromEntries(fields.filter(p =>
      settings.parameters.includes(p.path) && p.value != null).map(p => [p.path,p.value]));
    const frame = state.result && state.resultFrames[state.frame];
    const output = frame ? {
      frames:state.resultFrames.length,
      history:state.record.files.some(f=>["nodes_history.csv","shape.csv"].includes(f)) &&
        state.resultFrames.some(f=>Number.isFinite(f.fairlead)),
      points:state.tab==="compare" ? null : frame.rod ? "rod" : "line",
      clouds:state.tab==="compare" ? [] : ["speed","tension","axial_force_N"].filter(k=>view.fields.some(f=>f.range && f.key===k))
    } : undefined;
    return {mode:state.result ? "result" : "model", route:route(state.draft || state.loadedResultConfig),output,
      running:!!state.monitor, dirty:state.draftDirty, parameters, focus:focus(), history:memory.history()};
  }

  // Prepare a local preview. Managed writes are separately bound and approved on the server.
  async function prepare(steps, copy, runInput) {
    if (runInput) {
      if (copy || steps.length!==1 || steps[0].tool!=="run_solver" || Object.keys(steps[0].arguments).length)
        throw Error("本次只允许按已选版本计算一次。");
      return [{tool:"run_solver",note:runInput.note}];
    }
    const plan = [];
    let model = !state.result, dirty = state.draftDirty || !state.revision_id;
    if (copy) {
      if (state.monitor || state.busy) throw Error("请等待当前操作结束");
      plan.push({tool:"reference_copy",copy,preview:copy.preview,note:"另存新工况："+copy.row.title+" 对照"});
      model=true;
      dirty=false;
    }
    function saveStep() {
      if (!model) plan.push({tool:"show_model"});
      model = true;
      const fresh = !state.caseId || state.projectId === "legacy";
      plan.push({tool:"save_case", args:fresh ? {name:state.name} : {},
        note:(fresh ? "新建工况：" : "保存为新版本：") + state.name});
      dirty = false;
    }
    for (const {tool, arguments:args} of steps) {
      if (!labels.has(tool) || ["confirmed","request_id","revision_id","run_id","case_id"].some(k => Object.hasOwn(args,k)))
        throw Error("计划含有未授权的参数");
      if (tool === "update_parameters") {
        if (copy) continue;
        if (state.draft && (state.geometryRef || state.remesh || state.draft.line?.sections ||
            canRemesh(state.draft) && meshPointLoads(state.draft).length) &&
            ["geometry.ds","geometry.line_length"].some(k => Object.hasOwn(args.changes,k) && args.changes[k]!==val(state.draft,k)))
          throw Error("几何或载荷绑定需复核，请单独使用重划网格指令。");
        const preview = await read(tool,{changes:args.changes,preview:true});
        if (!model) plan.push({tool:"show_model"});
        model = true;
        dirty ||= preview.changes.length > 0;
        plan.push({tool,args:{changes:args.changes},preview});
      } else if (tool === "save_case") {
        if (copy) continue;
        saveStep();
      } else if (tool === "run_solver") {
        if (dirty) saveStep();
        if (!model) plan.push({tool:"show_model"});
        model = false;
        plan.push({tool,note:copy || plan.some(p => p.tool === "save_case") ? "使用本次新保存的版本" :
          "使用版本 " + short(state.revision_id)});
      } else if (tool === "cancel_run") {
        if (!state.monitor || !state.monitorEnabled) throw Error("当前没有可中止的运行");
        plan.push({tool,args:{run_id:state.attempt.run_id},note:"中止运行 " + short(state.attempt.run_id) + "，不可续算"});
      } else if (["validate_case","get_current_case","get_run_status","set_view"].includes(tool) || resultTools.has(tool)) {
        plan.push({tool,args});
      } else throw Error("规划器暂不支持该操作");
    }
    return plan;
  }
  function receipt(tool, result) {
    switch (tool) {
      case "get_tension_history": return "缆口保存帧峰值 " + result.peak.value_N + " N · " + result.peak.time_s + " s";
      case "reference_copy":
      case "save_case": return "已保存版本 " + short(result.revision_id);
      case "run_solver": return "已读入运行 " + short(result.loaded_run_id);
      case "get_run_status": return result.run ? [statuses[result.run.status],runPercent(result.run)].join(" ") : "尚未运行";
      case "validate_case": return "检查通过";
      case "get_result":
      case "set_playback_time":
      case "select_result":
        return [result.time_s + " s", result.fairlead_N != null && "缆口张力 " + result.fairlead_N + " N",
          result.selection && kinds[result.selection.kind] + " #" + result.selection.index].filter(Boolean).join(" · ");
      default: return "已完成";
    }
  }
  async function saveReference(copy) {
    const before = identity();
    if (!await writableProject(state.projectId)) throw Error("请先进入可写工程，再保存参考算例。");
    checkIdentity(before);
    if (state.busy || state.monitor || unsavedEdits()) throw Error("当前草稿有未保存修改或操作未完成，请先保存或结束后再新建");
    const {config,files}=copy.preview;
    resetDraft(config,copy.row.title+" 对照",files,{project_id:state.projectId},null,true);
    agentSources.select(null);
    undo=null;
    const saved=await read("save_case",{confirmed:true,name:state.name});
    const actual=await api("cases/"+saved.case_id+"/revisions/"+saved.revision_id);
    if (inputChanges(config,actual.config,files,actual.files).length || state.draft!==config ||
        saved.revision_id!==state.revision_id) throw Error("保存后核对不一致，已停止");
    return saved;
  }
  async function execute(plan) {
    let revision = state.revision_id, run = state.record?.run_id, summary = "";
    const reference=plan[0].copy?.row || agentSources.selected;
    for (const [index,step] of plan.entries()) {
      const {tool, args = {}} = step;
      status("执行 " + (index+1) + "/" + plan.length + " · " + labels.get(tool));
      step.row.className = "active";
      const input = {...args};
      if (["save_case","run_solver","cancel_run","update_parameters"].includes(tool)) input.confirmed = true;
      if (tool === "run_solver") input.revision_id = revision;
      if (resultTools.has(tool)) input.run_id = run;
      const oldDraft = state.draft;
      const result = step.copy ? await saveReference(step.copy) : await read(tool,input);
      if (tool === "update_parameters" && state.draft !== oldDraft)
        undo = {draft:state.draft, snapshot:state.history.at(-1)};
      if (tool === "save_case" || step.copy) revision = result.revision_id;
      if (tool === "run_solver") run = result.loaded_run_id;
      if (tool === "validate_case" && !result.valid) throw Error(result.issues.find(i=>i.level==="fail").message);
      step.row.className = "";
      const display = step.copy ? {revision_id:revision} : tool === "get_tension_history" ?
        {run_id:result.run.run_id, frames:result.rows.length, peak:result.peak} : result;
      const line = document.createElement("small");
      line.className = "done";
      line.textContent = receipt(tool,result);
      if (tool === "get_tension_history") {
        if (reference) {
          const {case_id,run_id}=result.run;
          const check=await api("agent/references/compare-peak",{id:reference.id,digest:reference.digest,case_id,run_id});
          display.comparison=check;
          line.textContent+=check.reason ? " · 不计算差值："+check.reason :
            " · 相对基准 "+check.baseline_N+" N，全程保存帧峰值差 "+
            (check.difference_N>0?"+":"")+Number(check.difference_N.toPrecision(6))+" N";
        }
        summary = line.textContent;
      }
      step.row.append(line);
      if (!["show_model","set_view","update_parameters"].includes(tool)) {
        const details = document.createElement("details");
        const heading = document.createElement("summary");
        heading.textContent = "返回数据";
        const pre = document.createElement("pre");
        pre.textContent = json(display);
        details.append(heading,pre);
        step.row.append(details);
      }
    }
    return summary;
  }
  function status(message, cls = "") {
    $("agentStatus").className = cls;
    $("agentStatus").textContent = message;
  }
  function discardPlan(message) {
    if (message && proposal) answer(message);
    proposal = null;
    $("agentActions").hidden = true;
    cardHelp.close($("agentActions"));
  }
  function describeChange({path,before,after}) {
    if (path==="initialization") {
      const describe=v=>[enums["initialization.mode"][v?.mode || "given"],
        ...Object.entries(v || {}).filter(([k])=>k!=="mode").map(([k,n])=>{
          const [label,unit]=info("initialization."+k);
          return label+" "+n+(unit==="整数"?"":" "+unit);
        })].join("，");
      return "起算方式："+describe(before)+" → "+describe(after);
    }
    const part = /^environment\.water\.current\.velocity\[([012])\]$/.exec(path);
    const [label,unit] = info(path);
    const name = part ? "XYZ"[part[1]] + " 向来流" : path === "geometry.ds" ? "网格尺寸" : label;
    const suffix = part ? "m/s" : path==="time.max_steps" ? "步" : ["1","选项","整数"].includes(unit) ? "" : unit.replace(/^三维 /,"");
    const show = v => {
      if (v === undefined) return "省略";
      if (enums[path] && Object.hasOwn(enums[path],v)) return enums[path][v];
      return JSON.stringify(v) + (suffix ? " " + suffix : "");
    };
    return name + "：" + show(before) + " → " + show(after);
  }
  function showSteps(steps) {
    for (const [i,step] of steps.entries()) {
      const row = step.row = document.createElement("div");
      const line = (tag,text,css = "") => {
        const node = document.createElement(tag);
        node.textContent = text;
        node.className = css;
        row.append(node);
      };
      line("strong",(i+1) + ". " + (step.item?.label || labels.get(step.tool)));
      if (step.note) line("small",step.note,"notice");
      if (step.copy) {
        const details=document.createElement("details"), title=document.createElement("summary");
        title.textContent="当前草稿 → 参考基准 · "+step.copy.baseline.length+" 项差异";
        details.append(title);
        for (const change of step.copy.baseline) {
          const part=document.createElement("small");
          part.textContent=change.path+"："+JSON.stringify(change.before)+" → "+JSON.stringify(change.after);
          details.append(part);
        }
        row.append(details);
        line("small","参考基准 → 新工况");
      }
      if (step.preview) {
        const {changes,reviews,issues} = step.preview;
        if (!changes.length) line("small","输入没有变化");
        for (const item of changes) line("small",describeChange(item));
        for (const item of reviews) line("small",item.title + (item.detail ? " · " + item.detail : ""),"notice");
        for (const item of issues) line("small",item.message,"notice");
      } else if (step.tool === "set_view") {
        line("small",$("angle").querySelector('[value="' + step.args.angle + '"]').textContent);
      } else if (step.tool === "set_playback_time") {
        line("small","定位至 " + step.args.time_s + " s");
      } else if (step.tool === "select_result") {
        line("small",kinds[step.args.kind] + " #" + step.args.index);
      } else if (step.tool === "set_cloud") {
        line("small",({speed:"速度",tension:"张力",axial_force_N:"轴向力"})[step.args.field]);
      }
      $("agentSteps").append(row);
    }
  }
  let verificationNotice = "";
  function answer(text, kind = "") {
    const el = $("agentAnswer");
    el.hidden = false;
    el.textContent = verificationNotice ? verificationNotice+"\n"+text : text;
    el.className = kind;
    if (followReply) $("agentLog").scrollTop = $("agentLog").scrollHeight;
  }
  function nextTurn(request) {
    clearFollowUp();
    clearOffer();
    verificationNotice = "";
    memory.listTurn=null;
    agentThreads.archive();
    savedTurn(null);
    agentThreads.begin(request);
    followReply = true;
    agentPlans.inline(null);
    sentContext = null;
    agentSources.clear();
    $("agentSteps").replaceChildren();
    $("agentRequest").textContent = request;
    $("agentRequest").hidden = false;
    $("agentExamples").hidden = $("agentIntro").hidden = $("agentWelcome").hidden = true;
    answer($("agentScope").value==="answer" ? "正在回答…" : "正在生成计划…");
  }
  function remember(turn) {
    memory.push(turn,settings?.memory);
  }
  function reset(next, previous) {
    clearFollowUp();
    cancelDecision?.();
    clearCheck();
    verificationNotice = "";
    agentProjects.reset();
    unfinishedReview=null;
    agentTasks.reset();
    if (previous) previous.context = memory;
    if (!next) agentThreads.reset();
    agentMemory.reset();
    agentRecall.clear();
    agentMentions.switchThread(previous,next);
    agentPlans.inline(null);
    sentContext = null;
    generation++;
    live?.dispose();
    live=null;
    $("agentStop").hidden=true;
    agentSources.clear();
    if (previous || live) savedTurn(null);
    agentSources.select(null);
    $("agentCompatibility").checked=false;
    updateEntryLabels();
    $("agentScope").value=next?.mode==="goal" ? "normal" : next?.mode || "normal";
    $("goalLimit").value="";
    discardPlan();
    undo = null;
    memory = next?.context || conversationDigest();
    $("agentHistory").replaceChildren(...(next?.log || []));
    $("agentSteps").replaceChildren();
    $("agentRequest").hidden = $("agentAnswer").hidden = true;
    $("agentRequest").textContent = $("agentAnswer").textContent = "";
    $("agentInput").value = next?.draft || "";
    $("agentContext").open = false;
    $("agentContext").hidden = true;
    $("agentPreferences").setAttribute("aria-expanded","false");
    $("agentContext").querySelector("pre").textContent = "";
    status(settings?.configured ? "待规划" : settings?.message || "尚未连接");
    busy(false);
    modeChanged();
    if (next) $("agentLog").scrollTop = $("agentLog").scrollHeight;
  }
  function canUndo() {
    return undo && state.draft === undo.draft && state.history.at(-1) === undo.snapshot;
  }
  function compatibilityMode() {
    return settings?.agent_entry==="default-new" && $("agentCompatibility").checked;
  }
  function updateEntryLabels() {
    const active=settings?.agent_entry==="default-new";
    const option=$("agentCompatibility");
    option.parentElement.hidden=!active;
    if (!active) option.checked=false;
    const prefix=active ? (compatibilityMode()?"兼容":"智能") : "";
    $("agentScope").classList.toggle("namedEntry",active);
    $("agentScope").querySelector('[value="normal"]').textContent=prefix+"规划";
    $("agentScope").querySelector('[value="answer"]').textContent=prefix+"问答";
  }
  function modeChanged() {
    const scope = $("agentScope").value, ask = scope==="answer";
    $("agentGoal").hidden=scope!=="goal";
    $("agentPlan").hidden = ask;
    $("agentAsk").hidden = !ask;
    $("agentScope").classList.toggle("specific",scope==="flow_x" || scope==="goal");
    $("agentInput").placeholder = agentTasks.managing ? "查询进度、申请中止或重试…" : ask ? "输入问题…" : "描述要检查或修改的内容…";
    if (!pending && !proposal && settings?.configured) status(agentTasks.managing?"任务操作 · 需确认":agentTasks.attached?"任务问答 · 只读":ask?"仅问答":"待规划");
  }
  // Query public capabilities before action parsing. Never attach a draft or a run.
  function capabilityQuestion(text) {
    return settings?.capabilities===1 && text.length<=200 &&
      /是否支持|是否兼容|能否|能不能|能.{1,40}吗|可以.{0,50}吗|支持.*[吗么?？]|兼容.*[吗么?？]|验证过|是否已验证|有没有验证|接入.*[吗么?？]|尚未接入|已接入.*[吗么?？]/.test(text) &&
      !/当前工况|本次运行|我的工程|这次结果|为什么|如何|怎么|推荐|参考算例|哪些|对比|比较|峰值|谁有权限|我有权限/.test(text);
  }
  function busy(value) {
    pending = value;
    if (!value && proposal && !$("agentActions").hidden) {
      const paths=proposal.steps.flatMap(step=>(step.preview?.changes || []).map(change=>change.path));
      if (proposal.editor?.fieldPaths) paths.push(...proposal.editor.fieldPaths);
      cardHelp.open($("agentActions"),"操作确认",paths);
    }
    const task = agentTasks.attached;
    $("agentTasks").disabled = $("recoveryClose").disabled = value || !!proposal;
    $("recoveryManage").disabled=$("approveRetry").disabled=$("declineRetry").disabled=value || !!proposal;
    $("agentRefresh").disabled = value;
    $("agentCompatibility").disabled=value || !!proposal;
    $("threadToggle").disabled = $("agentNew").disabled = value || !!proposal;
    if (value || proposal) agentThreads.close();
    $("agentMemory").disabled = $("memoryClear").disabled = value || !!proposal || task;
    $("agentRecall").disabled = $("recallClear").disabled = value || !!proposal || task;
    agentMentions.disable(value || !!proposal || task);
    for (const id of ["agentSettings","agentConnect","agentModel"]) $(id).disabled = value || !settings || settings.managed;
    for (const id of ["agentScope","agentBrowse","agentLibrary","agentSkills","agentDetach"]) $(id).disabled=value || !!proposal || task;
    $("agentStream").disabled=value || !!proposal;
    $("agentReview").disabled=value;
    $("goalBudget").disabled=value || !!proposal;
    $("goalLimit").disabled=value || !!proposal || !!$("goalBudget").selectedOptions[0]?.dataset.limit;
    $("agentInput").disabled = !replyToQuestion && (value || !settings);
    const local = settings?.configured || (settings?.operation_guard===1 && !!$("agentInput").value.trim()) ||
      capabilityQuestion($("agentInput").value.trim()) || settings?.project_actions===1 && agentProjects.mayMatch($("agentInput").value.trim()) ||
      settings?.task_commands===1 && state.taskHistory && agentTaskCommands.matches($("agentInput").value) ||
      settings?.diagnostics===1 && agentDiagnostics.matches($("agentInput").value) ||
      settings?.skill_preview===1 && agentSkills.matches($("agentInput").value) ||
      settings?.skill_selection===1 && agentSkills.candidate($("agentInput").value);
    $("agentPlan").disabled = $("agentAsk").disabled = !replyToQuestion && (value || (!settings?.configured && !local) || !!proposal || (task && !agentTasks.current));
    $("agentUndo").hidden = task || value || !!proposal || !canUndo();
    const hasTurns = task || !$("agentRequest").hidden || $("agentHistory").childElementCount>0;
    $("agentIntro").hidden = hasTurns;
    $("agentExamples").hidden = !settings?.configured || hasTurns || !state.projectId;
    caseShortcut();
    $("agentWelcome").hidden = !!settings?.configured || hasTurns;
  }
  function configured(result) {
    if (settings?.version !== result.version || settings?.agent_entry !== result.agent_entry) {
      if (settings) agentThreads.invalidate();
      reset();
    }
    settings = result;
    cardHelp.configure(result.configured && result.card_help);
    agentThreads.configure(result.context_resume===1);
    updateEntryLabels();
    const choices=$("agentScope");
    const original=choices.value;
    choices.querySelectorAll("[data-pilot]").forEach(item=>item.remove());
    const addPilot=(id,label)=>{
      const option=new Option(label,id);
      option.dataset.pilot="1";
      choices.add(option);
    };
    if (result.pilot_read && result.pilot!=="shadow") addPilot("pilot-read","助手 · 查结果");
    if (result.pilot==="pilot-approved" || result.pilot==="shadow")
      addPilot("pilot",result.pilot==="shadow"?"助手 · 只预演":"助手 · 操作");
    if (result.pilot==="pilot-approved") {
      addPilot("pilot-skill","助手 · 技能");
      if (state.taskHistory) addPilot("pilot-task","助手 · 任务");
    }
    if ([...choices.options].some(o=>o.value===original)) choices.value=original;
    else if (original.startsWith("pilot")) {
      addPilot("pilot-closed","当前模式已关闭，请重新选择");
      choices.value="pilot-closed";
    }
    $("agentBrowse").hidden=$("agentLibrary").hidden=!result.extensions;
    $("agentSkills").hidden=result.skill_preview!==1;
    $("agentPlans").hidden=!result.background;
    $("agentScope").querySelector('[value="goal"]').hidden=!result.background;
    $("agentTasks").hidden=!result.extensions || !state.taskHistory;
    $("recoveryManage").hidden=result.task_commands!==1 || !state.taskHistory;
    $("agentMemory").hidden=$("recoveryTrack").hidden=!result.memory;
    agentLifecycle.configure(result.memory);
    agentRecall.configure(result.memory);
    $("agentMention").hidden=!result.mentions;
    $("agentOptions").hidden=!result.extensions || !result.configured;
    $("agentConnect").hidden=$("agentSettings").hidden=!!result.managed;
    $("agentHint").textContent=result.managed?"模型由管理员配置":result.project_actions ?
      "工程建模指令可直接使用。其他问答需配置模型。":"尚未连接模型";
    $("agentModel").textContent = result.model || "未配置模型";
    $("agentModel").title = result.host ? result.model + " · " + result.host : "模型配置";
    $("agentPreferences").hidden = !result.configured;
    status(result.configured ? "待规划" : result.message);
    busy(false);
    if (result.extensions && state.taskHistory) agentTasks.restore();
    sync();
  }
  async function refresh() {
    discardPlan("已放弃计划");
    const token = ++generation;
    busy(true);
    status("检查配置中");
    try {
      const result = await api("agent/status");
      if (token !== generation) return;
      if (!result.version) throw Error("请重启新版工作台服务");
      if (result.extensions && result.software_questions !== true)
        throw Error("助手后台版本过旧，请重启工作台服务后刷新页面");
      if (!$("openCodePanel").hidden) {
        // Shared controls only. Never restore the old assistant's pending turn or task.
        settings = result;
        cardHelp.configure(result.configured && result.card_help);
        $("agentPlans").hidden = !result.background;
        $("recoveryManage").hidden = result.task_commands !== 1 || !state.taskHistory;
        busy(false);
        openCodeChat.sync();
        return;
      }
      const first=!settings;
      configured(result);
      if (!first || agentTasks.attached) return;
      if (result.source_view===1 && savedTurn()) return await restoreQuestion();
      if (result.context_resume===1 && agentThreads.hasPointer) {
        const token=generation, before=identity();
        busy(true);
        try {
          const message=await agentThreads.resume(()=>token===generation && !agentTasks.attached &&
            !proposal && identity().every((x,i)=>x===before[i]));
          if (message && token===generation) answer(message);
        } finally {
          if (token===generation) busy(false);
        }
      }
    } catch (e) {
      if (token !== generation) return;
      settings = null;
      status(e.message,"failed");
      busy(false);
    }
  }
  async function previewContext() {
    const box = $("agentContext");
    if (!box.open || box.hidden || !settings) return;
    const token = generation, content = box.querySelector("pre");
    try {
      const ctx = sentContext || (agentTasks.attached ? agentTasks.current?.facts || {} : await context());
      if (token === generation) {
        box.querySelector("summary").textContent = sentContext ? "本轮发送的摘要" : agentTasks.attached ? "当前任务摘要" : "当前草稿与会话摘要";
        content.textContent = json(sentContext || ctx);
      }
    } catch (e) {
      content.textContent = e.message;
    }
  }
  function progress() {
    const el = $("agentProgress");
    el.hidden = !state.monitor || agentTasks.attached;
    if (state.monitor) el.textContent = state.monitor.retry ? "正在重新连接求解器" :
      (statuses[state.attempt.status] || "计算中") + " " + runPercent(state.attempt);
  }
  let checkedRun;
  function resultRef() {
    const run=state.record;
    if (!state.result || state.tab==="compare" || agentTasks.attached || run?.archive ||
        !state.projectId || !run?.run_id || !run.revision_id || run.case_id!==state.caseId) return null;
    return {project:state.projectId,case_id:run.case_id,revision_id:run.revision_id,run_id:run.run_id};
  }
  function clearOffer() {
    const button=$("verificationPreview");
    button.hidden=true;
    button.onclick=null;
    $("studyResume").hidden=true;
    $("studyResume").onclick=null;
    $("studyDownload").hidden=true;
    $("studyDownload").onclick=null;
    $("studyChoices").hidden=true;
    $("studyChoices").replaceChildren();
  }
  function showContinuation(study,ref,token) {
    const button=$(study.download?"studyDownload":"studyResume");
    const next=study.followup;
    const list=$("studyChoices");
    if (study.choices?.length) {
      list.replaceChildren(new Option("请选择验证计划",""),
        ...study.choices.map((p,i)=>new Option((i+1)+". "+p.label+" · "+short(p.plan_id),String(i))));
      list.hidden=false;
    }
    const current=()=>token===generation && JSON.stringify(ref)===JSON.stringify(resultRef());
    button.hidden=false;
    if (study.download) {
      button.onclick=()=>safe(async()=>{
        if (!current()) throw Error("运行已改变，请重新核对");
        button.disabled=true;
        try { await agentPlans.exportStudy(study.download,current); }
        finally { button.disabled=false; }
      });
      return;
    }
    button.querySelector("span").textContent=next?"预览下一轮":"查看原计划";
    button.onclick=()=>safe(async()=>{
      if (!current()) throw Error("运行已改变，请重新规划");
      const selected=list.value && study.choices?.[Number(list.value)];
      const id=selected?.plan_id || next?.plan_id || study.existing;
      if (!id) throw Error("请选择要查看的验证计划");
      button.disabled=true;
      list.disabled=true;
      try {
        const path="agent/plans/"+id;
        const plan=next?await api(path+"/followup",{digest:next.digest}):await api(path);
        if (!current()) return;
        if (plan.recipe.source?.run_id!==ref.run_id || (selected && plan.digest!==selected.digest))
          throw Error("原运行或计划已变化，请重新核对");
        clearOffer();
        agentPlans.study(plan);
      } finally { button.disabled=false; list.disabled=false; }
    });
  }
  function showOffer(offer,ref,token) {
    const button=$("verificationPreview");
    const current=()=>token===generation && JSON.stringify(ref)===JSON.stringify(resultRef());
    button.hidden=false;
    button.onclick=()=>safe(async()=>{
      if (!current()) throw Error("运行已变化，请重新生成验证方案。");
      clearOffer();
      const plan=await api("agent/verification/preview",offer);
      if (!current()) return;
      agentPlans.study(plan);
      status("验证方案已保存到后台计划 · 等待审批");
    });
  }
  function clearCheck() {
    clearOffer();
    checkedRun=null;
    const box=$("agentResultCheck");
    box.hidden=true;
    box.open=false;
    box.querySelector("summary").textContent=box.querySelector("div").textContent="";
  }
  async function screenResult() {
    const ref=resultRef();
    if (!ref) {
      if (checkedRun) clearCheck();
      return;
    }
    if (checkedRun?.run===state.record && checkedRun.project===ref.project) return;
    clearCheck();
    const source=checkedRun={run:state.record,project:ref.project};
    const box=$("agentResultCheck");
    let report;
    try {
      report=await api("agent/result-check",ref);
    } catch {
      report={status:"insufficient",summary:"运行或读取权限未能核实，请重新打开结果。",findings:[]};
    }
    if (checkedRun!==source || state.record!==source.run || resultRef()?.project!==ref.project) return;
    const label=report.status==="insufficient"?"证据不足":report.findings.length ?
      report.findings[0].title+(report.findings.length>1?" 等 "+report.findings.length+" 项":""):"保存帧概览";
    box.dataset.status=report.status;
    box.querySelector("summary").textContent="结果复核 · "+label+" · "+short(ref.run_id);
    box.querySelector("div").textContent=[report.summary,...report.findings.map(f=>f.evidence+f.check),
      report.next_check].filter(Boolean).join("\n");
    box.hidden=false;
  }
  function caseShortcut() {
    const start=!state.draft && !state.modeling && !state.result;
    const resume=!!state.modeling && !!state.projectId && !state.result;
    $("agentIntro").querySelector("h3").textContent=start?"从新建工况开始":resume?"继续建立工况":"从当前工况开始";
    const shortcut=$("agentStartCase"), shape=$("agentShape"), log=$("agentLog");
    const atEnd=shortcut.hidden && shape.hidden && log.scrollHeight-log.clientHeight-log.scrollTop<36;
    const enabled=settings && !pending && !proposal && !agentTasks.attached && $("agentScope").value==="normal";
    shape.hidden=!enabled || !resume || !!state.modeling.values["geometry.initial.kind"];
    shape.querySelector('[data-shape="library"]').hidden=!state.geometryLibrary;
    shortcut.hidden=!enabled || !(start || resume);
    shortcut.querySelector("span").textContent=!resume?"引导我新建工况":shape.hidden?"继续分步填写":"从模型选择开始";
    if (atEnd && (!shortcut.hidden || !shape.hidden)) log.scrollTop=log.scrollHeight;
  }
  function sync() {
    if ($("agentBody").hidden) return;
    caseShortcut();
    screenResult();
    if (agentTasks.attached) {
      const task = agentTasks.current;
      $("agentCase").textContent = task?.project_name || "原任务";
      $("agentModeLabel").textContent = agentTasks.managing ? "任务操作" : "只读";
      $("agentFocus").textContent = task ? "任务 "+task.ref.task_id.slice(0,8)+" · "+task.name : "未核对";
      $("agentProgress").hidden = $("agentUndo").hidden = true;
      if (!pending) previewContext();
      return;
    }
    $("agentCase").textContent = state.name;
    const f = focus();
    $("agentModeLabel").textContent = f ? (f.stale ? "旧版结果" : "结果回放") :
      state.draftDirty ? "未保存草稿" : "建模";
    $("agentFocus").textContent = f ? [f.time_s + " s",
      f.kind && kinds[f.kind] + " #" + f.index, f.fairlead_N != null && "缆口 " + fmt(f.fairlead_N) + " N"
    ].filter(Boolean).join("  ·  ") : state.draft ? routes[route(state.draft)] : "未选择求解路线";
    $("agentUndo").hidden = pending || !!proposal || !canUndo();
    progress();
    if (!state.playing && !pending && !proposal) previewContext();
  }
  function previewRequest(request,ctx,mode) {
    if (agentTasks.attached) {
      const task = agentTasks.current;
      if (!task) throw Error("请先刷新任务");
      return {request,version:settings.version,mode:"answer",stream:$("agentStream").checked,
        project:task.project_id,task:task.ref};
    }
    if (agentMentions.assessment) {
      if (mode!=="answer") throw Error("结果分析仅用于问答，请切回问答或移除分析。");
      agentMentions.references();
      return {request,version:settings.version,mode,stream:$("agentStream").checked,
        project:state.projectId,review:agentMentions.assessment};
    }
    const reference=agentSources.selected;
    const scope=mode==="answer"?"normal":$("agentScope").value;
    let goal;
    if (scope==="goal") {
      if (!settings.background || !state.projectId || !state.caseId || !state.revision_id || state.draftDirty || reference?.use==="copy")
        throw Error("峰值验收需要当前工程的已保存版本，请先保存工况。");
      const limit_N=$("goalLimit").valueAsNumber, option=$("goalBudget").selectedOptions[0];
      if (!Number.isFinite(limit_N) || limit_N<0) throw Error("请填写非负的缆口张力上限（N）");
      goal={limit_N, max_runs:option.dataset.limit ? 2 : Number(option.value),
        parent:option.dataset.limit ? option.value : null};
    }
    return {request,context:ctx,version:settings.version,mode,stream:$("agentStream").checked,
      ...agentMemory.references(),
      ...agentMentions.references(),
      ...agentRecall.references(request,mode),
      ...(goal ? {goal} : {}),scope:goal?"normal":scope,project:state.projectId || null,
      reference:reference && mode==="answer" ? {...reference,use:"read"} : reference};
  }
  // Only the current turn can resolve this card. It never grants execution rights.
  function decision(title, body, actions, cancelValue=false, question=null) {
    if (cancelDecision) throw Error("请先处理当前确认。");
    const card=$("agentDecision"), log=$("agentLog");
    const previousStatus=$("agentStatus").textContent;
    const answerHidden=$("agentAnswer").hidden;
    $("agentAnswer").hidden=true;
    card.innerHTML='<strong id="agentDecisionTitle">'+esc(title)+'</strong>'+body+
      '<div class="decisionActions">'+actions.map(({id,label,primary},i)=>
        '<button type="button" class="'+(primary?"primary":"border")+'" data-decision="'+i+'"'+
        (id?' id="'+id+'"':'')+'>'+esc(label)+'</button>').join("")+'</div>';
    card.hidden=false;
    const step=guidePanels.find(([,name])=>title.endsWith(" · "+name));
    cardHelp.open(card,step?.[1] || (card.querySelector(".guideFields")?"新建工况":"待确认操作"),[],!!question);
    status(question?"等待回答":"等待确认");
    card.focus({preventScroll:true});
    return new Promise(resolve=>{
      const finish=value=>{
        if (cancelDecision!==cancel) return;
        cancelDecision=null;
        if (question) {
          replyToQuestion=null;
          $("agentInput").value="";
          $("agentPlan").title="生成计划";
          modeChanged();
          busy(true);
        }
        card.onclick=card.onkeydown=null;
        cardHelp.close(card);
        card.hidden=true;
        card.replaceChildren();
        $("agentAnswer").hidden=answerHidden;
        status(previousStatus);
        resolve(value);
      };
      const cancel=cancelDecision=()=>finish(cancelValue);
      if (question) {
        const input=$("agentInput");
        input.placeholder=question;
        input.value="";
        $("agentPlan").title="回答当前问题";
        replyToQuestion=()=>{
          const text=input.value.trim();
          if (text) finish({utterance:text});
        };
        busy(true);
      }
      // The reply composer changes the available height of the log.
      log.scrollTop+=card.getBoundingClientRect().top-log.getBoundingClientRect().top-8;
      card.onkeydown=e=>{
        if (e.key==="Escape") { e.preventDefault(); e.stopPropagation(); cancel(); }
      };
      card.onclick=e=>{
        const button=e.target.closest("button[data-decision]");
        if (!button || !card.contains(button)) return;
        const action=actions[button.dataset.decision];
        if (!action.read) return finish(action.value);
        try { finish(action.read(card)); }
        catch (error) {
          const alert=card.querySelector('[role="alert"]');
          alert.textContent=error.message;
          alert.scrollIntoView({block:"nearest"});
        }
      };
    });
  }
  function chooseRecord(preview) {
    const result=decision("选择"+preview.choose,"",[
      ...preview.choices.map(r=>({label:r.label,value:r.id})),
      {id:"agentDismiss",label:"取消",value:null}
    ],null);
    $("agentDecision").querySelector(".decisionActions").id="recordChoices";
    return result;
  }
  function confirmChange(title,message,label) {
    return decision(title,"<p>"+esc(message)+"</p>",[
      {id:"agentDismiss",label:"取消",value:false},
      {id:"agentConfirmAction",label,value:true,primary:true}
    ]);
  }
  // File picker callbacks and recovered tasks happen outside the active chat turn.
  async function confirmAction(title, message, label) {
    if (pending || proposal || $("agentBody").hidden) return false;
    const token=generation;
    busy(true);
    try {
      const accepted=await confirmChange(title,message,label);
      return accepted && token===generation;
    } finally {
      if (token===generation) busy(false);
    }
  }
  function confirmRunSave() {
    return decision("确认保存草稿为新版本",
      "<p>"+esc(state.name)+" · 当前基版 "+esc(short(state.revision_id))+"</p>"+
      "<p>仅追加保存当前草稿及其附件。计算需另行批准；即使稍后拒绝计算，新版本也会保留。</p>"+
      diffRows(draftChanges()),[
        {id:"agentDismiss",label:"取消",value:false},
        {id:"confirmRunSave",label:"确认保存新版本",value:true,primary:true}
      ]);
  }
  async function resolveRunInput(choice,request,check) {
    if (!settings.background || !state.revision_id || !state.caseId || state.projectId==="legacy" ||
        state.monitor || state.busy || state.saveIntent?.pending)
      throw Error("请先打开有保存版本的工程工况，核对后台计划服务和未完成操作。");
    const head=state.revision_id, cid=state.caseId, project=state.projectId;
    let source=choice.run_source || "ask", revision=head;
    if (source==="ask" && state.draftDirty) {
      source=await chooseRecord({choose:"本次计算的输入（尚未提交）",choices:[
        {id:"saved",label:"已保存版本 "+short(head)+" · 保留未保存的草稿"},
        {id:"draft",label:"当前草稿 · 先核对保存差异，再单独批准计算"},
      ]});
      check();
      if (!source) return;
    }
    let savedNow=false;
    if (source==="history") {
      const {items}=await api(endpoint()+"/revisions");
      check();
      const choices=items.filter(r=>r.revision_id!==head).map(r=>({
        id:r.revision_id,label:short(r.revision_id)+" · "+revisionLabel(r)+" · "+new Date(r.created*1000).toLocaleString()
      }));
      if (!choices.length) throw Error("本工况没有更早的版本，不会改跑当前版本。");
      revision=await chooseRecord({choose:"要复算的历史版本",choices});
      check();
      if (!revision) return;
    } else if (source==="draft" && state.draftDirty) {
      ensureValid(state.draft);
      if (!await confirmRunSave()) return;
      check();
      const auth=await api("agent/run-input/save-check",{project,request,mode:"plan",version:settings.version,
        selection:choice.selection,case_id:cid,revision_id:head});
      check();
      if (!auth.selection || state.busy || state.monitor) throw Error("本次保存授权已过期。");
      choice.selection=auth.selection;
      if (!await locked(()=>save())) return;
      if (state.caseId!==cid || state.projectId!==project || state.draftDirty || state.revision_id===head)
        throw Error("未核实新版本，请检查保存记录。未提交计算。");
      savedNow=true;
      revision=state.revision_id;
    }
    const rev=await api("cases/"+cid+"/revisions/"+revision);
    if (!savedNow) check();
    if (rev.case_id!==cid || rev.revision_id!==revision || state.caseId!==cid || state.projectId!==project ||
        state.revision_id!==(savedNow?revision:head) || state.busy || state.result || state.monitor)
      throw Error("计算版本已变化，请重新选择。");
    const files=rev.files || {};
    const delta=inputChanges(state.draft,rev.config,state.files,files);
    if (savedNow && delta.length) throw Error("保存后的输入与草稿不一致，未提交计算。");
    const base={case_id:cid,revision_id:revision};
    if (source==="history") base.head_revision_id=head;
    const parameters=Object.fromEntries([...inputParameters(rev.config).values()]
      .filter(f=>settings.parameters.includes(f.path) && f.value!=null).map(f=>[f.path,f.value]));
    const context={mode:"model",route:route(rev.config),running:false,dirty:false,parameters,history:[]};
    const label=savedNow?"已新保存":source==="history"?"历史版本":"当前已保存版本";
    const note=[label+" "+short(revision)+" · 只计算一次", "附件："+(Object.keys(files).join("、")||"无"),
      state.draftDirty?"保留草稿，不将未保存的修改带入本次计算。":"",
      delta.length?"草稿 → 计算输入，共 "+delta.length+" 处差异："+agentEditor.diffText(delta):"计算输入与当前草稿一致。"
    ].filter(Boolean).join("\n");
    return {base,context,note,savedNow};
  }
  function linkedOrigins(preview) {
    return preview.linked ? '<div class="mentionEvidence">'+preview.linked.labels.map((s,i)=>
      '<div>'+ (preview.task?"":"@"+(i+1)+" ")+esc(s)+'</div>').join("")+'</div>' : "";
  }
  // Only automatically send the submitted question and public protocol data.
  // A read permission on the server does not authorize sharing project details.
  function publicRequest(preview) {
    const out=preview.outbound;
    if ($("agentReview").checked || !settings.model_routing || compatibilityMode() || !out) return false;
    const only=(object,keys)=>Object.keys(object).every(key=>keys.includes(key));
    if (preview.routing)
      return typeof out.request==="string" && (out.blank_active===undefined || typeof out.blank_active==="boolean") &&
        only(out,["request","screen","mode","tools","unavailable","blank_active","missing"]);
    if (out.request!==$("agentInput").value.trim()) return false;
    if (preview.fileCommand || preview.viewCommand) return only(out,["request","fields"]);
    if (preview.taskCommand) return only(out,["request","actions"]);
    if (preview.candidates) return only(out,["request","candidates"]);
    return out.phase==="问答" && !!out.workbench_help && !out.available_tools?.length && !out.allowed_actions?.length &&
      only(out,["request","scope","phase","intent","available_tools","allowed_actions","workbench_help","software","basis"]) &&
      only(out.basis || {},["skills","knowledge"]);
  }
  function confirmContext(preview) {
    if (publicRequest(preview)) return true;
    const direct = preview.retrieval?.direct;
    const label = preview.fileCommand ? "文件操作 · 仅发送问句和操作选项" : preview.viewCommand ? "三维视图与回放 · 仅发送问句及显示选项" : preview.taskCommand ? "计算任务 · 仅识别操作类型" : preview.diagnostics ? "建模诊断 · 仅发送问句与诊断摘要" : preview.candidates ? "仅选择技能 · 最多一次模型调用" : preview.modeling ? "建模规划 · "+preview.outbound.available_tools.length+" 项候选操作" :
      preview.batch ? "批量规划 · 不发送工况名称和编号" : direct ? "按编号核对公共算例 · 一次回答" :
      preview.retrieval ? "公共资料核对 · 最多两次补查决策和一次回答" :
      preview.outbound.workbench_help ? "软件使用说明 · 仅问答，不执行操作" :
      preview.reference ? (preview.copy ? "新建基准" : "仅参考")+" · "+preview.reference.title :
      preview.resultReview ? "结果复核 · 仅发送问句及保存帧摘要" :
      preview.review ? "结果分析摘要与专项技能" : preview.task ? "原任务 · 只读问答" : preview.mentions ? "本轮工程引用" :
      preview.outbound.basis?.memory ? "本轮记忆" : "本轮工况摘要";
    const sourceLabel = direct==="case_difference" ? "工况不符 · 仅供对比" :
      direct ? "已匹配的验证记录" : "允许按需补充";
    const promptLabel = preview.routing ? "模型自主选工具 · 发送问句、页面类型、模式、可用工具及权限限制" :
      preview.read_loop ? "助手 · 只读查询，最多 6 次模型请求" :
      preview.pilot ? (settings?.agent_entry==="default-new"?"智能":"助手")+" · 操作预览，最多 3 次模型请求" : label;
    const response=decision("确认发送给 "+settings.model, '<div class="decisionBody">'+esc(promptLabel)+
      (preview.outbound.basis?.memory?' · '+(preview.outbound.basis.memory.evidence?.length ?? Object.keys(preview.outbound.basis.memory).length)+' 项记忆':'')+
      (preview.recall ? agentRecall.review() : '')+
      (preview.outbound.basis?.memory?'<pre class="memoryPreview">'+esc(json(preview.outbound.basis.memory))+'</pre>':'')+
      (preview.retrieval ? '<b>首批依据</b>'+agentSources.evidence(preview,labels)+
        (preview.retrieval.optional.length?'<b>'+sourceLabel+'</b>'+agentSources.knowledge(preview.retrieval.optional,[],true):""):"")+
      linkedOrigins(preview)+agentMentions.review(preview)+
      (preview.routing ? '<small>发送不代表批准操作。模型只能从下方清单中提议一个工具。'+
        (Object.keys(preview.extensions || {}).length?"可按需展开一个目录，只补发该组工具和同一问句。":"")+'</small>' :
      preview.read_loop ? '<p>'+esc(preview.outbound.scope)+'</p><small>工况 '+esc(short(preview.read_loop.case_id))+
        ' · 运行 '+esc(preview.read_loop.run_id ? short(preview.read_loop.run_id) : "无")+'</small>' :
      preview.pilot ? '<small>确认发送不代表批准操作。'+(preview.pilot.mode==="shadow"?"仅预演，不可执行。":"操作需另行审批。")+'</small>' :
      preview.fileCommand ? '<small>不发送附件、计算数据或运行编号。确认发送后，仍需单独确认文件操作。</small>' :
      preview.viewCommand ? '<small>不发送工况内容或运行数据。仅在当前页面应用已核对的视图。</small>' :
      preview.taskCommand ? '<small>不附带任务记录或计算结果。确认发送不代表批准中止或重算。</small>' :
      preview.resultReview ? '<p>'+esc(preview.outbound.summary)+'</p><small>仅选择优先复核项，不修改工况或提交计算。</small>' :
      preview.diagnostics ? '<p>'+preview.outbound.findings.map(i=>esc(i.hint)).join('<br>')+
        '</p><small>取消后仍可查看本地诊断。确认发送不等于同意修改参数。</small>' :
      preview.candidates ? '<small>'+esc(preview.candidates.join("、"))+' · 不含工程文件和结果。确认发送不代表批准计算。</small>' :
      preview.modeling ? '<pre class="memoryPreview">'+esc(json(preview.outbound.basis.draft))+'</pre>' :
        preview.retrieval ? "" : preview.task ? '<small>'+esc(agentTasks.next(preview.outbound.basis.task))+'</small>' :
        '<small>匹配技能：'+esc(preview.skills?.map(s=>s.title).join("、") || "无")+'</small>')+
      '<details class="refSkill"><summary>查看发送内容</summary><pre id="agentPayload"></pre></details></div>',[
        {id:"agentDismiss",label:"不发送",value:false},
        {id:"agentSendContext",label:"确认发送",value:true,primary:true}
      ]);
    $("agentPayload").textContent=json(preview.routing && Object.keys(preview.extensions || {}).length ?
      {first:preview.outbound,optional_groups:preview.extensions} : direct ?
      {...preview.outbound,supplementary_evidence:preview.retrieval.optional} : preview.outbound);
    return response;
  }
  function confirmEvidence(evidence) {
    return decision("补充资料确认",esc(evidence.purpose)+
      '<p>仅发送给 '+esc(settings.model)+'，不修改工况。</p>'+agentSources.knowledge(evidence.items,[],true),[
        {id:"stopLookup",label:"停止本轮",value:null},
        {id:"agentDismiss",label:"不发送",value:false},
        {id:"agentApproveEvidence",label:"发送补充资料",value:true,primary:true}
      ]);
  }
  async function followTurn(turnId,token,before,publicLookup=false) {
    for (;;) {
      $("agentStop").hidden=false;
      live=watchAgentTurn(turnId,p=>status(p==="researching"?"正在核对公共资料":
        p==="checking"?"正在校验回复":p==="repairing"?"正在补充峰值读取":"正在生成"),s=>answer(s));
      if ($("agentBody").hidden) live.pause();
      const row=await live.done;
      if (token!==generation) return;
      $("agentStop").hidden=true;
      live=null;
      if (row.state!=="awaiting_evidence") return row;
      const approved=publicLookup || await confirmEvidence(row.evidence);
      if (token!==generation) return;
      if (approved===null) return api("agent/turns/"+turnId+"/stop",{});
      checkIdentity(before);
      await api("agent/turns/"+turnId+"/evidence",{approved,digest:row.evidence.digest});
    }
  }
  function showReply(row) {
    answer(row.text);
    if (row.source_view) {
      agentSources.display(row.source_view);
      if (followReply) $("agentRequest").scrollIntoView({block:"start"});
    }
    status(row.source_view?.warning?"引用核对未通过 · 已显示资料摘要":"回复完成 · 未执行操作",
      row.source_view?.warning?"failed":"ok");
  }
  async function restoreQuestion() {
    const turnId=savedTurn();
    if (!/^[a-f0-9]{32}$/.test(turnId || "") || !$("agentRequest").hidden) return;
    const token=++generation;
    busy(true);
    try {
      let row=await api("agent/turns/"+turnId);
      if (token!==generation) return;
      if (!row.source_view || row.plan) throw Error("不可恢复");
      nextTurn(row.source_view.question);
      savedTurn(turnId);
      status("正在恢复原回复");
      if (row.state==="running" || row.state==="awaiting_evidence")
        row=await followTurn(turnId,token,identity());
      if (token!==generation) return;
      if (row.state==="completed") showReply(row);
      else {
        savedTurn(null);
        agentSources.trace(row.source_view);
        answer(row.error || "已停止","failed");
        status("回复未完成","failed");
      }
    } catch {
      if (token===generation) {
        savedTurn(null);
        status("原回复不可用，请重新预览。未重发请求。","failed");
      }
    } finally {
      if (token===generation) { live=null; $("agentStop").hidden=true; busy(false); }
    }
  }
  function propose(before,steps,request,turnId,record) {
    proposal={before,steps,request,turnId,record};
    $("agentInput").value="";
    if (verificationNotice) answer("");
    else $("agentAnswer").hidden=true;
    showSteps(steps);
    if (record) {
      const panel=document.createElement("div");
      panel.className="planSummary";
      panel.innerHTML=agentPlans.summary(record,describeChange);
      $("agentSteps").append(panel);
    }
    $("agentApply").lastChild.textContent=record?"批准后台执行":"确认执行";
    $("agentReject").textContent=record?"拒绝计划":"放弃计划";
    $("agentActions").hidden=false;
    $("agentLog").scrollTop=$("agentRequest").offsetTop-12;
    status("待确认 · "+steps.length+" 步");
  }
  async function manualCopy(row,changes) {
    if (pending || proposal) return;
    agentSources.select(row,"copy");
    const before=identity(), token=++generation, request="新建对照 · "+row.title;
    busy(true);
    nextTurn(request);
    try {
      const copy=await agentSources.copy(row,changes);
      if (token!==generation) return;
      checkIdentity(before);
      propose(before,await prepare([],copy),request);
    } catch(e) {
      if (token===generation) { answer(e.message,"failed"); status("未创建副本","failed"); }
    } finally {
      if (token===generation) busy(false);
    }
  }
  async function modelProposal(group,request,token,before,choice) {
    const payload={project:state.projectId, request, version:settings.version, mode:"plan",scope:"normal",
      stream:$("agentStream").checked, modeling:agentModeling.context(group),
      source:{case_id:state.caseId ?? null,revision_id:state.revision_id ?? null}};
    if (choice) payload.selection=choice.selection;
    const preview=await api("agent/context/preview",payload);
    if (token!==generation) return;
    checkIdentity(before);
    const approved=await confirmContext(preview);
    if (token!==generation) return;
    if (!approved) {
      answer("已取消发送，草稿未修改。");
      return status(sentContext ? "未发送建模摘要" : "未请求模型");
    }
    checkIdentity(before);
    sentContext=preview.outbound;
    previewContext();
    const {turn_id}=await api("agent/turns",{snapshot_id:preview.snapshot_id,request_id:crypto.randomUUID()});
    const result=await followTurn(turn_id,token,before);
    if (token!==generation) return;
    checkIdentity(before);
    if (result.state!=="completed") throw Error(result.error || "建模规划未完成");
    if (!result.plan) {
      answer(result.text || "请补充目标与单位。");
      return status("需要澄清");
    }
    const [step]=result.plan.steps;
    const variant=group==="case" && ["case.list","case.save_as"].includes(step.tool);
    if (result.plan.steps.length!==1 || !sentContext.available_tools.includes(step.tool) ||
        !(variant || agentModeling.handles(step.tool))) throw Error("建模操作超出范围");
    // Reuse the same action preview and approval path as a direct command. Never re-query the model.
    const local=choice ? await agentProjects.prepare(request,"normal",agentThreads.recentProject,false,null,turn_id) :
      await agentProjects.prepare(variant ? request : step.arguments.command,"normal",agentThreads.recentProject);
    if (token!==generation) return;
    checkIdentity(before);
    if (variant && step.tool==="case.list" && local.answer) {
      $("agentEvidence").textContent="已核对工程内的保存版本";
      $("agentInput").value="";
      answer(local.answer);
      return status("只读核对完成");
    }
    if (local.step?.tool!==step.tool) throw Error(local.question || "建模目标已变化，请重新核对。");
    $("agentEvidence").textContent="模型建模提议 · "+(choice || variant ? request : step.arguments.command);
    propose(before,[local.step],request,turn_id);
  }
  async function chooseTool(request,mode,token,before,question,continuation) {
    const project=agentTasks.current?.project_id || state.projectId || null;
    const task=agentTaskCommands.current() || null;
    const screen=agentTasks.attached?"task":!project?"workspace":state.result?(state.tab==="compare"?"compare":"result"):
      state.draft && !state.modeling?"draft":"blank";
    const working=screen==="draft" && !task && !question ? agentThreads.working() : undefined;
    const subject=screen==="draft" && !task && !question ? agentThreads.subject() : undefined;
    const issue=!task && !question && screen!=="task" ? agentThreads.issue() : undefined;
    const check=()=>{
      if (token!==generation || task!==(agentTaskCommands.current() || null)) throw Error("任务已变化，请重新提问");
      if (working && agentThreads.working()!==working) throw Error("会话计算已变化，请重新提问。");
      if (subject && agentThreads.subject()!==subject) throw Error("草稿对象已变化，请重新提问。");
      checkIdentity(before);
    };
    const preview=await api("agent/routing/preview",{project,request,mode,screen,version:settings.version,task_id:task,question,working,continuation,
      subject,issue,previous:working ? agentThreads.previous : undefined,
      blank_active:screen==="blank" ? !!state.modeling : undefined});
    check();
    if (!await confirmContext({...preview,routing:true})) return null;
    check();
    sentContext=preview.outbound;
    previewContext();
    const started=performance.now();
    status("模型正在选择工具 · 未执行");
    const elapsed=setInterval(()=>{
      if (token===generation) status("正在等模型回复 · "+Math.floor((performance.now()-started)/1000)+" 秒 · 未执行");
    },1000);
    let choice;
    try {
      choice=await api("agent/routing/select",{project,preview_id:preview.preview_id,plan_digest:preview.plan_digest});
    } finally {
      clearInterval(elapsed);
    }
    check();
    if (question) {
      if (choice.reply && !choice.selection) return choice.reply;
      if (choice.clarify) return null;
      throw Error("补充回答无效，未执行操作。");
    }
    if (choice.expanded && preview.extensions?.[choice.expanded]) {
      sentContext={...sentContext,additional_tools:preview.extensions[choice.expanded]};
      previewContext();
    }
    if (choice.tool==="error.explain" && choice.adapter==="explanation" &&
        typeof choice.text==="string" && !choice.selection) return choice;
    if (!choice.denied && !choice.clarify && (!choice.selection || !choice.adapter || !choice.tool))
      throw Error("模型选择无效，未执行操作。");
    return choice;
  }
  async function guideCase(token,before,seed={},resume=false) {
    const epoch=draftEpoch;
    const check=()=>{
      if (token!==generation || draftEpoch!==epoch || state.busy || state.monitor || agentTasks.attached ||
          document.querySelector("dialog[open]")) throw Error("工作台已变化，请重新开始新建工况。");
      checkIdentity(before);
    };
    check();
    $("agentEvidence").textContent="新建工况 · 本地引导";
    const interpret=settings?.configured && settings.model_routing && !compatibilityMode() &&
      $("agentScope").value==="normal" ? async(slot,title,text)=>{
        check();
        answer(title);
        nextTurn(text);
        const reply=await chooseTool(text,"plan",token,before,slot);
        check();
        $("agentEvidence").textContent="新建工况 · 接续回答";
        return reply;
      } : null;
    const result=await agentCaseGuide({decision,confirmChange,check,seed,resume,interpret});
    if (token!==generation) return;
    if (result.applied) { undo=null; unfinishedReview=null; }
    answer(result.message);
    status(result.applied?"草稿已就绪 · 未保存":"已取消引导");
    sync();
  }
  async function plan(mode="plan") {
    if (replyToQuestion) return replyToQuestion();
    if (proposal || pending || !settings) return;
    const recovering = agentTasks.attached;
    if (recovering && (!agentTasks.current || mode!==(agentTasks.managing?"plan":"answer"))) return;
    const utterance = $("agentInput").value.trim();
    if (!utterance) return status("请输入操作需求","failed");
    const follow=clearFollowUp();
    const request=follow ? follow.request+"\n"+utterance : utterance;
    const scope=$("agentScope").value;
    let trial=scope.startsWith("pilot");
    let reading=scope==="pilot-read";
    if (trial && (scope==="pilot-closed" || !settings.pilot || !state.projectId || recovering || agentSources.selected ||
        agentMentions.assessment || (scope!=="pilot-skill" && agentMentions.references().mentions) ||
        Object.keys(agentMemory.references()).some(k=>!reading || k!=="memories")))
      return status("请核对操作范围及所选引用，未执行操作","failed");
    if (reading) mode="answer";
    const compatibility=compatibilityMode();
    const routed=settings.model_routing && !compatibility;
    const autonomous=routed && ["normal","pilot","answer"].includes(scope) &&
      !agentSources.selected && !agentMentions.assessment &&
      !agentMentions.references().mentions && !Object.keys(agentMemory.references()).length;
    const lookup = !routed && !trial && !recovering && !agentSources.selected && !agentMentions.assessment &&
      !agentMentions.references().mentions && capabilityQuestion(request);
    let filing = !routed && !recovering && settings.file_commands===1 && settings.configured && mode==="plan" &&
      $("agentScope").value==="normal" && !agentSources.selected && !agentMentions.assessment &&
      !agentMentions.references().mentions && agentFiles.matches(request);
    let viewing = !routed && !filing && !recovering && settings.view_commands===1 && mode==="plan" &&
      $("agentScope").value==="normal" && !agentSources.selected && !agentMentions.assessment &&
      !agentMentions.references().mentions && agentView.matches(request);
    const preflight = mode==="plan" && settings.operation_guard===1;
    let batchRequest=false;
    const token = ++generation, editorEpoch = draftEpoch;
    let before=identity(), runInput;
    const previousList = memory.listTurn;
    busy(true);
    nextTurn(utterance);
    status(mode==="answer" ? "正在准备回答" : "正在生成计划");
    try {
      if (follow) {
        if (!autonomous || follow.mode!==mode || follow.scope!==scope || recovering ||
            editorEpoch!==follow.epoch || follow.version!==settings.version)
          throw Error("原问题对应的工况或模式已变化，请重新说明操作。");
        checkIdentity(follow.before);
      }
      if (lookup) {
        const result=await api("agent/capabilities",{request});
        if (token!==generation) return;
        if (result.handled || !settings.configured || viewing) {
          $("agentInput").value="";
          $("agentEvidence").textContent="软件能力核对 · "+(result.capability?.source || "公开目录");
          answer(result.answer);
          return status("只读核对 · 未执行操作");
        }
      }
      if (preflight) {
        const check={request};
        if (compatibility) check.compatibility=true;
        if (state.draft && !recovering && !agentSources.selected && !state.result)
          check.route=route(state.draft);
        const decision=await api("agent/operations/check",check);
        if (token!==generation) return;
        if (decision.version!==1 || typeof decision.blocked!=="boolean")
          throw Error("无法核对操作范围，请刷新工作台后重试。");
        if (decision.blocked) {
          if (autonomous) await agentThreads.setIssue("blocked");
          if (token!==generation) return;
          $("agentInput").value="";
          $("agentEvidence").textContent="操作核对 · "+[...new Set(decision.issues.map(i=>i.source))].join("、");
          answer(decision.answer);
          return status("未执行 · 仅提供建议");
        }
        verificationNotice=decision.notice;
        batchRequest=!!decision.batch;
      }
      let choice=null;
      if (autonomous) {
        if (!settings.configured) throw Error("本轮需要已配置的模型来选择工具，未执行操作。");
        choice=await chooseTool(utterance,mode,token,before,undefined,follow?.continuation);
        if (token!==generation) return;
        if (editorEpoch!==draftEpoch) throw Error("草稿已修改，请重新提出操作。");
        if (choice?.denied) {
          await agentThreads.setIssue("permission");
          if (token!==generation) return;
          $("agentEvidence").textContent="工程权限核对";
          answer(choice.message);
          return status("权限不足 · 未执行操作");
        }
        if (!choice || choice.clarify) {
          $("agentInput").value="";
          if (choice?.continuation && !recovering) {
            followUp={continuation:choice.continuation,request,before,mode,scope,epoch:editorEpoch,version:settings.version};
            $("agentEndQuestion").hidden=false;
            answer(choice.question);
            return status("等待补充 · 未执行操作");
          }
          answer(choice?(choice.question || "你想了解操作步骤，还是让我代为操作？请说明要处理的工况或结果。"):"已取消发送。");
          return status("未执行操作");
        }
        $("agentEvidence").textContent="模型选择 · "+choice.tool;
        if (choice.adapter==="explanation") {
          $("agentInput").value="";
          $("agentEvidence").textContent="异常说明 · 本地核对";
          answer(choice.text);
          return status("只读解释 · 未修改或重试");
        }
        await agentThreads.setIssue(null);
        if (token!==generation) return;
        checkIdentity(before);
        if (choice.adapter==="guide" && choice.tool==="case.guide" && !state.projectId) {
          const {guide}=await api("agent/case-guide/preview",{project:null,request,selection:choice.selection});
          if (token!==generation) return;
          $("agentInput").value="";
          return await guideCase(token,before,guide);
        }
        if (choice.tool==="run_solver" && (state.draftDirty || choice.run_source==="history")) {
          runInput=await resolveRunInput(choice,request,()=>{
            if (token!==generation || draftEpoch!==editorEpoch) throw Error("草稿已变化，请重新核对。");
            checkIdentity(before);
          });
          if (token!==generation) return;
          if (!runInput) {
            answer("已取消选择，未提交计算。");
            return status("已取消");
          }
          if (runInput.savedNow) {
            before=identity();
            undo=null;
          }
        }
        if (choice.adapter==="editor") {
          const payload={project:state.projectId,request,mode,version:settings.version};
          const preview=await api("agent/editor/preview",{...payload,selection:choice.selection});
          if (token!==generation) return;
          checkIdentity(before);
          if (preview.tool!==choice.tool || !preview.recheck || draftEpoch!==editorEpoch)
            throw Error("编辑上下文已变化，请重新预览。");
          const {text,pickGrid,fieldPaths}=agentEditor.prepare(preview.tool,preview.arguments);
          proposal={editor:{preview,payload,text,pickGrid,fieldPaths,epoch:editorEpoch},before,request,steps:[]};
          $("agentApply").lastChild.textContent=pickGrid?"选择地形文件":choice.tool==="editor.screen"?"切换视图":"确认修改草稿";
          $("agentReject").textContent="放弃操作";
          $("agentActions").hidden=false;
          status("待确认 · 仅当前页面");
          return answer(text);
        }
        if (choice.adapter==="linked_result") {
          const ref=agentThreads.working();
          if (!ref) throw Error("请先确认要分析的计算。");
          const result=await api("agent/context/linked-result",{project:state.projectId,request,mode,selection:choice.selection});
          if (token!==generation || ref!==agentThreads.working()) return;
          checkIdentity(before);
          $("agentEvidence").textContent=result.run_id ?
            "会话计算 · 版本 "+short(result.revision_id)+" · 运行 "+short(result.run_id) : "会话计算 · 后台计划";
          answer(result.text);
          return status("只读核对 · 未修改或重算");
        }
        if (choice.adapter==="result_review") {
          const ref=resultRef();
          if (!ref) throw Error("请打开当前工程中的一份已完成结果。");
          const check=()=>{
            if (token!==generation || resultRef()?.run_id!==ref.run_id) throw Error("运行已变化，请重新核对。");
            checkIdentity(before);
          };
          const preview=await api("agent/result-review/preview",{...ref,request,mode,
            version:settings.version,selection:choice.selection});
          check();
          if (preview.study) {
            $("agentEvidence").textContent="运行 "+short(ref.run_id)+" · "+choice.tool;
            answer(preview.study.text);
            if (preview.study.offer) showOffer(preview.study.offer,ref,token);
            if (preview.study.existing || preview.study.followup || preview.study.download || preview.study.choices?.length)
              showContinuation(preview.study,ref,token);
            return status("已核对保存记录 · 未修改或重算");
          }
          if (preview.verification) {
            $("agentEvidence").textContent="运行 "+short(ref.run_id)+" · 基于已保存版本";
            answer(preview.verification.text);
            if (preview.offer) showOffer(preview.offer,ref,token);
            if (followReply) $("agentLog").scrollTop=$("agentRequest").offsetTop-12;
            return status("验证建议 · 未修改或提交计算");
          }
          if (!await confirmContext({...preview,resultReview:true})) {
            check();
            answer("已取消发送诊断摘要，仍可查看本地结果复核。");
            return status("未执行操作");
          }
          check();
          status("正在选择优先复核项");
          const report=await api("agent/result-review/analyze",{project:ref.project,
            preview_id:preview.preview_id,plan_digest:preview.plan_digest});
          check();
          $("agentEvidence").textContent="运行 "+short(ref.run_id)+" · 已保存时程";
          answer(report.text);
          return status("已只读复核 · 未修改或重算");
        }
        filing=choice.adapter==="file";
        viewing=choice.adapter==="view";
        reading=choice.adapter==="read";
        trial=reading || choice.adapter==="operation";
        if (reading || choice.adapter==="answer") mode="answer";
        batchRequest=false;
      }
      if (filing && !batchRequest) {
        status("正在核对文件操作");
        const result=await agentFiles.prepare(request,confirmContext,()=>{
          if (token!==generation) throw Error("本轮已结束");
          checkIdentity(before);
        },choice);
        if (token!==generation) return;
        if (!result) {
          status("未执行文件操作");
          return answer("已取消发送，未读取或下载文件。");
        }
        $("agentInput").value="";
        $("agentEvidence").textContent="文件操作 · 仅当前工作台";
        proposal={fileCommand:result,request,steps:[]};
        $("agentApply").lastChild.textContent=result.importing?"选择文件":"确认下载";
        $("agentReject").textContent="放弃操作";
        $("agentActions").hidden=false;
        status("文件操作待确认");
        return answer(result.text);
      }
      if (!recovering && !viewing && choice?.tool!=="project.create" && state.playing) { pause(); render(); }
      if (viewing && !batchRequest) {
        status("正在核对视图");
        const result=await agentView.prepare(request,confirmContext,()=>{
          if (token!==generation) throw Error("本轮已结束");
        },choice);
        if (token!==generation) return;
        if (!result) {
          status("未改变视图");
          return answer("已取消发送，未执行视图操作。");
        }
        $("agentInput").value="";
        if (choice?.tool==="get_result") {
          const message=await agentView.execute(result,read);
          if (token!==generation) return;
          $("agentEvidence").textContent="当前回放帧 · 只读";
          answer(message);
          return status("读取完成 · 未修改结果");
        }
        $("agentEvidence").textContent="三维视图与回放 · 仅当前页面";
        proposal={viewCommand:result,request,steps:[]};
        $("agentApply").lastChild.textContent="应用视图";
        $("agentReject").textContent="放弃操作";
        $("agentActions").hidden=false;
        status("待确认 · 不修改工况");
        return answer(result.text);
      }
      if (choice ? choice.adapter==="task" : settings.task_commands===1 && state.taskHistory && (scope==="pilot-task" ||
          (!routed && !trial && agentTaskCommands.matches(request) && (mode==="answer" || scope==="normal"))) &&
          !agentSources.selected && !agentMentions.assessment && !agentMentions.references().mentions) {
        status("正在核对任务");
        const result=await agentTaskCommands.prepare(request,mode,confirmContext,()=>{
          if (token!==generation) throw Error("本轮已结束");
        },scope==="pilot-task",choice);
        if (token!==generation) return;
        $("agentInput").value="";
        $("agentEvidence").textContent="计算任务 · 工作台记录";
        if (result.issue && autonomous && !recovering) await agentThreads.setIssue(result.issue);
        if (token!==generation) return;
        if (result.control) {
          proposal={taskCommand:result,request,steps:[],pilot:trial || !!choice};
          $("agentApply").lastChild.textContent=result.button;
          $("agentReject").textContent="放弃操作";
          $("agentActions").hidden=false;
          status("待确认 · 尚未执行");
        } else status("只读查询 · 未重复提交");
        return answer(result.text);
      }
      if (recovering && mode==="plan") throw Error("请切回任务问答或退出任务跟踪。");
      if (choice ? choice.adapter==="diagnose" : !routed && !trial && !recovering && settings.diagnostics===1 && agentDiagnostics.matches(request) &&
          (mode==="answer" || $("agentScope").value==="normal") &&
          !agentSources.selected && !agentMentions.assessment && !agentMentions.references().mentions) {
        status("正在诊断当前草稿");
        const result=await agentDiagnostics.inspect(request,mode,confirmContext,()=>{
          if (token!==generation) throw Error("本轮已结束");
          checkIdentity(before);
        },choice);
        if (token!==generation) return;
        $("agentEvidence").textContent=result.evidence || "本地输入检查";
        if (result.repair) {
          const steps=await prepare([{tool:"update_parameters",arguments:{changes:result.repair.changes}}]);
          result.check();
          agentDiagnostics.compare(result.repair,steps);
          propose(before,steps,request);
          proposal.diagnostic=result;
          $("agentApply").lastChild.textContent="确认修改草稿";
          $("agentReject").textContent="放弃修正";
        } else {
          $("agentInput").value="";
          status("诊断完成 · 未修改草稿");
        }
        return answer(result.text);
      }
      // Draft skills require normal mode; @ references are for read-only reviews.
      const previewScope=routed ? false : mode==="plan" ? $("agentScope").value==="normal" :
        !settings.configured || request.includes("预览");
      const selecting=choice ? choice.adapter==="skill" : scope==="pilot-skill" || (!routed && !trial && settings.skill_selection===1 && agentSkills.candidate(request));
      if (choice ? selecting : !recovering && settings.skill_preview===1 && (scope==="pilot-skill" || (!trial && previewScope)) &&
          !agentSources.selected && !agentMentions.assessment && (selecting || agentSkills.matches(request))) {
        const writable=mode==="plan" && (scope==="normal" || scope==="pilot-skill" || !!choice);
        const check=()=>{
          if (token!==generation) throw Error("本轮已结束");
          checkIdentity(before);
        };
        let selected=null;
        if (selecting) {
          status("正在核对可用技能");
          selected=await agentSkills.select(request,!writable,async row=>{
            const yes=await confirmContext({candidates:Object.keys(row.outbound.candidates),outbound:row.outbound});
            if (yes) status("正在选择技能 · 未执行");
            return yes;
          },check,choice);
          if (token!==generation) return;
          const source=choice || selected.model_calls?"模型选择 · 1 次请求":"本地识别";
          $("agentEvidence").textContent=source+(selected.id?" · "+selected.title+" v"+selected.version:"");
          if (selected.status!=="selected") {
            answer(selected.message);
            return status(selected.status==="guide"?"仅说明 · 未执行":selected.status==="cancelled"?"已取消":"需要澄清 · 未执行");
          }
        }
        const message=await agentSkills.open(request,()=>token===generation,"review-mesh",(summary,effect)=>{
          if (token!==generation) return;
          answer(summary);
          status(effect==="draft"?"已更新草稿 · 未保存或计算":"只读核对完成 · 结果未发送给模型");
        },writable,selected);
        if (token!==generation) return;
        answer(selected?"已选择「"+selected.title+"」。"+message:message);
        $("agentInput").value="";
        if ($("studyPreview") && $("dialog").open) return status("后台技能 · 未提交计算");
        return status($("meshSkillValue") && $("dialog").open ? "建模预览 · 未修改草稿" : "只读预览 · 未执行");
      }
      const semantic=!!(settings.configured && settings.modeling===1 && mode==="plan" &&
        $("agentScope").value==="normal" && state.projectId && !state.result && !state.busy && !state.monitor);
      if (choice?.adapter==="modeling") return await modelProposal(choice.tool.split(".")[0],request,token,before,choice);
      if (choice ? choice.adapter==="project" : !routed && !trial && !recovering && settings.project_actions===1 && (agentProjects.mayMatch(request) || semantic) &&
          !agentSources.selected && !agentMentions.assessment && !agentMentions.references().mentions) {
        const scope=mode==="answer" ? "answer" : $("agentScope").value;
        const local=await agentProjects.prepare(request,choice && mode==="plan"?"normal":scope,agentThreads.recentProject,semantic,choice);
        if (token!==generation) return;
        checkIdentity(before);
        if (local.modeling) return await modelProposal(local.modeling,request,token,before);
        if (!local.unmatched) {
          $("agentEvidence").textContent="工作台 · 工程与工况 · 本地核对";
          if (local.step) return propose(before,[local.step],request);
          $("agentInput").value="";
          if (choice?.tool==="draft.blank" && local.guide)
            return await guideCase(token,before,local.guide);
          if (local.subject) {
            agentThreads.rememberSubject(local.subject.fields,local.subject.section);
            await agentThreads.checkpoint();
            if (token!==generation) return;
          }
          answer(local.answer || local.question);
          return status(local.answer ? "回复完成" : "需要澄清");
        }
      }
      if (choice && !["read","answer","operation"].includes(choice.adapter)) throw Error("工具未能核对参数，未执行操作。");
      if (!settings.configured) throw Error("请先配置模型，或使用明确的工程与工况指令。");
      if (!choice && trial && !["pilot","pilot-read"].includes(scope)) throw Error("助手入口不可用，未执行操作");
      const defer = !routed && !trial && settings.extensions && settings.software_questions;
      const ctx = recovering || defer || reading || choice?.adapter==="answer" ? null : runInput?.context || await context();
      if (token !== generation) return;
      if (!recovering) checkIdentity(before);
      let reply, copy, turnId;
      if (settings.extensions) {
        let payload=trial ? {request,project:state.projectId,version:settings.version,stream:$("agentStream").checked} :
          previewRequest(request,ctx,mode);
        if (choice?.adapter==="answer") {
          payload={request,mode,version:settings.version,stream:$("agentStream").checked,scope:"normal",
            project:state.projectId || null,context:null,retrieval:!!settings.retrieval,source_view:settings.source_view===1?1:0};
        }
        if (choice) payload.selection=choice.selection;
        const runId=state.result && state.record?.run_id;
        if (reading) {
          if (!state.caseId) throw Error("请打开已保存工况");
          if (runId && state.record.case_id!==state.caseId) throw Error("请先打开该结果对应的工况");
          payload.case_id=state.caseId;
          if (runId) payload.run_id=runId;
          Object.assign(payload,agentMemory.references());
        } else if (trial) {
          payload.context=ctx;
          if (state.caseId && state.revision_id) payload.base=runInput?.base || {case_id:state.caseId,revision_id:state.revision_id};
        }
        const pendingReview=unfinishedReview?.project===state.projectId && unfinishedReview?.run===runId ?
          unfinishedReview : null;
        if (defer && "context" in payload) {
          payload.defer_context=true;
          if (settings.batch_plans && !state.draftDirty && state.revision_id && !state.busy)
            payload.batch_base={case_id:state.caseId,revision_id:state.revision_id};
          if (settings.retrieval) payload.retrieval=true;
          if (settings.source_view===1 && payload.retrieval) payload.source_view=1;
          if (previousList) payload.previous_turn=previousList;
          if (settings.workflow && payload.scope==="normal" && !payload.reference && !payload.mentions &&
              !payload.memories && !payload.page_notes && !payload.recall && !payload.goal) {
            payload.workflow={pending:!!pendingReview};
            if (runId && state.record.revision_id && !state.loadedResultMeta.stale)
              payload.workflow.run={kind:"run",case_id:state.record.case_id,revision_id:state.record.revision_id,run_id:runId};
          }
        }
        let preview=await api(reading?"agent/read-only/preview":trial?"agent/pilot/preview":"agent/context/preview",payload);
        if (token!==generation) return;
        if (preview.resume_review && pendingReview) {
          checkIdentity(before);
          payload.request=pendingReview.request;
          payload.workflow.pending=false;
          preview=await api("agent/context/preview",payload);
        }
        if (token!==generation) return;
        if (preview.choices) {
          checkIdentity(before);
          const choice=await chooseRecord(preview);
          if (token!==generation) return;
          if (!choice) { answer("已取消选择"); return status(sentContext ? "未发送记录" : "未请求模型"); }
          checkIdentity(before);
          payload.workflow.choice=choice;
          preview=await api("agent/context/preview",payload);
        }
        if (token!==generation) return;
        if (preview.notice) {
          checkIdentity(before);
          answer(preview.notice);
          return status(sentContext ? "未执行操作" : "未请求模型 · 未执行操作");
        }
        if (defer && preview.needs_context) {
          checkIdentity(before);
          delete payload.workflow;
          delete payload.batch_base;
          delete payload.defer_context;
          delete payload.retrieval;
          delete payload.source_view;
          delete payload.previous_turn;
          payload.context=await context();
          if (token!==generation) return;
          checkIdentity(before);
          preview=await api("agent/context/preview",payload);
        }
        if (token!==generation) return;
        if (!recovering) checkIdentity(before);
        if (preview.outbound.phase==="问答" || preview.task) mode="answer";
        if (trial) $("agentEvidence").textContent=reading?"只读自主查询":"模型选工具 · 等待核对";
        else $("agentEvidence").innerHTML=agentSources.evidence(preview,labels);
        const localEdit = trial && (choice?.tool==="update_parameters" && preview.structured_changes ||
          choice?.tool==="run_solver" && choice.run_source);
        if (!localEdit && (choice || trial || preview.batch || preview.retrieval || preview.review || preview.reference || preview.memories || preview.recall || preview.page_notes || preview.mentions || preview.task)) {
          if (preview.task) $("agentEvidence").textContent = "任务 "+preview.task.task_id.slice(0,8)+" · 只读快照";
          if (preview.linked) $("agentEvidence").insertAdjacentHTML("afterbegin",linkedOrigins(preview));
          else if (preview.mentions || preview.review) $("agentEvidence").insertAdjacentHTML("afterbegin",agentMentions.evidence());
          if (preview.reference) $("agentEvidence").prepend((preview.copy?"新建基准：":"仅参考：")+preview.reference.title);
          const approved=await confirmContext(preview);
          if (token!==generation) return;
          if (!approved) {
            if (preview.linked && preview.review)
              unfinishedReview={project:state.projectId,run:runId,request:payload.request};
            answer("已取消发送"); return status(sentContext ? "未发送补充内容" : "未请求模型");
          }
          if (!recovering) checkIdentity(before);
          if (preview.linked && preview.task) agentTasks.attach(preview.task.task_id);
        }
        if (!localEdit) sentContext=preview.outbound;
        agentMemory.clear();
        agentRecall.clear();
        previewContext();
        const created=await api("agent/turns",{snapshot_id:preview.snapshot_id,request_id:crypto.randomUUID()});
        if (token!==generation) return;
        turnId=created.turn_id;
        agentMentions.clear();
        if (preview.source_view) {
          savedTurn(turnId);
          $("agentEvidence").replaceChildren();
          agentSources.trace({initial:preview.outbound.basis.knowledge?.length || 0,mode:preview.search_mode,steps:[]});
          answer("正在核对资料…");
        }
        const completed=await followTurn(turnId,token,before,!!preview.retrieval && publicRequest(preview));
        if (token!==generation) return;
        if (completed.research) {
          const {decisions,queries,cards}=completed.research;
          sentContext={...sentContext,supplementary_evidence:cards};
          previewContext();
          if (!completed.source_view) $("agentEvidence").insertAdjacentHTML("beforeend",'<small>资料核对 · '+decisions+' 次决策 · '+
            queries+' 次查询</small>'+agentSources.knowledge(cards));
        }
        if (completed.state!=="completed") {
          savedTurn(null);
          if (autonomous && completed.state==="failed") await agentThreads.setIssue("preview");
          if (token!==generation) return;
          if (completed.source_view) agentSources.trace(completed.source_view);
          answer((completed.text?completed.text+"\n（回复不完整）\n":"")+completed.error,"failed");
          return status(completed.error || "生成已停止","failed");
        }
        if (completed.read_loop) $("agentEvidence").textContent="只读查询 · "+completed.read_loop.steps.map(s=>s.tool).join(" → ");
        if (completed.pilot) $("agentEvidence").textContent="模型选择 · "+completed.pilot.tool;
        if (trial && !completed.plan) return showReply(completed);
        if (!trial && settings.memory && !recovering && !preview.batch) agentMemory.record(turnId);
        if (preview.batch && completed.plan) {
          const batch=await api("agent/turns/"+turnId+"/batch",{});
          if (token!==generation) return;
          checkIdentity(before);
          const scan=batch.mode==="scan";
          const note=scan ? "以 "+preview.batch[0].name+" · "+short(batch.sources[0].revision_id)+" 为基准，另建扫描工程" :
            "按已保存版本新增运行，不替换原结果";
          const step={tool:"run_batch",note};
          propose(before,[step],request,turnId);
          proposal.pilot=trial;
          proposal.batch=batch;
          batch.study?.phases.forEach((text,i)=>{
            const line=document.createElement("small");
            line.textContent=(i+1)+". "+text;
            step.row.append(line);
          });
          batch.rows.forEach((row,i)=>{
            const line=document.createElement("small");
            line.textContent=(scan ? row.name : (i+1)+". "+row.name+" · "+short(row.revision_id))+
              (row.note ? " · "+row.note : "");
            step.row.append(line);
          });
          $("agentApply").lastChild.textContent="批准计算 "+batch.rows.length+" 组";
          if (batch.study) step.row.scrollIntoView({block:"start"});
          return status("待确认 · "+batch.rows.length+" 组");
        }
        if (mode==="answer") {
          if (preview.linked && preview.review) unfinishedReview=null;
          if (defer && preview.skills.some(s=>s.id==="element-selection")) memory.listTurn=turnId;
          if (settings.memory && !recovering) remember({request,answer:true});
          $("agentInput").value="";
          return showReply(completed);
        }
        reply=completed.plan || {question:completed.text};
        if (reply.steps && preview.copy) {
          copy=await agentSources.copy(preview.reference,reply.steps[0].arguments.changes || {});
          if (copy.preview.candidate_digest!==reply.candidate_digest) throw Error("副本输入已变化");
        }
      } else {
        reply=await api("agent/plan",{request,context:ctx,version:settings.version});
      }
      if (token !== generation) return;
      checkIdentity(before);
      if (reply.question) {
        remember({request,question:reply.question});
        $("agentInput").value = "";
        answer(reply.question);
        return status("需要澄清");
      }
      const steps = await prepare(reply.steps,copy,runInput);
      if (sentContext?.available_tools) {
        const allowed = sentContext.available_tools;
        if (steps.some(s=>s.tool!=="show_model" && !allowed.includes(s.copy?"save_case":s.tool)))
          throw Error("实际步骤超出本轮授权，请重新规划");
      }
      if (token !== generation) return;
      checkIdentity(before);
      let record;
      if (settings.background) {
        record=await agentPlans.bind(turnId,copy,steps,()=>{
          if (token!==generation) throw Error("规划已取消");
          checkIdentity(before);
        },runInput?.base,chooseRecord);
      }
      if (token!==generation) return;
      checkIdentity(before);
      if (runInput && !record) throw Error("没有生成后台审批记录，不执行计算。");
      propose(before,steps,request,turnId,record);
      if (runInput) proposal.inputEpoch=draftEpoch;
      proposal.pilot=trial;
      if (record?.recipe?.goal) {
        $("agentScope").value="normal";
        modeChanged();
      }
    } catch (e) {
      if (token===generation && autonomous && !recovering && editorEpoch===draftEpoch &&
          identity().every((x,i)=>x===before[i])) {
        const issue=e.issue || ({403:"permission",409:"stale"})[e.httpStatus] || "preview";
        await agentThreads.setIssue(issue);
      }
      if (token === generation) { answer(e.message,"failed"); status("请求失败","failed"); }
    } finally {
      if (token === generation) { live=null; $("agentStop").hidden=true; busy(false); }
    }
  }
  async function showDecision(record) {
    if (proposal?.record?.plan_id===record.plan_id) discardPlan();
    if (record.decision==="approve") {
      const token=generation;
      agentThreads.approved(record);
      if (record.recipe.runs) await agentThreads.checkpoint();
      if (token!==generation) return;
      $("agentSteps").replaceChildren();
      $("agentAnswer").hidden=true;
      agentPlans.inline(record,describeChange);
      status("后台计划");
      busy(false);
      return;
    }
    status(agentPlans.text(record), "ok");
    answer("计划 "+short(record.plan_id)+" · "+agentPlans.text(record)+
      (record.decision==="approve"?"，可在「我的后台计划」查看任务与结果。":""),"ok");
    busy(false);
  }
  async function decide(choice) {
    const selected=proposal;
    if (!selected?.record || pending) return;
    busy(true);
    try {
      if (choice==="approve") {
        checkIdentity(selected.before);
        if (selected.inputEpoch!=null && selected.inputEpoch!==draftEpoch)
          throw Error("草稿已变化，请重新核对运行版本。");
      }
      const row=await agentPlans.decide(selected.record,choice);
      if (selected===proposal) await showDecision(row);
    } catch(e) {
      if (selected!==proposal) return;
      await agentThreads.setIssue("confirmation");
      if (selected!==proposal) return;
      status("请核对后台计划","failed");
      answer(e.message,"failed");
    } finally { busy(false); }
  }
  async function submitApprovedBatch(selected) {
    const expected=selected.batch;
    try {
      return await api("agent/turns/"+selected.turnId+"/batch",{confirmed:true,digest:expected.digest});
    } catch (error) {
      if (!state.taskHistory || (error.httpStatus && error.httpStatus<500)) throw error;
      // The plan may be gone after restart. Resolve its durable receipt using GET only.
      const key="agent-"+selected.turnId;
      try {
        const task=await api("task-requests/"+key);
        if (task.client_request_id===key && task.batch_id && task.task_id && task.kind===expected.mode) {
          const batch=await api("batches/"+task.batch_id);
          if (batch.batch_id===task.batch_id && batch.task_id===task.task_id && batch.mode===expected.mode &&
              batch.rows.length===expected.rows.length && batch.sources.length===expected.sources.length &&
              batch.sources.every((s,i)=>s.case_id===expected.sources[i].case_id &&
                s.revision_id===expected.sources[i].revision_id)) return batch;
        }
      } catch { /* Ambiguous: leave a lookup key without submitting again. */ }
      throw Error("批次回执待核对，未自动重算。请求号："+key);
    }
  }
  async function applyBatch(selected) {
    const token=generation, project=state.projectId;
    const active=()=>token===generation && state.projectId===project;
    busy(true);
    status("正在核对批次");
    try {
      checkIdentity(selected.before);
      const batch=await submitApprovedBatch(selected);
      if (!active()) return;
      discardPlan();
      const row=selected.steps[0].row;
      const details=document.createElement("button");
      details.className="border";
      details.innerHTML=icon("List")+"批次详情";
      details.onclick=()=>safe(()=>openBatch(batch.batch_id));
      row.append(details);
      icons();
      details.scrollIntoView({block:"nearest"});
      watchBatch(batch,(item,done)=>{
        if (!active()) return;
        if (!item) return status("进度中断，请查看批次详情","failed");
        if (inFlight(item)) return status("计算中 · "+done+"/"+item.rows.length);
        const label="批次"+(statuses[item.status] || item.status);
        const action=document.createElement("button");
        action.className="border";
        action.hidden=true;
        row.append(action);
        async function fetchReport() {
          if (!active()) return;
          action.disabled=true;
          status("正在核对输出");
          try {
            const report=await readBatchReport(item.batch_id);
            if (!active()) return;
            action.id="agentBatchReport";
            action.innerHTML=icon("Download")+"分析报告";
            action.onclick=()=>exportBatchReport(report);
            const metrics=selected.batch.study?.metrics;
            const observations=metrics ? report.rows.map(r=>{
              if (r.issue) return r.name+"："+r.issue;
              const fields={
                peak:"缆口峰值 "+r.peak+" N（"+r.peak_s+" s）",
                edge_peak:r.edge_peak==null ? "单元峰值缺项" : "单元峰值 "+r.edge_peak+" N（"+r.edge_peak_s+" s）",
                final:"末帧缆口张力 "+r.final+" N",
                tip_z:"末端 Z "+r.tip_z+" m",
                tip_xyz:"末端 XYZ ("+[r.tip_x,r.tip_y,r.tip_z].join(", ")+") m"
              };
              return r.name+"："+metrics.map(key=>fields[key]).join("，");
            }) : [];
            answer([report.summary,...observations,report.diagnosis].filter(Boolean).join("\n"));
            status(label+" · 报告已生成");
          } catch {
            if (!active()) return;
            action.id="agentRetryReport";
            action.innerHTML=icon("RefreshCw")+"重取报告";
            action.onclick=fetchReport;
            status(label+" · 未取得报告，不会重新计算","failed");
          } finally {
            action.disabled=false;
            action.hidden=false;
            icons();
            if (active() && (followReply || details.getBoundingClientRect().top < $("agentLog").getBoundingClientRect().bottom))
              $("agentLog").scrollTop=$("agentLog").scrollHeight;
          }
        }
        fetchReport();
      });
    } catch(e) {
      if (active()) {
        answer(e.message+"。请先核对批次记录。","failed");
        status("批次未确认","failed");
      }
    } finally {
      if (active()) busy(false);
    }
  }
  async function apply() {
    const selected = proposal;
    if (!selected || pending) return;
    if (selected.batch) return applyBatch(selected);
    if (selected.record) return decide("approve");
    discardPlan();
    busy(true);
    status("正在核对计划");
    const token = generation, running = selected.steps.some(s => s.tool === "run_solver");
    try {
      if (selected.editor?.pickGrid) {
        const edit=selected.editor;
        const check=()=>{
          if (token!==generation || draftEpoch!==edit.epoch) throw Error("预览已过期，请重新确认。");
          checkIdentity(selected.before);
        };
        check();
        const grid=await new Promise((finish,fail)=>upload(bottom+".grid_path",edit.payload.project,null,check,
          {accept:".txt,.csv,.dat,.grid",previewOnly:true,finish,fail}));
        check();
        if (!grid) {
          status("已取消");
          return answer("未选择地形文件，草稿未修改。");
        }
        const {text}=agentEditor.prepare(edit.preview.tool,edit.preview.arguments,grid);
        proposal={...selected,editor:{...edit,grid,text,pickGrid:false}};
        $("agentApply").lastChild.textContent="确认修改草稿";
        $("agentActions").hidden=false;
        status("待确认 · 已校验地形");
        return answer(text);
      }
      const current = await api("agent/status");
      if (token !== generation) return;
      // A task preview can be newer than this tab after an Agent service restart.
      if (current.version !== (selected.fileCommand?.plan.version ?? selected.viewCommand?.plan.version ?? selected.taskCommand?.control.version ?? settings.version))
        throw Error("模型配置已改变，请刷新助手后重试");
      if (selected.editor) {
        await agentEditor.execute(selected.editor,()=>{
          if (token!==generation || draftEpoch!==selected.editor.epoch) throw Error("预览已过期，请重新确认。");
          checkIdentity(selected.before);
        });
        const edit=selected.editor.preview;
        if (edit.tool==="editor.solver") {
          const fields=Object.keys(edit.arguments).map(k=>k==="history_interval" ? H : "time."+k);
          if (fields.every(k=>settings.parameters.includes(k))) agentThreads.rememberSubject(fields);
        }
        undo=null;
        status("已应用","ok");
        return answer(selected.editor.preview.tool==="editor.screen"?"已切换视图。":"已更新草稿，未保存或启动计算。","ok");
      }
      if (selected.fileCommand) {
        status("正在核对权限并准备文件");
        const result=await agentFiles.execute(selected.fileCommand,()=>status("等待选择文件"),confirmChange);
        if (token!==generation) return;
        if (result.imported) {
          undo=null;
          unfinishedReview=null;
          memory=conversationDigest();
          agentMemory.reset();
          agentRecall.clear();
          agentMentions.clear();
        }
        status(result.cancelled?"已取消":result.imported?"已导入":"已请求下载","ok");
        return answer(result.text,"ok");
      }
      if (selected.viewCommand) {
        const message=await agentView.execute(selected.viewCommand,read);
        if (token!==generation) return;
        status("视图已更新","ok");
        return answer(message,"ok");
      }
      if (selected.taskCommand) {
        const message=await agentTaskCommands.execute(selected.taskCommand);
        if (token!==generation) return;
        status("请核对原任务");
        return answer(message);
      }
      if (selected.turnId) await api("agent/turns/"+selected.turnId+"/check",{});
      const projectStep=selected.steps[0];
      if (projectStep.item) {
        const check=(inAction=false)=>{
          if (token!==generation || (!inAction && state.busy) || document.querySelector("dialog[open]")) throw Error("当前操作已失效");
          checkIdentity(selected.before);
        };
        check();
        const draft = state.draft, project = state.projectId;
        projectStep.row.className="active";
        const receipt=await agentProjects.apply(projectStep,check,(message,failed=false)=>{
          if (token!==generation) return;
          answer(message || "已导入「"+state.name+"」为草稿，未保存或计算。",failed?"failed":"ok");
          status(failed?"未导入":"已导入",failed?"failed":"ok");
        },confirmChange);
        if (token!==generation) return;
        if (receipt.recent) {
          agentThreads.recentProject=receipt.recent;
          await agentThreads.checkpoint("recent");
        } else if (projectStep.tool==="project.open") await agentThreads.checkpoint("project");
        else if (projectStep.tool==="case.open") await agentThreads.checkpoint();
        if (token!==generation) return;
        if (draft!==state.draft || project!==state.projectId) {
          undo=null;
          unfinishedReview=null;
          memory=conversationDigest();
          agentMemory.reset();
          agentRecall.clear();
          agentMentions.clear();
        }
        projectStep.row.className="";
        status(receipt.waiting?"等待选择文件":"执行完成","ok");
        return answer(receipt.text,"ok");
      }
      const copy=selected.steps[0].copy;
      if (copy) {
        const checked=await agentSources.copy(copy.row,copy.edits);
        if (checked.preview.candidate_digest!==copy.preview.candidate_digest) throw Error("基准或附件已变化");
      }
      if (selected.diagnostic) await agentDiagnostics.verify(selected.diagnostic,selected.steps);
      checkIdentity(selected.before);
      const summary = await execute(selected.steps);
      if (token !== generation) return;
      if (selected.steps.length===1 && projectStep.tool==="update_parameters") {
        const fields=Object.keys(projectStep.args.changes);
        const paths=fields.filter(k=>k!=="environment.water.current.kind" || !fields.includes("environment.water.current.velocity"));
        agentThreads.rememberSubject(paths,paths.every(k=>k.startsWith("line.")) && !state.draft.line.sections ? 0 : undefined);
      }
      remember({request:selected.request,completed:true});
      status("执行完成","ok");
      if (selected.diagnostic)
        return answer("已修改草稿，可撤销。未保存、未计算。\n"+agentDiagnostics.describe(checks()),"ok");
      answer("已完成 " + selected.steps.length + " 步","ok");
      if (running) toast(summary || "计划已完成，结果已加载",true);
    } catch (e) {
      if (token !== generation) return;
      if (!agentTasks.attached) await agentThreads.setIssue("confirmation");
      if (token !== generation) return;
      const active = $("agentSteps").querySelector(".active");
      if (active) active.className = "stopped";
      status("执行已停止：" + e.message,"failed");
      answer(selected.editor || selected.fileCommand || selected.viewCommand || selected.taskCommand || selected.steps[0]?.item || selected.diagnostic ? e.message : "已停止，未执行后续步骤","failed");
      if ($("agentBody").hidden) toast(e.message);
    } finally {
      if (token === generation) { busy(false); sync(); }
    }
  }
  async function undoChange() {
    if (pending || proposal || !canUndo()) return;
    busy(true);
    try {
      if (state.result) await read("show_model");
      if (!canUndo()) throw Error("草稿已改变，无法撤销");
      await read("undo");
      undo = null;
      memory = conversationDigest();
      agentMemory.reset();
      status("已撤销草稿修改","ok");
      answer("最近一次参数修改已撤销，已保存的版本和结果保留。");
    } catch (e) {
      status(e.message,"failed");
    } finally {
      busy(false);
      sync();
    }
  }
  function close() {
    clearCheck();
    agentTasks.pause();
    agentThreads.close();
    live?.pause();
    $("agentBody").hidden = true;
    $("assistantToggle").setAttribute("aria-expanded","false");
    document.querySelector("main").classList.remove("assistantOpen");
  }
  function open() {
    if ($("assistantToggle").hidden) return;
    live?.resume();
    $("left").classList.remove("open");
    $("right").classList.remove("open");
    $("agentBody").hidden = false;
    agentTasks.resume();
    $("assistantToggle").setAttribute("aria-expanded","true");
    document.querySelector("main").classList.add("assistantOpen");
    sync();
    openCodeChat.opened();
    if (!settings && !pending) refresh();
  }
  function setup() {
    labels.set("run_batch","批量计算与分析报告");
    for (const spec of commands.list()) labels.set(spec.name,spec.label);
    $("assistantToggle").onclick = () => $("agentBody").hidden ? open() : close();
    $("agentMode").onclick = () => { $("commandPanel").close(); open(); };
    $("agentClose").onclick = close;
    const startGuide=async(kind)=>{
      if (pending || proposal || $(kind?"agentShape":"agentStartCase").hidden) return;
      const resume=!!state.modeling;
      const seed=resume ? {name:state.name,fields:{...state.modeling.values},sources:{...state.modeling.sources}} : {};
      if (kind) {
        seed.shape=kind;
        seed.fields["geometry.initial.kind"]=kind==="library"?"xyz":kind;
        seed.sources["geometry.initial.kind"]="user";
      }
      const token=++generation;
      busy(true);
      nextTurn(kind?guideShapes()[kind]:resume?"继续分步填写":"引导我新建工况");
      try { await guideCase(token,identity(),seed,resume); }
      catch (error) {
        if (token===generation) { answer(error.message,"failed"); status("引导已停止","failed"); }
      } finally { if (token===generation) busy(false); }
    };
    $("agentStartCase").onclick=()=>startGuide();
    for (const button of $("agentShape").querySelectorAll("button"))
      button.onclick=()=>startGuide(button.dataset.shape);
    $("agentEndQuestion").onclick=()=>{
      clearFollowUp();
      answer("已取消上次追问，未执行操作。");
      status("已取消");
      $("agentInput").focus();
    };
    agentThreads.setup(reset);
    agentSources.setup();
    agentTasks.setup(changed=>{
      openCodeChat.sync();
      if (changed) {
        agentPlans.inline(null);
        sentContext=null;
        agentSources.select(null);
        agentMemory.clear();
        agentRecall.clear();
        agentMentions.clear();
        modeChanged();
      }
      busy(pending);
      sync();
    });
    $("agentScope").onchange = () => {
      modeChanged();
      caseShortcut();
      if ($("agentScope").value!=="goal") return;
      const select=$("goalBudget");
      select.length=2;
      select.value="1";
      $("goalLimit").disabled=false;
      $("goalLimit").value="";
      const version=state.revision_id, token=generation;
      safe(async()=>{
        const rows=(await api("agent/plans")).items;
        if (generation!==token || state.revision_id!==version || $("agentScope").value!=="goal") return;
        for (const p of rows) {
          const r=p.receipt;
          if (r.review?.status!=="needs_approval" || r.continuation ||
              r.case_id!==state.caseId || r.revision_id!==version) continue;
          const option=new Option("续第 2 档 · "+short(r.run_id),p.plan_id);
          option.dataset.limit=p.recipe.goal.limit_N;
          select.add(option);
        }
      });
    };
    $("goalBudget").onchange=()=>{
      const prior=$("goalBudget").selectedOptions[0].dataset.limit;
      $("goalLimit").disabled=!!prior;
      if (prior) $("goalLimit").value=prior;
    };
    $("agentLog").onscroll = e => {
      const log = e.currentTarget;
      followReply = log.scrollHeight - log.clientHeight - log.scrollTop < 36;
    };
    $("agentMemory").onclick = () => safe(()=>agentMemory.open(memory));
    $("agentRecall").onclick = () => safe(()=>agentRecall.open());
    $("recallClear").onclick = agentRecall.clear;
    $("agentMention").onclick = () => safe(agentMentions.open);
    $("memoryClear").onclick = agentMemory.clear;
    $("agentRefresh").onclick = refresh;
    labels.set("reference_copy","从参考算例新建并保存");
    $("agentPlan").onclick = () => plan();
    $("agentAsk").onclick = () => plan("answer");
    $("agentStop").onclick = () => safe(async()=>{if(live) await live.stop();});
    $("agentBrowse").onclick = () => safe(()=>agentSources.browse(()=>status("已选择来源"),manualCopy));
    $("agentLibrary").onclick = () => $("agentBrowse").click();
    $("agentSkills").onclick = () => safe(()=>agentSkills.open());
    $("agentDetach").onclick = () => agentSources.select(null);
    $("agentApply").onclick = apply;
    $("agentUndo").onclick = undoChange;
    $("agentContext").ontoggle = previewContext;
    $("agentCompatibility").onchange = () => {
      updateEntryLabels();
      modeChanged();
      status(compatibilityMode()?"兼容模式 · 旧版助手":"智能模式 · 模型选工具");
    };
    $("agentPreferences").onclick = () => {
      const box = $("agentContext");
      box.hidden = !box.hidden;
      box.open = !box.hidden;
      $("agentPreferences").setAttribute("aria-expanded",String(!box.hidden));
      if (!box.hidden) box.scrollIntoView({block:"nearest"});
    };
    $("agentPlans").onclick=()=>safe(()=>agentPlans.history(describeChange,row=>{
      if (row.plan_id===proposal?.record?.plan_id) showDecision(row);
    }));
    $("agentReject").onclick = () => {
      if (proposal?.record) return decide("reject");
      if (proposal?.pilot && (proposal.turnId || proposal.taskCommand)) return safe(async()=>{
        const selected=proposal;
        busy(true);
        try {
          if (selected.taskCommand) await agentTaskCommands.discard(selected.taskCommand);
          else await api("agent/turns/"+selected.turnId+"/discard",{});
        } finally { if (proposal===selected) busy(false); }
        // Input events are intentionally ignored while a request is pending.
        // Release the decision UI only after the server discarded this ticket.
        if (proposal===selected) $("agentInput").oninput();
      });
      $("agentInput").oninput();
    };
    $("agentInput").oninput = e => {
      if (pending) return;
      discardPlan(proposal?.record?"原计划仍在「我的后台计划」中待审批":"已放弃计划");
      modeChanged();
      busy(false);
      agentRecall.input(e?.isComposing);
      if (!agentTasks.attached && !e?.isComposing && e?.data === "@" && settings?.mentions) agentMentions.trigger();
    };
    $("agentInput").onkeydown = e => {
      if (replyToQuestion && e.key==="Escape") {
        e.preventDefault();
        e.stopPropagation();
        cancelDecision?.();
        return;
      }
      if (e.key === "Enter" && !e.shiftKey && !e.isComposing) {
        e.preventDefault();
        plan($("agentScope").value==="answer" ? "answer" : "plan");
      }
    };
    for (const id of ["agentConnect","agentSettings","agentModel"])
      $(id).onclick = () => editModel(settings,configured);
    for (const button of $("agentExamples").querySelectorAll("button")) button.onclick = () => {
      $("agentInput").value = button.textContent;
      agentRecall.input(false);
      $("agentInput").focus();
    };
    reset();
  }
  function resume() {
    if (!$("openCodePanel").hidden) return;
    if (!settings && !pending && !$("assistantToggle").hidden && !state.busy && !state.monitor &&
        !state.projectId && !state.draft && agentThreads.hasPointer) open();
  }
  return {setup,sync,progress,close,reset,confirmAction,resume,describeChange};
})();
