// A batch outlives this dialog. Opening it never replaces the current draft.
let activeBatch=null;
function batchStatus(row) {
  return '<span class="batchState '+esc(row.status)+'">'+esc(statuses[row.status] || row.status)+
    (inFlight(row) ? " "+esc(runPercent(row)) : "")+'</span>';
}

function batchCsv(batch) {
  const keys=(batch.axes || []).map(a=>a.key);
  const lines=[["批次ID","工况","工况ID","版本ID","运行ID",...keys,
    "状态","缆口峰值 (N)","峰时 (s)","末帧缆口张力 (N)","备注"]];
  for (const row of batch.rows) lines.push([batch.batch_id,row.name,row.case_id,row.revision_id,row.run_id,
    ...(row.values || []),statuses[row.status],row.peak,row.peak_time,row.final,row.error || row.note]);
  const csv="\uFEFF"+lines.map(r=>r.map(csvValue).join(",")).join("\r\n")+"\r\n";
  downloadFile("batch_"+short(batch.batch_id)+".csv",new Blob([csv],{type:"text/csv;charset=utf-8"}));
}

async function viewBatchResults(rows) {
  if (!rows.length || rows.length>comparisonStyles.length) throw Error("请勾选一至四组已完成的计算");
  if (!await discard()) return;
  const loaded=[];
  for (const r of rows) {
    const run=await api("cases/"+r.case_id+"/runs/"+r.run_id);
    if (run.case_id!==r.case_id || run.revision_id!==r.revision_id || run.run_id!==r.run_id || run.status!=="completed")
      throw Error("运行与批次记录不符");
    loaded.push({run,name:r.name,frames:await loadRunFrames(run)});
  }
  const {run,frames,name}=loaded[0];
  const meta=await api("cases/"+run.case_id);
  const rev=await api("cases/"+run.case_id+"/revisions/"+meta.revision_id);
  resetDraft(rev.config,meta.name,rev.files,meta,rev);
  await loadRecord(run,frames);
  if (rows.length>1) {
    const model=newComparison(run,frames,name);
    for (const r of loaded.slice(1))
      model.items.push(comparisonItem(r.run,r.frames,r.name,comparisonSlot(model,r.run)));
    view.comparison=model;
    state.tab="compare";
    render();
    setAngle();
  }
}

async function readBatchReport(id) {
  const report=await api("batches/"+id+"/report");
  if (report.batch_id!==id) throw Error("报告批次与所选记录不一致");
  return report;
}

function exportBatchReport(report) {
  downloadFile("批次分析_"+short(report.batch_id)+".html",new Blob([report.html],{type:"text/html;charset=utf-8"}));
}

function watchBatch(batch,onUpdate) {
  const id=batch.batch_id;
  const button=$("batchOpen");
  activeBatch?.feed?.close();
  const watching={id,feed:monitorFeed(batch.task_id,"batches/"+id),
    onUpdate:onUpdate || (activeBatch?.id===id ? activeBatch.onUpdate : null)};
  activeBatch=watching;
  async function refresh() {
    if (activeBatch!==watching) return;
    const panel=$("batchDetail");
    if (panel?.dataset.id===id && $("dialog").open) panel.update(batch);
    const finished=batch.rows.filter(r=>!["queued","publish_pending","unconfirmed"].includes(r.status) && !inFlight(r)).length;
    watching.onUpdate?.(batch,finished);
    button.classList.toggle("active",inFlight(batch));
    button.querySelector("span").textContent=inFlight(batch) ? "批次 "+finished+"/"+batch.rows.length : "批量计算";
    if (!inFlight(batch)) {
      watching.feed.close();
      activeBatch=null;
      if (!$("dialog").open) toast("批次「"+batch.name+"」"+statuses[batch.status],batch.status==="completed");
      return;
    }
    try {
      const sample=await watching.feed.next();
      if (activeBatch!==watching) return;
      batch=sample ?? await api("batches/"+id);
      if (batch.batch_id!==id) throw Error("批次编号不匹配");
      refresh();
    } catch (e) {
      if (activeBatch!==watching) return;
      watching.feed.close();
      activeBatch=null;
      watching.onUpdate?.(null);
      button.classList.remove("active");
      button.querySelector("span").textContent="批量计算";
      if ($("batchDetail")?.dataset.id===id) $("batchError").textContent=watching.feed.denied ?
        "批次不存在或已无权访问" : "连接中断，请从批次记录重新查看";
    }
  }
  refresh();
}

