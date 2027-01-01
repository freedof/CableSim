// Freeze the loaded run and visible comparisons, not the modeling draft.
function resultExportData({tab=state.tab,selection=view.selection}={}) {
  const {record:run,resultFrames:frames,frame:index}=state;
  if (!state.result || !frames[index] || run?.status!=="completed" || !run.config)
    throw Error("请先读取已完成的计算结果");
  const comparison=tab==="compare" ? view.comparison : null;
  if (tab==="trace" && frames.remote && selection?.channel &&
      (!selection.trace?.rows || selection.trace.key!==selection.channel.key))
    throw Error("请等待选中时程读取完成");
  if (comparison?.projection && !comparison.projection.rows) throw Error("请等待对比结果读取完成");
  const items=comparison ? comparison.items.filter(r=>r.visible) :
    [{...comparisonStyles[0],name:state.name,run,frames,frame:frames[index]}];
  const base=items[0];
  const {first,last}=comparison?.window || {first:0,last:frames.length-1};
  const start=comparison?.window?.start ?? frames[first].time, end=comparison?.window?.end ?? frames[last].time;
  const data={base,items,tab,selection,comparison,index,first,last,start,end,
    events:(view.events || []).filter(e=>e.time>=start && e.time<=end),
    cloud:comparison ? null : view.cloud};
  data.curve=resultCurve(data);
  data.svg=curveSvg(data.curve,base);
  const hit=selection;
  data.options={tab,index,ids:items.map(r=>r.id),names:items.map(r=>r.name),
    profile:view.profileKey,event_index:view.eventIndex,event_window:view.eventWindow,
    cloud:data.cloud ? {key:data.cloud.field.key,bounds:data.cloud.bounds} : null,
    selection:hit && {i:hit.i,edge:hit.edge,key:hit.channel?.key},
    compare:comparison && comparisonQuery(comparison,index),difference:comparison?.difference};
  return data;
}

async function resultPackage(data,progress,signal) {
  const files={}, runs=[];
  for (const {id,name,run} of data.items) {
    const {case_id,run_id,revision_id}=run;
    runs.push({id,name,case_id,run_id,revision_id,files:run.files});
    const inputs=inputPackage(run.config,run.resources || {});
    for (const [key,bytes] of Object.entries(inputs)) files[id+"/input/"+key]=bytes;
    if (!run.files?.length) throw Error(id+" 无可下载的结果文件");
    for (const file of run.files) {
      if (!file || /[:\\/]/.test(file) || file==="." || file==="..") throw Error("无效结果文件名");
      progress(id+" · "+file);
      const response=await WorkbenchClient.loadOutput(case_id,run_id,file,signal);
      files[id+"/output/"+file]=new Uint8Array(await response.arrayBuffer());
    }
  }
  const {tab,start,end,index,curve,comparison:m}=data;
  const manifest={runs,scope:"full_run",view:{tab,start,end,index,time:data.base.frame.time,
    curve:data.svg ? curve.title : null,mode:m?.mode,exact:m?.exact,difference:m?.difference}};
  files["manifest.json"]=WorkbenchLib.strToU8(json(manifest));
  if (data.svg) files["curve.csv"]=WorkbenchLib.strToU8(curveCsv(curve,data.base));
  progress("正在打包计算结果");
  return new Blob([WorkbenchLib.zipSync(files,{level:1})],{type:"application/zip"});
}

