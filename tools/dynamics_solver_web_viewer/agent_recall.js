// Suggestions stay on the workbench. Only an explicit, one-turn selection can enter a preview.
const agentRecall = (() => {
  let timer, selection, enabled = false, sequence = 0;
  const labels = {run:"计算结果",pair:"运行对照",session:"会话要点",task:"跟踪任务",baseline:"工程基准",preference:"个人偏好"};
  function query(scope) {
    const project = state.projectId || null;
    const result = state.result && state.record;
    const case_id = result?.case_id || state.caseId;
    const revision_id = result?.revision_id || state.revision_id;
    const focus = project && case_id && revision_id ? {case_id,revision_id} : null;
    if (focus && result?.run_id) focus.run_id = result.run_id;
    return {project,focus,scope,request:$("agentInput").value.trim()};
  }
  const same = q => JSON.stringify(q) === JSON.stringify(query(q.scope));
  function clear() {
    sequence++;
    clearTimeout(timer);
    selection = null;
    $("recallLabel").textContent = "相关记忆";
    $("agentRecall").classList.remove("active");
    $("recallClear").hidden = true;
  }
  function configure(active) {
    enabled = !!active;
    $("agentRecall").hidden = !enabled;
    if (!enabled) clear();
  }
  function input(composing) {
    if (!enabled || (selection && same(selection.q))) return;
    clear();
    const q = query("current"), ticket = sequence;
    if (composing || q.request.length < 3 || q.request.includes("@") || agentTasks.attached ||
        !$("memorySelection").hidden || agentSources.selected) return;
    timer = setTimeout(async()=>{
      if ($("agentRecall").disabled || !same(q)) return;
      try {
        const data = await api("agent/memories/search",q);
        if (ticket===sequence && same(q) && data.items.length)
          $("recallLabel").textContent = "相关记忆 · "+data.items.length;
      } catch { /* Optional suggestions must not interrupt typing or manual questions. */ }
    },800);
  }
  function origin(ref) {
    if (ref.runs) return ref.runs.map(origin).join(" / ");
    return [ref.case_id && "工况 "+short(ref.case_id),ref.revision_id && "版本 "+short(ref.revision_id),
      ref.run_id && "运行 "+short(ref.run_id),ref.revision && "记忆版本 "+short(ref.revision),
      ref.task_id && "任务 "+short(ref.task_id)].filter(Boolean).join(" · ");
  }
  function review() {
    return selection.rows.map((r,i)=>'<div class="mentionReview">资料'+(i+1)+' · '+esc(r.title)+
      '<div>'+esc(origin(r.source))+'</div></div>').join("");
  }
  function item(r,i,checked) {
    const tag = r.task_id ? "div" : "label";
    return '<'+tag+' class="recallItem" data-kind="'+r.kind+'">'+(r.task_id ? "" :
      '<input type="checkbox" data-row="'+i+'" '+(checked?"checked":"")+'>')+
      '<span><b>'+labels[r.kind]+(r.required?" · 必要依据":"")+' · '+esc(r.title)+'</b>'+
      esc(r.use)+'<small>'+esc(r.reasons.join(" · "))+'</small><em>'+esc(origin(r.source))+'</em></span>'+
      (r.task_id ? '<button data-resume="'+i+'">恢复任务</button>' : "")+'</'+tag+'>';
  }
  async function open(scope=selection?.q.scope || "current") {
    const q = query(scope);
    if (!q.request) { $("agentInput").focus(); throw Error("请先输入本轮问题"); }
    if (agentSources.selected || agentMentions.references().mentions || Object.keys(agentMemory.references()).length)
      throw Error("本轮已有手选资料，请先移除再检索");
    clearTimeout(timer);
    const ticket = ++sequence;
    const data = await api("agent/memories/search",q);
    if (ticket!==sequence || !same(q) || $("agentRecall").disabled) return;
    const picked = selection && same(selection.q) && selection.digest===data.digest ? selection.selected : data.selected;
    dialog("相关记忆", '<section id="recallPanel"><div class="recallTools"><strong>本轮依据 · 只读问答</strong>'+
      '<select id="recallScope" aria-label="检索范围"><option value="current">'+
      (q.focus?.run_id?"当前运行":q.focus?"当前版本":"当前会话资料")+'</option>'+
      (q.project?'<option value="project">本工程</option>':'')+'</select></div>'+
      data.warnings.map(w=>'<p class="recallWarning">'+esc(w)+'</p>').join("")+
      (data.items.map((r,i)=>item(r,i,picked.includes(r.token))).join("") || '<p>未找到匹配的资料</p>')+
      '<div class="recallTools"><span id="recallCount"></span><div class="agentLine"><button id="skipRecall">本轮不用</button>'+
      '<button class="primary" id="useRecall">使用所选</button></div></div></section>');
    $("recallScope").value=scope;
    $("recallScope").onchange=e=>safe(()=>open(e.target.value));
    const boxes = [...$("recallPanel").querySelectorAll("[data-row]")];
    const chosen = ()=>boxes.filter(b=>b.checked).map(b=>data.items[b.dataset.row]);
    function update() {
      const rows = chosen();
      const missing = data.items.some(r=>r.required && !rows.includes(r));
      const ambiguous = data.choose_run && rows.filter(r=>r.kind==="run").length!==1;
      $("recallCount").textContent = rows.length+" / 5"+(ambiguous?" · 请选择一个运行":missing?" · 排除必要依据，结论待核对":"");
      $("useRecall").disabled = data.blocked || ambiguous || !rows.length || rows.length>5;
    }
    boxes.forEach(b=>b.onchange=update);
    update();
    $("recallPanel").querySelectorAll("[data-resume]").forEach(b=>b.onclick=()=>{
      closeDialog();
      agentTasks.attach(data.items[b.dataset.resume].task_id);
    });
    $("skipRecall").onclick=()=>{ clear(); closeDialog(); };
    $("useRecall").onclick=()=>{
      const rows = chosen();
      selection = {q,rows,digest:data.digest,selected:rows.map(r=>r.token)};
      $("agentScope").value = "answer";
      $("agentScope").onchange();
      $("recallLabel").textContent = "本轮资料 · "+rows.length;
      $("agentRecall").classList.add("active");
      $("recallClear").hidden = false;
      closeDialog();
    };
  }
  function references(request,mode) {
    if (!selection) return {};
    const {q,digest,selected} = selection;
    if (!same(q) || request!==q.request) { clear(); throw Error("问题、工况或版本已变更，请重新检索"); }
    if (mode!=="answer") throw Error("本轮检索资料仅用于问答，请先移除再规划");
    return {recall:{focus:q.focus,scope:q.scope,digest,selected}};
  }
  return {configure,clear,input,open,references,review};
})();
