// Counters locate the first saved frame after an event. Its time and tension
// need not be the time and tension of the topology update itself.
function eventDifference(a,b) {
  return Number.isFinite(a) && Number.isFinite(b) ? b-a : null;
}

function eventJumps(data,water) {
  const metrics = [
    ["材料动量差大小","topology_event_material_momentum_jump","kg·m/s"],
    ["附加水动量差大小","topology_event_water_momentum_jump","kg·m/s"],
    ["材料动能","topology_event_material_kinetic_energy_jump","J"],
    ["附加水动能","topology_event_water_kinetic_energy_jump","J"],
    ["总弹性能","topology_event_elastic_energy_jump","J"],
    ["其中弯曲能","event_bending_energy_jump_J","J"]
  ];
  // The solver writes zero placeholders when water event accounting is disabled.
  return metrics.filter(([,key])=>Number.isFinite(data[key]) && (water || !key.startsWith("topology_event_water_")))
    .map(([label,key,unit])=>[label,data[key],unit]);
}

function rodJumps(a,b) {
  const changes = [];
  if (!a || !b) return changes;
  const delta = key=>b.changes ? b.changes[key] : eventDifference(a[key],b[key]);
  let momentum=b.changes?.momentum;
  if (!b.changes) {
    const p = ["px","py","pz"].map(delta);
    if (p.every(Number.isFinite)) momentum=Math.hypot(...p);
  }
  if (Number.isFinite(momentum)) changes.push(["动量变化量的模",momentum,"kg·m/s"]);
  for (const [label,key] of [["动能","kinetic_J"],["轴向储能","axial_J"],["弯曲能","bending_J"]])
    if (delta(key) != null) changes.push([label,delta(key),"J"]);
  return changes;
}

function meshEvent(prev,frame,i,water) {
  const rod = frame.rod;
  const out = rod ? eventDifference(Number(prev.releases),Number(frame.releases)) :
    eventDifference(prev.released,frame.released);
  const back = eventDifference(prev.retrieved,frame.retrieved);
  const count = eventDifference(prev.eventCount,frame.eventCount);
  const n = frame.nodes.length-prev.nodes.length;
  // Curve sampling density can change without adding a physical node.
  if (!(out>0 || back>0 || count>0 || (!rod && n!==0))) return null;
  const data = frame.eventData;
  const multiple = count>1 || (out||0)+(back||0)>1;
  const kind = data?.last_topology_event_kind;
  const release = out>0 || (kind===1 && !(back>0));
  const retrieval = back>0 || (kind===2 && !(out>0));
  const name = multiple ? "多次拆合" : release ? "释放节点" : retrieval ? "回收节点" : "网格变化";
  const e = {mesh:true, name, type:multiple ? "group" : release ? "out" : retrieval ? "in" : "group",
    time:frame.time, first:i-1, last:i, source:"相邻帧", jumps:[]};
  if (multiple) {
    e.group = {out, back, count};
  } else if (rod && out===1 && prev.time===frame.time) {
    e.source = "同刻双帧";
    e.pair = [prev.fairlead,frame.fairlead];
    e.jumps = rodJumps(prev.rodState,frame.rodState);
  } else if (!rod && count===1 && ((release && kind===1) || (retrieval && kind===2)) &&
      Number.isFinite(data.topology_event_time) && data.topology_event_time>=prev.time &&
      data.topology_event_time<=frame.time) {
    e.time = data.topology_event_time;
    e.source = "事件记录";
    e.pair = release ? [data.release_parent_tension,data.release_near_tension] :
      [data.retrieval_near_tension,data.retrieval_merged_tension];
    e.far = release ? data.release_far_tension : data.retrieval_far_tension;
    e.jumps = eventJumps(data,water);
  }
  return e;
}

