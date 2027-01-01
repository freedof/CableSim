// Saved context is never a command. Only selected references travel to the next preview.
const agentMemory = (() => {
  let selected = [], turns = [], pageNotes = [], scope;
  const current = () => state.projectId || null;
  const titles = {preference:"个人偏好", baseline:"工程基准", session:"会话摘要",pair:"对照摘要"};
  const styles = {plain:"通俗解释", brief:"简洁结论", detail:"详细推导"};
  const metrics = {peak:"保存帧峰值", final:"末帧张力"};
  const kind = key => key.startsWith("session-") ? "session" : key.startsWith("pair-") ? "pair" : key;
  function clear() {
    selected = [];
    pageNotes = [];
    $("memorySelection").hidden = true;
    $("memoryLabel").textContent = "";
  }
  function reset() { clear(); turns = []; }
  function record(id) {
    turns = [...turns, {id, project:current(), at:Date.now()}].slice(-4);
  }
  function references() {
    if (scope !== current()) clear();
    return {...(selected.length ? {memories:selected} : {}),...(pageNotes.length ? {page_notes:pageNotes} : {})};
  }
  function select(id, options, active) {
    return '<select id="'+id+'">'+Object.entries(options).map(([key,label]) =>
      '<option value="'+key+'"'+(active===key?" selected":"")+'>'+label+'</option>').join("")+'</select>';
  }
  function tool(action, key, label, image) {
    return '<button title="'+label+'" data-memory="'+action+'" data-key="'+esc(key)+'">'+icon(image)+'</button>';
  }
  async function open(digest) {
    const project = current(), cid = state.caseId, revision = state.revision_id;
    const path = "agent/memories";
    const recent = turns.filter(t=>t.project===project && Date.now()-t.at<540000).map(t=>t.id);
    const canPin = project && cid && revision && !state.draftDirty;
    let items, canShare, editing, overview, invalid;
    const runs = agentMentions.pair;
    const chosen = new Map((references().memories || []).map(ref=>[kind(ref.key), ref]));
    const picked = new Set(pageNotes);
    const count = () => { $("memoryCount").textContent = "已选 "+(chosen.size+Number(!!picked.size))+" 项"; };
    const options = () => Array.from(chosen.values());
    const find = key => items.find(item=>item.key===key) || overview.records.find(item=>item.key===key);
    async function load() {
      overview = await api(path+"/review",{project});
      const result = await api(path+(project?"?project="+encodeURIComponent(project):""));
      items = result.items;
      invalid = result.invalid || [];
      canShare = result.can_share;
      for (const [k,ref] of chosen)
        if (find(ref.key)?.revision!==ref.revision || invalid.includes(ref.key) || find(ref.key)?.value.state==="invalid")
          chosen.delete(k);
    }
    function choice(row) {
      if (!row) return "";
      const {key, value:v, updated} = row, category = kind(key);
      const checked = chosen.get(category)?.revision===row.revision;
      const title = category==="session" ? v.note : category==="preference" ? styles[v.style] :
        "版本 "+short(v.revision_id)+" · "+metrics[v.metric];
      const details = (v.history || []).map(entry=>{
        const values = Object.entries(entry.saved_values || {}).map(([k,value]) =>
          '<div>已保存 · '+esc(k)+' = '+esc(JSON.stringify(value))+'</div>').join("");
        return '<div>'+esc([entry.mode,entry.reference,...entry.topic].filter(Boolean).join(" · "))+values+'</div>';
      }).join("");
      return '<div class="memoryChoice"><label><input type="checkbox" data-choice="'+esc(key)+'"'+
        (checked?" checked":"")+(invalid.includes(key)?" disabled":"")+'><span>'+esc(title)+'<br><small>'+
        (invalid.includes(key)?"来源待核对 · ":"")+new Date(updated*1000).toLocaleString("zh-CN")+
        '</small></span></label>'+(category==="session"?tool("edit",key,"编辑会话摘要","Pencil"):"")+
        (category!=="baseline" || canShare ? tool("delete",key,"删除"+titles[category],"Trash2"):"")+'</div>'+
        (details?'<details><summary>关联记录 · '+v.history.length+' 轮</summary>'+details+'</details>':"");
    }
    function render(message="") {
      const pref = find("preference"), base = find("baseline");
      const saved = items.filter(row=>kind(row.key)==="session");
      const notes = digest.summary();
      const page = notes.length ? '<section><h4>'+icon("ListChecks")+'本页要点 · 仅答疑</h4>'+
        notes.map((n,i)=>'<div class="memoryChoice"><label><input type="checkbox" data-note="'+i+'"'+
          (picked.has(n)?" checked":"")+'><span><small>'+n.kind+'</small> '+esc(n.text)+'</span></label>'+
          tool("revoke",String(i),"撤销本页要点","X")+'</div>').join("")+'</section>' : "";
      const records = overview.records.length || runs.length ? '<section><h4>'+icon("Bookmark")+'任务与对照</h4>'+
        agentLifecycle.pairForm(runs)+agentLifecycle.records(overview.records)+'</section>' : "";
      const hasScope = saved.length || overview.records.length || (base && canShare);
      dialog("会话与记忆",'<div id="memoryPanel"><div class="memoryControls"><small>'+
        esc(project ? (projectNames.get(project) || short(project))+" · "+state.name : "未归档")+'</small><span id="memoryFeedback" role="status">'+
        esc(message)+'</span></div>'+page+records+'<section><h4>'+icon("MessageSquare")+'我的会话</h4>'+
        '<div class="memoryControls"><input id="memoryNote" aria-label="会话要点" maxlength="160" placeholder="会话要点（不含凭据和路径）">'+
        '<button class="border" id="saveSession" data-memory="session">保存摘要</button></div>'+
        (recent.length?'<div class="memoryChoice" id="memoryRecent"><label><input type="checkbox" checked id="attachRecent">'+
          '<small>附最近 '+recent.length+' 轮主题与已核实的修改</small></label></div>':"")+
        saved.map(choice).join("")+'</section><section><h4>'+icon("SlidersHorizontal")+'个人偏好</h4>'+
        '<div class="memoryControls">'+select("memoryStyle",styles,pref?.value.style)+
        '<button class="border" data-memory="preference">保存偏好</button></div>'+choice(pref)+'</section>'+
        (project?'<section><h4>'+icon("Folder")+'工程共享基准</h4>'+choice(base)+
          (canShare && canPin ? '<div class="memoryControls">'+select("memoryMetric",metrics,base?.value.metric)+
            '<button class="border" data-memory="baseline">绑定当前版本 '+esc(short(revision))+'</button></div>' :
            '<small>'+(canShare?"当前草稿未保存":"只读")+'</small>')+'</section>':"")+
        '<div class="memoryControls memoryMaintenance"><small>最近整理 · '+(overview.last?at(overview.last):"尚无记录")+'</small>'+
        (hasScope?'<button data-memory="clear">清除本范围记忆</button>':"")+'</div>'+
        '<div class="memoryControls memoryFooter"><span id="memoryCount"></span>'+
        '<button data-memory="none">本轮不用</button><button class="primary" id="useMemory" data-memory="use">用于本轮</button></div></div>');
      count();
      const panel = $("memoryPanel");
      for (const box of panel.querySelectorAll("[data-choice]"))
        box.checked = chosen.get(kind(box.dataset.choice))?.key===box.dataset.choice;
      panel.onchange = event=>{
        if (event.target.dataset.note!=null) {
          const note=notes[Number(event.target.dataset.note)];
          if (event.target.checked) picked.add(note); else picked.delete(note);
          return count();
        }
        const key = event.target.dataset.choice;
        if (!key) return;
        if (event.target.checked) {
          for (const other of panel.querySelectorAll("[data-choice]"))
            if (other!==event.target && kind(other.dataset.choice)===kind(key)) other.checked=false;
          chosen.set(kind(key), {key, revision:find(key).revision});
        } else chosen.delete(kind(key));
        count();
      };
      panel.onclick = async event=>{
        const button = event.target.closest("[data-memory]");
        if (!button || panel.inert) return;
        const action = button.dataset.memory;
        const record = button.closest("[data-record]")?.dataset.record;
        if (action==="resume") {
          closeDialog();
          return agentTasks.attach(find(record).value.source.task_id);
        }
        if (action==="revoke") {
          const note = notes[Number(button.dataset.key)];
          digest.forget(note);
          picked.delete(note);
          clear();
          return render("已从本页上下文移除");
        }
        if (action==="use" || action==="none") {
          if (action==="use" && (picked.size>50 || digest.bytes([...picked])>8192)) {
            $("memoryFeedback").textContent="本页要点超过 50 条或 8 KiB，请少选几条";
            return;
          }
          clear();
          if (action==="use" && (chosen.size || picked.size) && current()===project) {
            selected = options();
            pageNotes = [...picked];
            const names = [...chosen.keys()].map(k=>titles[k]);
            if (picked.size) {
              names.push("本页要点");
              $("agentScope").value="answer";
              $("agentScope").onchange();
            }
            scope = project;
            $("memoryLabel").textContent = "本轮 · "+names.join("、");
            $("memorySelection").hidden = false;
          }
          closeDialog();
          return;
        }
        if (action==="edit") {
          editing = button.dataset.key;
          $("memoryNote").value = find(editing).value.note;
          if ($("memoryRecent")) $("memoryRecent").hidden = true;
          $("saveSession").textContent = "更新摘要";
          $("memoryNote").focus();
          return;
        }
        const remove = action==="delete", key = button.dataset.key || (action==="session" && editing) || action;
        let body = {project, key, revision:find(key)?.revision || null, confirmed:true};
        let operation = remove ? "forget" : "set";
        if (action==="clear") {
          if (!confirm("清除当前范围内我的会话、任务和对照摘要？个人偏好、工况、计算及结果将保留。")) return;
          const shared = !!(base && canShare && confirm("还要移除本工程所有成员共享的基准吗？取消则保留基准。"));
          operation=action;
          body={project,versions:overview.versions,shared,confirmed:true};
        } else if (action==="remove") {
          if (!confirm("移除这项摘要？原任务、工况和计算结果将保留。")) return;
          operation=action;
          body={project,key:record,revision:find(record).revision,confirmed:true};
        } else if (action==="compare") {
          operation=action;
          body={project,runs:runs.map(r=>r.ref),sampling:$("compareSampling").value,
            window_s:[$("compareFrom").valueAsNumber,$("compareTo").valueAsNumber],confirmed:true};
        } else if (remove) {
          if (!confirm("删除"+titles[kind(key)]+"？工况和计算结果将保留。")) return;
        } else if (action==="session") {
          body.value = {note:$("memoryNote").value, turns:!editing && $("attachRecent")?.checked ? recent : []};
        } else if (action==="preference") {
          body.value = {style:$("memoryStyle").value};
        } else if (action==="baseline") {
          if (!confirm("将此版本设为工程成员共享的对照基准？")) return;
          body.value = {case_id:cid,revision_id:revision,metric:$("memoryMetric").value};
        }
        panel.inert = true;
        try {
          if (project!==current() || state.caseId!==cid || state.revision_id!==revision)
            throw Error("工况已变化，请重新打开");
          await api(path+"/"+operation,body);
          clear();
          if (action==="clear") {
            chosen.clear(); picked.clear(); agentThreads.clearContext(); digest.reset();
            recent.length=turns.length=0;
          }
          await load();
          if (!panel.isConnected || !$("dialog").open) return;
          editing = null;
          render(remove || ["remove","clear"].includes(action)?"已删除":"已保存");
        } catch (error) {
          if (panel.isConnected) $("memoryFeedback").textContent = error.message;
        } finally { panel.inert = false; }
      };
    }
    await load();
    if (project!==current() || cid!==state.caseId) return;
    render();
  }
  return {reset,clear,record,open,references};
})();
