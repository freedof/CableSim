// Only stable business objects can leave this tab. The server owns the operation list.
const agentPlans = (() => {
  const states = {pending:"待审批", approved:"已批准", rejected:"已拒绝", expired:"已过期",
    executing:"执行中", waiting:"已提交计算", completed:"已完成", failed:"计算失败",
    blocked:"需核对", cancelled:"已取消"};
  const date = seconds => new Date(seconds*1000).toLocaleString("zh-CN",{hour12:false});
  function text(p) {
    if (p.state==="completed" && p.recipe.skill) {
      if (p.receipt.analysis?.items) return "计算完成 · 已分项判读";
      const verdict={passed:"差值达标",exceeded:"差值超限",measured:"未设容差",insufficient:"证据不足",recorded:"已提取峰值"};
      return "计算完成 · "+(verdict[p.receipt.analysis?.status] || "待核对");
    }
    if (p.state==="completed" && p.recipe.goal) {
      const review = p.receipt.review;
      const label = {passed:"已达标",needs_approval:"未达标",exhausted:"未达标",
        missing:"证据不足",timeout:"核对超时"}[review?.status] || "尚未核验";
      return "计算完成 · "+label;
    }
    return states[p.state] || p.state;
  }
  async function destination(chooseRecord,check) {
    if (state.projectId && state.projectId !== "legacy") return state.projectId;
    const items = (await api("projects")).items.filter(p=>p.project_id!=="legacy");
    if (!items.length) throw Error("请先创建目标工程，再申请后台执行");
    if (items.length===1) return items[0].project_id;
    check();
    const selected=await chooseRecord({choose:"计划的目标工程",
      choices:items.map(p=>({id:p.project_id,label:p.name}))});
    if (!selected) throw Error("未选择目标工程");
    return selected;
  }
  async function bind(turn, copy, steps, check, pinned, chooseRecord) {
    if (!turn || !(copy || steps.some(s=>["run_solver","save_case"].includes(s.tool)))) return;
    const target = {};
    if (pinned) {
      if (copy || steps.length!==1 || steps[0].tool!=="run_solver" || !pinned.revision_id ||
          !state.caseId || pinned.case_id!==state.caseId || (pinned.head_revision_id || pinned.revision_id)!==state.revision_id)
        throw Error("所选工况版本已改变，请重新确认。");
      Object.assign(target,{case_id:pinned.case_id,revision_id:pinned.revision_id});
    } else if (!copy) {
      if (!state.caseId || !state.revision_id || state.draftDirty || state.projectId==="legacy")
        throw Error("后台计划需要固定输入，请先保存工况，再重新规划");
      Object.assign(target,{case_id:state.caseId,revision_id:state.revision_id});
    }
    const project_id = await destination(chooseRecord,check);
    check();
    return api("agent/plans",{turn_id:turn,project_id,...target});
  }
  const active=p=>["approved","executing","waiting"].includes(p.state);
  const liveStatus=p=>p.receipt.stop_requested && active(p)?"正在中止":
    ({queued:"排队中",claimed:"已分配",running:"计算中",blocked:"派发暂停",unconfirmed:"执行机失联，待核对",
      cancelling:"正在中止",publish_pending:"等待结果发布",completed:"正在核对结果"})[p.dispatch] || text(p);
  async function decide(p,choice) {
    const path="agent/plans/"+p.plan_id;
    const body={digest:p.digest};
    if (["cancel","resume"].includes(choice)) body.confirmed=true;
    try { return await api(path+"/"+choice,body); }
    catch(e) {
      if (e.httpStatus && e.httpStatus<500) throw e;
      // A lost reply is not proof that the command failed.
      const current=await api(path);
      if (current.digest===p.digest && (current.decision===choice ||
          (choice==="cancel" && (current.state==="cancelled" || current.receipt.stop_requested ||
           current.dispatch==="cancelling")) ||
          (choice==="resume" && current.receipt.rechecks>(p.receipt.rechecks||0)))) return current;
      throw Error("操作尚未确认，请刷新后台计划。未重复提交。");
    }
  }
  function steps(p) {
    const s=p.recipe, r=p.receipt;
    const items=s.skill==="result-verification" ? [["variants","新建独立对照"],["solve","逐组计算"],["analyze","核对输出"]] :
      s.skill ? [["variants","新建并核对网格"],["solve","按档计算"],["analyze","核对张力峰值"]] : [["validate",s.changes.length?"修改并校验参数":"校验输入"]];
    if (!s.skill) {
      if (s.save) items.push(["save",s.reference?"新建并保存副本":"保存新版本"]);
      items.push(["verify","核对版本与附件"]);
      if (s.runs) items.push(["submit","提交任务"],["solve",s.save?"运行新版本":"运行指定版本"]);
      if (s.tools.includes("get_tension_history")) items.push(["analyze","提取缆口张力峰值"]);
    }
    if (!p.decision || p.decision==="reject") return '<div>'+items.map(a=>a[1]).join(" → ")+'</div>';
    const index=p.state==="completed"?items.length:items.findIndex(a=>a[0]===(r.stage || items[0][0]));
    const labels={done:"完成",next:"待执行",current:"处理中",paused:"待核对",skip:"已停止",failure:"失败"};
    return '<ol class="planSteps">'+items.map(([key,title],i)=>{
      let kind=i<index?"done":i===index?"current":"next";
      if (kind==="current" && p.state==="blocked") kind="paused";
      if (kind==="current" && p.state==="failed") kind="failure";
      if (kind!=="done" && (p.state==="cancelled" || (kind==="next" && p.state==="failed"))) kind="skip";
      const solve=key==="solve" && kind==="current";
      const fraction=solve?p.progress?.fraction:null;
      const meter=fraction!=null?'<progress max="1" value="'+Number(fraction)+'"></progress>':'';
      const label=solve?liveStatus(p)+" "+runPercent(p):labels[kind];
      return '<li class="step-'+kind+'"><span>'+title+'</span><small>'+esc(label)+'</small>'+meter+'</li>';
    }).join("")+'</ol>';
  }
  function goalSummary(p) {
    const g=p.recipe.goal, r=p.receipt.review;
    if (!g) return "";
    const tone=!r?"":r.status==="passed"?"passed":"attention";
    const actual=p.receipt.peak_N!=null ? '<div>实测 '+esc(p.receipt.peak_N)+' N · '+
      esc(p.receipt.peak_s)+' s · '+esc(p.receipt.samples)+' 帧</div>' : '';
    const reason=p.receipt.continuation?"首档未达标，第二档已批准。":r?.reason;
    return '<div class="planGoal '+tone+'"><b>第 '+esc(g.attempt)+' / '+esc(g.max_runs)+
      ' 档 · 全程缆口保存帧峰值 ≤ '+esc(g.limit_N)+' N</b>'+actual+
      (reason?'<div>'+esc(reason)+'</div>':'')+
      '<small>规划调用 '+esc(g.model_calls)+' / '+esc(g.model_limit)+' · 审批后 '+esc(g.review_seconds)+
      ' s 内自动核对 · 每档单独审批</small></div>';
  }
  function assessment(items) {
    if (!items?.length) return "";
    return '<div class="verifyFindings">'+items.map(item=>{
      const tone=item.status==="within"?"verified":item.status==="exceeded"?"notice":"";
      return '<div><b class="'+tone+'">'+esc(item.title+" · "+item.label)+'</b><div>'+esc(item.message)+'</div>'+
        (item.next_check?'<small>建议：'+esc(item.next_check)+'</small>':'')+'</div>';
    }).join("")+'<small>仅判读保存帧。未追加计算，新对照需另行审批。</small></div>';
  }
  function limitsSummary(s) {
    return (s.criteria||[]).filter(c=>s.limits?.[c.topic]).map(c=>
      c.title+"上限："+Object.entries(c.fields).map(([k,[title,unit]])=>
        title+" ≤ "+s.limits[c.topic][k]+" "+unit).join("、"));
  }
  function allowance(s) {
    return Math.min(3,s.run_limit,s.chain?s.chain.max_runs-s.chain.spent:3);
  }
  function nextRound(r) {
    const step=r.next_round;
    if (!step) return "";
    const advice=r.next_plan_id?["已生成后续计划 "+short(r.next_plan_id)+"，以该计划审批状态为准。"]:
      step.reason?[step.reason]:["建议下一轮 · 尚未提交",...step.options.map(c=>
        c.targets.join("、")+" · "+c.label+" "+c.previous+" → "+c.value+" "+c.unit)];
    return '<div class="planGoal"><b>第 '+esc(step.round)+" / "+esc(step.max_rounds)+" 轮 · 累计计算 "+
      esc(step.spent)+" / "+esc(step.max_runs)+" 次</b>"+advice.map(t=>'<div>'+esc(t)+'</div>').join("")+
      step.notes.map(t=>'<small>'+esc(t)+'</small>').join("")+'</div>';
  }
  function summary(p, change) {
    const s=p.recipe, r=p.receipt;
    const lines = s.skill==="result-verification" ? [
      s.project+" / "+s.name+" · 方案第 "+(s.edit_no+1)+" 版",
      "复用运行 "+short(s.source.run_id)+" · 新建独立工程，计划计算 "+s.runs+" 次",
      ...(s.chain && p.state==="pending"?["第 "+s.chain.round+" / "+s.chain.max_rounds+" 轮 · 前序 "+s.chain.spent+" 次，剩余 "+
        (s.chain.max_runs-s.chain.spent)+" 次 · 沿用原判读上限"]:[]),
      ...(s.round_policy && !s.chain && p.state==="pending"?["本方案最多 "+s.round_policy.max_rounds+" 轮、累计 "+
        s.round_policy.max_runs+" 次新增计算。每轮单独审批。"]:[]),
      ...(s.runs>allowance(s)?["单次上限 "+allowance(s)+" 组，请调整方案后再审批。"]:[]),
      "每组只改原工况的一项参数，不重算原工况。",
      ...s.variants.map((c,i)=>{
        const reading=r.readings?.[i];
        const grid=c.segments?"（实际 "+Number(c.actual_m.toPrecision(7))+" m，"+c.segments+" 段）":"";
        return (i+1)+". "+c.targets.join("、")+" · "+c.label+" "+(c.previous??c.old)+" → "+c.value+" "+c.unit+grid+
          (reading?.peak!=null?" · 最大值 "+Number(reading.peak.toPrecision(7))+" N（"+fmt(reading.peak_s)+" s）":reading?.issue || "");
      }),
      ...limitsSummary(s),
      r.analysis?.message || "完成后按保存帧判读。未设上限的项目仅报告测量结果。"
    ] : s.skill ? [
      "网格收敛性后台计算 v"+s.version+" · "+s.project+" / "+s.name,
      "基准版本 "+short(s.revision_id)+" · 新建独立工程，"+s.runs+" 个工况",
      "计划计算 "+s.runs+" 次 · 预算上限 "+s.budget+" 次 · 执行阶段不调用模型",
      ...s.grids.map((g,i)=>{
        const reading=r.readings?.[i];
        const actual=g.ds_m===g.actual_m?"":"（实际 "+Number(g.actual_m.toPrecision(7))+" m）";
        return g.ds_m+" m · "+g.segments+" 段"+actual+
          (reading?.peak!=null?" · 峰值 "+Number(reading.peak.toPrecision(7))+" N（"+fmt(reading.peak_s)+" s）":
          reading?.issue || g.note || "");
      }),
      r.analysis?.message || (s.tolerance_N==null?"最细两档峰值差：未设容差":"最细两档峰值差 ≤ "+s.tolerance_N+" N"),
      ...(s.prior.length || s.prior_batches.length ? ["已有基准运行或同档批次。本计划全部新算，已有结果可另做只读核对。"] : []),
      ...(r.attempts!=null ? ["实际启动 "+r.attempts+" 次 · 完成 "+r.completed+" 次"] : [])
    ] : [s.project+" / "+s.name,
      s.reference ? "参考基准："+s.reference.title : "基准版本："+s.revision_id,
      ...s.changes.map(change), ...s.reviews.map(v=>v.title+(v.detail?"："+v.detail:"")),
      s.runs?(s.goal?"本档运行上限：1 次":"运行上限：1 次"):"仅保存，不启动计算"];
    if (p.state==="pending") lines.push("审批截止："+date(p.expires));
    if (p.decision) lines.push((p.decision==="approve"?"批准":"拒绝")+"时间："+date(p.decided));
    if (r.recoveries) lines.push("服务接续核对："+r.recoveries+" 次");
    if (r.rechecks) lines.push("人工重新核对："+r.rechecks+" 次");
    const ids={"工程":s.project_id,"基准工况":s.case_id,"参考摘要":s.reference?.digest,
      "上一轮计划":s.chain?.plan_id,"前序运行":s.chain?.prior.map(r=>r.ref.run_id).join("、"),
      "输入摘要":s.candidate_digest, "计划":p.plan_id, "审批摘要":p.digest, "工况":r.case_id,
      "版本":r.revision_id, "任务":p.task_id, "运行":r.run_id, "规则":s.rules,
      "技能摘要":s.skill_digest, "原始版本":s.skill && s.revision_id, "批次":r.batch?.batch_id,
      "对照工程":r.project_id, "分析摘要":r.report_digest, "基准运行":s.source?.run_id,
      "已有基准运行":s.prior?.join("、"),"已有同档批次":s.prior_batches?.join("、"),
      "上一档计划":s.parent?.plan_id, "下一档计划":r.continuation, ...s.assets};
    for (const [i, ref] of (s.mentions || []).entries()) {
      ids["@"+(i+1)+" 只读来源"] = [ref.case_id,ref.revision_id,ref.run_id,ref.kind,ref.frame!=null?"第 "+(ref.frame+1)+" 帧":null,ref.index]
        .filter(v=>v!=null).join(" · ");
    }
    return goalSummary(p)+lines.map((t,i)=>'<div'+(i===0?' class="planTitle"':'')+'>'+esc(t)+'</div>'+
      (i===0?nextRound(r)+assessment(r.analysis?.items):"")).join("")+steps(p)+
      (!s.goal && r.peak_N!=null ? '<div class="planMetric">缆口保存帧峰值 '+esc(fmt(r.peak_N))+' N · '+esc(fmt(r.peak_s))+' s</div>' : '')+
      (r.comparison ? '<div>'+esc(r.comparison.reason || "与参考峰值之差 "+fmt(r.comparison.difference_N)+" N")+'</div>' : '')+
      (r.error?'<div class="notice">'+esc(r.error)+'</div>':'')+
      '<details><summary>编号与摘要</summary>'+Object.entries(ids).filter(([,v])=>v)
        .map(([k,v])=>'<div>'+esc(k)+"："+esc(v)+'</div>').join("")+'</details>';
  }
  function actions(p) {
    const buttons=[];
    if (p.state==="pending" && p.recipe.skill==="result-verification")
      buttons.push('<button class="border" data-study-adjust>'+icon("SlidersHorizontal")+'调整方案</button>');
    if (p.state==="pending") {
      buttons.push('<button class="border" data-decision="reject">拒绝</button>');
      if (p.recipe.skill!=="result-verification" || p.recipe.runs<=allowance(p.recipe))
        buttons.push('<button class="primary" data-decision="approve">批准后台执行</button>');
    }
    if (p.state==="completed" && p.receipt.next_round?.options.length)
      buttons.push('<button class="border" data-followup>'+icon("ListChecks")+
        (p.receipt.next_plan_id?"查看下一轮":"预览下一轮")+'</button>');
    if (p.receipt.batch) buttons.push('<button class="border" data-study-batch>'+icon("Layers")+'查看批次</button>');
    const combined=p.state==="completed" && p.recipe.skill==="result-verification" && p.receipt.next_round;
    if (p.receipt.analysis) buttons.push('<button class="border" data-study-report>'+icon("FileText")+
      (combined?"本轮报告":"分析报告")+'</button>');
    if (combined) buttons.push('<button class="border" data-verification-report>'+icon("Files")+'综合报告</button>');
    if (p.task_id) buttons.push('<button class="border" data-plan-task>查看任务</button>',
      '<button class="border" data-plan-track>'+icon("Activity")+'跟踪任务</button>');
    if (p.state==="blocked" && (p.task_id || Date.now()<p.expires*1000))
      buttons.push('<button class="border" data-decision="resume">重新核对并继续</button>');
    if (active(p) && !p.receipt.stop_requested && (!p.task_id || (p.state==="waiting" &&
        ["queued","blocked","claimed","running","unconfirmed"].includes(p.dispatch))))
      buttons.push('<button class="border" data-decision="cancel">'+icon("Square")+'中止</button>');
    return buttons.length?'<div class="refActions">'+buttons.join("")+'</div>':"";
  }
  function limitEditor(s) {
    if (s.chain || !s.criteria?.length) return "";
    return '<details class="verifyLimits"><summary>判读上限（可选）</summary>'+s.criteria.map(c=>
      '<fieldset data-topic="'+esc(c.topic)+'"><legend>'+esc(c.title)+'</legend>'+
      Object.entries(c.fields).map(([k,[title,unit]])=>
        '<label>'+esc(title)+'<input type="number" data-limit="'+esc(k)+'" min="0" step="any" placeholder="未设置" value="'+
        esc(s.limits?.[c.topic]?.[k]??"")+'"><span>'+esc(unit)+'</span></label>').join("")+'</fieldset>').join("")+'</details>';
  }
  function updateLimits(section,s) {
    const boxes=section.querySelectorAll(".verifyOption input[type=checkbox]");
    section.querySelectorAll("[data-topic]").forEach(el=>{
      const group=s.criteria.find(c=>c.topic===el.dataset.topic);
      el.hidden=!group.options.some(i=>boxes[i].checked);
    });
  }
  function editor(s) {
    return '<div class="planTitle">调整对照组 · '+esc(s.name)+'</div>'+s.options.map((c,i)=>
      '<div class="verifyOption"><label><input type="checkbox" '+(s.choices[i]==null?"":"checked")+'>'+
      esc(c.label+" "+(c.previous??c.old)+" "+c.unit)+'</label><input aria-label="'+esc(c.label+"对照值 "+(i+1))+
      '" type="number" min="0" step="any" value="'+esc(s.choices[i]??c.value)+'" '+(s.choices[i]==null?"disabled":"")+'>'+
      '<span>'+esc(c.unit)+'</span><small>'+esc(c.targets.join("、"))+'</small></div>').join("")+
      limitEditor(s)+'<div class="notice" role="alert"></div><div class="refActions"><button class="border" data-edit-cancel>取消修改</button>'+
      '<button class="primary" data-edit-save>更新预览</button></div>';
  }
  // The list and the inline approval share the task SSE transport. Reconnects
  // refresh read-only snapshots; no automatic POST, retry or navigation.
  function watch(root, initial, change, onDecision, inline=false) {
    let rows=initial, timer, stopEvents, stream, retry=0, closed=false, busy=false, dirty=false;
    const feed=root.querySelector(".planFeed"), note=root.querySelector(".planNote");
    const alive=()=>!closed && root.isConnected;
    function disconnect() {stopEvents?.(); stopEvents=null; stream=null;}
    function stop() {closed=true; clearTimeout(timer); disconnect();}
    function queue(ms) {clearTimeout(timer); if (alive()) timer=setTimeout(refresh,ms);}
    function lost() {disconnect(); retry=Date.now()+15000; queue(100);}
    function follow() {
      const current=rows.find(p=>p.state==="waiting" && p.stream_id);
      if (current?.stream_id===stream) return;
      disconnect();
      if (!current || Date.now()<retry) return;
      stream=current.stream_id;
      stopEvents=listenWorkbenchEvents("/api/v2/tasks/"+current.task_id+"/events",stream,current.cursor,{
        change(){ if (!dirty) {dirty=true; queue(120);} },
        reset:lost, fallback:lost, denied(){feed.replaceChildren();lost();}
      });
    }
    function render() {
      const draft=feed.querySelector(".verifyOption")?.closest("[data-plan]");
      const open=new Set([...feed.querySelectorAll("details[open]")].map(n=>n.closest("[data-plan]").dataset.plan));
      feed.innerHTML=rows.map(p=>'<section class="refCase" data-plan="'+esc(p.plan_id)+'"><div class="planHeading"><b class="'+
        (p.state==="completed" && (!p.recipe.goal || p.receipt.review?.status==="passed") &&
          !["insufficient","exceeded","reviewed"].includes(p.receipt.analysis?.status)?"verified":"notice")+
        '">'+esc(liveStatus(p))+'</b><time>'+date(p.created)+'</time></div>'+
        (inline?actions(p)+summary(p,change):summary(p,change)+actions(p))+'</section>').join("") || "暂无后台计划";
      if (draft && rows.some(p=>p.plan_id===draft.dataset.plan && p.digest===draft.dataset.digest && p.state==="pending"))
        feed.querySelector('[data-plan="'+draft.dataset.plan+'"]')?.replaceWith(draft);
      for (const el of feed.querySelectorAll("details")) el.open=open.has(el.closest("[data-plan]").dataset.plan);
      icons();
      follow();
      dirty=false;
      note.textContent=rows.some(active)?(stream?"正在同步任务进度":"正在同步计划"):(inline?"":"最近 "+rows.length+" 条");
      const expires=rows.filter(p=>p.state==="pending").map(p=>p.expires*1000-Date.now()+200);
      if (rows.some(active)) queue(stream?2200:850);
      else if (expires.length) queue(Math.max(1000,Math.min(...expires)));
    }
    async function refresh() {
      if (!alive()) return stop();
      if (busy) {queue(450);return;}
      const seq=++serial;
      try {
        const result=await api(inline?"agent/plans/"+initial[0].plan_id:"agent/plans");
        if (!alive() || seq!==serial) return;
        const next=inline?[result]:result.items;
        if (JSON.stringify(rows)!==JSON.stringify(next) || !feed.childElementCount || note.dataset.offline) {
          delete note.dataset.offline;
          rows=next;
          render();
        } else {
          dirty=false; follow();
          if (rows.some(active)) queue(stream?2200:850);
          else if (rows.some(p=>p.state==="pending")) queue(2000);
        }
      } catch(e) {
        if (!alive() || seq!==serial) return;
        disconnect();
        if ([401,403,404].includes(e.httpStatus)) {
          feed.replaceChildren(); note.textContent="计划访问已失效"; return stop();
        }
        note.dataset.offline="1";
        note.textContent="连接中断，正在重新核对。未重复提交。";
        feed.inert=true; queue(2000);
      } finally { if (seq===serial && !note.dataset.offline) feed.inert=false; }
    }
    let serial=0;
    root.querySelector("[data-reload]")?.addEventListener("click",refresh);
    feed.onchange=e=>{
      if (e.target.matches('.verifyOption input[type=checkbox]')) {
        e.target.closest(".verifyOption").querySelector("input[type=number]").disabled=!e.target.checked;
        const section=e.target.closest("[data-plan]");
        updateLimits(section,rows.find(p=>p.plan_id===section.dataset.plan).recipe);
      }
    };
    feed.onclick=e=>safe(async()=>{
      const button=e.target.closest("button");
      if (!button || busy) return;
      const p=rows.find(r=>r.plan_id===button.closest("[data-plan]").dataset.plan);
      const section=button.closest("[data-plan]");
      if (button.hasAttribute("data-followup")) {
        if (feed.querySelector(".verifyOption")) return toast("请先完成当前调整");
        ++serial;busy=true;feed.inert=true;
        try {
          const next=p.receipt.next_plan_id?await api("agent/plans/"+p.receipt.next_plan_id):
            await api("agent/plans/"+p.plan_id+"/followup",{digest:p.digest});
          if (alive()) {stop();study(next);$("body").scrollTop=0;}
        } finally {
          busy=false;feed.inert=false;
          if (alive()) queue(100);
        }
        return;
      }
      if (button.hasAttribute("data-study-adjust")) {
        if (feed.querySelector(".verifyOption")) return toast("请先完成当前调整");
        section.dataset.digest=p.digest;
        section.innerHTML=editor(p.recipe);
        updateLimits(section,p.recipe);
        return;
      }
      if (button.hasAttribute("data-edit-cancel")) {
        delete section.dataset.digest;
        return render();
      }
      if (button.hasAttribute("data-edit-save")) {
        const choices=[...section.querySelectorAll(".verifyOption input[type=number]")]
          .map(el=>el.disabled?null:el.valueAsNumber);
        const error=section.querySelector(".notice");
        if (choices.some(v=>v!==null && !Number.isFinite(v))) return error.textContent="请填写已勾选的对照值";
        const limits={};
        for (const group of section.querySelectorAll(".verifyLimits fieldset:not([hidden])")) {
          const inputs=[...group.querySelectorAll("input")];
          if (inputs.every(el=>!el.value && !el.validity.badInput)) continue;
          if (inputs.some(el=>!Number.isFinite(el.valueAsNumber) || el.valueAsNumber<0)) {
            group.closest("details").open=true;
            return error.textContent=group.querySelector("legend").textContent+"上限须全部填写或全部留空";
          }
          limits[group.dataset.topic]=Object.fromEntries(inputs.map(el=>[el.dataset.limit,el.valueAsNumber]));
        }
        ++serial; busy=true; feed.inert=true;
        try {
          const body={digest:p.digest,choices};
          if (!p.recipe.chain) body.limits=limits;
          const updated=await api("agent/plans/"+p.plan_id+"/adjust",body);
          if (alive()) {
            rows=rows.map(row=>row===p?updated:row);
            render();
          }
        } catch(e) {error.textContent=e.message;}
        finally {busy=false;feed.inert=false;if (alive()) queue(500);}
        return;
      }
      if (button.hasAttribute("data-study-report"))
        return exportBatchReport(await readBatchReport(p.receipt.batch.batch_id));
      if (button.hasAttribute("data-verification-report")) {
        button.disabled=true;
        button.setAttribute("aria-busy","true");
        try {
          await exportStudy(p);
        } finally {
          button.disabled=false;
          button.removeAttribute("aria-busy");
        }
        return;
      }
      if (button.hasAttribute("data-study-batch")) {
        stop();
        return openBatch(p.receipt.batch.batch_id);
      }
      if (button.hasAttribute("data-plan-task")) {
        if (!inline) stop();
        return openTaskHistory(p.task_id);
      }
      if (button.hasAttribute("data-plan-track")) {
        if ($("agentTasks").disabled) return toast("请先处理本轮计划");
        if (!inline) closeDialog();
        return agentTasks.attach(p.task_id);
      }
      const choice=button.dataset.decision;
      if (!choice) return;
      if (choice==="cancel" && !confirm("中止「"+p.recipe.name+"」的本次计划？已保存的版本不会删除。")) return;
      if (choice==="resume" && !confirm("核对原请求并继续尚未完成的获批步骤？不会重跑已提交的计算。")) return;
      ++serial; busy=true; feed.inert=true;
      try {
        const updated=await decide(p,choice);
        if (!alive()) return;
        onDecision?.(updated);
      } catch(e) {
        if (alive()) toast(e.message);
      } finally {
        busy=false;feed.inert=false;
        if (alive()) await refresh();
      }
    });
    render();
    return stop;
  }
  let closeHistory, closeInline;
  async function history(change,onDecision) {
    const rows=(await api("agent/plans")).items;
    closeHistory?.();
    dialog("我的后台计划",'<div id="planHistory"><div class="planToolbar"><span class="planNote" role="status"></span>'+
      '<button class="border" data-reload id="reloadPlans" title="刷新计划"><i data-lucide="RefreshCw"></i></button></div>'+
      '<div class="planFeed"></div></div>');
    closeHistory=watch($("planHistory"),rows,change,onDecision);
    $("dialog").addEventListener("close",closeHistory,{once:true});
  }
  function inline(p,change) {
    closeInline?.();
    const root=$("agentLivePlan");
    root.hidden=!p;
    root.replaceChildren();
    if (!p) return;
    root.innerHTML='<small class="planNote" role="status"></small><div class="planFeed"></div>';
    closeInline=watch(root,[p],change,null,true);
  }
  function study(plan) {
    closeHistory?.();
    dialog(plan.recipe.skill==="result-verification"?"验证方案审批":"后台网格计划",'<div id="planHistory"><div class="planToolbar"><span class="planNote" role="status"></span></div>'+
      '<div class="planFeed"></div></div>');
    closeHistory=watch($("planHistory"),[plan],null,null,true);
    $("dialog").addEventListener("close",closeHistory,{once:true});
  }
  async function exportStudy({plan_id,digest,signature}, current=()=>true) {
    const report=await api("agent/plans/"+plan_id+"/verification-report");
    if (!current() || (signature && signature!==report.signature) ||
        !report.rounds.some(r=>r.plan_id===plan_id && r.digest===digest))
      throw Error("验证记录已变化，请刷新后重新核对");
    downloadFile("综合验证_"+short(report.rounds[0].plan_id)+".html",
      new Blob([report.html],{type:"text/html;charset=utf-8"}));
  }
  return {bind,decide,history,summary,text,inline,study,exportStudy};
})();