function phaseEvents(frames,c) {
  if (!c || !moving(c)) return [];
  const events = [];
  const add = (name,time,last,source) => events.push({name, time, first: last ? last-1 : null,
    last, source, type:"phase", jumps:[]});
  const fn = get(c,P+".speed_time_function");
  if (!control(c) && (!fn || ["constant","ramp","piecewise-linear"].includes(fn.kind))) {
    // Only the saved input determines commanded phases, never the live editor.
    const points = commandCurve(c);
    let cursor = 0, previous = 0;
    for (let i=0; i<points.length; i++) {
      const {t,v} = points[i];
      if (t>frames.at(-1).time) break;
      const direction = Math.sign(v || points[i+1]?.v || 0);
      if (t>=frames[0].time && direction!==previous) {
        while (frames[cursor].time < t) cursor++;
        add(direction>0 ? "放缆启动" : direction<0 ? "收缆启动" : "停缆",t,cursor,"速度指令");
      }
      previous = direction;
    }
  } else {
    // For feedback and harmonic commands report observed changes, not guessed zero-crossings.
    let previous;
    frames.forEach((frame,i)=>{
      if (!Number.isFinite(frame.payoutSpeed)) { previous=undefined; return; }
      const direction = Math.sign(frame.payoutSpeed);
      if (direction!==previous && (previous!=null || (i===0 && direction)))
        add(direction>0 ? "开始放缆" : direction<0 ? "开始收缆" : "停缆",frame.time,i,"输出速度");
      previous = direction;
    });
  }
  return events;
}

function runEvents(frames,c) {
  if (frames.length<2) return [];
  const events = phaseEvents(frames,c);
  const water=!c || get(c,P+".water_collinear_events_enabled")===true;
  for (let i=1; i<frames.length; i++) {
    const e = meshEvent(frames[i-1],frames[i],i,water);
    if (e) {
      const n=e.type==="out" ? (frames[i].rod ? Number(frames[i].releases) : frames[i].released) :
        e.type==="in" ? frames[i].retrieved : null;
      if (n>0) e.ordinal=n;
      events.push(e);
    }
  }
  return events.sort((a,b)=>a.time-b.time);
}

function eventSamples(frames,e,seconds) {
  let first=e.last, last=e.last;
  while (first>0 && frames[first-1].time>=e.time-seconds) first--;
  while (last+1<frames.length && frames[last+1].time<=e.time+seconds) last++;
  const rows = [];
  for (let i=first; i<=last; i++) {
    const frame=frames[i];
    if (Math.abs(frame.time-e.time)<=seconds+1e-12)
      rows.push({i,t:frame.time-e.time,v:frame.fairlead,epoch:frame.epoch});
  }
  return rows;
}

function eventTime(e) {
  return (e.source==="相邻帧" ? "≤ " : "") + e.time + " s";
}

function eventName(e) {
  return e.ordinal ? (e.type==="out" ? "释放" : "回收")+" #"+e.ordinal : e.name;
}

function eventCounts(e,frames) {
  const count = f => f.rod ? f.rodState?.spans : f.nodes.length;
  const a = e.first==null ? null : count(frames[e.first]), b = count(frames[e.last]);
  if (b==null) return "";
  if (a==null) return String(b);
  return a===b ? String(b) : a+" → "+b;
}

function chooseEvent(index,frame) {
  const e = view.events[index];
  if (!e) return;
  pause();
  view.eventIndex = index;
  state.tab = "events";
  $("props").scrollTop=0;
  return seekResult(frame ?? e.last,true);
}

// Keep the full-run plot readable when several events share the same few pixels.
function markEvents(svg,xAt,top,bottom) {
  const layer = document.createElementNS(svg.namespaceURI,"g");
  layer.id="eventMarks";
  const groups = [], lanes = [null,null];
  view.events.forEach((e,i)=>{
    const x=xAt(e.time);
    const lane=lanes.findIndex(last=>!last || x-last.x>=11);
    if (lane<0) groups.at(-1).end=i;
    else {
      lanes[lane]={x,i,end:i,lane};
      groups.push(lanes[lane]);
    }
  });
  layer.innerHTML = groups.map(({x,i,end,lane})=>{
    const e = view.events[i];
    const label = eventName(e)+" · "+eventTime(e)+(end>i ? " 等 "+(end-i+1)+" 项" : "");
    return '<g class="eventMark '+e.type+'" data-event="'+i+'" transform="translate('+x+' 0)" role="button" tabindex="0" aria-label="'+esc(label)+'">'+
      '<title>'+esc(label)+'</title><path d="M0 '+top+'V'+bottom+'" pointer-events="none" stroke="currentColor" stroke-dasharray="3 4" opacity=".45"/>'+
      '<g transform="translate(0 '+(lane*12)+')"><path d="M-5 2H5L0 11Z" fill="currentColor"/>'+
      '<rect x="-5" width="10" height="12" fill="transparent"/></g></g>';
  }).join("");
  layer.onpointerdown = e=>e.stopPropagation();
  layer.onpointermove = e=>e.stopPropagation();
  layer.onclick = layer.onkeydown = e=>{
    if (e.type==="keydown" && e.key!=="Enter" && e.key!==" ") return;
    const pin = e.target.closest("[data-event]");
    if (pin) { e.preventDefault(); chooseEvent(+pin.dataset.event); }
  };
  svg.append(layer);
}

