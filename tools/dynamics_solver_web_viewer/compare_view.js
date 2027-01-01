async function comparisonDialog() {
  pause();
  render();
  const model=view.comparison;
  const projects=(await api("projects")).items;
  if (state.tab!=="compare" || view.comparison!==model) return;
  projects.push({project_id:"legacy",name:"旧工作区"});
  dialog("添加对照算例",
    '<div id="comparePicker"><label>工程<select id="compareProject">'+
    options(Object.fromEntries(projects.map(p=>[p.project_id,p.name])),state.projectId)+'</select></label>'+
    '<label>工况<select id="compareCase"></select></label><h4>运行记录</h4><div id="compareRuns"></div></div>');
  const project=$("compareProject"), cases=$("compareCase"), list=$("compareRuns");
  let request=0;
  const current=id=>request===id && $("dialog").open && $("compareRuns")===list && view.comparison===model;
  async function refresh(changeProject) {
    const id=++request;
    list.textContent="读取运行记录…";
    try {
      if (changeProject) {
        cases.disabled=true;
        cases.replaceChildren();
        const result=await api("projects/"+project.value+"/cases");
        if (!current(id)) return;
        cases.innerHTML=options(Object.fromEntries(result.items.map(c=>[c.case_id,c.name])),
          result.items.find(c=>c.case_id!==state.record.case_id)?.case_id);
        cases.disabled=!result.items.length;
      }
      if (!cases.value) { list.textContent="暂无工况"; return; }
      const runs=(await api("cases/"+cases.value+"/runs")).items;
      if (!current(id)) return;
      list.innerHTML=runs.map(r=>{
        const used=model.items.some(item=>item.run.case_id===cases.value && item.run.run_id===r.run_id);
        const canAdd=r.status==="completed" && !used;
        return '<div class="item"><span>'+esc(at(r.created))+' · '+esc(routes[r.route] || "求解结果")+
          '<small>运行 '+esc(short(r.run_id))+' · 版本 '+esc(short(r.revision_id))+'</small></span>'+
          (canAdd ? '<button class="border" data-compare-run="'+esc(r.run_id)+'">'+icon("Plus")+'加入对比</button>' :
            '<span class="compareStatus">'+esc(used ? "已选" : statuses[r.status] || "不可用")+'</span>')+'</div>';
      }).join("") || note("暂无运行记录");
      icons();
    } catch (error) { if (current(id)) list.textContent=error.message; }
  }
  project.onchange=()=>refresh(true);
  cases.onchange=()=>refresh(false);
  list.onclick=async ev=>{
    const button=ev.target.closest("[data-compare-run]");
    if (!button) return;
    const runId=button.dataset.compareRun, caseId=cases.value, name=cases.selectedOptions[0].textContent;
    const id=++request;
    project.disabled=cases.disabled=list.inert=true;
    button.textContent="读取中…";
    try {
      const item=await readComparisonItem(model,name,{case_id:caseId,run_id:runId});
      if (!current(id)) return;
      model.items.push(item);
      model.bounds=null;
      closeDialog();
      render();
    } catch (error) {
      if (!current(id)) return;
      project.disabled=cases.disabled=list.inert=false;
      button.textContent="重试";
      const msg=document.createElement("p");
      msg.className="fail";
      msg.textContent=error.message;
      list.querySelector(".fail")?.remove();
      list.prepend(msg);
    }
  };
  await refresh(true);
}

async function readComparisonItem(model,name,{case_id,run_id,revision_id}) {
  const run=await WorkbenchClient.query("get_run",{case_id,run_id});
  if (run.run_id!==run_id || run.case_id!==case_id || revision_id && run.revision_id!==revision_id)
    throw Error("运行记录与所选工况或版本不符");
  const slot=comparisonSlot(model,run);
  return comparisonItem(run,await loadRunFrames(run),name,slot);
}

function comparisonKey(item) {
  return '<span class="compareKey" style="--series:'+item.color+'">'+
    '<svg aria-hidden="true" viewBox="0 0 23 4"><path d="M0 2H23" stroke="var(--series)" stroke-width="2" '+
    'stroke-dasharray="'+(item.dash.join(" ") || "none")+'"/></svg>'+item.id+'</span>';
}

