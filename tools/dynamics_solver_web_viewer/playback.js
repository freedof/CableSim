// Scalar time axis + a small sliding cache. A frame number, not a time,
// distinguishes both sides of a same-time topology event.
const playbackWindowSize=24;

async function viewQuery(run, query) {
  const ref="cases/"+encodeURIComponent(run.case_id)+"/runs/"+encodeURIComponent(run.run_id);
  const data=await WorkbenchClient.request("/api/v2/"+ref+"/playback",
    {method:"POST",body:JSON.stringify(query)});
  if (data.case_id!==run.case_id || data.run_id!==run.run_id ||
      (run.revision_id && data.revision_id!==run.revision_id) ||
      (run.input_hash && data.input_hash!==run.input_hash)) throw Error("回放数据与所选运行不匹配");
  return data;
}

async function loadRunFrames(run) {
  // Older running servers can serve the updated static files before restart.
  // Never downgrade an authorization or integrity failure to a raw CSV read.
  if (state.remotePlayback===false || !run.run_id) return loadCsvFrames(run);
  const frames=[], platform=motion(run.config)==="platform-pose";
  let offset=0, page;
  do {
    page=await viewQuery(run,{mode:"timeline",offset,platform});
    for (const [j,row] of page.rows.entries()) {
      const f={rod:page.rod};
      page.columns.forEach((k,i)=>f[k]=row[i]);
      f.nodes={length:f.count};
      if (platform) {
        const [x,y,z]=page.heads[j];
        f.nodes[0]={x,y,z};
      }
      frames.push(f);
    }
    offset=page.next_offset;
  } while (offset!==null);
  if (!frames.length || frames.length!==page.count) throw Error("时间轴记录不完整");
  // Only warm a whole short run if both the request count and geometry fit.
  const compact=frames.length<=24*playbackWindowSize && frames.reduce((n,f)=>n+f.count,0)<=12000;
  frames.remote={run,ranges:page.ranges,extrema:page.extrema,histories:page.histories,
    compact,windows:new Map(),pending:new Map()};
  attachPlatformFrames(frames,run.config);
  await frameWindow(frames,frames.length-1);
  if (sea(run.config)==="plane") {
    const limit=Math.max(.05,val(run.config,"line.diameter")), floor=run.config.environment.seabed.z;
    if (Number.isFinite(floor) && frames.at(-1).nodes.some(n=>floor-n.z>limit))
      throw Error("末帧穿透平床超过 "+limit+" m，暂停播放，请检查运行文件");
  }
  return frames;
}

function frameWindow(frames,i) {
  const source=frames.remote;
  if (!source || !frames[i]) return;
  const {run,pending,windows}=source, size=playbackWindowSize, offset=i-i%size;
  if (windows.has(offset)) {
    const items=windows.get(offset);
    windows.delete(offset);
    windows.set(offset,items);
    return;
  }
  if (pending.has(offset)) return pending.get(offset);
  const load=viewQuery(run,{mode:"window",offset,limit:size}).then(({items})=>{
    if (items.length!==Math.min(size,frames.length-offset) || items.some((r,j)=>
      r.index!==offset+j || frames[r.index].time!==r.time || r.nodes.length!==frames[r.index].count))
      throw Error("缆形窗口与时间轴不匹配");
    for (const r of items) Object.assign(frames[r.index],r);
    windows.set(offset,items);
    // Never evict the frame still being painted while a slow request completes.
    for (const [key,rows] of windows) {
      if (source.compact || windows.size<=4) break;
      if (key===offset || rows.some(r=>r.index===frames.target || frames[r.index]===view.samples?.frame ||
        view.comparison?.items.some(item=>item.frame===frames[r.index]))) continue;
      for (const r of rows) {
        const f=frames[r.index];
        f.nodes={length:f.count};
        delete f.edges;
        delete f.stations;
      }
      windows.delete(key);
    }
  }).finally(()=>pending.delete(offset));
  pending.set(offset,load);
  return load;
}

function warmPlayback(frames,index) {
  const source=frames.remote;
  if (!source || !state.result || frames!==state.resultFrames || frames.target!=null ||
      source.warming || source.pending.size || state.tab==="compare") return;
  const size=playbackWindowSize, start=index-index%size;
  let next=start+size;
  if (source.compact) {
    // One speculative read at a time, always starting just ahead of the current frame.
    const end=Math.ceil(frames.length/size)*size;
    for (next%=end; next!==start && source.windows.has(next); next=(next+size)%end) {}
    if (next===start) return;
  } else if (next>=frames.length) {
    next=state.playing ? 0 : start-size;
  }
  if (next<0 || source.windows.has(next)) return;
  source.warming=true;
  frameWindow(frames,next).then(()=>{
    source.warming=false;
    if (source.compact) warmPlayback(frames,state.frame);
  },()=>{
    // A speculative failure never replaces the displayed frame or retries in a loop.
    source.warming=false;
  });
}