function eventDetails(e,frames) {
  const a=frames[e.first], b=frames[e.last];
  const cells=(name,left,right,unit="")=>'<tr><th>'+name+'</th><td>'+
    (left==null ? "—" : fieldNumber(left,unit))+'</td><td>'+fieldNumber(right,unit)+'</td></tr>';
  const head='<h4>'+eventName(e)+'<span>'+eventTime(e)+'</span></h4>';
  let html = head+'<div class="eventSource">'+e.source+'</div>';
  if (e.source==="相邻帧") html += note("仅定位到两帧之间，未确认瞬时跳量。");
  if (e.group) {
    const {out,back,count}=e.group;
    html+=note(out!=null && back!=null ? "区间内释放 "+out+" 次，回收 "+back+" 次。" : "区间内包含 "+count+" 次拆合。");
  }
  if (e.pair) {
    const [v0,v1]=e.pair;
    const delta=eventDifference(v0,v1);
    html+='<table><thead><tr><th>事件瞬时</th><th class="jumpBefore">之前</th><th class="jumpAfter">之后</th></tr></thead><tbody>'+
      cells("缆口张力",v0,v1,"N")+'</tbody></table>'+
      summary({"张力跳量":fieldNumber(delta,"N"),...(Number.isFinite(e.far)?
        {[e.type==="out"?"拆后远段张力":"合前远段张力"]:fieldNumber(e.far,"N")}:{})});
  }
  html+='<table><thead><tr><th>三维输出</th><th>前帧</th><th>定位帧</th></tr></thead><tbody>'+
    cells("时刻",a?.time,b.time,"s")+
    (b.rod ? cells("跨数",a?.rodState?.spans,b.rodState?.spans) : cells("节点数",a?.nodes.length,b.nodes.length))+
    cells("缆口张力",a?.fairlead,b.fairlead,"N")+
    cells("末端 Z",a?.tipZ ?? a?.nodes.at(-1).z,b.tipZ ?? b.nodes.at(-1).z,"m")+'</tbody></table>';
  if (e.jumps.length) html+='<h4>瞬时跳量</h4>'+
    summary(Object.fromEntries(e.jumps.map(([label,v,unit])=>[label,fieldNumber(v,unit)])));
  return html;
}