function renderCompareTools() {
  const model=view.comparison ??= newComparison(state.record,state.resultFrames,state.name);
  $("content").replaceChildren();
  const tools=$("compareTools"), panel=$("comparisonPanel");
  panel.hidden=false;
  const items=model.items;
  const label=r=>items.some(other=>other!==r && other.name===r.name)
    ? r.name+" · "+short(r.run.run_id) : r.name;
  const tool=(id,title,symbol,name,disabled=false)=>'<button id="'+id+'" title="'+esc(title)+
    '" aria-label="'+esc(title)+'"'+(disabled ? " disabled" : "")+'>'+icon(symbol)+'<span>'+name+'</span></button>';
  const single=!items.slice(1).some(r=>r.visible);
  const w=model.window;
  const range=w ? fieldNumber(w.start)+"–"+fieldNumber(w.end,"s") : "全程";
  tools.innerHTML=items.map((r,i)=>'<div class="compareEntry" data-series="'+r.id+'">'+
    '<button title="'+esc((i ? "显示或隐藏 · " : "基准 · ")+label(r)+" · "+comparisonGeometry(r.run.config))+
    '" data-show="'+i+'" aria-pressed="'+r.visible+'"'+(i ? "" : " disabled")+'>'+
    comparisonKey(r)+'<span class="compareName">'+esc(label(r))+'</span></button>'+
    (i ? '<button data-remove="'+i+'" title="移除对照 '+r.id+'">'+icon("X")+'</button>' : "")+'</div>').join("")+
    '<div class="compareActions">'+
    tool("compareWindow","对比区间与时间对齐 · "+range,"Clock",range,state.resultFrames.length<2)+
    tool("compareMetrics","偏差统计与峰值","Activity","指标",single)+
    tool("compareInputs","输入参数差异","SlidersHorizontal","参数差异",single)+
    (items.length<comparisonStyles.length ? btn("compareAdd","添加对照","Plus","border") : "")+'</div>';
  $("compareWindow").classList.toggle("active",!!w || model.exact);
  $("compareWindow").onclick=()=>comparisonWindowDialog(model);
  $("compareMetrics").onclick=()=>comparisonStatsDialog(model);
  $("compareInputs").onclick=()=>comparisonInputsDialog(model);
  tools.onclick=ev=>{
    const button=ev.target.closest("button");
    if (!button) return;
    const {show,remove}=button.dataset;
    if (+remove) model.items.splice(+remove,1);
    else if (+show) model.items[show].visible=!model.items[show].visible;
    else return;
    model.bounds=null;
    render();
  };
  panel.innerHTML='<fieldset><h4>算例对比<span>基准 A · 环境与时钟</span></h4>'+
    items.map(r=>'<div class="compareItem" data-series="'+r.id+'"><strong>'+comparisonKey(r)+esc(r.name)+'</strong>'+
      '<div>'+esc(comparisonGeometry(r.run.config))+'</div>'+
      '<div title="'+esc(r.run.run_id)+'">运行 '+esc(short(r.run.run_id))+' · '+r.frames.length+' 帧 · 至 '+r.frames.at(-1).time+' s</div>'+
      '<div id="compareTime'+r.id+'"></div><output id="compareData'+r.id+'"></output></div>').join("")+'</fieldset>';
}

function comparisonField(m,fields) {
  return m.mode==="shape" ? {label:"三维距离",unit:"m"} :
    fields.find(f=>f.key===m[m.mode==="history"?"historyKey":"profileKey"]) || fields[0];
}

