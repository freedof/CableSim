// Task Q&A is read-only. Only a separate user decision can request one extra attempt.
const agentTasks = (() => {
  let id, snapshot, notify, previousMode, unsubscribe, timer, generation = 0, paused = false;
  const followKey="workbench.followTask";
  let restoreId, failures=0, managing=false;
  try { restoreId=sessionStorage.getItem(followKey); } catch { /* optional tab recovery */ }
  const milestones = {
    proposed:"计划已提出",approved:"用户已批准",queued:"已入队",claimed:"执行机已接单",
    running:"开始计算",completed:"计算完成",published:"结果已发布",failed:"计算失败",blocked:"派发暂停",
    timed_out:"计算超时",unconfirmed:"执行未确认",cancel_requested:"请求中止",cancelled:"已中止",
    publish_pending:"等待发布",skipped:"未执行",plan_completed:"计划执行完成",plan_blocked:"计划待核对",
    plan_failed:"原计划失败",plan_cancelled:"计划已取消",retry_approve:"用户批准额外重试",retry_decline:"用户拒绝重试"
  };
  const reasons = {
    service_interrupted:"计算服务中断",
    setup_failed:"运行准备失败，求解器未启动",output_invalid:"运行文件校验失败",
    waiting_worker:"等待匹配的在线执行机",waiting_slot:"等待空闲计算名额",claimed:"执行机已接单，等待启动",
    step_limit:"达到计算步数上限",nonconvergence:"求解未收敛",timed_out:"达到计算时限",
    worker_lost:"执行机失联，尚未确认停止",blocked:"版本或授权变化，派发暂停",
    unconfirmed:"运行或文件回执待核对",publish_pending:"结果待发布，暂不能比较",
    failed:"任务失败，未识别出具体原因",cancelled:"计算已中止",skipped:"本项未执行"
  };
  const labels = {...statuses, queued:"排队中", blocked:"暂停派发", verified:"结果已核验", completed:"已完成，待验文件"};
  const analysis = {pending:"等待原计划分析", verified:"已核验", unconfirmed:"分析待核对",
    stopped:"分析已停止", other_attempt:"本次运行不是原审批的那一次"};
  const shortId = value => value.slice(0,8);

  function next(f) {
    const c = f.counts, a = f.approval;
    if (c.publish_pending) return "结果待补传，请在任务中心核对原运行。";
    if (f.tracking?.review_stop==="timeout") return "自动验收超时，未判定是否达标。求解状态以原任务为准。";
    if (f.tracking?.review_stop==="missing") return "缺少完整的保存帧，无法判断是否达标。";
    if (f.needs_review) return (reasons[f.steps.find(s=>reasons[s.reason])?.reason] || "进度或回执待核对")+"。未发起新计算。";
    if (f.tracking?.retry_choice==="decline" && !f.tracking.budget.extra_attempts) return "已选择不重试，原计算失败。";
    if (f.tracking?.plan_state==="blocked") return "原计划暂停，请到计划记录核对。未发起新计算。";
    if (c.cancelling) return "已请求中止，等待原任务确认。";
    if (c.running || c.queued) return reasons[f.steps.find(s=>s.status==="queued")?.reason] || "已登记，等待原任务完成。";
    if (a?.analysis==="other_attempt") return "当前是额外尝试，不沿用原计划的验收结论。";
    if (f.tracking?.plan_state==="failed") return "原计划失败，重试需要单独批准，不会自动重算。";
    if (c.failed || c.timed_out || c.cancelled || c.skipped) return "任务已结束，请到任务中心查看未完成项。";
    if (a && !["not_requested","verified"].includes(a.analysis)) return analysis[a.analysis];
    if (a?.review) {
      const r = a.review;
      return "第 "+r.attempt+" / "+r.max_runs+" 档 · 上限 "+r.limit_N+" N · "+
        (r.status==="passed"?"已达标":r.status==="exhausted"?"未达标，额度已用完":
         r.continued?"未达标，第二档已批准":"未达标，第二档需单独审批");
    }
    if (a?.comparison==="unavailable") return "计算已完成，参考峰值不可比。请查看原计划。";
    if (a?.comparison==="recorded") return "计算已完成，原计划已记录参考峰值对比。";
    return "已完成，可在原任务中查看结果。";
  }
  function render(s) {
    const f = s.facts, a = f.approval, trace=s.trace, b=trace.budget;
    const row = (label, value, note="", warn=false) => '<div><span>'+esc(label)+
      (note?'<small>'+esc(note)+'</small>':'')+'</span><b'+(warn?' class="warn"':'')+'>'+esc(value)+'</b></div>';
    $("recoveryTitle").textContent = s.name;
    $("recoveryTitle").title = s.project_name+" · "+s.name+" · "+id;
    $("recoverySteps").innerHTML = (a?.submitted ? row(a.saved?"保存工况 · 提交计算":"使用已存版本 · 提交计算",
      "已完成","原审批额度已用 "+a.used_runs+" / "+a.approved_runs) : "")+
      (b && (trace.deadline || b.extra_attempts) ? row("原目标 "+b.submitted+" / "+b.limit+" 档已提交","未占用 "+b.remaining+" 档",
        [b.available?"可另行申请 "+b.available+" 档":"",b.reserved?"已预留 "+b.reserved+" 档":"",
          b.extra_attempts?"另有 "+b.extra_attempts+" 次额外尝试":"",
          trace.deadline && s.active?"自动核对截止 "+new Date(trace.deadline*1000).toLocaleTimeString("zh-CN"):""].filter(Boolean).join(" · ")):"")+
      s.steps.map(step=>{
        const pct = step.status==="running" && step.fraction!=null ? " "+runPercent({progress:step}) : "";
        const note = step.run_id ? "运行 "+shortId(step.run_id)+" · 第 "+step.attempts+" 次尝试" : "尚无运行编号";
        return row(f.total===1?"求解":step.number+" · "+step.name, labels[step.status]+pct,
          note+(reasons[step.reason]?" · "+reasons[step.reason]:""),
          ["blocked","unconfirmed","failed","timed_out","publish_pending"].includes(step.status));
      }).join("")+(a?.analysis==="verified" ? row("缆口张力峰值",fieldNumber(a.peak_N)+" N",
        "保存帧 · "+seconds(a.peak_s)+" · 共 "+a.samples+" 帧") : "");
    $("recoveryNext").className = f.needs_review || trace.retry || f.counts.failed || f.counts.timed_out ? "warn" : "";
    $("recoveryNext").textContent = (f.total>1 ? "已核验 "+(f.counts.verified||0)+" / "+f.total+" · " : "")+next(f);
    $("recoveryRetry").hidden=!trace.retry;
    const details=$("recoveryTrace"), numbers=new Map(s.steps.map(step=>[step.step_id,step.number]));
    const basis=trace.basis;
    $("recoveryBasis").textContent=basis ? [
      basis.limit_N!=null?"缆口峰值上限 "+basis.limit_N+" N":"",
      basis.model_calls?"本档规划 "+basis.model_calls+" / "+basis.model_limit+" 次":"",
      basis.skills.join("、"), "原版本 "+shortId(basis.revision),
      basis.snapshot?"审批快照 "+shortId(basis.snapshot):"", basis.reference?"参考 "+shortId(basis.reference):""
    ].filter(Boolean).join(" · ") : "";
    details.hidden=!trace.events.length && !trace.partial;
    details.querySelector("ol").innerHTML=trace.events.map(event=>{
      const date=new Date(event.at*1000), n=numbers.get(event.step_id);
      return '<li><time title="'+esc(date.toLocaleString("zh-CN"))+'">'+
        esc(date.toLocaleTimeString("zh-CN",{hour12:false}))+'</time><span>'+
        (n && f.total>1?n+" · ":"")+esc(milestones[event.action] || event.action)+'</span><small>'+
        esc(event.run_id ? shortId(event.run_id) : "")+'</small></li>';
    }).join("");
    details.querySelector(":scope > small").textContent=trace.partial?"仅列最近可核对的关键事件":"";
  }
  function stop() {
    ++generation;
    clearTimeout(timer);
    unsubscribe?.();
    unsubscribe = null;
  }
  function placeholder(message) {
    snapshot = null;
    $("recoveryBasis").textContent="";
    $("recoveryTitle").textContent = "任务 "+shortId(id);
    $("recoveryTitle").removeAttribute("title");
    $("recoverySteps").replaceChildren();
    $("recoveryTrace").querySelector("ol").replaceChildren();
    $("recoveryTrace").hidden=$("recoveryRetry").hidden=true;
    $("recoveryNext").textContent = message;
  }
  async function refresh(poll = false) {
    if (!id || paused) return;
    stop();
    const token = generation;
    try {
      const s = await api("agent/context/task",{task_id:id});
      if (token!==generation) return;
      if (s.ref.digest!==snapshot?.ref.digest) agentLifecycle.update(s);
      snapshot = s;
      failures=0;
      render(s);
      notify(false);
      const watch = s.active || ["waiting","executing"].includes(s.trace.plan_state) || s.facts.approval?.analysis==="pending" ||
        ["publish_pending","blocked"].some(key=>s.facts.counts[key]) || (s.facts.counts.unconfirmed && s.stream_id);
      if (!watch) return;
      const update = () => {
        if (token!==generation) return;
        stop();
        timer = setTimeout(()=>refresh(),200);
      };
      if (!poll && s.stream_id && (s.active || s.facts.needs_review)) {
        unsubscribe = listenWorkbenchEvents("/api/v2/tasks/"+id+"/events",s.stream_id,s.cursor,{
          change:update, reset:update, denied:()=>{ if (token===generation) refresh(); },
          fallback:()=>{ if (token===generation) refresh(true); }
        });
      }
      // Plan analysis can finish after the final solver event.
      timer = setTimeout(()=>refresh(),unsubscribe ? 15000 : 2500);
    } catch (e) {
      if (token!==generation) return;
      stop();
      snapshot=null;
      $("recoveryRetry").hidden=true;
      if (!e.httpStatus || e.httpStatus>=500) {
        $("recoveryNext").textContent="连接中断，正在核对原任务。当前显示的是上次进度。";
        timer=setTimeout(()=>refresh(),Math.min(15000,1000*2**Math.min(failures++,4)));
      } else {
        placeholder("无法确认任务，请刷新或重新选择。未发起新计算。");
      }
      notify(false);
    }
  }
  async function decide(choice) {
    const offer=snapshot?.trace.retry;
    if (!offer) return;
    const retry=choice==="approve";
    if (!await assistant.confirmAction(retry?"重试计算":"不再重试",
        retry?"按原输入额外计算一次，原计划的失败结果会保留。":"确认不重试这次失败的计算？",
        retry?"确认重试":"确认不重试")) return;
    if (JSON.stringify(offer)!==JSON.stringify(snapshot?.trace.retry))
      return toast("重试条件已变化，请核对当前任务。未提交决定。");
    stop();
    const token=generation;
    $("recoveryRetry").hidden=true;
    try {
      const {plan_id,...body}=offer;
      await api("agent/plans/"+plan_id+"/retry",{...body,choice,confirmed:true});
    } catch(e) {
      if (token===generation) toast(e.httpStatus && e.httpStatus<500 ? e.message : "重试决定尚未确认，正在核对原记录。未重复提交。");
    } finally {
      if (token===generation) refresh();
    }
  }
  function reset() {
    stop();
    id = snapshot = null;
    managing=false;
    try { sessionStorage.removeItem(followKey); } catch { /* optional */ }
    $("agentRecovered").hidden = true;
    $("recoveryBasis").textContent="";
    $("recoveryTrace").querySelector("ol").replaceChildren();
    $("recoveryRetry").hidden=true;
    $("recoverySteps").replaceChildren();
    $("recoveryTitle").textContent = $("recoveryNext").textContent = "";
    $("recoveryTitle").removeAttribute("title");
  }
  function taskMode(enable) {
    managing = enable && !$("recoveryManage").hidden;
    $("agentScope").value = managing ? "normal" : "answer";
    $("recoveryManage").setAttribute("aria-pressed",String(managing));
    $("recoveryManage").title=managing ? "切回只读问答" : "切换到任务操作模式";
  }
  function attach(task, operate=false) {
    if (!id) previousMode = $("agentScope").value;
    id = task;
    failures=0;
    $("recoveryTrace").open=false;
    try { sessionStorage.setItem(followKey,task); } catch { /* optional */ }
    taskMode(operate);
    $("agentRecovered").hidden = false;
    $("agentRecovered").scrollTop=0;
    placeholder("正在读取任务…");
    notify(true);
    refresh();
  }
  function setup(changed) {
    notify = changed;
    $("recoveryManage").onclick = () => {
      taskMode(!managing);
      notify(true);
    };
    $("recoveryTrack").onclick = () => agentLifecycle.follow(snapshot);
    $("agentTasks").onclick = () => {
      agentThreads.close();
      openTaskHistory("", attach);
    };
    $("recoveryDetail").onclick = () => openTaskHistory(id);
    $("recoveryRefresh").onclick = () => refresh();
    $("approveRetry").onclick = () => decide("approve");
    $("declineRetry").onclick = () => decide("decline");
    $("recoveryClose").onclick = () => {
      reset();
      $("agentScope").value = previousMode;
      notify(true);
    };
  }
  function restore() {
    const saved=restoreId;
    restoreId=null;
    if (!id && saved && /^[a-f0-9]{32}$/.test(saved)) attach(saved);
  }
  return {setup,reset,attach,next,restore,reason:key=>reasons[key], pause(){paused=true;stop();}, resume(){paused=false;refresh();},
    get managing(){return managing;}, get attached(){return !!id;}, get current(){return snapshot;}};
})();