function renderEventView(target) {
  const frames=state.resultFrames, index=view.eventIndex, e=view.events[index];
  $("eventDetails").innerHTML = eventDetails(e,frames);
  const list=view.events.map((item,i)=>'<button class="eventRow '+item.type+'" data-event="'+i+'" aria-pressed="'+(index===i)+'">'+
    '<span>'+eventName(item)+'</span><span>'+eventCounts(item,frames)+'</span><time>'+eventTime(item)+'</time></button>').join("");
  const items=view.events.map((item,i)=>[i,eventName(item)+" · "+eventTime(item)]);
  target.innerHTML='<div id="eventRail"><div class="eventHead"><span>事件 · '+items.length+'</span><span>'+
    (frames[0].rod ? "跨数" : "节点")+'</span><span>时刻</span></div><div id="eventList">'+list+'</div></div>'+
    '<div id="eventFocus"><div class="eventTools">'+
    '<select id="eventPicker" aria-label="收放事件">'+options(Object.fromEntries(items),index)+'</select>'+
    '<div class="eventSides"><button id="eventPrev" title="查看前一输出帧">前帧</button>'+
    '<button id="eventNext" title="查看事件所在的输出帧">定位帧</button></div>'+
    '<button id="eventOverlay" title="叠加前帧缆形（虚线）" aria-label="叠加前帧缆形" aria-pressed="'+
      (view.eventOverlay && e.first!=null)+'">'+icon("Layers")+'</button>'+
    '<select id="eventWindow" aria-label="事件前后时间范围">'+
      [0.025,0.1,0.5,1,5].map(t=>options({[t]:"±"+(t<0.5 ? (t*1000)+" ms" : t+" s")},view.eventWindow)).join("")+'</select>'+
    (e.pair?.every(Number.isFinite) ? '<span class="jumpLegend"><span class="jumpBefore">之前</span><span class="jumpAfter">之后</span></span>' : '')+
    '<output id="eventReading"></output></div>'+
    '<div class="eventPlot"><svg id="eventChart" role="img" aria-label="相对事件时刻的缆口张力"></svg>'+
    '<span id="eventTip" hidden></span></div></div>';
  const rail=$("eventList");
  rail.onclick=ev=>{
    const row=ev.target.closest("[data-event]");
    if (row) chooseEvent(+row.dataset.event);
  };
  rail.scrollTop=rail.children[index].offsetTop-rail.clientHeight/2+rail.children[index].offsetHeight/2;
  $("eventPicker").onchange=ev=>chooseEvent(+ev.target.value);
  $("eventPrev").disabled=$("eventOverlay").disabled=e.first==null;
  $("eventPrev").onclick=()=>seekResult(e.first);
  $("eventNext").onclick=()=>seekResult(e.last);
  $("eventOverlay").onclick=ev=>{
    view.eventOverlay=!view.eventOverlay;
    ev.currentTarget.setAttribute("aria-pressed",view.eventOverlay);
    draw();
  };
  $("eventWindow").onchange=ev=>{
    view.eventWindow=+ev.target.value;
    drawEventChart(frames,e);
    syncEventFrame();
  };
  drawEventChart(frames,e);
  syncEventFrame();
}

function syncEventFrame() {
  const reading=$("eventReading");
  if (!reading) return;
  const e=view.events[view.eventIndex], frame=state.resultFrames[state.frame];
  const delta=frame.time-e.time;
  $("eventPrev").setAttribute("aria-pressed",state.frame===e.first);
  $("eventNext").setAttribute("aria-pressed",state.frame===e.last);
  const outside=Math.abs(delta)>view.eventWindow+1e-12;
  reading.textContent="缆口张力　"+fieldNumber(frame.fairlead,"N")+(outside ? " · 窗口外" : "");
  const cursor=$("eventCursor");
  if (cursor) {
    cursor.style.display=outside ? "none" : "";
    cursor.setAttribute("transform","translate("+cursor.xAt(delta)+",0)");
  }
}

