// Retain only unresolved submissions in this tab. An ambiguous reply triggers GET, never another POST.
const pendingSubmissions = new Map();
async function submitComputation(path, input, requestId) {
  if (!state.taskHistory) return api(path, {...input, request_id:requestId || crypto.randomUUID()});
  const batch = path === "batches";
  const key = "workbench.submit."+JSON.stringify([currentAccount?.workspace_id,currentAccount?.user_id,path,input,batch ? null : requestId]);
  let prior = pendingSubmissions.get(key);
  try { prior ||= sessionStorage.getItem(key); } catch { /* This tab can still use its in-memory receipt. */ }
  const id = prior || requestId || crypto.randomUUID();
  const remember = value => {
    if (value) pendingSubmissions.set(key,value);
    else pendingSubmissions.delete(key);
    try { if (value) sessionStorage.setItem(key,value); else sessionStorage.removeItem(key); } catch { /* optional */ }
  };
  async function lookup() {
    const t = await api("task-requests/"+encodeURIComponent(id));
    const a = t.steps[0]?.attempts.at(-1);
    if (t.client_request_id !== id || (batch ? t.kind !== input.mode || !t.batch_id :
        t.kind !== "single" || !a || a.revision_id !== input.revision_id || path !== "cases/"+a.case_id+"/runs"))
      throw Error("原请求的工况与任务不一致");
    const found = await api(batch ? "batches/"+t.batch_id : path+"/"+a.run_id);
    if (found.task_id !== t.task_id) throw Error("原任务回执不匹配");
    remember(null);
    return found;
  }
  if (prior) {
    try { return await lookup(); }
    catch (e) {
      if (e.httpStatus !== 404 || !confirm("未查到完整回执。是否使用原请求号再次提交相同输入？"))
        throw Error("原请求 "+id+" 仍待核对，未发起新计算。");
    }
  }
  remember(id);
  try {
    const result = await api(path, {...input,request_id:id});
    if (!(batch ? result.batch_id : result.run_id)) throw Error("未收到运行编号");
    remember(null);
    return result;
  } catch (e) {
    if (e.httpStatus >= 400 && e.httpStatus < 500) {
      remember(null);
      throw e;
    }
    try { return await lookup(); }
    catch { throw Error("提交回执待核对，请查看任务中心。请求号："+id+"。未自动重算。"); }
  }
}

