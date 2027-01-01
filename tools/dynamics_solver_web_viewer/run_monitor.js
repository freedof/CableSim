const statuses = {
  partial: "部分成功", unconfirmed: "待核对",
  publish_pending: "待补传",
  queued: "等待中", skipped: "已跳过",
  running: "计算中", cancelling: "正在中止", cancelled: "已中止", timed_out: "超时停止",
  completed: "已完成", failed: "计算失败", interrupted: "服务中断", disconnected: "连接中断",
};
const inFlight = (r) => ["queued","running","cancelling"].includes(r.status);
function solverFailureText(message) {
  if (!message) return "";
  if (message === "max_steps reached before t_end" || message.startsWith("insufficient max_steps="))
    return "最大步数不足，无法算到目标时刻。原始信息："+message;
  if (!message.startsWith("non-finite state:")) return message;
  const details = Object.fromEntries([...message.matchAll(/(step|time_s|node|edge|field)=([^ ]+)/g)]
    .map(([,key,value])=>[key,value]));
  const location = details.node != null ? "节点 #"+details.node : details.edge != null ? "单元 #"+details.edge : "";
  const label = {position:"位置",velocity:"速度",acceleration:"加速度",force:"节点力",external_force:"外力模长",
    bending_force:"弯曲力",length:"长度",tension:"张力",strain:"应变",curvature:"曲率"}[details.field] || details.field;
  const at = details.step && details.time_s && label ? "第 "+details.step+" 步（"+details.time_s+" s）"+
    location+"的"+label+"异常。" : "";
  return "数值发散，已停止。"+at+"请核对主时间步和材料单位。停止前的数值也可能不可靠。原始信息："+message;
}
const seconds = (s) => Number(s.toPrecision(7)) + " s";
const elapsed = (s) => s < 60 ? s.toFixed(1) + " s" : Math.floor(s / 60) + " 分 " + Math.floor(s % 60) + " 秒";
function runPercent(run) {
  const f = run.progress?.fraction;
  if (f == null) return "";
  if (f >= 1) return "100%";
  if (f > 0 && f < 0.001) return "<0.1%";
  return (Math.floor(f * 1000) / 10).toFixed(1) + "%";
}
function runFacts(run) {
  const p = run.progress;
  const facts = ["运行 " + short(run.run_id), "版本 " + short(run.revision_id)];
  if (run.created) facts.push(at(run.created) + " 启动");
  if (p && !inFlight(run)) {
    if (p.step != null) facts.push("仿真 " + seconds(p.time_s) + " / " + seconds(p.target_s), p.step + " 步");
    facts.push("耗时 " + elapsed(p.elapsed_s));
  }
  if (run.return_code != null && run.status === "failed") facts.push("退出码 " + run.return_code);
  return '<div class="runFacts"><b class="' + esc(run.status) + '">' + esc(statuses[run.status] || run.status) +
    "</b>" + facts.map((x) => "<span>" + esc(x) + "</span>").join("") + "</div>" +
    (inFlight(run) ? '<div id="runRates" class="runFacts"></div>' : "");
}

function updateRates() {
  const rates = $("runRates"), job = state.monitor, p = state.attempt?.progress;
  if (!rates || !job) return;
  if (job.retry || !p?.step || !(p.elapsed_s > 0)) {
    rates.textContent = job.retry ? "连接中断，保留最近一次进度" : "";
    return;
  }
  const wait = p.elapsed_s - job.lastAdvance;
  if (wait >= 5) {
    rates.textContent = "已 " + Math.floor(wait) + " 秒未收到新步数";
    return;
  }
  const speed = Math.round(p.step / p.elapsed_s).toLocaleString("zh-CN");
  rates.innerHTML = "<span>平均速度　<b>" + speed + " 步/秒</b></span>";
  if (p.elapsed_s >= 1 && p.fraction > 0 && p.fraction < 1 && !job.stopping) {
    const remaining = Math.ceil(p.elapsed_s * (1 - p.fraction) / p.fraction);
    rates.innerHTML += '<span title="按已完成的仿真时间与实际耗时估算，不含结果读取">预计剩余　<b>' +
      elapsed(remaining) + "</b></span>";
  }
}

function renderMonitor() {
  assistant.progress();
  const job = state.monitor;
  $("runMonitor").hidden = !job;
  if (!job) return;
  const r = state.attempt, p = r.progress;
  const stopping = job.stopping || r.status === "cancelling";
  const label = job.retry ? "正在重连" : !inFlight(r) ? (r.status === "completed" ? "读取结果" : statuses[r.status])
    : stopping ? "正在中止" : r.status === "queued" ? "排队中" : p?.fraction === 1 ? "写入结果" : "计算中";
  if ($("runState").textContent !== label) $("runState").textContent = label;
  $("mockRun").querySelector("span").textContent = label;
  $("runTime").textContent = p?.step != null ? seconds(p.time_s) + " / " + seconds(p.target_s) : "等待求解进度";
  $("runPercent").textContent = runPercent(r);
  if (p?.fraction == null) $("runProgress").removeAttribute("value");
  else $("runProgress").value = p.fraction;
  $("runStep").textContent = p?.step != null ? "第 " + p.step.toLocaleString("zh-CN") + " 步" : "运行 " + short(r.run_id);
  $("runElapsed").textContent = p?.elapsed_s != null ? "已用 " + elapsed(p.elapsed_s) : "";
  $("cancelRun").hidden = !state.monitorEnabled;
  $("cancelRun").disabled = stopping || !inFlight(r);
  updateRates();
}

