// Public examples are addressed by registered ids. The browser never supplies a source path.
const agentSources = (() => {
  const flow = "environment.water.current.velocity";
  let selected, searchNo = 0;
  function select(row, use) {
    selected = row && {id:row.id,digest:row.digest,use};
    $("agentBasis").textContent = row ? (use==="copy" ? "新建 · " : "参考 · ")+row.title : "当前草稿";
    $("agentBasis").title = $("agentBasis").textContent;
    $("agentDetach").hidden = !row;
    $("agentSources").hidden = !row;
  }
  function skills(items) {
    return items.map(s => '<details class="refSkill"><summary>'+esc(s.title)+' · v'+s.version+
      '</summary><p>'+esc(s.content.split("\n").slice(1).join("\n").trim().replaceAll("\n\n","\n"))+
      '</p><small>核对：'+esc(s.checklist.join("、"))+'</small></details>').join("");
  }
  function wetEvidence(routes,label) {
    return Object.entries(routes || {}).map(([id,r])=>
      '<p><b>'+esc(id)+' · '+label+' · '+esc(r.entry)+'</b><br>'+esc(r.verified)+' '+esc(r.limits)+'</p>').join("");
  }
  function sourceName(k) {
    const cite=[k.category,k.source];
    if (k.section && !k.source.endsWith(k.section)) cite.push(k.section);
    if (k.version) cite.push("v"+k.version);
    return cite.join(" · ");
  }
  function knowledge(items,unavailable=[],catalog=false) {
    if (!items.length && !unavailable.length) return "";
    return '<div class="knowledgeList">'+items.map(k=>
      '<details class="knowledgeRow"'+(k.key?' data-source="'+esc(k.key)+'"':'')+'><summary><span>'+esc(k.key || (catalog?k.category:k.alias))+'</span> '+
      esc(k.title)+(k.cited?' <small class="citedFlag">已引用</small>':'')+'</summary><small>'+esc(sourceName(k))+'</small>'+
      '<p>'+esc(k.summary)+'</p><p><b>适用范围</b> '+esc(k.limits)+'</p>'+
      wetEvidence(k.wet_fixed,"定长湿缆")+wetEvidence(k.wet_cycle,"湿缆收放")+
      '</details>').join("")+
      (unavailable.length?'<p class="notice">来源缺失或版本待核对：'+esc(unavailable.join("、"))+'</p>':"")+'</div>';
  }
  function coverage(mode) {
    const label={alias:"别名匹配",lexical:"别名与全文检索",hybrid:"全文与本地语义检索",
      fallback:"本地语义检索不可用，已使用别名与全文检索"}[mode];
    return label ? '<small>'+esc(label)+'</small>' : "";
  }
  function evidence(preview,labels) {
    const ctx=preview.outbound, tools=ctx.available_tools || [];
    const cards=(ctx.basis.knowledge || []).map(k=>({...k,version:preview.knowledge_revisions?.[k.alias] ?? k.version}));
    return coverage(preview.search_mode)+knowledge(cards,preview.unavailable)+skills(preview.skills)+
      (tools.length?'<details class="refSkill"><summary>'+esc(ctx.phase)+' · 本轮可用工具 '+tools.length+
       '</summary>'+tools.map(t=>esc(labels.get(t)||t)).join("、")+'</details>':"");
  }
  const phases={started:"正在核对资料",researching:"正在补查",awaiting_evidence:"等待确认补充资料",
    generating:"正在生成回答",checking:"正在核对引用",completed:"检索过程",failed:"检索中断",stopped:"已停止"};
  function trace(view) {
    const el=$("agentTrace"), open=el.querySelector("details")?.open;
    const rows=view.steps.map(s=>{
      const state={no_match:"未命中",conflict:"条件不符",partial:"资料不全"}[s.status] || s.count+" 条";
      return '<li>'+esc(s.label)+'<b>'+esc(state)+(s.gaps?' · 缺 '+s.gaps+' 项':'')+'</b></li>';
    });
    if (view.approval!=null) rows.push('<li>补充授权<b>'+(view.approval?"已同意":"已拒绝")+'</b></li>');
    const stage=phases[view.phase] || phases.started;
    el.innerHTML='<details class="sourceTrace"'+(open?' open':'')+'><summary>'+stage+
      ' <span>首批 '+view.initial+' 条'+(view.steps.length?' · 补查 '+view.steps.length+' 次':'')+'</span></summary>'+
      coverage(view.mode)+'<ol><li>'+esc(view.categories?.join("、") || "首批资料")+'<b>'+view.initial+' 条</b></li>'+rows.join("")+'</ol></details>'+
      (view.gaps?.length?'<p class="sourceGap">待核对：'+esc(view.gaps.join("；"))+'</p>':"")+
      (view.facts || []).map(f=>'<div class="sourceFact"><b>'+esc(f.key)+' · 保存帧峰值</b> '+
        esc(f.peak_N+' N · '+f.time_s+' s')+'<small>'+esc(f.samples+' 帧 · '+f.window)+'</small></div>').join("");
  }
  function display(view) {
    trace(view);
    const answer=$("agentAnswer"), sources=$("agentEvidence");
    const cards=view.cards || [];
    answer.after(sources);
    sources.classList.add("sourceDeck");
    const cited=cards.filter(c=>c.cited).length;
    sources.innerHTML='<div class="sourceCaption">'+(cards.length?'本轮资料 · '+cards.length+'　正文引用 '+cited+' 条':'未找到可引用的公开资料')+'</div>'+
      knowledge(cards);
    // Build only from text nodes and server-bound aliases. Model HTML and URLs stay inert.
    const refs=new Map(cards.map(c=>[c.key,c.title]));
    const text=answer.textContent;
    const content=document.createDocumentFragment();
    let offset=0;
    for (const hit of text.matchAll(/(?<![a-zA-Z0-9_])K[0-9]+(?![a-zA-Z0-9_])/g)) {
      const key=hit[0];
      if (!refs.has(key)) continue;
      const button=document.createElement("button");
      button.className="sourceJump";
      button.textContent=key;
      button.title="查看来源："+refs.get(key);
      button.setAttribute("aria-label",key+" "+button.title);
      content.append(text.slice(offset,hit.index),button);
      offset=hit.index+key.length;
    }
    content.append(text.slice(offset));
    answer.replaceChildren(content);
  }
  function setup() {
    $("agentLog").addEventListener("click",e=>{
      const button=e.target.closest(".sourceJump");
      if (!button) return;
      const deck=button.closest("#agentAnswer,.pastAnswer")?.nextElementSibling;
      if (!deck?.classList.contains("sourceDeck")) return;
      const row=[...deck.querySelectorAll("[data-source]")].find(r=>r.dataset.source===button.textContent);
      if (!row) return;
      row.open=true;
      row.querySelector("summary").focus({preventScroll:true});
      row.scrollIntoView({block:"start"});
    });
  }
  function clear() {
    $("agentTrace").replaceChildren();
    $("agentEvidence").classList.remove("sourceDeck");
    $("agentSteps").before($("agentEvidence"));
    $("agentEvidence").replaceChildren();
  }
  function entry(row, i) {
    const f=row.facts, e=row.evidence;
    const kind = {verified:"工作台已复现",special:"专用验证",pending:"待复现",blocked:"缺少资料"}[row.status];
    const facts = f ? [
      f.length_m+" m", f.element, "网格 "+f.ds_m+" m", "步长 "+f.dt_s+" s", f.end_s+" s",
      "来流 "+JSON.stringify(f.current)+" m/s", {none:"无床",grid:"网格海床",flat:"平床"}[f.seabed],
      f.platform ? "给定平台运动" : null,
      ...(f.holds_s || []).map(([a,b])=>"停缆 "+a+"–"+b+" s"),
      f.payout_m!=null ? "放 / 收 "+f.payout_m+" / "+f.retrieval_m+" m" : null,
      ...f.nodal_N.map(a=>"节点 "+a.node+" 载荷 "+JSON.stringify(a.force)+" N"),
    ].filter(Boolean).join(" · ") : "";
    const canCopy = row.usable && !row.conflicts.length;
    return '<section class="refCase" data-ref="'+i+'"><div class="agentLine"><b>'+esc(row.title)+'</b>'+
      '<small class="'+(row.usable?"verified":"notice")+'">'+esc(kind)+'</small></div>'+
      (facts ? '<p>'+esc(facts)+'</p>' : '')+
      '<p>'+esc(row.note)+'</p>'+
      (row.matches.length?'<small>匹配：'+esc(row.matches.join("、"))+'</small><br>':'')+
      (row.conflicts.length ? '<p class="notice">条件不符：'+esc(row.conflicts.join("、"))+'</p>' : '')+
      (row.reason ? '<p class="notice">'+esc(row.reason)+'</p>':'')+
      (e ? '<small>全程保存帧峰值 '+e.peak_N+' N · '+e.peak_s+' s · '+e.frames+' 帧</small><br>' : '')+
      '<small>来源：'+esc([row.source,...row.assets].join(" · "))+' · v'+row.version+'</small>'+
      (row.digest ? '<div class="refActions"><button class="border" data-refuse="read">仅参考</button>'+
        (canCopy ? '<button class="border" data-refuse="copy">设为新建基准</button>'+
          (f.current ? '<label>X 向来流 <input type="number" step="any" aria-label="X 向来流" value="'+f.current[0]+'"> m/s</label>':'')+
          '<button class="primary" data-refuse="manual">预览副本</button>' : '')+'</div>' : '')+'</section>';
  }
  function browse(onChange, manual) {
    dialog("工程资料库",'<form id="referenceSearch"><input id="referenceQuery" aria-label="搜索资料" placeholder="物理问题、工程条件或算例编号" maxlength="2000">'+
      '<button type="submit" class="primary">查找</button><button type="button" id="allReferences" class="border">全部</button></form>'+
      '<div id="sourceTabs"><button type="button" aria-pressed="true">技能与算例</button>'+
      '<button type="button" aria-pressed="false" id="theoryTab">理论知识库</button></div>'+
      '<div id="referenceList"></div><div id="knowledgeCatalog" hidden></div>');
    const query=$("referenceQuery"), list=$("referenceList");
    const catalog=$("knowledgeCatalog"), tabs=[...$("sourceTabs").children];
    for (const tab of tabs) tab.onclick=()=>{
      tabs.forEach(b=>b.setAttribute("aria-pressed",String(b===tab)));
      catalog.hidden=tab===tabs[0];
      list.hidden=!catalog.hidden;
    };
    query.value=$("agentInput").value.replace(/@[1-4]\b/g,"").trim();
    const lookup=async () => {
      const n=++searchNo;
      catalog.textContent=list.textContent="正在核对资料来源…";
      const r=await api("agent/lookup",{request:query.value});
      if (n!==searchNo || !list.isConnected) return;
      catalog.innerHTML=coverage(r.knowledge.search_mode)+
        (knowledge(r.knowledge.items,r.knowledge.unavailable,true) || note("未找到匹配的理论资料"));
      tabs[1].textContent="理论知识库 · "+r.knowledge.items.length;
      list.innerHTML=skills(r.skills)+(r.items.map(entry).join("") || note("未找到匹配的算例"));
      list.onclick=e=>{
        const button=e.target.closest("[data-refuse]");
        if (!button) return;
        const box=button.closest(".refCase"), row=r.items[+box.dataset.ref], use=button.dataset.refuse;
        if (use!=="manual") {
          select(row,use);
          closeDialog();
          onChange();
          return;
        }
        const field=box.querySelector("input"), changes={};
        if (field) {
          if (!Number.isFinite(field.valueAsNumber)) return field.focus();
          const [x,y,z]=row.facts.current;
          if (field.valueAsNumber!==x) changes[flow]=[field.valueAsNumber,y,z];
        }
        closeDialog();
        manual(row,changes);
      };
    };
    $("referenceSearch").onsubmit=e=>{ e.preventDefault(); safe(lookup); };
    $("allReferences").onclick=()=>{ query.value=""; safe(lookup); };
    query.focus();
    return lookup();
  }
  async function copy(row,changes) {
    const preview=await api("agent/references/preview-copy",{id:row.id,digest:row.digest,changes});
    return {row, edits:changes, preview, baseline:inputChanges(state.draft,preview.original,state.files,preview.files)};
  }
  return {select,browse,copy,evidence,knowledge,trace,display,setup,clear,get selected(){return selected;}};
})();