function renderComparison(target) {
  const m=view.comparison, local=m.mode!=="history", fields=comparisonFields(m.items,local);
  const shape=m.mode==="shape", differential=comparisonDeltaMode(m);
  const compared=m.items.slice(1).some(item=>item.visible);
  const key=local ? "profileKey" : "historyKey";
  m.field=comparisonField(m,fields);
  const label=f=>f.label+(f.unit==="1" ? "" : " · "+f.unit);
  target.innerHTML='<div class="compareControls"><div class="compareModes">'+
    '<button id="compareHistory" aria-pressed="'+(m.mode==="history")+'"'+(state.resultFrames.length<2 ? " disabled" : "")+'>时程</button>'+
    '<button id="compareStation" aria-pressed="'+(m.mode==="station")+'"'+(state.resultFrames.length<2 ? " disabled" : "")+'>定点时程</button>'+
    '<button id="compareProfile" aria-pressed="'+(m.mode==="profile")+'">沿缆</button>'+
    '<button id="compareShape" aria-pressed="'+shape+'"'+(!compared && !shape ? " disabled" : "")+'>缆形偏差</button></div>'+
    (shape ? '<span class="compareDistance">三维距离 · m</span>' :
      '<select aria-label="对比物理量" id="compareField">'+options(Object.fromEntries(fields.map(f=>[f.key,label(f)])),m.field.key)+'</select>')+
    (local ? '<label class="compareStation">距口 <input id="compareAt" type="number" min="0" step="any" value="'+m.distance+'"> m</label>' : "")+
    (shape ? "" : '<div class="compareModes compareScale"><button id="compareRaw" aria-pressed="'+!differential+'">原值</button>'+
      '<button id="compareDelta" aria-pressed="'+differential+'"'+(!compared ? " disabled" : "")+'>差值</button></div>')+
    '<div id="compareValues">'+(differential ? '<span class="comparePairing">'+(m.exact ? "仅同刻" : "最近帧")+'</span>' : "")+
    m.items.filter(r=>r.visible && !(differential && r.id==="A")).map(r=>'<span data-series="'+r.id+'">'+comparisonKey(r)+
      (differential ? (shape ? "↔A" : "−A") : "")+
      '<output id="compareValue'+r.id+'"></output></span>').join("")+'</div></div>'+
    '<div class="comparePlot"><svg id="compareChart" role="img" aria-label="'+esc(label(m.field))+'对比"></svg></div>';
  $("compareHistory").onclick=()=>changeComparison("history");
  $("compareStation").onclick=()=>changeComparison("station");
  $("compareProfile").onclick=()=>changeComparison("profile");
  $("compareShape").onclick=()=>changeComparison("shape");
  if (!shape) {
    $("compareRaw").onclick=()=>{ m.difference=false; renderDock(); };
    $("compareDelta").onclick=()=>{ m.difference=true; renderDock(); };
  }
  if (!shape) $("compareField").onchange=ev=>{
    m[key]=ev.target.value;
    renderDock();
    $("compareField").focus({preventScroll:true});
  };
  if (local) $("compareAt").onchange=ev=>{
    const input=ev.target;
    if (Number.isFinite(input.valueAsNumber) && input.valueAsNumber>=0) m.distance=input.valueAsNumber;
    input.value=m.distance;
    $("compareChart").prepared=false;
    syncComparison();
    draw();
  };
  syncComparison();
  if (local) draw();
}

function changeComparison(mode) {
  view.comparison.mode=mode;
  renderDock();
  if (mode==="history") draw();
}