function monitorRequest(job, cancel = false) {
  const path = job.path + (cancel ? "/cancel" : state.monitorEnabled ? "/status" : "");
  return WorkbenchClient.request("/api/v2/" + path, {
    ...(cancel ? { method: "POST", body: "{}" } : {}),
    signal: AbortSignal.timeout(6000),
  });
}

async function cancelRun(confirmed = false) {
  const job = state.monitor;
  if (!job || job.stopping || !["queued","running"].includes(state.attempt.status)) return;
  if (!confirmed && !confirm("中止运行 " + short(state.attempt.run_id) + "？本次计算无法续算，之前完成的结果会保留。")) return;
  job.stopping = true;
  renderMonitor();
  try {
    await monitorRequest(job, true);
    return true;
  } catch {
    if (state.monitor !== job) return;
    job.stopping = false;
    renderMonitor();
    if (confirmed) throw Error("未确认中止，请核对运行状态后重试");
    toast("未确认中止，请核对运行状态后重试");
  }
}

const activeRunKey = "workbench.activeRun";
function rememberRun(run) {
  try {
    if (run) sessionStorage.setItem(activeRunKey, JSON.stringify([run.case_id, run.run_id]));
    else sessionStorage.removeItem(activeRunKey);
  } catch { /* The history dialog still works if browser storage is blocked. */ }
}

function transientRunRead(error) {
  return error.incompleteRun || error instanceof TypeError || ["AbortError","TimeoutError"].includes(error.name) ||
    [408,429,500,502,503,504].includes(error.httpStatus);
}

// A reconnect only wakes a read. Never replay the submit, approval or cancel request.
function waitForRunConnection(retry) {
  return new Promise(resolve => {
    function wake() {
      window.removeEventListener("online",wake);
      clearTimeout(timer);
      resolve();
    }
    const timer=setTimeout(wake,navigator.onLine===false ? 10000 : 1000 * 2**(retry-1));
    window.addEventListener("online",wake);
  });
}

async function watchRun(run) {
  const job = { path: "cases/" + run.case_id + "/runs/" + run.run_id, retry: 0, lastAdvance: run.progress?.elapsed_s || 0 };
  const page = {project:state.projectId, caseId:state.caseId, revision:state.revision_id, draft:state.draft};
  const current = () => state.monitor===job && state.projectId===page.project && state.caseId===page.caseId &&
    state.revision_id===page.revision && state.draft===page.draft;
  function verify(row) {
    if (!row?.run_id || !row.case_id || !row.status)
      throw Object.assign(Error("运行记录不完整"),{incompleteRun:true});
    if (row.run_id!==run.run_id || row.case_id!==run.case_id || row.revision_id!==run.revision_id ||
        (row.task_id && run.task_id && row.task_id!==run.task_id)) throw Error("运行编号或版本不匹配");
  }
  rememberRun(run);
  pause();
  $("viewport").classList.remove("large");
  for (const side of ["left", "right"]) $(side).classList.remove("open");
  Object.assign(state, { monitor: job, attempt: run, result: false, tab: "log" });
  if (currentRun(run)) {
    clearTimeout(runRefreshTimer);
    versionRuns={...versionRuns,checking:true};
  }
  const feed=monitorFeed(run.task_id,job.path+"/status");
  let record, frames;
  try {
    render();
    while (current()) {
      try {
        if (!inFlight(state.attempt)) {
          record=run.config && !inFlight(run) ? run : await api(job.path);
          verify(record);
          if (!current()) break;
          if (record.status==="completed") frames=await loadRunFrames(record);
          break;
        }
        const sample = (job.retry ? null : await feed.next()) ?? await monitorRequest(job);
        if (!current()) break;
        verify(sample);
        const changed = state.attempt.status !== sample.status;
        if (sample.progress?.step !== state.attempt.progress?.step) job.lastAdvance = sample.progress?.elapsed_s || 0;
        state.attempt = sample;
        job.retry = 0;
        if (changed && state.tab === "log") renderDock();
      } catch (cause) {
        if (!current()) break;
        const denied=feed.denied || [401,403,404].includes(cause.httpStatus);
        const retryable=!denied && transientRunRead(cause);
        if (!retryable || ++job.retry>4) {
          const error=denied ? "已停止监控：任务不存在或已无权访问。" :
            retryable ? "运行状态待核对，恢复连接后请查看原运行，勿重复提交。" : cause.message;
          state.attempt = { ...state.attempt, status: "disconnected", error };
          state.tab = "log";
          if (currentRun(run)) deferRunCheck(run,denied);
          if (!retryable) rememberRun(null);
          throw Error(error);
        }
        renderMonitor();
        await waitForRunConnection(job.retry);
        continue;
      }
      renderMonitor();
    }
    if (!current()) throw Error("页面已变化，请重新打开结果。");
    rememberRun(null);
  } finally {
    feed.close();
    if (state.monitor===job) {
      state.monitor = null;
      renderMonitor();
    }
  }
  await loadRecord(record,frames);
}

function resumeMonitor() {
  let pair;
  try { pair = JSON.parse(sessionStorage.getItem(activeRunKey)); } catch { return; }
  if (!Array.isArray(pair) || pair.length !== 2 || !pair.every((id) => /^[a-f0-9]{32}$/.test(id))) return;
  const [caseId, runId] = pair;
  safe(() => locked(async () => {
    if (!await openCase(caseId)) return;
    const run = await api(endpoint() + "/runs/" + runId);
    if (run.run_id!==runId || run.case_id!==caseId) throw Error("运行编号不匹配");
    await watchRun(run);
  }));
}