function batchDetail(batch) {
  const id=batch.batch_id, selected=new Set();
  $("batchContent").innerHTML='<div id="batchDetail" data-id="'+id+'">'+
    '<div class="batchBar"><strong>'+esc(batch.name)+'</strong><span id="batchStatus"></span></div>'+
    '<progress id="batchMeter" max="'+batch.rows.length+'" value="0"></progress>'+
    '<div class="batchBar"><small id="batchSummary"></small><span id="batchActions"></span></div>'+
    '<div class="batchTable"><table><thead><tr><th>工况 / 运行</th><th>状态</th><th>缆口峰值 (N)</th>'+
    '<th>峰时 (s)</th><th>末帧 (N)</th></tr></thead><tbody id="batchRows"></tbody></table></div>'+
    '<div class="batchBar"><small>按实际输出帧统计 · 最多 4 组，表内首选为基准 A</small>'+
    '<button id="batchView" class="primary" disabled>'+icon("Activity")+'<span>查看结果</span></button></div></div>';
  const panel=$("batchDetail"), body=$("batchRows"), action=$("batchView");
  const setButtons=()=>{
    action.disabled=!selected.size;
    action.querySelector("span").textContent=selected.size>1 ? "对比所选 ("+selected.size+")" : "查看结果";
    body.querySelectorAll("input").forEach(box=>box.disabled=!box.checked && selected.size>=4);
  };
  body.onchange=e=>{
    const i=Number(e.target.value);
    if (e.target.checked) selected.add(i); else selected.delete(i);
    setButtons();
  };
  action.onclick=()=>safe(()=>locked(()=>viewBatchResults(batch.rows.filter((r,i)=>selected.has(i)))));
  panel.update=item=>{
    batch=item;
    let count=0, completed=0, failed=0;
    const number=v=>Number.isFinite(v) ? fieldNumber(v) : "—";
    batch.rows.forEach((r,i)=>{
      const row=body.rows[i] || body.insertRow();
      const ok=r.status==="completed";
      const running=inFlight(r);
      count+=running ? r.progress?.fraction || 0 : Number(!["queued","publish_pending","unconfirmed"].includes(r.status));
      if (ok) completed++;
      if (["failed","timed_out","interrupted"].includes(r.status)) failed++;
      if (row.dataset.state===r.status && !running) return;
      row.dataset.state=r.status;
      const check=ok ? '<input aria-label="选择第 '+(i+1)+' 组" type="checkbox" value="'+i+'">' : "";
      row.innerHTML='<td><label>'+check+'<span>'+esc(r.name)+
        (r.run_id ? '<small>运行 '+short(r.run_id)+'</small>' : "")+
        (r.error || r.note ? '<small class="'+(r.error ? 'fail' : '')+'">'+esc(r.error || r.note)+'</small>' : "")+
        '</span></label></td><td>'+batchStatus(r)+'</td><td>'+number(r.peak)+'</td><td>'+
        number(r.peak_time)+'</td><td>'+number(r.final)+'</td>';
    });
    $("batchMeter").value=count;
    $("batchStatus").innerHTML=batchStatus(batch);
    $("batchSummary").textContent=batch.rows.length+" 组 · 已完成 "+completed+" · 失败 "+failed+
      " · "+(batch.mode==="scan" ? "基准版本 "+short(batch.sources[0].revision_id) : "已保存工况");
    const actions=$("batchActions");
    if (actions.dataset.status!==batch.status) {
      actions.dataset.status=batch.status;
      actions.innerHTML='<button class="border" id="batchCsv">'+icon("Download")+'汇总 CSV</button>'+
        (!inFlight(batch) ? '<button class="border" id="batchReport">'+icon("FileText")+'分析报告</button>' : "")+
        (inFlight(batch) ? '<button id="batchCancel" class="border"'+(batch.status==="cancelling" ? ' disabled' : '')+
          '>'+icon("Square")+'中止批次</button>' : "");
      $("batchCsv").onclick=()=>batchCsv(batch);
      if ($("batchReport")) $("batchReport").onclick=()=>safe(async()=>exportBatchReport(await readBatchReport(id)));
      if ($("batchCancel")) $("batchCancel").onclick=()=>safe(async()=>{
        if (!confirm("停止当前计算并跳过排队中的工况？已完成的结果会保留。")) return;
        watchBatch(await api("batches/"+id+"/cancel",{}));
      });
      icons();
    }
    setButtons();
  };
  if (inFlight(batch)) watchBatch(batch);
  else panel.update(batch);
}

