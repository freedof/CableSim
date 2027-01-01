// Separate the assistant's task commands from its read-only recovery Q&A and from solver submission.
const agentTaskCommands = (() => {
  const base = "agent/task-commands/";
  const actions = {cancel:"确认中止",retry:"确认重试一次",reconcile:"确认核对回执"};
  const kinds = {single:"单次",cases:"批量",scan:"参数扫描"};
  const advice = {
    service_interrupted:"先确认计算服务已恢复；中断不能证明模型不收敛。",
    setup_failed:"先检查输入版本和计算环境，确认能启动求解器。",
    output_invalid:"先核对结果文件与存储状态，不能据此判断计算是否收敛。",
    step_limit:"核对总步数上限、时间步与结束时间。原样重试可能仍到不了目标时刻。",
    nonconvergence:"检查失败时刻附近的载荷变化、时间步和迭代记录。原样重试可能仍不收敛。",
    timed_out:"核对运行时限和最后进度；超时不等于求解不收敛。",
    failed:"请核对任务中心的原始报错，现有记录不足以判断根因。",
    worker_lost:"先核对执行机和原运行回执，避免重复计算。",
    unconfirmed:"请先核对原运行回执，不要直接重算。",
    publish_pending:"核对原结果并补传，无需重算。"
  };
  const ticket = ({project,preview_id,plan_digest}) => ({project,preview_id,plan_digest});
  const label = key => statuses[key] || ({verified:"已完成，结果已核验",blocked:"暂停派发",queued:"排队中",
    unconfirmed:"待核对",publish_pending:"待发布",partial:"部分成功"})[key] || key;
  const current = () => agentTasks.attached ? agentTasks.current?.ref.task_id :
    state.monitor ? state.attempt?.task_id : null;

  function matches(text) {
    if (agentTasks.managing) return true;
    if (agentTasks.attached && !/编号|请求号|任务号/.test(text)) return false;
    return /(?:任务|批次|计算|求解).{0,10}(?:有哪些|列表|记录|历史|进度|排队|状态|跟踪|跟进|中止|重试|监控|恢复|补传|回执|到哪|跑完)/.test(text) ||
      /(?:查询|查一下|有哪些|查看|列出|列一下|找出|看看|跟踪|跟进|盯|监控|恢复|接回|找回|取消|中止|终止|停掉|停止|撤掉|重试|重跑|补传|核对).{0,15}(?:任务|批次|排队|计算进度|计算记录|求解进度|失败项|回执)/.test(text) ||
      /任务编号|请求编号|请求号|任务号|(?:任务|批次|中止|跟踪|重试|找回).{0,10}[a-f0-9]{32}/i.test(text) ||
      /(?:中止|停止|取消|重试|重算).{0,6}(?:当前|这次|本次|这个).{0,5}(?:计算|求解)/.test(text);
  }

  function row(item, note, canOperate) {
    const el=document.createElement("div"), title=document.createElement("strong");
    title.textContent=item.name;
    const details=document.createElement("small");
    details.textContent=item.project_name+" · "+item.task_id.slice(0,8)+" · "+note;
    details.title=item.task_id;
    const button=document.createElement("button");
    button.type="button";
    button.className="border";
    button.innerHTML=icon("Activity")+"跟踪";
    button.onclick=()=>{
      if (!$("agentActions").hidden || $("agentRefresh").disabled || !el.isConnected) return;
      agentTasks.attach(item.task_id,canOperate);
    };
    el.className="taskMatch";
    el.append(title,details,button);
    $("agentSteps").append(el);
  }

  function list(page, canOperate) {
    for (const item of page.items) {
      const counts=item.counts;
      row(item,[kinds[item.kind],item.needs_review?"待核对":label(item.status),
        "完成 "+counts.completed+"/"+counts.total,counts.failed?"失败 "+counts.failed:"",
        new Date(item.created*1000).toLocaleString("zh-CN")].filter(Boolean).join(" · "),canOperate);
    }
    icons();
    const f=page.filters||{};
    const scope=[f.mine?"我提交的":"",kinds[f.kind],f.origin==="agent"?"助手提交":"",
      f.status==="has_failures"?"含失败或超时项":f.status==="retried"?"有重试记录":f.status?label(f.status):""].filter(Boolean);
    return (scope.length?scope.join(" · ")+"，":"")+"共 "+page.total+" 条任务"+(page.items.length ?
      "，显示第 "+(page.offset+1)+" 至 "+(page.offset+page.items.length)+" 条。" : "，本页没有记录。");
  }

  function describeStep(x) {
    const parts=["第 "+x.number+" 项 · "+label(x.status)+
      (x.fraction!=null && x.status==="running" ? " "+runPercent({progress:x}) : ""),
      "已登记 "+x.attempts+" 次",agentTasks.reason(x.reason),
      x.revision_id?"版本 "+x.revision_id.slice(0,8):"",x.run_id?"运行 "+x.run_id.slice(0,8):""];
    let text=parts.filter(Boolean).join(" · ");
    if (x.prior?.length) {
      const history=x.prior.map(a=>"第 "+a.number+" 次："+(agentTasks.reason(a.reason)||label(a.status)));
      if (x.prior[0].number>1) history.unshift("仅列最近 "+x.prior.length+" 次旧记录");
      text+="\n"+history.join("；")+"；第 "+x.attempts+" 次："+label(x.status);
    }
    if (Object.hasOwn(advice,x.reason)) text+="\n建议："+advice[x.reason];
    return text;
  }

  async function prepare(request,mode,confirm,guard,pilot=false,choice) {
    const project=agentTasks.current?.project_id || state.projectId || null;
    const task_id=current() || null;
    const check=()=>{
      guard();
      if ((current()||null)!==task_id || (agentTasks.current?.project_id || state.projectId || null)!==project)
        throw Error("任务或工程已切换，请重新发起请求。");
    };
    let response=await api(base+"preview",{project,request,task_id,mode,selection:choice?.selection,...(pilot?{pilot:true}:{})});
    check();
    if (response.action==="classify") {
      if (!await confirm({taskCommand:true,outbound:response.outbound}))
        return {text:"已取消发送，未执行任务操作。"};
      check();
      response=await api(base+"interpret",ticket(response));
      check();
    }
    const operate=mode==="plan", action=response.action;
    if (action==="clarify") {
      const summary=response.choices ? "\n"+list(response.choices,operate) : "";
      return {text:response.message+summary};
    }
    if (action==="list") return {text:list(response,operate)};
    if (action==="status") {
      const s=await api("agent/context/task",{task_id:response.task_id});
      check();
      row({...s,task_id:response.task_id},kinds[s.facts.kind],operate);
      icons();
      const steps=s.steps.filter(x=>response.step ? x.number===response.step :
        !response.failed_only || ["failed","timed_out"].includes(x.status));
      const details=steps.length?steps.map(describeStep).join("\n"):"当前没有已确认失败或超时的步骤。";
      const failures=steps.filter(x=>["failed","timed_out"].includes(x.status));
      const failed=failures.length===1 && failures[0];
      const issue=failed?.run_id && failed.step_id ?
        {task_id:response.task_id,step_id:failed.step_id,run_id:failed.run_id} : undefined;
      return {issue,text:"任务 "+response.task_id.slice(0,8)+"\n"+details+"\n整项任务："+agentTasks.next(s.facts)};
    }
    if (action==="track" || action==="recover") {
      agentTasks.attach(response.task_id,operate);
      return {text:(action==="track"?"已跟踪任务 ":"已接回原任务 ")+response.task_id.slice(0,8)+"，没有提交新计算。"};
    }
    if (!operate || !Object.hasOwn(actions,action)) throw Error("未授权的任务操作");
    const impact=action==="retry"?"仅按该项原版本额外计算 1 次，保留原失败记录。":
      action==="cancel"?"只中止下列 "+response.steps.length+" 项，保留已完成的结果。":
        "仅按原记录核对回执或补传已生成的文件，不重新计算。";
    const details=response.steps.map(x=>"第 "+x.number+" 项 · "+label(x.status)+
      (action==="retry"?" · "+(agentTasks.reason(x.reason)||"未记录明确原因"):"")+" · 版本 "+x.revision_id.slice(0,8)+
      (x.run_id?" · 第 "+x.attempt_no+" 次运行 "+x.run_id.slice(0,8):" · 尚未启动"));
    if (action==="retry") {
      const x=response.steps[0];
      if (x.input_hash) details.push("原输入指纹 "+x.input_hash.slice(0,12)+" · 不读取当前草稿");
      if (Object.hasOwn(advice,x.reason)) details.push("建议："+advice[x.reason]);
    }
    return {control:response,check,button:actions[action],
      text:[impact,response.project_name+" · "+response.name,"任务 "+response.task_id,...details].join("\n")};
  }

  async function execute({control,check}) {
    check();
    let receipt;
    try {
      receipt=await api(base+"confirm",{...ticket(control),confirmed:true});
    } catch(e) {
      if (e.httpStatus && e.httpStatus<500) throw e;
      check();
      agentTasks.attach(control.task_id);
      return "操作回执未确认，已接回原任务核对。没有重复提交。";
    }
    if (receipt.task_id!==control.task_id || receipt.action!==control.action)
      throw Error("回执与原任务不一致，请核对任务记录。");
    agentTasks.attach(control.task_id,true);
    return {cancel:"中止请求已受理，是否停止以任务实际状态为准。",
      retry:"已登记 1 次额外计算，请查看新的运行编号。",reconcile:"已核对原回执，没有重新计算。"}[control.action];
  }

  const discard = ({control}) => api(base+"discard",ticket(control));
  return {current,matches,prepare,execute,discard};
})();
