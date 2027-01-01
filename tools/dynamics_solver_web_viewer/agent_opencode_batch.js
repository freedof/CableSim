// One monitor per approved batch. Opening the manual batch dialog must not steal its feed.
const openCodeBatch = (() => {
  const feeds = new Set();

  function preview(v) {
    const scan = v.mode === "scan";
    const lines = [v.groups.length+" 组 · "+(scan ? "另建扫描结果工程" : "在各原工况新增运行")];
    for (const source of v.sources)
      lines.push(source.name+" · 版本 "+short(source.revision_id));
    if (scan) for (const row of v.groups)
      lines.push(row.name+(row.note ? " · "+row.note : ""));
    return lines;
  }

  function analysis(box,report) {
    box.textContent=report.summary;
    const table=document.createElement("table");
    table.innerHTML="<thead><tr><th>工况 / 参数</th><th>缆口峰值 (N)</th><th>峰时 (s)</th></tr></thead><tbody></tbody>";
    for (const item of report.rows) {
      const row=table.tBodies[0].insertRow();
      row.insertCell().textContent=item.name;
      if (Number.isFinite(item.peak)) {
        row.insertCell().textContent=fieldNumber(item.peak);
        row.insertCell().textContent=fieldNumber(item.peak_s);
      } else {
        const note=row.insertCell();
        note.colSpan=2;
        note.textContent=item.status==="completed" ? "无可用峰值" : statuses[item.status] || item.status;
      }
    }
    box.append(table);
    if (!report.contrasts.length) return;
    const block=document.createElement("details");
    const summary=document.createElement("summary");
    summary.textContent="固定其他参数 · "+report.contrasts.length+" 项峰值对照";
    block.append(summary);
    for (const c of report.contrasts) {
      const line=document.createElement("div");
      const title=c.axis.startsWith(flowPath+".") ? "来流 "+"XYZ"[Number(c.axis.at(-1))] : info(c.axis)[0];
      line.textContent=title+" · 组号 "+c.groups.join(" → ")+"，末减首 "+
        (c.delta>0 ? "+" : "")+fieldNumber(c.delta,"N");
      block.append(line);
    }
    box.append(block);
  }

  function show(ref) {
    const log=$("ocLog"), box=document.createElement("section");
    box.className="ocBatch ocReceipt";
    box.dataset.batch=ref.batch_id;
    box.innerHTML='<strong></strong><div class="ocProgress" role="status"></div>'+
      '<progress aria-label="批次进度"></progress><div class="ocSummary"></div>'+
      '<div class="agentLine"><button class="border">'+icon("List")+'批次详情</button>'+
      '<button class="border" hidden></button></div>';
    log.append(box);
    const [details,action]=box.querySelectorAll("button");
    const status=box.querySelector(".ocProgress"), meter=box.querySelector("progress");
    box.querySelector("strong").textContent=ref.name;
    details.onclick=()=>safe(()=>openBatch(ref.batch_id));
    meter.max=ref.groups;
    meter.value=0;
    const path="batches/"+ref.batch_id;
    const current=()=>box.isConnected && state.projectId===ref.source_project_id;
    function button(symbol,label,fn) {
      action.hidden=false;
      action.innerHTML=icon(symbol)+label;
      action.onclick=()=>safe(fn);
      icons();
    }
    async function follow() {
      if (!current()) throw Error("请返回批次来源工程。");
      action.hidden=true;
      status.textContent="已提交 · 正在读取进度";
      const feed=monitorFeed(ref.task_id,path);
      feeds.add(feed);
      try {
        let batch=await api(path);
        while (current() && feeds.has(feed)) {
          if (batch.batch_id!==ref.batch_id || batch.task_id!==ref.task_id || batch.rows.length!==ref.groups)
            throw Error("批次不匹配");
          const done=batch.rows.filter(r=>!inFlight(r) && !["publish_pending","unconfirmed"].includes(r.status)).length;
          meter.value=done+batch.rows.reduce((n,r)=>n+(inFlight(r) ? r.progress?.fraction || 0 : 0),0);
          status.textContent=(statuses[batch.status] || batch.status)+" · "+done+"/"+ref.groups;
          if (!inFlight(batch)) break;
          const event=await feed.next();
          if (!current() || !feeds.has(feed)) return;
          batch=event ?? await api(path);
        }
        if (!current() || !feeds.has(feed)) return;
        const report=await readBatchReport(ref.batch_id);
        if (!current() || !feeds.has(feed)) return;
        analysis(box.querySelector(".ocSummary"),report);
        button("Download","分析报告",async()=>{
          if (!current()) throw Error("请返回批次来源工程。");
          const data=await readBatchReport(ref.batch_id);
          if (current()) exportBatchReport(data);
        });
        if (box===log.lastElementChild) log.scrollTop=log.scrollHeight;
      } catch {
        status.textContent="进度或报告暂不可用，未重新提交。";
        button("RefreshCw","重新读取",follow);
      } finally {
        feed.close();
        feeds.delete(feed);
        if (!current()) status.textContent="跟踪已停止，请查看批次详情。";
      }
    }
    icons();
    if (current()) follow();
    else status.textContent="已提交，请返回来源工程查看。";
  }
  function reset() {
    for (const feed of feeds) feed.close();
    feeds.clear();
  }
  return {preview,show,reset};
})();