function scanControls(section,c) {
  const fields=sweepFields(c);
  const axes=[];
  section.innerHTML='<div class="batchBar"><strong>扫描参数</strong><button class="border" id="addAxis">'+
    icon("Plus")+'添加参数</button></div><div id="scanAxes"></div>'+
    '<div class="batchBar"><strong id="scanCount">组合预览</strong><small>全组合 · 上限 '+sweepLimit+' 组</small></div>'+
    '<div id="scanPreview" class="batchTable"></div>';
  const fieldName=f=>f.label+(f.unit ? " ("+f.unit+")" : "");
  const read=()=>axes.map(a=>({key:a.querySelector("select").value,values:sweepValues(a.querySelector("input").value)}));
  const preview=()=>{
    const out=$("scanPreview"), start=$("batchStart");
    $("batchError").textContent="";
    start.disabled=true;
    try {
      const params=read(), rows=sweepPlan(c,params,state.savedRemesh);
      $("scanCount").textContent="组合预览 · "+rows.length+" 组";
      out.innerHTML='<table><thead><tr><th>序号</th>'+params.map(p=>'<th>'+
        esc(fieldName(fields.find(f=>f.key===p.key)))+'</th>').join("")+'<th>输入检查</th></tr></thead><tbody>'+
        rows.map((r,i)=>'<tr><td>'+String(i+1).padStart(2,"0")+'</td>'+r.values.map(v=>'<td>'+v+'</td>').join("")+
          '<td class="'+(r.error ? "fail" : r.note ? "warn" : "ok")+'">'+esc(r.error || r.note || "通过")+'</td></tr>').join("")+
        '</tbody></table>';
      start.disabled=rows.some(r=>r.error);
    } catch(e) {
      $("scanCount").textContent="组合预览";
      out.textContent="";
      $("batchError").textContent=e.message;
    }
  };
  function addAxis() {
    const used=axes.map(a=>a.querySelector("select").value);
    const item=fields.find(f=>!used.includes(f.key) && !f.key.startsWith(flowPath)) || fields[0];
    const axis=document.createElement("div");
    axis.className="scanAxis";
    axis.innerHTML='<select aria-label="扫描参数">'+options(Object.fromEntries(fields.map(f=>[f.key,fieldName(f)])),
      axes.length ? item.key : fields[0].key)+'</select><small></small>'+
      '<input aria-label="扫描取值" placeholder="逗号分隔，如 0, 0.1, 0.3"><button title="移除参数">'+icon("Minus")+'</button>';
    axes.push(axis);
    $("scanAxes").append(axis);
    const select=axis.querySelector("select"), input=axis.querySelector("input");
    const init=()=>{
      const f=fields.find(x=>x.key===select.value);
      axis.querySelector("small").textContent="基准 "+fieldNumber(f.value);
      input.value=f.key.startsWith(flowPath) ? (f.value ? [0,+((f.value/2).toPrecision(8)),f.value] : [0,0.1,0.3]).join(", ") : f.value;
      preview();
    };
    select.onchange=init;
    input.oninput=preview;
    axis.querySelector("button").onclick=()=>{
      axis.remove();axes.splice(axes.indexOf(axis),1);
      update();
      preview();
    };
    update();
    icons();
    init();
  }
  function update() {
    $("addAxis").disabled=axes.length>=3;
    axes.forEach(a=>a.querySelector("button").disabled=axes.length===1);
  }
  $("addAxis").onclick=addAxis;
  addAxis();
  return read;
}