async function exportArtifact(data,kind,progress,signal) {
  const {base,svg,curve}=data;
  const blob=(source,type)=>new Blob([source],{type:type+";charset=utf-8"});
  if ((kind==="html" || kind==="zip") && data.items.every(r=>r.frames.remote)) {
    const sources=data.items.map(({run:{case_id,run_id}})=>({case_id,run_id}));
    const snapshot=kind==="html" ? $("scene").toDataURL("image/png") : "";
    progress("服务器正在生成"+(kind==="html" ? "报告" : "结果包"));
    const response=await fetch("/api/v2/reports",{method:"POST",signal,headers:{"Content-Type":"application/json",...WorkbenchClient.sessionHeaders()},
      body:JSON.stringify({sources,view:data.options,kind,snapshot})});
    if (!response.ok) throw Error((await response.json()).error || "未生成报告");
    if (kind==="html" && document.documentElement.lang==="en")
      return blob(workbenchLanguage.report(await response.text(),data.items),"text/html");
    return response.blob();
  }
  switch (kind) {
    case "zip": return resultPackage(data,progress,signal);
    case "html": return blob(reportDocument(data,$("scene").toDataURL("image/png")),"text/html");
    case "png": return curvePng(svg);
    case "svg": return blob(svg,"image/svg+xml");
    case "csv": return blob(curveCsv(curve,base),"text/csv");
    default: throw Error("未知导出格式");
  }
}

function exportName(data,kind) {
  const prefix=kind==="html" ? "report" : kind==="zip" ? "results" : "curve_"+data.tab;
  return prefix+"_"+short(data.base.run.run_id)+"."+kind;
}

function openResultExport() {
  seekResult(state.frame);
  const data=resultExportData(), {base,items,svg}=data;
  const action=(kind,label,image,primary=false)=>
    '<button class="'+(primary ? "primary" : "border")+'" data-result-file="'+kind+'">'+icon(image)+label+'</button>';
  const range=fieldNumber(data.start)+" – "+fieldNumber(data.end,"s");
  const tag=short(base.run.run_id);
  dialog("导出计算结果",'<section id="resultExport">'+
    '<div class="exportName">'+esc(base.name)+' · '+esc(tag)+'</div>'+
    '<p>'+items.length+' 组运行 · '+range+(state.loadedResultMeta?.stale ? ' · 使用运行时输入，未采用当前草稿' : '')+'</p>'+
    '<div class="exportRow">'+action("html","中文报告 HTML","File",true)+action("zip","完整结果 ZIP","Archive")+'</div>'+
    '<p>报告保留当前视图和回放区间。ZIP 包含各组完整输出、输入和关联文件。</p>'+
    (svg ? '<div class="exportPreview">'+svg+'</div><div class="exportRow"><strong>当前曲线</strong>'+
      action("png","PNG","Scan")+action("svg","SVG","Spline")+action("csv","数据 CSV","Grid3x3")+'</div>' :
      '<p class="exportEmpty">当前页面没有可导出的曲线</p>')+
    '<div class="exportRow exportInputs"><strong>'+(items.length>1 ? '基准 A 输入' : '运行输入')+'</strong>'+
      btn("download","输入 JSON","FileJson","border")+btn("download:zip","含资源 ZIP","Archive","border")+'</div>'+
    '<div id="exportFeedback" role="status"></div></section>');
  const root=$("resultExport"), feedback=$("exportFeedback"), controller=new AbortController();
  $("dialog").addEventListener("close",()=>{controller.abort(); root.remove();},{once:true});
  root.onclick=async e=>{
    const trigger=e.target.closest("[data-result-file]");
    if (!trigger || trigger.disabled) return;
    const kind=trigger.dataset.resultFile;
    const name=exportName(data,kind);
    const buttons=root.querySelectorAll("button");
    const progress=s=>feedback.textContent=s;
    buttons.forEach(b=>b.disabled=true);
    feedback.classList.remove("failed");
    progress("正在生成 "+name);
    try {
      const file=await exportArtifact(data,kind,progress,controller.signal);
      if (!root.isConnected || controller.signal.aborted) return;
      downloadFile(name,file);
      progress("已生成 "+name+" · "+Math.ceil(file.size/1024)+" KB");
    } catch (err) {
      feedback.classList.add("failed");
      progress("导出失败："+err.message);
    } finally {
      buttons.forEach(b=>b.disabled=false);
    }
  };
}
