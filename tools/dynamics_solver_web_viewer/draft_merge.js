// Review edits in a modal. Only a successful server preview can supply a commit token.
function reviewDraftMerge(root,docs,request,back,preview,apply) {
  const t=(zh,en)=>document.documentElement.lang==="en" ? en : zh;
  const plan=draftMergePlan(...docs), picks=new Map(), groups=new Map();
  const titles={
    "@mesh":t("几何、网格与绑定","Geometry, mesh and bindings"),
    "@material":t("材料与换算参数","Material and derived inputs"),
    "@files":t("环境、运动与附件","Environment, motion and files"),
    "@current":t("来流","Current"),
    "@added":t("方向附加质量","Directional added mass"),
    "@model":t("单元与求解模式","Element and solver mode")
  };
  const {rows,label}=draftConflict;
  for (const g of plan.groups) {
    groups.set(g.id,{...g,rows:[]});
    if (g.local!==g.server) picks.set(g.id,g.local?"local":"server");
  }
  for (const row of rows(docs)) {
    let key=plan.groupFor(row.key);
    while (key.includes(".") && !groups.has(key)) key=key.slice(0,key.lastIndexOf("."));
    groups.get(key)?.rows.push(row);
  }
  const ordered=[...groups.values()].sort((a,b)=>Number(b.local&&b.server)-Number(a.local&&a.server));
  if (!ordered.length) throw Error(t("两端输入一致，请读取服务器版。","No differences. Load the server draft."));
  if (ordered.some(g=>!g.rows.length)) throw Error(t("有无法展示的差异，请另存本机草稿。","Some changes cannot be displayed. Save a copy."));
  const title=g=>titles[g.id] || label(g.id);
  const box=root.querySelector(".draftDiffScroll"), actions=root.querySelector(".actions");
  const note=document.createElement("div");
  note.className="mergeStatus";
  note.setAttribute("role","status");
  box.after(note);
  for (const el of actions.children) if (el.dataset.draftAction!=="refresh") el.hidden=true;
  actions.insertAdjacentHTML("beforeend",'<button class="border" data-merge="back"></button>'+
    '<button class="primary" data-merge="next"></button>');
  const prev=actions.querySelector('[data-merge="back"]'), next=actions.querySelector('[data-merge="next"]');
  const header=root.querySelector(".draftSummary span");
  const table=(cols,body)=>'<table><thead><tr>'+cols.map(c=>'<th>'+esc(c)+'</th>').join("")+
    '</tr></thead><tbody>'+body+'</tbody></table>';
  const cell=(name,v)=>'<td data-col="'+esc(name)+'">'+esc(v)+'</td>';
  let reviewed=null;
  function controls() {
    const n=groups.size-picks.size;
    note.classList.remove("fail");
    note.textContent=n ? t("待选择 "+n+" 项","Choose "+n+" more") :
      t("已选 "+picks.size+" 项，仅更新个人草稿。",picks.size+" choices. Personal draft only.");
    next.disabled=!!n;
  }
  function edit() {
    reviewed=null;
    header.textContent=t("同组参数一起选取","Linked fields stay together");
    prev.textContent=t("返回对比","Comparison");
    next.textContent=t("重新校验并预览","Validate and preview");
    const cols=[t("参数","Parameter"),t("本机","Local"),t("服务器","Server")];
    function choice(g,i,side,col) {
      const value=g.rows.length===1 ? esc(g.rows[0].values[col]) : cols[col];
      return '<td><label><input type="radio" name="pick'+i+'" value="'+side+'" '+
        (picks.get(g.id)===side?"checked ":"")+'aria-label="'+esc(title(g)+" · "+cols[col])+'">'+
        (g.rows.length===1 ? '<span class="pickSide">'+cols[col]+'</span>' : "")+value+'</label></td>';
    }
    box.innerHTML=table(cols,ordered.map((g,i)=>
      '<tr class="mergeChoice" data-group="'+esc(g.id)+'"><th>'+esc(g.rows.length===1?label(g.rows[0].key):title(g))+
      (g.local && g.server ? '<small>'+t("双方不同","Conflict")+'</small>':"")+'</th>'+
      choice(g,i,"local",1)+choice(g,i,"server",2)+'</tr>'+
      (g.rows.length===1?"":g.rows.map(r=>'<tr data-diff="'+esc(r.key)+'"><th>'+esc(label(r.key))+'</th>'+
        cell(cols[1],r.values[1])+cell(cols[2],r.values[2])+'</tr>').join(""))).join(""));
    box.scrollTop=0;
    box.onchange=e=>{
      const group=e.target.closest("[data-group]");
      if (!group || reviewed) return;
      picks.set(group.dataset.group,e.target.value);
      controls();
    };
    controls();
  }
  function show(result,body) {
    const diffs=new Set(rows([docs[2],result.content,docs[2]]).map(r=>r.key));
    const review=rows([docs[0],result.content,docs[2]]);
    const cols=[t("参数","Parameter"),t("服务器","Server"),t("合并后","Merged")];
    header.textContent=t("已校验 · 服务器 #","Validated · Server #")+result.seq;
    box.innerHTML=table(cols,review.map(r=>'<tr class="'+(diffs.has(r.key)?"merged":"")+'" data-diff="'+esc(r.key)+'"><th>'+
      esc(label(r.key))+'<small>'+(diffs.has(r.key)?t("修改","Change"):t("保留","Keep"))+'</small></th>'+
      cell(cols[1],r.values[2])+cell(cols[2],r.values[1])+'</tr>').join(""));
    box.scrollTop=0;
    const missing=result.missing.length;
    const msg=missing ? t("仍有 "+missing+" 项待填，仅可暂存。",missing+" fields missing. Draft only.") :
      t("只保存草稿，不发布或计算。","Draft only. No publication or run.");
    note.textContent=diffs.size ? msg : t("与服务器一致，无需写入。","No changes to save.");
    const warnings=(result.issues || []).filter(i=>i.level==="warn");
    if (warnings.length) note.textContent+=" "+warnings.map(i=>i.message).join("；");
    prev.textContent=t("调整选择","Edit choices");
    next.textContent=t("确认合并","Confirm merge");
    next.disabled=!diffs.size;
    reviewed={...body,candidate_digest:result.candidate_digest,request_id:crypto.randomUUID()};
  }
  prev.onclick=()=>safe(async()=>reviewed ? edit() : back());
  next.onclick=async()=>{
    if (root.classList.contains("stale")) return;
    box.inert=prev.disabled=next.disabled=true;
    note.classList.remove("fail");
    try {
      if (reviewed) {
        await apply(reviewed);
      } else {
        const body={...request,merge:{...request.merge,choices:Object.fromEntries(picks)}};
        const result=await preview(body);
        if (root.isConnected && !root.classList.contains("stale")) show(result,body);
      }
    } catch (error) {
      note.textContent=error.message;
      note.classList.add("fail");
      next.disabled=false;
    } finally {
      box.inert=prev.disabled=false;
      if (root.classList.contains("stale")) next.disabled=true;
    }
  };
  edit();
}