// Only the completed HTTP snapshot supplies executable steps. Reconnection never resubmits.
function watchAgentTurn(id, phase, delta) {
  let feed, timer, suspended=false, finished=false, epoch=0;
  const path="agent/turns/"+id;
  let resolve, reject;
  const done=new Promise((ok,fail)=>{resolve=ok;reject=fail;});
  function pause() {
    epoch++;
    suspended=true;
    feed?.();
    clearTimeout(timer);
  }
  function fail(e) {
    pause(); finished=true; reject(e);
  }
  async function resume(poll=false) {
    if (finished) return;
    pause();
    suspended=false;
    const attempt=epoch;
    try {
      const row=await api(path);
      if (attempt!==epoch) return;
      const view=row.source_view;
      if (view) agentSources.trace(view);
      if (row.state!=="running") {
        finished=true;
        resolve(row);
        return;
      }
      if (row.text) delta(row.text);
      timer=setTimeout(()=>resume(poll),poll ? 800 : 12000);
      if (poll) return;
      let text=row.text;
      feed=listenWorkbenchEvents("/api/v2/"+path+"/events",row.stream_id,row.cursor,{
        change(event) {
          if (attempt!==epoch) return;
          if (!event) return resume();
          if (!view && event.event==="text_delta") delta(text+=event.payload.text);
          if (view && event.event==="evidence_found") {
            view.steps=event.payload.steps;
            agentSources.trace(view);
          }
          if (view && event.event==="phase_changed") {
            view.phase=event.payload.phase;
            agentSources.trace(view);
          }
          if (event.event==="phase_changed" && event.payload.phase==="awaiting_evidence") return resume();
          if (event.event==="phase_changed") phase(event.payload.phase);
          if (event.event==="turn_finished") resume();
        },
        denied:()=>fail(Error("会话或工程权限已变化，回复不可用")),
        reset:()=>resume(), fallback:()=>resume(true),
      });
    } catch(e) {
      if (attempt===epoch) fail(e);
    }
  }
  resume();
  return {done,pause,resume:()=>{if(suspended) resume();},dispose:()=>fail(Error("已离开对话")),
    async stop(){await api(path+"/stop",{});resume();}};
}