function requiredWindows(i) {
  const frames=state.resultFrames;
  const pending=[frameWindow(frames,i)];
  if (state.tab==="compare" && view.comparison)
    for (const item of view.comparison.items.slice(1))
      if (item.visible) pending.push(frameWindow(item.frames,comparisonMatchIndex(item.frames,frames,i)));
  if (state.tab==="events") {
    const e=view.events[view.eventIndex];
    if (e?.first!=null) pending.push(frameWindow(frames,e.first));
    if (e) pending.push(frameWindow(frames,e.last));
  }
  if (pending.some(Boolean)) return Promise.all(pending);
}

async function readTraceRows(frames,hit,current) {
  const key=hit.channel.key;
  const neighbor=key.startsWith("adjacent");
  const object=neighbor || hit.edge ? "edge" : frames[0].rod ? "sample" : "node";
  const request={mode:"trace",frame:hit.first,object,index:neighbor ? Number(key.slice(8)) : hit.i,
    quantity:neighbor ? "tension" : key};
  let offset=0;
  const rows=[];
  do {
    const page=await viewQuery(frames.remote.run,{...request,offset});
    if (!current()) throw Error("选中对象已变化");
    if (page.first!==hit.first || page.last!==hit.last) throw Error("选择的网格区间已变化");
    for (const value of page.values) rows.push([frames[hit.first+rows.length].time,value]);
    offset=page.next_offset;
  } while (offset!==null);
  return rows;
}

function loadTrace(frames,hit) {
  const key=hit.channel.key;
  if (hit.trace?.key===key) return hit.trace;
  const trace=hit.trace={key};
  trace.pending=readTraceRows(frames,hit,()=>hit.trace===trace && state.resultFrames===frames && view.selection===hit)
    .then(rows=>{trace.rows=rows;}).catch(e=>{ trace.error=e.message; }).finally(()=>{
    if (state.result && state.tab==="trace" && view.selection===hit && hit.trace===trace) renderDock();
  });
  return trace;
}

function comparisonQuery(m,index) {
  return {mode:m.mode,quantity:m.field.key,exact:m.exact,
    ...(comparisonIsSpatial(m) ? {frame:index} : {}),
    ...(m.mode==="station" ? {distance_m:m.distance} : {}),
    ...(m.window ? {window_s:[m.window.start,m.window.end]} : {})};
}

function comparisonRequest(m,index) {
  const items=m.items.filter(r=>r.visible);
  const sources=items.map(({run:{case_id,run_id}})=>({case_id,run_id}));
  const key=JSON.stringify({sources,query:comparisonQuery(m,index)});
  return {items,key};
}

async function comparisonRows({items,key,controller}) {
  const reply=await WorkbenchClient.request("/api/v2/comparisons/view",{method:"POST",body:key,signal:controller.signal});
  if (reply.items.length!==items.length || reply.items.some((r,i)=>
      r.run_id!==items[i].run.run_id || r.case_id!==items[i].run.case_id ||
      (items[i].run.revision_id && r.revision_id!==items[i].run.revision_id)))
    throw Error("对照组与请求不匹配");
  return new Map(reply.items.map(row=>[row.run_id,row]));
}

function comparisonReady(m,svg) {
  const {items,key}=comparisonRequest(m,state.frame);
  if (m.projection?.key===key && m.projection.rows) {
    $("compareMetrics").disabled=items.length<2;
    return true;
  }
  $("compareMetrics").disabled=true;
  if (m.projection?.key===key && m.projection.pending) return false;
  m.projection?.controller.abort();
  const controller=new AbortController(), projection=m.projection={key,controller};
  for (const r of m.items) {
    const f=r.visible && comparisonFrame(r,state.resultFrames,state.frame,m.window);
    r.frame=Array.isArray(f?.nodes) ? f : null;
    r.series=r.delta=r.plot=r.reading=null;
    if ($("compareValue"+r.id)) $("compareValue"+r.id).textContent="…";
    if ($("compareTime"+r.id)) $("compareTime"+r.id).textContent="";
    if ($("compareData"+r.id)) $("compareData"+r.id).textContent="";
  }
  const index=state.frame;
  const current=()=>state.result && state.tab==="compare" && view.comparison===m &&
    m.projection===projection && (!comparisonIsSpatial(m) || state.frame===index);
  svg.prepared=false;
  svg.replaceChildren();
  projection.pending=Promise.all([requiredWindows(index),
    comparisonRows({items,key,controller})
  ]).then(([,rows])=>{
    if (!current()) return;
    projection.rows=rows;
    syncComparison();
    draw();
  }).catch(error=>{
    if (current()) toast("对比读取失败："+error.message);
  }).finally(()=>{ projection.pending=null; });
  return false;
}