// Stage the roster and the same server projection used by the manual panel before replacing the view.
async function applyComparison(a,current,locate) {
  const frames=state.resultFrames, action=a.compare;
  if (action==="exit") {
    if (state.tab!=="compare") throw Error("当前未打开对比");
    await act("tab:chart");
    return "已退出对比，保留对照列表";
  }
  const old=view.comparison ?? newComparison(state.record,frames,state.name);
  const m={...old,items:old.items.map(r=>({...r})),bounds:null,projection:null};
  const target=m.items.slice(1).find(r=>r.id===a.series);
  if (action==="add") {
    if (!Array.isArray(a.sources) || !a.sources.length || a.sources.length+m.items.length>comparisonStyles.length)
      throw Error("请指定本工程内的对照运行，最多三个");
    for (const {name,ref} of a.sources) {
      const item=await readComparisonItem(m,name,ref);
      m.items.push(item);
    }
  } else if (["hide","show","remove","locate"].includes(action)) {
    if (!target) throw Error("找不到指定的对照，不能操作基准 A");
    if (action==="remove") m.items.splice(m.items.indexOf(target),1);
    else if (action!=="locate") target.visible=action==="show";
    else if (!target.visible) throw Error("请先显示要定位的对照");
  } else if (!["open","inputs","stats","plot","settings"].includes(action)) throw Error("未知对比操作");
  const visible=m.items.filter(r=>r.visible);
  if (visible.length<2 && !["open","hide","remove"].includes(action))
    throw Error('请先添加或显示对照，例如：把工况“细网格”的最新结果加入对比');
  let index=state.frame;
  if (a.period_s!==undefined || a.alignment) {
    const all=[frames[0].time,frames.at(-1).time];
    const period=a.period_s==="full" ? all : a.period_s ?? (m.window ? [m.window.start,m.window.end] : all);
    if (!Array.isArray(period) || period.length!==2 || a.alignment && !["exact","nearest"].includes(a.alignment))
      throw Error("请核对时间区间和对齐方式");
    const range=comparisonWindow(frames,...period);
    setComparisonWindow(m,range,a.alignment ? a.alignment==="exact" : m.exact);
    index=range.first;
  }
  if (a.at_s!==undefined)
    index=locate({time_s:a.at_s},frames,m.window?.first??0,m.window?.last??frames.length-1);
  if (a.mode!==undefined) {
    if (!["history","profile","station","shape"].includes(a.mode) ||
        frames.length<2 && ["history","station"].includes(a.mode)) throw Error("此运行不支持所选对比模式");
    m.mode=a.mode;
    if (m.mode!=="shape") m[m.mode==="history"?"historyKey":"profileKey"]=a.quantity;
  }
  if (a.distance_m!==undefined) {
    if (!Number.isFinite(a.distance_m) || a.distance_m<0 || m.mode==="history") throw Error("参考距离无效");
    m.distance=a.distance_m;
  }
  if (a.display!==undefined) {
    if (m.mode==="shape" || !["raw","delta"].includes(a.display)) throw Error("缆形偏差只显示三维距离");
    m.difference=a.display==="delta";
  }
  m.field=comparisonField(m,comparisonFields(m.items,m.mode!=="history"));
  if (!m.field || a.quantity!==undefined && m.field.key!==a.quantity) throw Error("当前结果没有所选物理量");
  if (["plot","stats","locate"].includes(action) && m.mode!=="shape") {
    for (const r of visible) {
      if (!(m.mode==="history"?r.histories:r.fields).some(f=>f.key===m.field.key))
        throw Error("运行 "+r.id+" 未输出"+m.field.label+"，请更换物理量或隐藏该对照");
    }
  }
  const request=comparisonRequest(m,index);
  const controller=new AbortController();
  const rows=await comparisonRows({...request,controller});
  m.projection={key:request.key,rows,controller};
  if (action==="locate") {
    const stats=rows.get(target.run.run_id).stats;
    if (!stats) throw Error("没有可配对的数据，不能定位最大偏差");
    index=comparisonMaximum(m,stats,index);
  }
  await Promise.all(visible.map(r=>frameWindow(r.frames,comparisonMatchIndex(r.frames,frames,index))));
  if (!current()) throw Error("读取期间工况或对比已变化，请重新操作");
  old.projection?.controller.abort();
  view.comparison=m;
  state.frame=index;
  await act("tab:compare");
  if (action==="inputs") comparisonInputsDialog(m);
  if (action==="stats") comparisonStatsDialog(m);
  return comparisonSummary(m,action);
}

