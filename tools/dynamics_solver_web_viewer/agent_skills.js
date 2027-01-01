// Preview first. Only an explicit read can resolve the selected historical outputs.
const agentSkills = (() => {
  const quantity = {fairlead_tension:"缆口张力", tip_z:"末端 Z", min_z:"最低点 Z"};
  const missing = {project:"当前工程", runs:"同工程的 2 至 3 次计算", time_s:"保存时刻", quantity:"物理量"};
  const named=/^\s*(?:@\d+\s+)*预览技能\s*[「“"](.+?)[」”"]/;
  const studyRequest=text=>/后台网格扫描|网格收敛性后台计算|新建网格对照|mesh-study/i.test(text)
    && !/是什么|如何|怎么|介绍|不要|取消|只看|不需要/.test(text);
  // A narrow topic gate leaves ordinary single edits, QA and non-mesh scans on their original paths.
  const specialized=text=>/区间加密|曲率加密|局部加密|渐变网格|缆口渐变|^均匀重划网格\s*[\d.]|^(?:设置|修改|新增|添加)分段材料|参数扫描.{0,80}(?:流速|来流|步长)/.test(text);
  function candidate(text) {
    if (named.test(text) || specialized(text)) return false;
    if (/review-mesh|mesh-study|remesh-cable|网格收敛|加密趋势|最细两档|观测阶|后台网格扫描|新建网格对照|均分|均匀划分/i.test(text)) return true;
    return /网格|粗细|疏密|加密|重绑|缆.{0,10}\d+\s*段/.test(text) &&
      /比较|核对|对比|对照|相差|差多少|粗细|疏密|加密|重绑|保留载荷|分成|等分|划成|切成|重划|分为|重布|(?:两|三|2|3)档|新算|重跑|另算|分别跑|再跑|再算|补算|试算|看看网格|看一下网格|网格再细/.test(text);
  }
  async function select(request,readonly,confirm,check,choice) {
    const project=state.projectId || null;
    const refs=agentMentions.references().mentions || [];
    if (refs.some(ref=>ref.kind!=="run") || refs.length>3)
      throw Error("请只引用同一工程的两到三次历史计算");
    readonly=readonly || !!refs.length || !!(state.busy || state.monitor || state.result);
    const editable=!!(!readonly && project && state.meshRebinding && state.draft && canRemesh(state.draft));
    const base=!readonly && project && state.caseId && state.revision_id && !state.draftDirty ?
      {case_id:state.caseId, revision_id:state.revision_id} : null;
    const path="agent/skills/select";
    const row=await api(path,{project,request,readonly,editable,base,selection:choice?.selection,
      ...(!choice && $("agentScope").value==="pilot-skill"?{pilot:true}:{})});
    check();
    if (row.status!=="confirm") return row;
    if (!await confirm(row)) return {status:"cancelled",model_calls:0,message:"已取消发送。未选择技能，未执行操作。"};
    check();
    const chosen=await api(path,{project,preview_id:row.preview_id,plan_digest:row.plan_digest});
    check();
    return chosen;
  }
  function matches(text) {
    if (specialized(text) && !named.test(text)) return false;
    if (named.test(text) || studyRequest(text) || agentRemeshSkill.matches(text)) return true;
    return /网格.{0,8}(收敛|加密趋势|对比|比较)|加密趋势|最细两档|观测阶|review-mesh|(对比|比较|核对).{0,12}网格/i.test(text)
      && !/是什么|什么是|什么意思|如何|怎么|解释|介绍|原理|不要|取消|别做|不需要|重划|重跑|重算|补算|修改|求解|参数扫描/.test(text);
  }

  async function open(request="", current=()=>true, focusId="review-mesh", onRead=null, allowDraft=true, selection=null) {
    const project=state.projectId || null;
    const scope=$("agentScope").value;
    let refs=agentMentions.references().mentions || [];
    // Explicit mentions take precedence. Never substitute the most recent runs.
    if (selection?.id==="review-mesh" && !refs.length && state.result && view.comparison) {
      const items=resultExportData()?.items || [];
      if (items.length>=2 && items.length<=3)
        refs=items.map(({run:{case_id,run_id,revision_id}})=>({kind:"run",case_id,run_id,revision_id}));
    }
    if (request && (refs.some(ref=>ref.kind!=="run") || refs.length>3))
      throw Error("请只引用同一工程的两到三次历史计算");
    const {items, personal_enabled:enabled, background_enabled:background}=await api("agent/skills");
    if (!current() || (state.projectId || null)!==project) return;
    const target=!selection && request.match(named);
    let prompt="";
    if (selection) {
      const pinned=items.find(s=>s.id===selection.id && s.source==="builtin" && s.preview);
      if (!pinned || ["mode","digest","version","workflow_version"].some(k=>pinned[k]!==selection[k]))
        throw Error("技能已变化，请重新选择。");
      focusId=selection.id;
    } else if (target) {
      const matches=items.filter(s=>s.title===target[1] || s.aliases.includes(target[1]) || s.id===target[1]);
      if (matches.length===1) {
        focusId=matches[0].id;
        request=request.slice(target[0].length).trim() || "预览";
      } else {
        prompt=matches.length?"同名技能不止一个，请核对来源与编号后选择。":"未找到该技能，请从目录选择。";
        focusId=null;
      }
    }
    else if (studyRequest(request)) focusId="mesh-study";
    else if (agentRemeshSkill.matches(request)) focusId=agentRemeshSkill.id;
    if (focusId===agentRemeshSkill.id && (!allowDraft || refs.length))
      return "重划只针对当前建模草稿，请在普通操作模式下移除历史引用后预览。";
    dialog("技能目录与操作预览",'<section id="skillPanel">'+
      '<div class="skillBar"><button id="skillBuiltins">内置技能</button><button id="skillMine">我的技能</button>'+
      '<button id="skillNew" class="border"><i data-lucide="Plus"></i>新建</button></div>'+
      '<div class="skillHeader"><select id="skillChoice" aria-label="技能"></select><small id="skillMode"></small></div>'+
      '<div id="skillTools"><details id="skillVersions"><summary>版本记录</summary></details>'+
      '<button id="skillCopy" title="另存为我的技能"><i data-lucide="Copy"></i>另存为</button>'+
      '<button id="skillEdit" title="编辑个人技能" aria-label="编辑个人技能"><i data-lucide="Pencil"></i></button>'+
      '<button id="skillArchive" title="移除个人技能" aria-label="移除个人技能"><i data-lucide="Trash2"></i></button></div>'+
      '<small id="skillAbout"></small><section id="skillFields" hidden>'+
      '<details id="skillHistory" open><summary>历史计算</summary><div id="skillRuns"></div></details><div class="reviewFields">'+
      '<label>物理量<select id="skillQuantity"><option value="">请选择</option></select></label>'+
      '<label>保存时刻 (s)<input type="number" id="skillTime" min="0" step="any"></label>'+
      '<label><span id="skillLimit">绝对差上限（可选）</span><input type="number" id="skillTolerance" min="0" step="any"></label>'+
      '</div><div class="skillFooter"><small>预览不读取轨迹</small>'+
      '<button class="primary" id="skillPreview"><i data-lucide="List"></i>预览计划</button></div>'+
      '</section><section id="skillDraft" hidden></section><div id="skillSummary" role="status"></div></section>');
    const root=$("skillPanel"), choice=$("skillChoice"), summary=$("skillSummary"), preview=$("skillPreview");
    const field=$("skillQuantity"), time=$("skillTime"), tolerance=$("skillTolerance");
    const active=()=>current() && scope===$("agentScope").value && root.isConnected &&
      $("dialog").open && project===(state.projectId || null);
    const canPlan=item=>allowDraft && !refs.length && (scope==="normal" ||
      (scope==="pilot-skill" && selection?.id===item.id && selection.preview_only===true));
    let ticket=0;
    const inputs=[], names=new Map();
    const selected=()=>items.find(s=>s.id===choice.value);
    const versions=$("skillVersions");
    const personal=id=>id==="personal" || items.find(s=>s.id===id)?.source==="personal";
    function tab(mine,id) {
      $("skillBuiltins").setAttribute("aria-pressed",String(!mine));
      $("skillMine").setAttribute("aria-pressed",String(mine));
      const rows=items.filter(s=>(s.source==="personal")===mine);
      choice.replaceChildren();
      if (!rows.length || id===null) choice.add(new Option(rows.length?"请选择技能":"还没有个人技能",""));
      for (const s of rows) {
        const suffix=mine?s.id.slice(5,13):(s.mode==="background"?"审批后计算":s.mode==="draft"?"确认后改草稿":s.preview?"只读核对":"说明");
        choice.add(new Option(s.title+" · "+suffix,s.id));
      }
      choice.disabled=!rows.length;
      if (rows.some(s=>s.id===id)) choice.value=id;
      choice.onchange();
    }
    $("skillBuiltins").onclick=()=>tab(false,prompt?null:"review-mesh");
    $("skillMine").onclick=()=>tab(true,prompt?null:undefined);
    $("skillNew").disabled=!enabled;
    for (const [button,mode] of [["skillNew","new"],["skillEdit","edit"],["skillCopy","copy"],["skillArchive","archive"]]) {
      $(button).onclick=()=>{
        const id=choice.value || ($("skillMine").getAttribute("aria-pressed")==="true"?"personal":"review-mesh");
        const valid=()=>current() && project===(state.projectId || null);
        let item=mode==="new"?null:selected();
        if (mode==="copy") {
          const defaults={};
          if (field.value) defaults.quantity=field.value;
          if (time.value) defaults.time_s=time.valueAsNumber;
          if (field.value && tolerance.value) defaults.tolerance=tolerance.valueAsNumber;
          item={...item,defaults};
        }
        agentSkillEditor.edit(mode,item,quantity,
          next=>open("",valid,next || id,onRead),valid);
      };
    }
    versions.ontoggle=()=>{
      if (!versions.open || !selected()) return;
      const list=document.createElement("section");
      versions.querySelector("section")?.remove();
      versions.append(list);
      agentSkillEditor.history(selected(),quantity,list);
    };
    function invalidate() {
      ++ticket;
      summary.replaceChildren();
      delete summary.dataset.digest;
      delete summary.dataset.evidence;
      preview.disabled=!project;
      $("skillLimit").textContent="绝对差上限"+(field.value ? " ("+(field.value==="fairlead_tension"?"N":"m")+"，可选)" : "（可选）");
    }
    function studyForm(item) {
      const base={case_id:state.caseId,revision_id:state.revision_id};
      const host=$("skillDraft");
      host.innerHTML='<div class="reviewFields">'+
        '<label>网格尺寸 (m)<input id="studySizes" placeholder="如 1, 0.5, 0.25" autocomplete="off"></label>'+
        '<label>新增计算上限<select id="studyBudget"><option value="2">2 次</option><option value="3">3 次</option></select></label>'+
        '<label>最细两档峰值绝对差上限 (N)<input type="number" id="studyTolerance" step="any" min="0" placeholder="可选"></label></div>'+
        '<div class="skillFooter"><small>2 至 3 档 · 新建独立工程 · 执行时不调用模型</small>'+
        '<button class="primary" id="studyPreview">'+icon("List")+'预览后台计划</button></div>';
      icons();
      const fields=selection?.id===item.id ? selection.fields : null;
      if (fields?.sizes_m) $("studySizes").value=fields.sizes_m.join(", ");
      if (selection) {
        const budget=$("studyBudget");
        budget.add(new Option("请选择上限",""),0);
        budget.value=fields?.budget ? String(fields.budget) : "";
        if (fields?.budget===2) budget.querySelector('[value="3"]').disabled=true;
      }
      const button=$("studyPreview");
      button.onclick=async()=>{
        const valid=()=>active() && button.isConnected && !state.draftDirty && !state.result &&
          base.case_id===state.caseId && base.revision_id===state.revision_id;
        if (!valid()) return summary.textContent="当前版本已变化，请重新打开技能。";
        const sizes_m=$("studySizes").value.trim().split(/[,，;；\s]+/).map(Number);
        const inputs={base,sizes_m,budget:Number($("studyBudget").value)};
        if (inputs.budget<sizes_m.length || !inputs.budget)
          return summary.textContent="请明确选择能覆盖全部网格的计算上限，不会自动增加预算。";
        const limit=$("studyTolerance");
        if (limit.value) inputs.tolerance_N=limit.valueAsNumber;
        if (!limit.checkValidity() || ![2,3].includes(sizes_m.length) ||
            !sizes_m.every(x=>Number.isFinite(x) && x>0) || new Set(sizes_m).size!==sizes_m.length)
          return summary.textContent="请输入两至三档不同的正数间距，差值上限不能小于零。";
        const seq=++ticket;
        host.inert=true;
        summary.textContent="正在核对基准版本、载荷绑定和计算预算…";
        try {
          const plan=await api("agent/skills/background-preview",{project,id:item.id,version:item.version,
            workflow_version:item.workflow_version,digest:item.digest,inputs});
          if (seq===ticket && valid()) agentPlans.study(plan);
        } catch(e) {
          if (seq===ticket && valid()) summary.textContent=e.message;
        } finally { host.inert=false; }
      };
    }
    let draftPreview, draftOnly=false;
    choice.onchange=()=>{
      const item=selected();
      // A direct draft request did not load any historical runs.
      if (draftOnly && item?.mode==="read")
        return safe(()=>open("",current,item.id,onRead,allowDraft));
      const mine=item?.source==="personal";
      field.value=item?.defaults?.quantity || "";
      time.value=item?.defaults?.time_s ?? "";
      tolerance.value=item?.defaults?.tolerance ?? "";
      invalidate();
      versions.open=false;
      versions.querySelector("section")?.remove();
      $("skillTools").hidden=!item;
      const draft=item?.mode==="draft" || item?.mode==="background";
      $("skillDraft").replaceChildren();
      $("skillDraft").hidden=!draft;
      $("skillFields").hidden=draft || !item?.preview;
      draftPreview=null;
      $("skillMode").textContent=item?(mine?"个人":"内置")+" v"+item.version:"";
      if (!item) {
        $("skillAbout").textContent=prompt || (enabled?"可新建或从内置网格技能另存。":"请管理员先初始化个人技能库。");
        return;
      }
      $("skillEdit").hidden=!mine || !item.preview;
      $("skillArchive").hidden=!mine;
      $("skillCopy").hidden=draft || !enabled || !item.preview;
      if (item.mode==="background") {
        $("skillAbout").textContent=state.name+" · 已保存版本 "+short(state.revision_id || "")+" · 缆口张力保存帧峰值";
        if (!background) summary.textContent="本服务未启用后台计算计划。";
        else if (!canPlan(item))
          summary.textContent="请在普通规划模式下移除历史引用，或选择只读核对。";
        else if (!project || project==="legacy" || !state.revision_id || state.draftDirty || state.result)
          summary.textContent="请先打开已保存的建模工况，未保存的改动不能用于后台扫描。";
        else studyForm(item);
        return;
      }
      if (draft) {
        $("skillAbout").textContent=state.name+" · "+short(state.revision_id)+" · 载荷按原长位置重新绑定";
        if (!canPlan(item)) summary.textContent="请在规划模式下移除历史引用后预览。";
        else if (!project) summary.textContent="请先在工程中打开建模草稿。";
        else draftPreview=agentRemeshSkill.mount($("skillDraft"),item,active,onRead);
        return;
      }
      $("skillAbout").textContent=item.reason || (item.preview?
        (item.origin?"源自 "+item.origin.id+" v"+item.origin.version+" · ":"")+
        (item.description || "比较同一保存时刻的网格加密趋势与最细两档差值"):"适用主题："+item.aliases.join("、"));
      if (item.preview && !project) summary.textContent="请先打开有计算记录的工程。";
    };
    for (const key of Object.keys(quantity)) field.add(new Option(quantity[key],key));
    tab(personal(focusId),focusId);
    field.onchange=()=>{tolerance.value=""; invalidate();};
    $("skillFields").oninput=invalidate;

    function show(result) {
      if (result.status!=="preview") {
        summary.textContent=result.message || "请补充："+result.missing.map(k=>missing[k]).join("、");
        return summary.textContent;
      }
      const {plan,plan_digest}=result, q=plan.query;
      const label=q.time_s+" s · "+plan.quantity_label+(q.tolerance==null?" · 未设容差":" · 最细两档绝对差 ≤ "+q.tolerance+" "+plan.unit);
      summary.dataset.digest=plan_digest;
      $("skillHistory").open=!matchMedia("(max-width:540px)").matches;
      summary.innerHTML='<div class="skillFooter"><strong>待核对 · '+esc(label)+'</strong>'+
        '<button class="primary" id="skillExecute"><i data-lucide="ChartNoAxesCombined"></i>核对历史结果</button></div><ol>'+plan.runs.map(r=>
        '<li>'+esc(names.get(r.ref.case_id))+' · '+esc(short(r.ref.run_id))+' · 网格 '+esc(String(r.ds_m))+' m</li>').join("")+
        '</ol><small>计划 1 步：按网格从粗到细核对保存帧。尚未检查帧和输入可比性。<br>'+
        '模型调用 0 · 写入 0 · 新增计算 0 · 预览编号 '+esc(short(plan_digest))+'</small>';
      icons();
      $("skillExecute").onclick=()=>execute(result);
      summary.scrollIntoView({block:"nearest"});
      return $("skillMode").textContent+" · "+selected().title+" 预览："+label+"，共 "+plan.runs.length+" 档。尚未读取结果或执行分析。";
    }
    async function execute({plan,plan_digest,preview_id}) {
      const n=++ticket;
      preview.disabled=true;
      summary.textContent="正在读取历史结果，核对保存帧和输入条件…";
      try {
        const result=await api("agent/skills/execute",{project,plan_digest,preview_id});
        if (!active() || n!==ticket) return;
        const {receipt,source,facts,digest}=result;
        if (receipt.plan_digest!==plan_digest || receipt.project!==project) throw Error("预览已变化，请重新核对");
        const labels=source.runs.map(r=>names.get(r.case_id)+" · 运行 "+short(r.run_id));
        const delta=receipt.finest_abs_delta;
        const reading=delta==null?"证据不足，未比较差值":"最细两档绝对差 "+Number(delta.toPrecision(7))+" "+plan.unit;
        $("skillHistory").open=false;
        $("skillVersions").open=false;
        summary.dataset.evidence=digest;
        summary.innerHTML='<div class="skillFooter"><strong>'+esc(reading)+'</strong>'+
          '<button id="skillUse" class="border" title="用本次结果替换助手引用，发送前另行确认"><i data-lucide="MessageSquare"></i>用于问答</button></div>'+
          '<section id="skillReadout">'+agentAssessment.report(facts,labels)+'</section>'+
          '<details id="skillOrigins"><summary>核对来源 · '+esc(short(digest))+'</summary>'+
          '<small>'+esc($("skillMode").textContent+" · "+receipt.skill+" · "+receipt.operation+" v"+receipt.operation_version)+'</small>'+
          source.runs.map((r,i)=>'<div>@'+(i+1)+' · '+esc(names.get(r.case_id))+
            '<small>工况 '+esc(r.case_id)+' · 版本 '+esc(r.revision_id)+' · 运行 '+esc(r.run_id)+'</small></div>').join("")+
          '<small>预览摘要 '+esc(plan_digest)+'</small><small>核对摘要 '+esc(digest)+'</small></details>'+
          '<small>已核对 · 分析 '+receipt.analyses+' 次 · 未启动求解 · 未发送给模型</small>';
        icons();
        $("skillUse").onclick=()=>{
          if (!active() || n!==ticket) return;
          agentMentions.selectReview(project,result,names);
          closeDialog();
          $("agentInput").focus();
        };
        if (onRead) {
          const checks=facts.checks.filter(c=>c.status!=="通过" || ["加密趋势","相邻差容差"].includes(c.item));
          onRead([$("skillMode").textContent+" · "+selected().title+" · "+plan.query.time_s+" s · "+plan.quantity_label,
            ...facts.runs.map((r,i)=>r.ds_m+" m 网格："+(r.missing || Number(r.value.toPrecision(7))+" "+plan.unit)+" · "+labels[i]),
            reading, ...checks.map(c=>c.item+"："+c.status+"。"+c.reason)].join("\n"));
        }
        summary.scrollIntoView({block:"start"});
      } catch(e) {
        if (active() && n===ticket) summary.textContent=e.message+" 请重新预览。";
      } finally { if (active() && n===ticket) preview.disabled=false; }
    }
    async function submit(text) {
      invalidate();
      const n=ticket, item=selected(), inputsBody={runs:[]};
      preview.disabled=true;
      summary.textContent="正在核对运行与网格…";
      try {
        for (const pair of inputs) {
          if (!pair.cid.value) continue;
          const run=pair.rows.find(row=>row.run_id===pair.rid.value);
          if (!run) throw Error("请选择对应的历史计算");
          inputsBody.runs.push({kind:"run",case_id:pair.cid.value,revision_id:run.revision_id,run_id:run.run_id});
        }
        if (!text) {
          if (!time.validity.valid || !tolerance.validity.valid) throw Error("时刻和容差须为非负数");
          if (field.value) inputsBody.quantity=field.value;
          if (time.value) inputsBody.time_s=time.valueAsNumber;
          if (tolerance.value) inputsBody.tolerance=tolerance.valueAsNumber;
          else if (item.defaults?.tolerance!=null) inputsBody.tolerance=null;
          if (item.defaults && (!field.value || !time.value)) throw Error("请选择物理量并填写保存时刻");
        }
        const result=await api("agent/skills/preview",{project,id:item.id,version:item.version,workflow_version:item.workflow_version,
          digest:item.digest,inputs:inputsBody,...(text?{request:text}:{})});
        if (!active() || ticket!==n) return;
        if (text && result.inputs) {
          const f=result.inputs;
          field.value=f.quantity || "";
          time.value=f.time_s ?? "";
          tolerance.value=f.tolerance ?? "";
          invalidate();
        }
        return show(result);
      } catch(e) {
        if (active() && ticket===n) summary.textContent=e.message;
        return e.message;
      } finally { if (active() && ticket===n) preview.disabled=false; }
    }
    preview.disabled=true;
    if (request && selected()?.mode==="background") {
      draftOnly=true;
      return summary.textContent || "请核对基准版本、网格尺寸与计算上限，预览后仍需审批。";
    }
    if (request && selected()?.mode==="draft") {
      draftOnly=true;
      if (!draftPreview) return summary.textContent;
      if (selection?.fields?.target) return draftPreview(selection.fields);
      return request==="预览" ? "请填写目标段数或最大间距。" : draftPreview(request);
    }
    if (!project) return prompt || summary.textContent;
    const {cases}=await api("agent/experience",{project});
    if (!active()) return;
    for (const row of cases) names.set(row.case_id,row.name);
    const attached=refs.length<=3 && refs.every(r=>r.kind==="run") ? refs : [];
    for (let i=0;i<3;i++) {
      const row=document.createElement("div");
      row.className="skillRun";
      const cid=document.createElement("select"),rid=document.createElement("select");
      cid.setAttribute("aria-label","工况 "+(i+1));
      rid.setAttribute("aria-label","运行 "+(i+1));
      cid.add(new Option(i===2?"第三档（可选）":"选择工况",""));
      for (const [id,name] of names) cid.add(new Option(name,id));
      row.append(String(i+1),cid,rid);
      $("skillRuns").append(row);
      const pair={cid,rid,rows:[]};
      inputs.push(pair);
      async function list(ref) {
        const id=cid.value;
        rid.replaceChildren(new Option("选择运行",""));
        rid.disabled=true;
        pair.rows=[];
        if (!id) return;
        const {runs}=await api("agent/experience",{project,case_id:id});
        if (!active() || id!==cid.value) return;
        pair.rows=runs.filter(r=>r.status==="completed" && r.revision_id);
        for (const r of pair.rows) rid.add(new Option(short(r.run_id)+" · "+at(r.created),r.run_id));
        if (!pair.rows.length) rid.options[0].text="无已完成的运行";
        rid.disabled=!pair.rows.length;
        if (ref && pair.rows.some(r=>r.run_id===ref.run_id && r.revision_id===ref.revision_id)) rid.value=ref.run_id;
      }
      cid.onchange=()=>list().catch(e=>{ if (active()) summary.textContent=e.message; });
      if (attached[i]) cid.value=attached[i].case_id;
      await list(attached[i]);
      if (!active()) return;
    }
    preview.onclick=()=>submit("");
    preview.disabled=false;
    if (prompt) return prompt;
    if (request && selected()?.id===focusId && selected().mode==="read" && selected().preview) {
      // A routed review has already checked the measurement against the question.
      // Use the same preview and one-use approval as manual form entry.
      const fields=selection?.id==="review-mesh" && selection.fields;
      if (fields?.quantity && fields.time_s!=null) {
        field.value=fields.quantity;
        time.value=fields.time_s;
        tolerance.value=fields.tolerance ?? "";
        invalidate();
        return await submit("") || "预览已取消";
      }
      return await submit(request) || "预览已取消";
    }
    if (request) return "未生成计划，请核对所选技能和版本。";
  }
  return {open,matches,candidate,select};
})();