async function openBatch(batchId) {
  if (state.batchEnabled===false) throw Error("请重启新版工作台服务后使用批量计算");
  if (state.playing) seekResult(state.frame);
  dialog("批量计算",'<div id="batchPanel"><div class="switch" id="batchTabs">'+
    '<button data-mode="scan">参数扫描</button><button data-mode="cases">批量算例</button>'+
    '<button data-mode="history">批次记录</button></div><div id="batchContent"></div>'+
    '<div class="fail" id="batchError" role="alert"></div></div>');
  const content=$("batchContent"), tabs=$("batchTabs");
  tabs.querySelector('[data-mode="scan"]').disabled = !state.draft;
  let request=0;
  const current=id=>request===id && content.isConnected && $("dialog").open;
  async function show(mode,detail=null) {
    const id=++request;
    $("batchError").textContent="";
    content.textContent="正在读取…";
    for (const b of tabs.children) b.classList.toggle("on",mode===b.dataset.mode);
    if (detail) return batchDetail(detail);
    if (mode==="history") {
      const {items}=await api("batches");
      if (!current(id)) return;
      content.innerHTML=items.map(b=>'<div class="item"><span>'+esc(b.name)+
        '<small>'+at(b.created)+' · 已完成 '+b.done+' / '+b.count+'</small></span>'+batchStatus(b)+
        '<button class="border" data-batch="'+b.batch_id+'">查看</button></div>').join("") || note("暂无批次记录");
      for (const button of content.querySelectorAll("[data-batch]")) button.onclick=()=>safe(async()=>{
        const result=await api("batches/"+button.dataset.batch);
        if (current(id)) batchDetail(result);
      });
      return;
    }
    const scan=mode==="scan";
    const needsSave=!state.revision_id || state.draftDirty || state.projectId==="legacy";
    if (scan && needsSave) {
      content.innerHTML='<div class="batchBar"><strong>'+esc(state.name)+'</strong><small>建模草稿 · 尚未保存</small></div>'+
        '<div class="batchBar">参数扫描以已保存的建模版本为基准。<button class="primary" id="batchSave">'+
        icon("Save")+'保存并设置扫描</button></div>';
      icons();
      $("batchSave").onclick=()=>safe(()=>locked(async()=>{if (await save()) await openBatch();}));
      return;
    }
    const name=(scan ? state.name+" · 参数扫描" : "批量算例")+" "+new Date().toTimeString().slice(0,5);
    content.innerHTML='<label class="batchName">批次名称<input id="batchName" maxlength="80" value="'+esc(name.slice(0,80))+'"></label>'+
      '<div id="batchSetup"></div><div class="batchBar"><small id="batchHint"></small>'+
      '<button class="primary" id="batchStart" disabled>'+icon("Play")+'开始计算</button></div>';
    const setup=$("batchSetup"), start=$("batchStart");
    let getRequest;
    if (scan) {
      setup.innerHTML='<div class="batchSource"><span>建模基准</span><strong>'+esc(state.name)+'</strong><code>'+
        short(state.revision_id)+'</code></div><div id="scanControls"></div>';
      const read=scanControls($("scanControls"),state.saved);
      $("batchHint").textContent="扫描结果生成独立工程，原工况保持不变";
      getRequest=()=>({sources:[{case_id:state.caseId,revision_id:state.revision_id}],axes:read()});
    } else {
      const projects=(await api("projects")).items;
      if (!current(id)) return;
      if (!projects.length) {content.innerHTML=note("尚无工程，请先保存工况");return;}
      setup.innerHTML='<label class="batchName">所在工程<select id="batchProject">'+
        options(Object.fromEntries(projects.map(p=>[p.project_id,p.name])),state.projectId)+'</select></label>'+
        '<div class="batchBar"><strong>已保存工况</strong><button class="border" id="batchAll">全选</button></div>'+
        '<div id="caseQueue"></div>';
      const project=$("batchProject"), list=$("caseQueue"), all=$("batchAll");
      let seq=0;
      const selected=()=>Array.from(list.querySelectorAll("input:checked"),b=>({case_id:b.value,revision_id:b.dataset.rev}));
      function update() {
        const n=selected().length;
        $("batchHint").textContent="选中 "+n+" 组 · 最新保存版本 · 上限 "+sweepLimit+" 组";
        start.disabled=!n || n>sweepLimit;
        all.textContent=n && n===list.children.length ? "取消全选" : "全选";
      }
      async function reload() {
        const token=++seq;
        start.disabled=all.disabled=true;
        list.textContent="正在读取…";
        const result=await api("projects/"+project.value+"/cases");
        if (!current(id) || token!==seq) return;
        const cases=result.items.filter(r=>r.revision_id);
        list.innerHTML=cases.map(r=>'<label><input type="checkbox" value="'+r.case_id+'" data-rev="'+r.revision_id+
          '"><span>'+esc(r.name)+'</span><code>'+short(r.revision_id)+'</code></label>').join("") || note("暂无已保存工况");
        all.disabled=!cases.length;
        update();
      }
      project.onchange=()=>safe(reload);
      list.onchange=update;
      all.onclick=()=>{
        const next=!!list.querySelector("input:not(:checked)");
        list.querySelectorAll("input").forEach(b=>b.checked=next);
        update();
      };
      getRequest=()=>({sources:selected()});
      await reload();
      if (!current(id)) return;
    }
    icons();
    let previous="", requestId;
    start.onclick=async()=>{
      const error=$("batchError");
      try {
        const payload={mode,name:$("batchName").value.trim(),...getRequest()};
        if (!payload.name) throw Error("请填写批次名称");
        const key=JSON.stringify(payload);
        if (key!==previous) {previous=key;requestId=crypto.randomUUID();}
        $("batchPanel").inert=true;
        error.textContent="";
        start.disabled=true;
        const batch=await submitComputation("batches",payload,requestId);
        if (current(id)) await show("history",batch);
        else watchBatch(batch);
      } catch(e) {
        error.textContent=e.message;
      } finally {
        if (content.isConnected) content.parentElement.inert=false;
        start.disabled=false;
      }
    };
  }
  tabs.onclick=e=>{
    const mode=e.target.closest("[data-mode]")?.dataset.mode;
    if (mode) safe(()=>show(mode));
  };
  if (typeof batchId==="string" || activeBatch) {
    const batch=await api("batches/"+(typeof batchId==="string"?batchId:activeBatch.id));
    if (current(0)) await show("history",batch);
  } else await show(state.draft ? "scan" : "history");
}