function comparisonSummary(m,action) {
  const visible=m.items.filter(r=>r.visible);
  const lines=m.items.map(r=>r.id+(r.visible?"":"（隐藏）")+" · "+r.name+" · "+short(r.run.run_id)+
    " · "+comparisonGeometry(r.run.config));
  if (action==="inputs") lines.push("输入快照差异 "+comparisonParameters(visible).length+" 项，见参数差异表");
  if (visible.length<2 || action==="inputs") return lines.join("\n");
  const [base,...others]=visible, spatial=comparisonIsSpatial(m);
  const fmt=v=>fieldNumber(v,m.field.unit==="1"?"":m.field.unit);
  const when=spatial ? "基准帧 "+fieldNumber(base.frame.time,"s") :
    fieldNumber(m.window?.start??base.frames[0].time)+" 至 "+fieldNumber(m.window?.end??base.frames.at(-1).time,"s");
  lines.push(m.field.label+" · "+when+(m.mode==="station"?" · 距口 "+fieldNumber(m.distance,"m"):"")+
    (m.exact?" · 仅同刻":" · 最近帧"));
  for (const r of others) {
    const {stats:d,peaks:p,delta}=m.projection.rows.get(r.run.run_id);
    const pair=r.id+(m.mode==="shape"?" ↔ A":" − A");
    if (!d) lines.push(pair+"：无可配对的有效数据");
    else {
      const lag=spatial ? Math.abs(base.frame.time-r.frame.time) : delta.maxLag;
      lines.push(pair+"：最大绝对偏差 "+fmt(d.max)+(spatial?"，距口 ":"，发生在 ")+fieldNumber(d.at,spatial?"m":"s")+
        "；平均绝对偏差 "+fmt(d.mae)+"，均方根偏差 "+fmt(d.rmse)+"；有效"+(m.mode==="profile"?"子区间 ":"点 ")+
        d.count+"，最大时差 "+fieldNumber(lag*1000,"ms"));
    }
    if (p) lines.push("共同区间 "+fieldNumber(p.start)+" 至 "+fieldNumber(p.end,"s")+" 各自保存帧峰值：A "+
      fmt(p.ref.value)+"，"+r.id+" "+fmt(p.other.value)+"，峰值差 "+fmt(p.delta)+"，峰时差 "+fieldNumber(p.lag*1000,"ms"));
  }
  return lines.join("\n");
}

function comparePick(hit) {
  if (!hit) return;
  const s=profileStations(state.resultFrames[state.frame]);
  if (!s) return;
  pause();
  view.comparison.distance=hit.edge ? (s[hit.i]+s[hit.i+1])/2 : s[hit.i];
  if (view.comparison.mode==="history") view.comparison.mode="station";
  render();
}

function syncComparison() {
  const m=view.comparison, base=m.items[0];
  const time=state.resultFrames[state.frame].time;
  const svg=$("compareChart");
  const local=m.mode!=="history", spatial=comparisonIsSpatial(m), shape=m.mode==="shape";
  const differential=comparisonDeltaMode(m);
  const refresh=svg && (spatial || !svg.prepared);
  const remote=svg && m.items.every(item=>item.frames.remote);
  if (remote && refresh && !comparisonReady(m,svg)) return;
  for (const item of m.items) {
    item.frame=item.visible ? comparisonFrame(item,state.resultFrames,state.frame,m.window) : null;
    item.reading=null;
    if (!svg) continue;
    const f=item.frame;
    const stamp=$("compareTime"+item.id), detail=$("compareData"+item.id);
    const output=$("compareValue"+item.id);
    if (refresh && remote) {
      const data=item.visible && m.projection.rows.get(item.run.run_id);
      item.series=data?.series ?? null;
      item.delta=data?.delta ?? null;
      item.plot=differential ? item.delta : item.series;
    } else if (refresh) {
      item.series=null;
      if (item.visible) {
        if (shape) {
          const s=f && profileStations(f);
          if (s) item.series={s};
        } else item.series=comparisonSeries(item,m,state.resultFrames);
      }
      item.delta=item===base || !item.visible || !differential ? null :
        spatial ? spatialDelta(base,item,m) : historyDelta(base,item,m);
      item.plot=differential ? item.delta : item.series;
    }
    item.displayValue=null;
    if (!item.visible || !f) {
      stamp.textContent=item.visible ? "该时刻无输出" : "已隐藏";
      detail.textContent="";
      if (output) output.textContent="—";
      continue;
    }
    const lag=f.time-time;
    stamp.textContent=fieldNumber(f.time,"s")+(lag ? " · 偏差 "+(lag>0?"+":"")+fieldNumber(lag*1000,"ms") : " · 同时刻");
    const channel=local && !shape && item.fields.find(c=>c.key===m.field.key);
    const reading=shape ? comparisonPosition(f,item.series?.s,m.distance) :
      channel ? comparisonSample(f,channel,m.distance,spatial ? item.series?.s : undefined) : null;
    item.reading=reading;
    item.rawValue=local ? reading?.value : m.field.read(f);
    const aligned=comparableTime(time,f.time,m.exact);
    if (!differential) item.displayValue=item.rawValue;
    else if (item!==base && aligned) {
      item.displayValue=shape ? shapeDistance(base.reading,reading) :
        comparisonSubtract(item.rawValue,base.rawValue);
    }
    if (output) output.textContent=Number.isFinite(item.displayValue) ? fieldNumber(item.displayValue) : "—";
    if (shape) {
      detail.textContent=!reading ? "无对应位置" : item===base ? "基准位置 · 距口 "+fieldNumber(m.distance,"m") :
        !aligned ? "无同刻帧" : "相距 "+fieldNumber(item.displayValue,"m");
    } else {
      const where=reading ? hitName(f,reading)+" #"+reading.i+" · "+fieldNumber(reading.start)+
        (reading.edge ? "–"+fieldNumber(reading.end) : "")+" m" : m.field.label;
      const text=channel && !reading ? (profileStations(f) ? "超出缆长" : "缺少位置") : fieldNumber(item.rawValue,m.field.unit);
      detail.textContent=where+"　"+text+(differential && item!==base && !aligned ? " · 无同刻帧" : "");
    }
  }
  if (refresh) {
    drawComparisonChart(svg,m);
    svg.prepared=true;
  }
  if (svg?.axes) comparisonCursor(svg,m,time);
}

