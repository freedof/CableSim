// Per-tab notes, independent of persisted summaries. Never store an answer or infer a preference.
function conversationDigest() {
  const encoder = new TextEncoder();
  const bytes = value => encoder.encode(JSON.stringify(value)).length;
  const recent = [], notes = [];
  const same = (a,b) => a.kind===b.kind && a.text===b.text;
  function compact() {
    const old = recent.shift();
    for (const note of old.notes) {
      if (!notes.some(n=>same(n,note))) notes.push(note);
    }
  }
  function forget(note) {
    for (let i=notes.length-1; i>=0; i--) if (same(notes[i],note)) notes.splice(i,1);
    for (let i=recent.length-1; i>=0; i--) {
      if (recent[i].notes.some(n=>same(n,note))) recent.splice(i,1);
    }
  }
  function push(turn,enabled=true) {
    if (!enabled) {
      recent.push({entry:turn,notes:[],size:0});
      if (recent.length>4) recent.shift();
      return;
    }
    const rows = [];
    // Keep explicit choices and open questions, not guesses about what has been resolved.
    for (const line of turn.request.split(/\r?\n/)) {
      const match = line.trim().match(/^(目标|决定|待办|选择|限制|要求|约定)\s*[:：]\s*(.+)$/);
      if (match) rows.push({kind:["目标","待办"].includes(match[1])?match[1]:"决定",text:match[2]});
    }
    if (turn.question) rows.push({kind:"待澄清",text:turn.request+" · "+turn.question});
    else if (turn.completed && !rows.length) rows.push({kind:"决定",text:turn.request});
    // Read-only answers contribute marked notes only, not a transcript in subsequent prompts.
    recent.push({entry:turn.answer?null:turn, notes:rows, size:bytes(turn)});
    while (recent.length>4 || (recent.length>1 && recent.reduce((n,r)=>n+r.size,0)>=8192*.7)) compact();
  }
  const history = () => recent.map(r=>r.entry).filter(Boolean);
  const summary = () => notes.filter(n=>!recent.some(r=>r.entry && r.notes.some(m=>same(n,m))));
  return {push,history,summary,forget,bytes,listTurn:null,reset(){recent.length=notes.length=0;this.listTurn=null;}};
}

const agentLifecycle = (() => {
  const path = "agent/memories/";
  let timer, enabled = false;
  function configure(on) {
    enabled = !!on;
    clearTimeout(timer);
    if (enabled) timer = setTimeout(idle, 2500);
  }
  async function idle() {
    if (!enabled) return;
    if (document.visibilityState==="visible" && !$("dialog").open && !state.busy && !state.playing &&
        !$("agentNew").disabled && !navigator.scheduling?.isInputPending?.()) {
      try { await api(path+"idle",{project:state.projectId || null}); }
      catch { /* Optional memory service: retry on the next idle check. */ }
    }
    if (enabled) timer = setTimeout(idle, 15*60*1000);
  }
  async function follow(task) {
    if (!task || !enabled) return;
    const button = $("recoveryTrack");
    button.disabled = true;
    try {
      await api(path+"track",{project:task.project_id, task:task.ref, confirmed:true});
      toast("已保存到本工程的任务摘要");
      if (agentTasks.current) update(agentTasks.current);
    } catch (e) { toast(e.message); }
    finally { button.disabled=false; }
  }
  function update(task) {
    if (!enabled || !task) return;
    api(path+"event",{project:task.project_id,task_id:task.ref.task_id}).catch(()=>{});
  }
  const states = {active:"跟踪中",review:"待核对",pending:"比较待完成",archived:"已归档",invalid:"来源待核对"};
  function records(list) {
    const draw = row => {
      const {source,state,counts} = row.value, task = source.task_id;
      const links = task ? "任务 "+short(task) : "A "+short(source.runs[0].run_id)+" / B "+short(source.runs[1].run_id);
      const note = task ? Object.entries(counts || {}).map(([key,n])=>
        ({verified:"已核验",blocked:"暂停派发",unconfirmed:"待核对",...statuses}[key] || key)+" "+n).join(" · ") :
        source.window_s.join("–")+" s · "+(source.sampling==="saved_frames"?"保存帧":"逐步");
      const action = task ? '<button data-memory="resume" title="查看原任务"><i data-lucide="ArrowUpRight"></i></button>' : "";
      const pick = task || state==="invalid" ? "" : '<input type="checkbox" data-choice="'+esc(row.key)+'">';
      const readings = (row.value.readings || []).map(r=>'<br><small>'+esc(r.alias+" · "+
        (r.missing || fieldNumber(r.peak_N)+" N · "+r.at_s+" s · "+r.samples+" 个读数"))+'</small>').join("");
      const refs = task ? "" : '<details><summary>版本及运行编号</summary>'+source.runs.map((r,i)=>
        '<p>'+("AB"[i])+' · 工况 '+esc(r.case_id)+'<br>版本 '+esc(r.revision_id)+'<br>运行 '+esc(r.run_id)+'</p>').join("")+'</details>';
      return '<div class="memoryChoice" data-record="'+esc(row.key)+'"><label>'+pick+'<span>'+esc(links)+
        '<br><small>'+esc([states[state],note].filter(Boolean).join(" · "))+'</small>'+readings+'</span></label>'+action+
        '<button data-memory="remove" title="移除摘要"><i data-lucide="Trash2"></i></button></div>'+refs;
    };
    const archive = list.filter(r=>r.value.state==="archived");
    return list.filter(r=>r.value.state!=="archived").map(draw).join("")+
      (archive.length?'<details id="memoryArchive"><summary>已归档 · '+archive.length+'</summary>'+archive.map(draw).join("")+'</details>':"");
  }
  function pairForm(runs) {
    if (runs.length!==2) return "";
    const [a,b] = runs.map(r=>r.facts.window_s);
    return '<div class="memoryPair"><small>缆口张力峰值 · @1 与 @2</small><div class="memoryControls">'+
      '<input id="compareFrom" type="number" min="0" step="any" aria-label="开始时间（秒）" value="'+Math.max(a[0],b[0])+'">至'+
      '<input id="compareTo" type="number" min="0" step="any" aria-label="结束时间（秒）" value="'+Math.min(a[1],b[1])+'">s</div>'+
      '<div class="memoryControls"><select id="compareSampling" aria-label="采样口径"><option value="saved_frames">保存帧</option>'+
      '<option value="accepted_steps">逐步记录</option></select><button class="border" data-memory="compare">保存对照</button></div></div>';
  }
  return {configure,follow,update,records,pairForm};
})();
