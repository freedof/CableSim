// Chat history stays in the tab. Only checked references can survive a reload.
const agentThreads = (() => {
  let active, threads, change, resumable=false, sequence=0;
  const limit = 20;
  function newThread() {
    return {name:"", draft:"", mode:"normal", log:[], context:null, working:{}};
  }
  // Never restore a command or copy a task/result from the DOM. The server
  // resolves this immutable approval to its current receipt on each read.
  function approved(plan) {
    const source=plan.recipe;
    if (plan.decision!=="approve" || !source.runs || !source.case_id || !source.revision_id) return;
    const w=active.working, prior=w.plan;
    if (prior?.ref.plan_id===plan.plan_id) return;
    w.previous=prior?.project===plan.project_id && prior.ref.case_id===source.case_id ? prior.ref : undefined;
    delete w.subject;
    w.plan={project:plan.project_id,ref:{plan_id:plan.plan_id,digest:plan.digest,
      case_id:source.case_id,revision_id:source.revision_id}};
  }
  function rememberSubject(fields=[],section) {
    // Only public paths and a local segment ordinal; never copy a material or a draft.
    const ref={fields:[...new Set(fields)]};
    if (section!==undefined) ref.section=section;
    active.working.subject={project:state.projectId,caseId:state.caseId,revision:state.revision_id,
      epoch:draftEpoch, ref};
  }
  function subject() {
    const s=active?.working.subject;
    if (!s || !state.draft || state.result || state.monitor || state.modeling || s.epoch!==draftEpoch ||
        s.project!==state.projectId || s.caseId!==state.caseId || s.revision!==state.revision_id) return;
    return s.ref;
  }
  function working() {
    const focus=active?.working.plan;
    if (!focus || focus.project!==state.projectId || focus.ref.case_id!==state.caseId ||
        focus.ref.revision_id!==state.revision_id || state.monitor || state.result || state.modeling) return;
    return focus.ref;
  }
  function rememberIssue(ref) {
    active.working.issue={project:state.projectId,caseId:state.caseId,revision:state.revision_id,
      epoch:draftEpoch,run:state.result ? state.record?.run_id : state.attempt?.run_id,ref};
  }
  function issue() {
    const entry=active?.working.issue;
    if (entry && entry.project===state.projectId && entry.caseId===state.caseId &&
        entry.revision===state.revision_id && entry.epoch===draftEpoch &&
        entry.run===(state.result ? state.record?.run_id : state.attempt?.run_id)) return entry.ref;
    // A visible failed run is a reference only. Never forward its log or trust the page's reason.
    const run=state.attempt;
    if (!state.result && !state.monitor && state.tab==="log" && state.caseId && run?.run_id &&
        run.revision_id && ["failed","timed_out"].includes(run.status))
      return {case_id:state.caseId,revision_id:run.revision_id,run_id:run.run_id};
  }
  async function setIssue(ref) {
    const prior=active.working.issue;
    if (ref) rememberIssue(ref);
    else delete active.working.issue;
    // Live task/run references must never be written into a resume point.
    if (state.saved && !state.draftDirty && !state.result && !state.monitor &&
        (typeof ref==="string" || typeof prior?.ref==="string")) await checkpoint();
  }
  function pointer(value) {
    if (!currentAccount?.workspace_id || !currentAccount.user_id) return;
    const key="workbench.resume."+currentAccount.workspace_id+"."+currentAccount.user_id;
    try {
      if (value===undefined) return sessionStorage.getItem(key);
      if (value) sessionStorage.setItem(key,value);
      else sessionStorage.removeItem(key);
    } catch { /* No automatic recovery when tab storage is unavailable. */ }
  }
  function invalidate() {
    ++sequence;
    for (const t of threads || []) delete t.resumeKey;
    pointer(null);
  }
  async function checkpoint(focus) {
    if (!resumable || !active) return;
    // Creating an empty project doesn't switch away from an open case.
    if (focus==="recent" && state.projectId) return;
    const seq=++sequence, thread=active, epoch=draftEpoch;
    delete thread.resumeKey;
    pointer(null);
    if (state.draftDirty || state.result || state.monitor || state.modeling) return;
    if (!focus && (!state.caseId || !state.revision_id || !state.saved || !state.draft)) return;
    const plan=working(), previous=plan && thread.working.previous;
    const context=focus ? {focus} : {case_id:state.caseId,revision_id:state.revision_id,subject:subject(),
      plan_id:plan?.plan_id,previous_id:previous?.plan_id};
    if (!focus && typeof issue()==="string") context.issue=issue();
    const project=focus==="recent" ? thread.working.recentProject : state.projectId;
    const valid=()=>seq===sequence && thread===active && epoch===draftEpoch && !state.draftDirty;
    try {
      const {key}=await api("agent/context/save",{project,context});
      if (valid()) pointer(thread.resumeKey=key);
    } catch {
      if (valid()) toast("本次会话关联未保存，刷新后需重新选择。");
    }
  }
  async function resume(guard) {
    const key=pointer(), thread=active, seq=++sequence;
    const valid=()=>guard() && seq===sequence && thread===active && pointer()===key &&
      !state.projectId && !state.draft && !state.busy && !state.monitor && !$("dialog").open;
    if (!resumable || !key || !valid()) return;
    try {
      const data=await api("agent/context/restore",{key});
      if (!valid()) return;
      if (data.focus) {
        if (data.focus==="recent") thread.working.recentProject=data.project;
        else openWorkspace(data.project,true);
        pointer(thread.resumeKey=key);
        thread.name="续接 · "+(projectNames.get(data.project) || short(data.project));
        title();
        const name=projectNames.get(data.project) || short(data.project);
        return data.focus==="recent" ? "已关联上次创建的工程「"+name+"」，尚未切换工况。" :
          "已恢复工程「"+name+"」，尚未打开工况。";
      }
      if (!await loadSavedCase(data.case_id,data,true,valid)) return;
      pointer(thread.resumeKey=key);
      thread.name="续接 · "+data.case_name;
      title();
      const refs=[];
      if (data.issue) {
        rememberIssue(data.issue);
        refs.push("上次报错");
      }
      if (data.subject) {
        rememberSubject(data.subject.fields,data.subject.section);
        if (data.subject.section!==undefined)
          refs.push(data.subject.section ? "第 "+data.subject.section+" 段材料" : "基础材料");
        if (data.subject.fields.length) {
          const parameters=inputParameters(state.draft);
          refs.push(data.subject.fields.map(path=>parameters.get(path)?.label || path).join("、"));
        }
      }
      if (data.working) {
        thread.working.plan={project:data.project,ref:data.working};
        thread.working.previous=data.previous;
        refs.push(data.previous?"前后两次计算":"上次计算");
      }
      return "已恢复工况「"+data.case_name+"」 · 版本 "+short(data.head)+
        (refs.length?"，已关联"+refs.join("、"):"")+"。未恢复待确认操作，未提交计算。";
    } catch (e) {
      if (!valid()) return;
      if ([400,403,404,409,422].includes(e.httpStatus)) pointer(null);
      return "未能核对上次会话的权限或版本，请重新打开工况。未执行操作。";
    }
  }
  function label(t) {
    return t.name || t.draft.trim().slice(0,40) || "新会话";
  }
  function title() {
    $("threadTitle").textContent = label(active);
    $("threadToggle").title = "切换会话 · " + label(active);
  }
  function close() {
    $("threadPanel").hidden = true;
    $("threadList").replaceChildren();
    $("threadFilter").value = "";
    $("threadToggle").setAttribute("aria-expanded","false");
  }
  function reset() {
    close();
    active = newThread();
    threads = [active];
    title();
  }
  function begin(request) {
    if (!active.name) active.name = request.replace(/\s+/g," ").slice(0,40);
    title();
    const now = new Date();
    $("agentTime").dateTime = now.toISOString();
    $("agentTime").textContent = now.toLocaleTimeString("zh-CN",{hour:"2-digit",minute:"2-digit"});
  }
  function archive() {
    if ($("agentRequest").hidden) return;
    const turn = document.createElement("article");
    turn.className = "pastTurn";
    const question = document.createElement("div");
    question.className = "userTurn";
    question.textContent = $("agentRequest").textContent;
    const line = document.querySelector("#agentLog > .assistantByline").cloneNode(true);
    line.querySelector("time").removeAttribute("id");
    turn.append(question,line);
    const deck=$("agentEvidence").classList.contains("sourceDeck");
    for (const row of $("agentTrace").children) turn.append(row.cloneNode(true));
    if (!deck) for (const source of $("agentEvidence").querySelectorAll(".mentionEvidence,.knowledgeList"))
      turn.append(source.cloneNode(true));
    const steps = $("agentSteps").querySelectorAll(":scope > div > strong");
    if (steps.length) {
      const details = document.createElement("details"), summary = document.createElement("summary");
      summary.textContent = "操作记录 · " + steps.length + " 步";
      details.append(summary);
      for (const step of steps) {
        const row = document.createElement("div");
        row.textContent = [step,...step.parentElement.querySelectorAll(":scope > small")].map(n=>n.textContent).join(" · ");
        details.append(row);
      }
      turn.append(details);
    }
    const result = document.createElement("div");
    result.className = "pastAnswer " + $("agentAnswer").className;
    result.textContent = !$("agentAnswer").hidden ? $("agentAnswer").textContent :
      !$("agentLivePlan").hidden ? ($("agentLivePlan").querySelector(".planHeading b")?.textContent || "已批准")+
        " · 详见「我的后台计划」。" : "已结束";
    turn.append(result);
    if (deck && !$("agentAnswer").hidden) {
      result.replaceChildren(...Array.from($("agentAnswer").childNodes,n=>n.cloneNode(true)));
      const sources=$("agentEvidence").cloneNode(true);
      sources.removeAttribute("id");
      sources.querySelectorAll("details").forEach(row=>row.open=false);
      turn.append(sources);
    }
    const history = $("agentHistory");
    history.append(turn);
    if (history.childElementCount > limit) history.firstChild.remove();
  }
  function activate(next, remove=false) {
    close();
    if (active === next) return;
    if (!remove) {
      archive();
      active.log = Array.from($("agentHistory").children);
      active.draft = $("agentInput").value;
      active.mode = $("agentScope").value;
    }
    const keep = !remove && (active.log.length || active.name || active.draft.trim());
    threads = threads.filter(t=>t!==next && (keep || t!==active));
    const previous = active;
    active = next;
    threads.unshift(active);
    ++sequence;
    pointer(active.resumeKey || null);
    change(active,previous);
    active.log = [];
    title();
    $("agentInput").focus();
  }
  function create() {
    if (threads.length >= limit && (active.name || $("agentInput").value.trim()))
      return toast("本页已有 20 个会话，请先删除不需要的会话");
    activate(newThread());
  }
  function list() {
    const filter = $("threadFilter").value.toLowerCase().trim();
    const root = $("threadList");
    root.replaceChildren();
    $("threadCount").textContent = threads.length + " / " + limit;
    for (const t of threads) {
      if (!label(t).toLowerCase().includes(filter)) continue;
      const row = document.createElement("div");
      row.className = "threadRow";
      row.innerHTML = '<button class="threadOpen" aria-current="'+(active===t)+'">'+icon("MessageSquare")+
        '<span class="ellipsis">'+esc(label(t))+'</span></button>'+
        '<button class="threadRename" title="重命名会话">'+icon("Pencil")+'</button>'+
        '<button class="threadDelete" title="删除会话">'+icon("Trash2")+'</button>';
      row.querySelector(".threadOpen").onclick = () => activate(t);
      row.querySelector(".threadDelete").onclick = () => {
        if (!confirm("删除本页会话「"+label(t)+"」？已保存的摘要、工程和计算任务不受影响。")) return;
        if (t===active) activate(threads[1] || newThread(),true);
        else { threads = threads.filter(item=>item!==t); list(); }
      };
      row.querySelector(".threadRename").onclick = () => {
        row.innerHTML = '<input maxlength="64" aria-label="会话名称"><button title="保存名称">'+icon("Check")+
          '</button><button title="取消重命名">'+icon("X")+'</button>';
        icons();
        const [input,save,cancel] = row.children;
        input.value = label(t);
        input.select();
        save.onclick = () => {
          if (!input.value.trim()) return input.focus();
          t.name = input.value.trim();
          title();
          list();
        };
        cancel.onclick = list;
        input.onkeydown = e => {
          if (e.isComposing) return;
          if (e.key==="Enter") save.click();
          if (e.key==="Escape") { e.stopPropagation(); list(); }
        };
      };
      root.append(row);
    }
    if (!root.childElementCount) root.textContent = "没有匹配的会话";
    icons();
  }
  function setup(onSwitch) {
    change = onSwitch;
    $("agentNew").onclick = create;
    $("threadToggle").onclick = () => {
      if (!$("threadPanel").hidden) return close();
      $("threadPanel").hidden = false;
      $("threadToggle").setAttribute("aria-expanded","true");
      $("threadSaved").hidden = $("agentMemory").hidden;
      list();
      $("threadFilter").focus();
    };
    $("threadSaved").onclick = () => { close(); $("agentMemory").click(); };
    $("threadFilter").oninput = list;
    $("agentThreadBar").onkeydown = e => {
      if (e.key==="Escape" && !$("threadPanel").hidden) {
        e.stopPropagation();
        close();
        $("threadToggle").focus();
      }
    };
    document.addEventListener("pointerdown", e=>{
      if (!$("threadPanel").hidden && !$("agentThreadBar").contains(e.target)) close();
    });
    const grip = $("agentResize"), main = document.querySelector("main");
    const width = px => main.style.setProperty("--assistant-width",Math.max(320,Math.min(px,innerWidth*.54))+"px");
    grip.onpointerdown = e => {
      grip.setPointerCapture(e.pointerId);
      e.preventDefault();
    };
    grip.onpointermove = e => {
      if (grip.hasPointerCapture(e.pointerId)) width(main.getBoundingClientRect().right-e.clientX);
    };
    grip.ondblclick = () => main.style.removeProperty("--assistant-width");
    grip.onkeydown = e => {
      if (!["ArrowLeft","ArrowRight"].includes(e.key)) return;
      e.preventDefault();
      width($("agentBody").offsetWidth + (e.key==="ArrowLeft"?20:-20));
    };
  }
  function clearContext() {
    invalidate();
    for (const t of threads) { t.context?.reset(); t.working={}; }
  }
  return {setup,reset,close,begin,archive,clearContext,approved,working,subject,rememberSubject,
    checkpoint,resume,invalidate,issue,setIssue,configure(enabled) {resumable=enabled;},
    get hasPointer() {return !!pointer();},
    get previous() {return working() ? active.working.previous : undefined;},
    get recentProject() {return active?.working.recentProject;},
    set recentProject(id) {active.working.recentProject=id;}
  };
})();