function drawComparisonChart(svg,m) {
  const w=svg.clientWidth, h=svg.clientHeight;
  const spatial=comparisonIsSpatial(m), differential=comparisonDeltaMode(m);
  const small=w<500, l=small?59:73, r=w-(spatial ? (small?61:108) : 41);
  const top=11, bottom=h-22;
  let min=Infinity, max=-Infinity;
  const start=spatial ? 0 : m.window?.start ?? state.resultFrames[0].time;
  let end=spatial ? 0 : m.window?.end ?? state.resultFrames.at(-1).time;
  for (const item of m.items) {
    if (!item.plot) continue;
    if (spatial) end=Math.max(end,item.plot.s.at(-1));
    for (const v of item.plot.values) if (Number.isFinite(v)) {
      min=Math.min(min,v);
      max=Math.max(max,v);
    }
  }
  const text=(x,y,t,anchor="middle")=>'<text x="'+x+'" y="'+y+'" text-anchor="'+anchor+'">'+esc(t)+'</text>';
  svg.axes=null;
  svg.onpointerdown=svg.onpointermove=null;
  if (!Number.isFinite(min) || !(end>start) || r<=l || bottom<=top) {
    svg.innerHTML=text(w/2,h/2,m.items.every(r=>r===m.items[0] || !r.visible) && differential ?
      "没有可见的对照算例" : m.exact && differential ? "此范围无同刻有效数据" : "当前范围无可对比数据");
    return;
  }
  if (differential) {
    min=Math.min(min,0);
    max=Math.max(max,0);
  }
  const scale=Math.max(Math.abs(min),Math.abs(max));
  const pad=max===min ? scale*0.05 || 1 : Math.max(0,(scale*0.004-(max-min))/2);
  const x=v=>l+(v-start)/(end-start)*(r-l);
  const y=v=>top+(max+pad-v)/(max-min+2*pad)*(bottom-top);
  svg.axes={x,y,start,end};
  const nx=Math.max(1,Math.min(8,Math.floor((r-l)/65))), ny=bottom-top>90 ? 4 : 2;
  const digits=Math.min(10,Math.max(0,2-Math.floor(Math.log10((end-start)/nx))));
  let plot=text(w-1,h-5,spatial ? small ? "距口 (m)" : "距口参考长度 (m)" : "s","end");
  for (let i=0; i<=nx; i++) {
    const t=start+(end-start)*i/nx;
    plot+='<path stroke="var(--grid)" d="M'+x(t)+' '+top+'V'+bottom+'"/>'+
      text(x(t),h-5,Number(t.toFixed(digits)));
  }
  for (let i=0; i<=ny; i++) {
    const v=max+pad-(max-min+2*pad)*i/ny, py=top+(bottom-top)*i/ny;
    plot+='<path stroke="var(--grid)" d="M'+l+' '+py+'H'+r+'"/>'+
      text(l-6,py+4,Number(v.toPrecision(4)),"end");
  }
  if (differential) plot+='<path stroke="var(--ink)" stroke-dasharray="5 4" d="M'+l+' '+y(0)+'H'+r+'"/>';
  for (const item of m.items) {
    if (!item.plot) continue;
    const {s,values,edge}=m.mode==="shape" ? shapePlot(m.items[0],item,x) : item.plot;
    plot+=profilePath(s,values,edge,x,y,"compareLine"+item.id,item.color,item.dash.join(" "));
  }
  svg.innerHTML=plot+'<g id="compareCursor"></g>';
  const pick=e=>{
    const px=e.clientX-svg.getBoundingClientRect().left;
    const pos=px<=l ? start : px>=r ? end : start+(px-l)/(r-l)*(end-start);
    if (spatial) {
      m.distance=pos===end ? end : Number(pos.toPrecision(7));
      $("compareAt").value=m.distance;
      seekResult(state.frame);
    } else seekResult(comparisonIndex(state.resultFrames,pos));
  };
  svg.onpointerdown=e=>{
    if (!e.isPrimary || e.button!==0) return;
    svg.setPointerCapture(e.pointerId);
    pick(e);
  };
  svg.onpointermove=e=>{ if (svg.hasPointerCapture(e.pointerId)) pick(e); };
}

