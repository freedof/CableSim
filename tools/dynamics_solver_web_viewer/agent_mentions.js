// Only stable locators leave the composer. Never take readings from the live draft or a rendered mesh.
const agentMentions = (() => {
  let items = [];
  let assessment = null;
  const labels = {case:"工况",run:"历史计算",node:"节点",edge:"单元",sample:"采样点"};
  const statuses = {completed:"已完成",failed:"失败",running:"运行中",cancelled:"已取消",
    interrupted:"中断",queued:"排队中",unconfirmed:"待确认",publish_pending:"待发布"};
  const display = n => Number(n.toPrecision(7)).toString();
  function title({ref,name,facts}) {
    const parts = [name, "版本 "+short(ref.revision_id)];
    if (ref.run_id) parts.push("运行 "+short(ref.run_id));
    if (ref.index != null) parts.push("第 "+facts.frame_number+" 帧 / "+facts.time_s+" s"+
      ({before:"（事件前）",after:"（事件后）"}[facts.side] || ""), labels[ref.kind]+" #"+ref.index);
    return parts.join(" · ");
  }
  function detail(facts) {
    if (facts.sampling==="final") return "仅末帧 · "+facts.window_s[1]+" s · 末端 z "+display(facts.final_tip_z_m)+" m"+
      (facts.final_N==null?"":" · 缆口 "+display(facts.final_N)+" N");
    if (facts.frames) return facts.frames+" 帧 · 缆口峰值 "+display(facts.peak_N)+" N（"+facts.peak_s+
      " s） · 末帧 "+display(facts.final_N)+" N · 末端 z "+display(facts.final_tip_z_m)+" m";
    if (facts.values) {
      const names = {x:"X",y:"Y",z:"Z",speed:"速度",tension:"张力",length:"长度",strain:"应变",curvature:"曲率"};
      return Object.keys(names).filter(k=>facts.values[k]!=null).map(k=>names[k]+" "+display(facts.values[k])+
        (facts.units[k]==="1"?"":" "+facts.units[k])).join(" · ") || "已读取保存帧";
    }
    const p=facts.parameters, velocity=p["environment.water.current.velocity"];
    return ["已保存输入",p["geometry.line_length"]!=null && "缆长 "+p["geometry.line_length"]+" m",
      velocity && "来流 ("+velocity.join(", ")+") m/s",p["time.dt"]!=null && "步长 "+p["time.dt"]+" s",
      Object.keys(p).length+" 项参数"].filter(Boolean).join(" · ");
  }
  const details = facts => '<details class="refSkill"><summary>数值与单位</summary><pre>'+
    esc(json(facts))+'</pre></details>';
  function draw() {
    const host=$("agentMentions");
    host.hidden=!items.length;
    host.innerHTML=items.map((item,i)=>{
      const ref=item.ref, label=labels[ref.kind]+" "+(ref.index!=null?"#"+ref.index+" · "+item.facts.time_s+" s":
        short(ref.run_id || ref.revision_id));
      return '<button type="button" title="'+esc(title(item)+" · 移除引用")+'" aria-label="移除引用 '+(i+1)+
        '"><span class="ellipsis">@'+(i+1)+" "+esc(label)+'</span><i data-lucide="X"></i></button>';
    }).join("");
    Array.from(host.children).forEach((b,i)=>b.onclick=()=>remove(i));
    if (items.length && items.length<=3 && items.every(i=>i.ref.kind==="run" && i.project===state.projectId)) {
      const audit=document.createElement("button");
      audit.id="reviewTension";
      audit.innerHTML='<i data-lucide="ChartNoAxesCombined"></i>'+(assessment?"已选结果分析":"结果分析");
      audit.onclick=()=>agentAssessment.open(items,ref=>{
        assessment=ref;
        $("agentScope").value="answer";
        $("agentScope").onchange();
        draw();
      });
      host.append(audit);
      if (assessment) {
        const clear=document.createElement("button");
        clear.title="移除结果分析，保留原引用";
        clear.innerHTML='<i data-lucide="X"></i>';
        clear.onclick=()=>{assessment=null;draw();};
        host.append(clear);
      }
    }
    if (items.length) icons();
  }
  function remove(i) {
    const box=$("agentInput");
    box.value=box.value.replace(/@(\d+)\b/g,(tag,n)=>{
      if (+n===i+1) return "";
      return +n>i+1 && +n<=items.length ? "@"+(+n-1) : tag;
    });
    items.splice(i,1);
    assessment=null;
    draw();
  }
  function clear() {
    while (items.length) remove(items.length-1);
  }
  function selectReview(project, {source,digest,windows_s}, names) {
    if (project!==state.projectId) throw Error("工程已变化，请重新核对");
    clear();
    items=source.runs.map((ref,i)=>({ref,project,name:names.get(ref.case_id),facts:{window_s:windows_s[i]}}));
    assessment={source,digest};
    $("agentScope").value="answer";
    $("agentScope").onchange();
    draw();
  }
  function switchThread(previous,next) {
    assessment=null;
    if (previous) previous.mentions=items;
    items=next?.mentions || [];
    draw();
  }
  function disable(on) {
    $("agentMention").disabled=on;
    for (const b of $("agentMentions").children) b.disabled=on;
  }
  function references() {
    if (items.some(i=>i.project!==state.projectId)) throw Error("工程已变更，请移除旧引用并重新选择");
    const tags=$("agentInput").value.matchAll(/@(\d+)\b/g);
    for (const [,n] of tags) if (!items[+n-1]) throw Error("@"+n+" 未绑定来源，请重新选择");
    return items.length ? {mentions:items.map(i=>i.ref)} : {};
  }
  function review(preview) {
    if (preview.review) return evidence()+agentAssessment.report(preview.outbound.basis.assessment);
    if (!preview.mentions) return "";
    return '<p>引用仅作对照，不会切换操作对象。峰值仅统计已保存帧。</p>'+
      preview.outbound.basis.mentions.map((m,i)=>'<div class="mentionReview"><strong>'+
        esc(m.alias+" "+title(items[i]))+'</strong><div>'+esc(detail(m))+'</div>'+details(m)+'</div>').join("");
  }
  function evidence() {
    return '<div class="mentionEvidence">'+items.map((item,i)=>'<div>@'+(i+1)+" "+esc(title(item))+'</div>').join("")+'</div>';
  }
  function trigger() {
    const box=$("agentInput"), pos=box.selectionStart;
    if (pos && !/[a-z0-9._+-]/i.test(box.value.charAt(pos-2))) {
      box.setRangeText("",pos-1,pos,"end");
      safe(open);
    }
  }
  function open() {
    const project=state.projectId;
    if (!project || project==="legacy") {
      dialog("引用工程数据",'<p>请先打开已有版本的工程工况，或保存当前草稿。</p>'+
        '<button class="primary" id="mentionProjects">打开工程</button>');
      $("mentionProjects").onclick=()=>{closeDialog(); $("project").click();};
      return;
    }
    if (items.length>=4) throw Error("本轮已有 4 项引用，请先移除一项");
    if (state.playing) { pause(); render(); }
    const record=state.record, selected=state.result && view.selection;
    const current=selected ? (selected.edge?"edge":state.resultFrames[state.frame].rod?"sample":"node") :
      state.result ? "run" : "case";
    let tab=current==="sample"?"node":current, serial=0, catalog, active, caseName;
    const box=$("agentInput"), cursor=box.selectionStart;
    dialog("引用工程数据",
      '<section id="mentionPicker">'+
      '<div class="mentionTabs">'+["case","run","node","edge"].map(k=>'<button data-mention="'+k+'">'+labels[k]+'</button>').join("")+
      '</div><label>工况<select id="mentionCase"></select></label>'+
      '<label><span id="mentionType"></span><select id="mentionEntry"></select></label>'+
      '<div id="mentionPosition" hidden><label>保存帧号<input type="number" min="1" step="1" id="mentionFrame"></label>'+
      '<label><span id="mentionObject"></span><input type="number" min="0" step="1" id="mentionIndex"></label></div>'+
      '<div id="mentionPreview" role="status">正在读取工程记录…</div>'+
      '<div class="mentionActions"><span>仅本轮 · '+items.length+' / 4</span><button class="border" data-do="close">取消</button>'+
      '<button id="mentionAdd" class="primary" disabled>添加引用</button></div></section>');
    const root=$("mentionPicker"), cases=$("mentionCase"), entry=$("mentionEntry"),
      frame=$("mentionFrame"), index=$("mentionIndex"), add=$("mentionAdd"), preview=$("mentionPreview");
    const alive=n=>n===serial && root.isConnected && $("dialog").open && project===state.projectId;
    function reset(text) {
      active=null;
      add.disabled=true;
      preview.textContent=text;
      return ++serial;
    }
    function tabs() {
      for (const b of root.querySelectorAll("[data-mention]")) b.setAttribute("aria-pressed",b.dataset.mention===tab);
      $("mentionType").textContent=tab==="case"?"输入版本":"计算记录";
      $("mentionPosition").hidden=tab!=="edge" && tab!=="node";
      $("mentionObject").textContent=tab==="edge"?"单元编号":"节点编号";
    }
    async function load() {
      const cid=cases.value, n=reset("正在读取版本与运行…");
      catalog=null;
      entry.replaceChildren();
      try {
        const result=await api("agent/experience",{project,case_id:cid});
        if (!alive(n)) return;
        catalog=result;
        caseName=cases.selectedOptions[0].textContent;
        populate();
      } catch(e) { if (alive(n)) reset(e.message); }
    }
    function populate() {
      tabs();
      if (!catalog) return;
      const input=tab==="case", list=input?catalog.revisions:catalog.runs;
      entry.replaceChildren();
      for (const r of list) {
        const label=input ? short(r.revision_id) : (statuses[r.status] || r.status)+" · "+short(r.run_id)+" · 版本 "+short(r.revision_id);
        const option=new Option(at(r.created)+" · "+label,input?r.revision_id:r.run_id);
        option.disabled=!r.revision_id || (!input && r.status!=="completed");
        entry.add(option);
      }
      const wanted=input?state.revision_id:record?.run_id;
      const options=Array.from(entry.options).filter(o=>!o.disabled);
      entry.disabled=!options.length;
      if (!options.length) {
        reset(input?"这个工况尚未保存输入版本。":"这个工况暂无可引用的已完成计算。");
        return;
      }
      entry.value=(options.find(o=>o.value===wanted) || options[0]).value;
      setPosition();
    }
    function setPosition() {
      const same=state.result && entry.value===record?.run_id;
      frame.value=same?state.frame+1:1;
      index.value=same && selected && (tab===current || (tab==="node" && current==="sample"))?selected.i:0;
      inspect();
    }
    async function inspect() {
      const n=reset("正在核对输入快照和结果…");
      if (!catalog || entry.disabled) return reset("请选择可用记录");
      const run=tab!=="case" && catalog.runs.find(r=>r.run_id===entry.value);
      const source={kind:tab,case_id:cases.value,revision_id:run?run.revision_id:entry.value};
      if (run) source.run_id=run.run_id;
      if (tab==="node" || tab==="edge") {
        source.frame=frame.valueAsNumber-1;
        source.index=index.valueAsNumber;
        if (![source.frame,source.index].every(v=>Number.isSafeInteger(v) && v>=0)) return reset("帧号从 1 开始，对象编号从 0 开始。");
      }
      try {
        if (tab==="node") {
          if (run.sampled) source.kind="sample";
          $("mentionObject").textContent=labels[source.kind]+"编号";
        }
        const data=await api("agent/experience/inspect",{project,source});
        if (!alive(n)) return;
        if (items.some(i=>i.ref.digest===data.ref.digest)) return reset("已添加此引用。");
        active={...data,project,name:caseName};
        preview.innerHTML='<strong>'+esc(title(active))+'</strong><div>'+esc(detail(data.facts))+'</div>'+
          (run?'<small>'+(tab==="run"?(data.facts.sampling==="final"?"没有时程，不统计峰值":"峰值范围：全程保存帧"):
            "对象编号从 0 开始，本帧共 "+data.facts.count+" 个"+labels[source.kind])+'</small>':"")+
          details(data.facts);
        add.disabled=false;
      } catch(e) { if (alive(n)) reset(e.message); }
    }
    root.querySelectorAll("[data-mention]").forEach(b=>b.onclick=()=>{tab=b.dataset.mention; populate();});
    cases.onchange=load;
    entry.onchange=setPosition;
    frame.oninput=index.oninput=inspect;
    add.onclick=()=>{
      if (!active || !alive(serial)) return;
      const tag="@"+(items.length+1)+" ";
      if (box.value.length+tag.length>box.maxLength) return reset("输入内容过长");
      assessment=null;
      items.push(active);
      draw();
      closeDialog();
      box.setRangeText(tag,cursor,cursor,"end");
      if (items.length===1 && $("agentScope").value==="normal") $("agentScope").value="answer";
      box.oninput();
      box.focus();
    };
    tabs();
    api("agent/experience",{project}).then(data=>{
      if (!alive(0)) return;
      if (!data.cases.length) return reset("工程内没有已保存工况。");
      for (const row of data.cases) cases.add(new Option(row.name,row.case_id));
      if (data.cases.some(r=>r.case_id===state.caseId)) cases.value=state.caseId;
      load();
    }).catch(e=>{ if (alive(0)) reset(e.message); });
  }
  return {open,trigger,clear,switchThread,disable,references,review,evidence,selectReview,
    get assessment(){return assessment;},
    get pair(){return items.length===2 && items.every(i=>i.project===state.projectId && i.ref.kind==="run") ? items.slice() : [];}};
})();