function drawEventChart(frames,e) {
  const svg=$("eventChart"), tip=$("eventTip"), radius=view.eventWindow;
  const rows=eventSamples(frames,e,radius);
  const w=svg.clientWidth, h=svg.clientHeight, left=w<420 ? 55 : 68, right=w-34;
  const top=12, bottom=h-23;
  const x=t=>left+(right-left)*(0.5+t/(2*radius));
  const label=(a,b,s,anchor="middle")=>'<text x="'+a+'" y="'+b+'" text-anchor="'+anchor+'">'+esc(s)+'</text>';
  svg.onclick=svg.onpointermove=svg.onpointerleave=null;
  tip.hidden=true;
  const values=rows.map(r=>r.v).concat(e.pair || []).filter(Number.isFinite);
  if (!values.length || right<=left || bottom<=top) {
    svg.innerHTML=label(w/2,h/2,"窗口内无张力数据");
    return;
  }
  const lo=values.reduce((a,b)=>Math.min(a,b)), hi=values.reduce((a,b)=>Math.max(a,b));
  const pad=Math.max((hi-lo)*0.07,Math.max(Math.abs(hi),Math.abs(lo))*0.0001) || 1;
  const y=v=>top+(hi+pad-v)/(hi-lo+2*pad)*(bottom-top);
  const units=radius<1 ? "ms" : "s", factor=radius<1 ? 1000 : 1;
  const grid=d=>'<path d="'+d+'" stroke="var(--grid)"/>';
  const nx=w>550 ? 8 : 4, ny=h>140 ? 4 : 2;
  let markup=label(w-2,h-5,units,"end");
  for (let k=0; k<=nx; k++) {
    const t=radius*(2*k/nx-1);
    markup+=grid("M"+x(t)+" "+top+"V"+bottom)+label(x(t),h-5,(t>0?"+":"")+fieldNumber(t*factor));
  }
  for (let k=0; k<=ny; k++) {
    const v=hi-(hi-lo)*k/ny;
    if (lo===hi && k) break;
    markup+=grid("M"+left+" "+y(v)+"H"+right)+label(left-6,y(v)+4,fieldNumber(v),"end");
  }
  markup+='<path d="M'+x(0)+' '+top+'V'+bottom+'" stroke="var(--secondary)" stroke-dasharray="4 3"/>';
  // Never draw a line connecting output rows on opposite sides of a mesh change.
  let path="",dots="",prev;
  for (const [index,r] of rows.entries()) {
    if (!Number.isFinite(r.v)) { prev=null; continue; }
    const start=prev?.epoch!==r.epoch;
    const px=x(r.t).toFixed(2), py=y(r.v).toFixed(2);
    path+=(start?"M":"L")+px+" "+py;
    if (rows.length<=80 || start || rows[index+1]?.epoch!==r.epoch)
      dots+='<circle cx="'+px+'" cy="'+py+'" r="2.3"/>';
    prev=r;
  }
  markup+='<path id="eventTrace" stroke="var(--accent)" stroke-width="2" fill="none" d="'+path+'"/>'+
    '<g fill="var(--accent)">'+dots+'</g>';
  if (e.pair?.every(Number.isFinite)) {
    const [a,b]=e.pair.map(y);
    markup+='<g id="eventJump" stroke="var(--secondary)" stroke-width="2">'+
      '<path d="M'+x(0)+' '+a+'V'+b+'"/><circle cx="'+x(0)+'" cy="'+a+'" r="4.5" fill="var(--surface)"/>'+
      '<circle cx="'+x(0)+'" cy="'+b+'" r="2.8" fill="var(--secondary)"/></g>';
  }
  svg.innerHTML=markup+'<g id="eventCursor"><path d="M0 '+top+'V'+bottom+
    '" stroke="var(--text)" stroke-dasharray="2 4"/><path d="M-4 2H4L0 9Z" fill="var(--text)"/></g>';
  $("eventCursor").xAt=x;
  const times=rows.map(r=>[r.t]);
  const pick=ev=>{
    const px=ev.clientX-svg.getBoundingClientRect().left;
    const t=((px-left)/(right-left)*2-1)*radius;
    const i=nearestTime(times,t);
    if (rows[i+1]?.t===rows[i].t && px>=x(rows[i].t)) return rows[i+1];
    return rows[i];
  };
  const instant=ev=>ev.target.closest("#eventJump");
  svg.onclick=ev=>{
    if (instant(ev)) {
      const py=ev.clientY-svg.getBoundingClientRect().top;
      seekResult(Math.abs(py-y(e.pair[0]))<Math.abs(py-y(e.pair[1])) ? e.first : e.last);
    } else if (rows.length) seekResult(pick(ev).i);
  };
  svg.onpointermove=ev=>{
    if (!rows.length && !instant(ev)) { tip.hidden=true; return; }
    const r=instant(ev) ? null : pick(ev);
    tip.textContent=r ? frames[r.i].time+" s · "+fieldNumber(r.v,"N") :
      e.time+" s · "+fieldNumber(e.pair[0])+" → "+fieldNumber(e.pair[1],"N");
    tip.hidden=false;
    tip.style.left=Math.max(0,Math.min(x(r?.t ?? 0)+8,w-tip.offsetWidth))+"px";
  };
  svg.onpointerleave=()=>{tip.hidden=true;};
}