function comparisonCursor(svg,m,time) {
  const {x,y,start,end}=svg.axes;
  const spatial=comparisonIsSpatial(m), pos=spatial ? m.distance : time;
  let shapes=pos>=start && pos<=end ?
    '<path d="M'+x(pos)+' 11V'+(svg.clientHeight-22)+'" stroke="var(--ink)" stroke-dasharray="3 3"/>' : "";
  for (const item of m.items) {
    if (!item.visible || !item.frame || !Array.isArray(item.frame.nodes)) continue;
    const v=item.displayValue;
    if (!Number.isFinite(v)) continue;
    const t=comparisonDeltaMode(m) ? pos : spatial ?
      (item.reading.edge ? pos : item.reading.start) : item.frame.time;
    if (t<start || t>end) continue;
    shapes+='<circle cx="'+x(t)+'" cy="'+y(v)+'" fill="'+item.color+'" stroke="var(--field)" stroke-width="1.5" r="4.3"/>';
  }
  $("compareCursor").innerHTML=shapes;
}

function paintComparison(ctx,pt,pts,radius,dark) {
  const {items}=view.comparison;
  ctx.save();
  ctx.lineCap="butt";
  for (const item of items) {
    if (!item.visible || !item.frame) continue;
    const points=item.id==="A" ? pts : item.frame.nodes.map(n=>pt(new Vec(n.x,n.y,n.z)));
    const color=dark ? item.color : item.light;
    ctx.beginPath();
    for (const p of points) ctx.lineTo(...p);
    ctx.setLineDash(item.dash);
    ctx.strokeStyle=color;
    ctx.lineWidth=item.id==="A" ? radius*1.7 : radius*1.2;
    ctx.stroke();
    ctx.setLineDash([]);
    const r=item.reading;
    if (r) {
      const a=points[r.i],b=points[r.i+Number(r.edge || r.t!=null)];
      const t=r.t ?? 0.5;
      ctx.beginPath();
      ctx.arc(a[0]+(b[0]-a[0])*t,a[1]+(b[1]-a[1])*t,7,0,2*Math.PI);
      ctx.strokeStyle=color;
      ctx.lineWidth=2;
      ctx.stroke();
    }
  }
  ctx.restore();
}