// Opening a run never switches the editor's draft.
function openTaskHistory(initialTask = "", recover = null) {
  const kinds = { single: "单次计算", cases: "批量计算", scan: "参数扫描" };
  const choices = (items) => Object.entries(items).map(([k, v]) => '<option value="'+k+'">'+v+'</option>').join("");
  const statusKeys = ["running", "queued", "partial", "completed", "failed", "cancelled", "publish_pending"];
  const current = state.projectId && state.projectId !== "legacy";
  const pageSize = 10;
  dialog(recover ? "恢复任务" : "任务中心", '<div id="taskHistory">'+
    '<div class="taskBar"><button id="taskBack" title="返回任务列表" hidden>'+icon("ArrowLeft")+'</button>'+
    '<div id="taskFilters"><select aria-label="任务范围" id="taskScope"><option value="">全部可见任务</option>'+
    (current ? '<option value="project_id">当前工程</option>' : '')+'<option value="mine">我提交的</option></select>'+
    '<select aria-label="任务类型" id="taskKind"><option value="">全部类型</option>'+choices(kinds)+'</select>'+
    '<select aria-label="任务状态" id="taskStatus"><option value="">全部状态</option>'+
    choices(Object.fromEntries(statusKeys.map(k => [k, statuses[k]])))+
    '<option value="has_failures">含失败或超时项</option><option value="retried">有重试记录</option></select></div>'+
    '<span id="taskHeading"></span><small id="taskChannel"></small>'+
    '<button id="taskCancel" class="border" hidden>'+icon("Square")+'取消任务</button>'+
    '<button id="taskReconcile" class="border" hidden>'+icon("RotateCcw")+'核对回执</button>'+
    '<button id="taskRefresh" title="刷新任务">'+icon("RefreshCw")+'</button></div>'+
    (recover ? '<div id="taskLookup"><select aria-label="查询方式"><option value="tasks">任务编号</option>'+
      '<option value="task-requests">请求编号</option></select><input aria-label="完整编号" placeholder="输入完整编号" maxlength="80">'+
      '<button class="border" title="按编号查找">'+icon("ArrowRight")+'查找</button></div>' : '')+
    '<div id="taskFeedback" role="status" hidden></div>'+
    '<div id="taskAlert" role="alert" hidden></div><div id="taskContent">正在读取任务…</div>'+
    '<div id="taskPager" hidden><small id="taskTotal"></small><button id="taskPrev" title="上一页">'+
    icon("ArrowLeft")+'</button><button id="taskNext" title="下一页">'+icon("ArrowRight")+'</button></div></div>');
  const root = $("taskHistory"), content = $("taskContent"), alert = $("taskAlert");
  const active = () => root.isConnected && $("dialog").open;
  const readings = new Map();
  let id = initialTask, offset = 0, sequence = 0, timer, steps = [], loading = false;
  let unsubscribe, streamId = "", fallbackUntil = 0, notification;
  function disconnect() {
    unsubscribe?.();
    unsubscribe = undefined;
    streamId = "";
    clearTimeout(notification);
    notification = null;
    if ($("taskChannel")) $("taskChannel").textContent = "";
  }
  function subscribe(t) {
    if (!t.stream_id || Date.now() < fallbackUntil) return false;
    if (streamId === t.stream_id) return true;
    disconnect();
    const target = id;
    streamId = t.stream_id;
    $("taskChannel").textContent = "实时订阅";
    unsubscribe = listenWorkbenchEvents("/api/v2/tasks/"+id+"/events", streamId, t.cursor, {
      change() {
        if (notification) return;
        notification = setTimeout(() => {
          notification = null;
          if (active() && target === id) refresh();
        }, 100);
      },
      reset() { disconnect(); refresh(); },
      denied() {
        disconnect();
        ++sequence;
        clearTimeout(timer);
        content.replaceChildren();
        delete content.dataset.rendered;
        steps = [];
        readings.clear();
        $("taskHeading").textContent = "";
        $("taskCancel").hidden = $("taskReconcile").hidden = $("taskFeedback").hidden = true;
        showError("无法继续访问此任务");
      },
      fallback() {
        disconnect();
        fallbackUntil = Date.now()+15000;
        $("taskChannel").textContent = "订阅中断，轮询中";
        refresh();
      }
    });
    return true;
  }
  const badge = status => '<span class="batchState '+esc(status)+'">'+esc(statuses[status] || status)+'</span>';
  const displayStatus = t => t.active[0]?.status || (t.needs_review && t.status !== "publish_pending" ? "unconfirmed" : t.status);
  const source = t => esc(t.project_name)+" · "+esc(t.creator_name)+" · "+(t.origin === "agent" ? "智能助手" : t.origin === "api" ? "工作台接口" : "后端服务");
  function counts(t) {
    const c = t.counts;
    return '已结束 '+c.finished+' / '+c.total+' · 成功 '+c.completed+
      (c.failed ? ' · 失败 '+c.failed : '')+(c.cancelled ? ' · 中止 '+c.cancelled : '')+
      (c.skipped ? ' · 跳过 '+c.skipped : '')+(c.publish_pending ? ' · 待补传 '+c.publish_pending : '')+
      (c.queued ? ' · 等待 '+c.queued : '');
  }
  function progress(p) {
    if (!p) return "";
    const time = p.step != null ? seconds(p.time_s)+" / "+seconds(p.target_s)+" · "+p.step+" 步" : "";
    return '<small>'+esc(time)+(time && p.elapsed_s != null ? " · " : "")+
      (p.elapsed_s != null ? "耗时 "+elapsed(p.elapsed_s) : "")+'</small>';
  }
  function live(item) {
    if (item.status === "unconfirmed") return '<small class="taskWarn">当前服务未确认执行进度</small>';
    return (item.progress?.fraction != null ? '<progress max="1" value="'+item.progress.fraction+
      '" aria-label="仿真进度"></progress> '+esc(runPercent(item)) : "")+progress(item.progress);
  }
  function row(t) {
    const running = t.active.map(a => (t.step_count > 1 ? '<small>第 '+a.ordinal_no+' 项</small>' : "")+live(a)).join("");
    return '<button class="taskRow" data-task="'+esc(t.task_id)+'"><span><strong>'+esc(t.name)+'</strong>'+
      '<small>'+source(t)+'</small></span><span>'+kinds[t.kind]+'<small>'+at(t.created)+'</small></span>'+
      '<span>'+badge(displayStatus(t))+'<small>'+counts(t)+'</small>'+running+'</span>'+
      icon("ChevronRight")+'</button>';
  }
  function stepRow(s, index) {
    const a = s.attempts.at(-1), key = s.step_id;
    const waiting = {waiting_slot:"等待空闲计算名额", waiting_worker:"等待匹配的执行机"};
    const reason = solverFailureText(s.error) || s.notice || waiting[s.dispatch?.reason];
    const params = Object.entries(s.parameters).map(([k,v]) => esc(k)+" = "+esc(v)).join(" · ");
    const retry = s.dispatch && a && ["failed","timed_out"].includes(s.status);
    const actions = recover ? "" : retry ? '<div class="taskButtons"><button class="border" data-retry="'+index+'">'+
      icon("RotateCcw")+'重试</button></div>' : s.result ? '<div class="taskButtons"><button data-summary="'+index+'" title="查看缆口张力统计">'+
      icon("Activity")+'统计</button><button class="border" data-replay="'+index+'"'+(state.busy ? ' disabled' : '')+
      '>'+icon("Play")+'回放</button></div>' : "";
    const current = s.live_status ? live({status:s.live_status,progress:s.progress}) : progress(s.progress);
    return '<div class="taskStep" data-step="'+esc(key)+'"><span class="taskIndex">'+s.ordinal_no+'</span>'+
      '<div><strong>'+esc(s.name)+'</strong>'+(params ? '<small>'+params+'</small>' : '')+
      '<small>版本 '+esc(short(a?.revision_id || s.source_revision_id))+
      (a ? ' · 运行 '+esc(short(a.run_id)) : ' · 未启动')+
      (s.dispatch?.worker_id ? ' · '+esc(s.dispatch.worker_id) : '')+'</small></div>'+
      '<div>'+badge(s.live_status || s.status)+current+'</div>'+actions+
      (reason ? '<div class="taskReason">'+esc(reason)+'</div>' : '')+
      (readings.has(key) ? '<div class="taskReadings">'+esc(readings.get(key))+'</div>' : '')+'</div>';
  }
  function detail(t) {
    steps = t.steps;
    $("taskHeading").textContent = t.name;
    $("taskCancel").hidden = !!recover || !steps.some(s => s.dispatch && !s.dispatch.cancel_requested &&
      ["queued","running"].includes(s.status));
    $("taskReconcile").hidden = !!recover || !t.needs_review;
    return '<div class="taskMeta">'+badge(displayStatus(t))+' '+kinds[t.kind]+' · '+counts(t)+
      '<small>'+source(t)+' · '+at(t.created)+' · 任务 '+esc(short(t.task_id))+'</small>'+
      (recover ? '<button class="primary" data-recover>'+icon("MessageSquare")+'接回助手</button>' : '')+'</div>'+
      '<div id="taskSteps">'+steps.map(stepRow).join("")+'</div>';
  }
  function query() {
    const params = new URLSearchParams({limit:pageSize, offset});
    if ($("taskKind").value) params.set("kind", $("taskKind").value);
    if ($("taskStatus").value) params.set("status", $("taskStatus").value);
    if ($("taskScope").value === "mine") params.set("mine", "1");
    if ($("taskScope").value === "project_id") params.set("project_id", state.projectId);
    return "tasks?"+params;
  }
  function showError(message) {
    alert.textContent = message;
    alert.hidden = !message;
  }
  async function refresh(reset = false) {
    clearTimeout(timer);
    const seq = ++sequence;
    if (!active() || loading) return;
    if (reset) {
      disconnect();
      fallbackUntil = 0;
      $("taskCancel").hidden = true;
      steps = [];
      content.textContent = "正在读取任务…";
      $("body").scrollTop = 0;
      $("taskPager").hidden = true;
      $("taskHeading").textContent = "";
      $("taskFeedback").hidden = $("taskReconcile").hidden = true;
      $("taskFilters").hidden = !!id;
      if (recover) $("taskLookup").hidden = !!id;
      $("taskBack").hidden = !id;
    }
    try {
      const data = await api(id ? "tasks/"+id : query());
      if (!active() || sequence !== seq) return;
      showError("");
      if (!id && !data.items.length && offset) {
        offset = 0;
        return refresh(true);
      }
      const html = id ? detail(data) : data.items.map(row).join("") || '<div class="taskEmpty">暂无符合条件的计算任务</div>';
      if (content.dataset.rendered !== html || reset) {
        const focused = content.contains(document.activeElement) ? document.activeElement : null;
        const index = focused ? [...content.querySelectorAll("button")].indexOf(focused) : -1;
        content.innerHTML = html;
        content.dataset.rendered = html;
        icons();
        if (index >= 0) content.querySelectorAll("button")[index]?.focus({preventScroll:true});
      }
      if (!id) {
        $("taskPager").hidden = !data.total;
        $("taskTotal").textContent = "共 "+data.total+" 个任务 · 第 "+(1+offset/pageSize)+" / "+Math.ceil(data.total/pageSize)+" 页";
        $("taskPrev").disabled = !offset;
        $("taskNext").disabled = offset+pageSize >= data.total;
      }
      const busy = t => ["queued","running","publish_pending"].includes(t.status);
      if (id && busy(data) && subscribe(data)) return;
      if (id && !busy(data)) disconnect();
      if (id ? busy(data) || data.steps.some(s=>s.notice) || state.busy : data.items.some(busy) || state.busy)
        timer = setTimeout(() => refresh(), 1200);
    } catch (e) {
      if (active() && sequence === seq) {
        content.textContent = "";
        delete content.dataset.rendered;
        $("taskPager").hidden = true;
        showError("任务读取失败："+e.message);
        $("taskReconcile").hidden = true;
        $("taskCancel").hidden = true;
        if ([401,403,404].includes(e.httpStatus)) disconnect();
        if (!e.httpStatus || e.httpStatus >= 500) timer = setTimeout(() => refresh(), 3000);
      }
    }
  }
  if (recover) {
    $("taskScope").value = "mine";
    const [kind, input, lookup] = $("taskLookup").children;
    input.onkeydown = e => { if (e.key === "Enter" && !e.isComposing) { e.preventDefault(); lookup.click(); } };
    lookup.onclick = async () => {
      const key = input.value.trim(), type = kind.value;
      if (!/^[a-z0-9][a-z0-9_.-]{0,79}$/i.test(key)) return showError("请输入完整的任务或请求编号");
      clearTimeout(timer);
      const seq = ++sequence;
      lookup.disabled = true;
      try {
        const data = await api(type+"/"+encodeURIComponent(key));
        if (!active() || seq !== sequence) return;
        if ((type === "tasks" ? data.task_id : data.client_request_id) !== key) throw Error("编号不匹配");
        id = data.task_id;
        refresh(true);
      } catch (e) {
        if (active() && seq === sequence) showError("未能确认原任务，未提交计算。"+e.message);
      } finally { lookup.disabled = false; }
    };
  }
  $("taskFilters").onchange = () => { offset=0; refresh(true); };
  $("taskRefresh").onclick = () => refresh();
  const approvals = new Map();
  async function command(step) {
    if (loading || !id) return;
    const attempt = step?.attempts.at(-1);
    if (!confirm(step ? "确认额外计算一次「"+step.name+"」？仅重试这个失败步骤。" :
                        "取消此任务未完成的计算？已完成的结果会保留。")) return;
    const body = {confirmed:true};
    if (attempt) {
      if (!approvals.has(attempt.attempt_id)) approvals.set(attempt.attempt_id,crypto.randomUUID());
      Object.assign(body,{step_id:step.step_id,attempt_id:attempt.attempt_id,request_id:approvals.get(attempt.attempt_id)});
    }
    loading = root.inert = true;
    clearTimeout(timer);
    ++sequence;
    try {
      await api("tasks/"+id+(step ? "/retry" : "/cancel"),body);
      if (step) readings.delete(step.step_id);
    } catch(e) {
      if (active()) {
        $("taskFeedback").hidden = false;
        $("taskFeedback").textContent = "操作未确认："+e.message;
      }
    } finally {
      loading = root.inert = false;
      if (active()) refresh();
    }
  }
  $("taskCancel").onclick = () => command();
  $("taskReconcile").onclick = async () => {
    if (loading || !id) return;
    clearTimeout(timer);
    ++sequence;
    loading = root.inert = true;
    const note = $("taskFeedback");
    note.hidden = false;
    note.textContent = "正在核对原运行和文件清单…";
    try {
      const result = await api("tasks/"+id+"/reconcile", {});
      note.textContent = "已核对 "+result.reconciled.length+" 次运行，未重算。"+
        (result.task.needs_review ? "仍有记录缺少可确认的回执。" : "");
    } catch (err) {
      note.textContent = "核对未确认："+err.message;
    } finally {
      loading = root.inert = false;
      if (active()) refresh();
    }
  };
  $("taskBack").onclick = () => { id=""; refresh(true); };
  $("taskPrev").onclick = () => { offset-=pageSize; refresh(true); };
  $("taskNext").onclick = () => { offset+=pageSize; refresh(true); };
  $("dialog").addEventListener("close", () => { clearTimeout(timer); disconnect(); }, {once:true});
  content.onclick = async e => {
    const b = e.target.closest("button");
    if (!b || loading) return;
    const {task, summary, replay} = b.dataset;
    if (recover && id && b.hasAttribute("data-recover")) { closeDialog(); return recover(id); }
    if (b.dataset.retry !== undefined) return command(steps[b.dataset.retry]);
    if (task) { id=task; return refresh(true); }
    const step = steps[summary ?? replay], ref = step?.result;
    if (!ref) return;
    const matches = run => run.run_id === ref.run_id && run.case_id === ref.case_id && run.revision_id === ref.revision_id;
    clearTimeout(timer);
    ++sequence;
    loading = true;
    root.inert = true;
    showError("");
    b.textContent = "读取中…";
    try {
      if (summary != null) {
        const result = await api("tasks/"+id+"/steps/"+step.step_id+"/result");
        if (!matches(result)) throw Error("统计与子任务不匹配");
        const r = result.readings;
        readings.set(step.step_id, r.peak == null ? "该运行没有缆口张力时程" :
          "缆口张力 · 输出帧峰值 "+fieldNumber(r.peak)+" N（"+seconds(r.peak_time)+"） · 末帧 "+fieldNumber(r.final)+" N");
      } else {
        await locked(async () => {
          const run = await api("cases/"+ref.case_id+"/runs/"+ref.run_id);
          if (!matches(run) || run.task_id !== id || run.step_id !== step.step_id || run.status !== "completed")
            throw Error("运行与子任务不匹配，未打开结果");
          const frames = await loadRunFrames(run);
          if (!active()) return;
          await loadRecord(run, frames);
          closeDialog();
        });
      }
    } catch (err) {
      if (active()) showError(err.message);
    } finally {
      loading = root.inert = false;
      if (active()) {
        $("taskSteps").innerHTML = steps.map(stepRow).join("");
        delete content.dataset.rendered;
        icons();
        timer = setTimeout(() => refresh(), alert.hidden ? 1200 : 8000);
      }
    }
  };
  return refresh(true);
}
