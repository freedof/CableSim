// Indices identify a result row within one unchanged mesh, not a persistent material ID.
function historyWindow(frames, index) {
  const epoch = frames[index].epoch;
  let first = index, last = index;
  while (first > 0 && frames[first-1].epoch === epoch) first--;
  while (last+1 < frames.length && frames[last+1].epoch === epoch) last++;
  return {first, last, epoch};
}

function historyChannels(frames, hit, fields) {
  const {edge,i,first,last} = hit;
  const channels = [];
  function add(key,label,unit,read) {
    if (frames.remote) {
      const adjacent=key.startsWith("adjacent");
      const ranges=frames.remote.ranges[adjacent || edge ? "edges" : "nodes"];
      if (ranges[adjacent ? "tension" : key]) channels.push({key,label,unit,read});
      return;
    }
    for (let j=first; j<=last; j++) {
      if (Number.isFinite(read(frames[j]))) {
        channels.push({key,label,unit,read});
        return;
      }
    }
  }
  const value = key => f => (edge ? f.edges : f.nodes)[i]?.[key];
  for (const f of fields)
    if (f.edge === edge) add(f.key,f.label,f.unit,value(f.key));

  if (edge) add("s_mid","中点坐标 s","m",value("s_mid"));
  else {
    add("s","参考坐标 s","m",value("s"));
    add("material","材料坐标","m",value("material"));
    if (!frames[first].rod) {
      for (const j of [i-1,i]) {
        if (j >= 0 && j+1 < frames[first].nodes.length)
          add("adjacent"+j,"相邻单元 #"+j+" 张力","N",f => f.edges[j]?.tension);
      }
      add("contact_sticking","粘着标志","1",value("contact_sticking"));
      add("contact_slipping","滑移标志","1",value("contact_slipping"));
    }
  }
  const vectors = edge ? [["中点","", "m", "_mid"]] :
    [["坐标","","m"],["速度","v","m/s"],["弯曲力","bending_f","N"],
      ["接触合力","contact_f","N"],["摩擦力","contact_friction_f","N"]];
  for (const [name,prefix,unit,suffix=""] of vectors) {
    for (const axis of ["x","y","z"]) {
      const key = prefix+axis+suffix;
      add(key, name+" "+axis.toUpperCase(),unit,value(key));
    }
  }
  return channels;
}

function makeSelection(hit, frames=state.resultFrames, index=state.frame, fields=view.fields) {
  const selected = {i:hit.i, edge:hit.edge, ...historyWindow(frames,index)};
  const channels = historyChannels(frames,selected,fields);
  const previous = view.selection;
  const preference = [previous?.edge === hit.edge && previous.channel?.key,
    view.cloud?.field.key, hit.edge || frames[index].rod ? "tension" : "speed","z"];
  selected.channels = channels;
  selected.channel = preference.map(k => channels.find(c=>c.key===k)).find(Boolean) || channels[0];
  return selected;
}

function historyRows(frames, hit) {
  if (frames.remote) {
    const trace=loadTrace(frames,hit);
    if (!trace.rows) throw Error(trace.error || "正在读取选中时程");
    return trace.rows;
  }
  const rows = [];
  for (let i=hit.first; i<=hit.last; i++) {
    const frame = frames[i];
    rows.push([frame.time,hit.channel.read(frame)]);
  }
  return rows;
}

// Work in actual output times: frames can have different spacing or share an event time.
function nearestTime(rows,t) {
  let a=0, b=rows.length-1;
  while (a<b) {
    const mid = (a+b) >>> 1;
    if (rows[mid][0] < t) a=mid+1;
    else b=mid;
  }
  return a && t-rows[a-1][0] <= rows[a][0]-t ? a-1 : a;
}

function historyBar(hit) {
  const name = hitName(state.resultFrames[state.frame],hit) + " #" + hit.i;
  const items = hit.channels.map(c=>[c.key,c.label + (c.unit==="1" ? "" : " · "+c.unit)]);
  const segmented = hit.first !== 0 || hit.last !== state.resultFrames.length-1;
  return '<div class="historyBar"><strong>' + esc(name) + '</strong>' +
    (segmented ? '<span class="epoch" title="仅显示本次网格不变的时段">本段</span>' : "") +
    '<select id="historyField" aria-label="时程物理量">' + options(Object.fromEntries(items),hit.channel.key) +
    '</select><output id="historyReading"></output></div>';
}

function setHistoryChannel(hit,key) {
  hit.channel = hit.channels.find(c=>c.key===key);
  if (view.fields.some(f=>f.range && f.edge===hit.edge && f.key===key)) {
    $("cloudField").value = key;
    showFrame();
  }
  renderDock();
}

function bindHistory(hit) {
  $("historyField").onchange = e => {
    setHistoryChannel(hit,e.target.value);
    $("historyField")?.focus({preventScroll:true});
  };
}

function syncHistory(frame) {
  const hit = view.selection;
  if (!hit?.channel || !$("historyReading")) return;
  const value = hit.channel.read(frame);
  $("historyReading").textContent = frame.time+" s  ·  "+fieldNumber(value,hit.channel.unit);
  const dot = $("historyDot");
  if (dot) {
    dot.style.display = Number.isFinite(value) ? "" : "none";
    if (Number.isFinite(value)) dot.setAttribute("cy",dot.yAt(value));
  }
}

function seekTarget(index) {
  const frames=state.resultFrames;
  frames.target=index;
  const busy=index!=null;
  $("seekStatus").hidden=!busy;
  $("seek").setAttribute("aria-busy",String(busy));
  $("seek").value=index ?? state.frame;
  if (busy) $("seekTarget").textContent=frames[index].time+" s · "+(index+1)+" / "+frames.length;
}

async function seekResult(index, rebuild=false, scrub=false) {
  const frames=state.resultFrames;
  if (scrub && frames.target===index) return;
  const wasPlaying = state.playing;
  pause();
  if (wasPlaying) {
    document.querySelector('[data-do="play"]').innerHTML = icon("Play");
    icons();
  }
  const request=frames.request=Symbol();
  const current=()=>state.result && state.resultFrames===frames && frames.request===request;
  try {
    if (scrub && frames.remote && (!Array.isArray(frames[index].nodes) || state.tab==="compare")) {
      seekTarget(index);
      // Merge pointer samples until the next slot. Never queue every crossed window.
      const gate=frames.scrubGate ??= new Promise(resolve=>setTimeout(resolve,45));
      await gate;
      if (frames.scrubGate===gate) frames.scrubGate=null;
      if (!current()) return;
    }
    const pending=requiredWindows(index);
    if (pending) {
      seekTarget(index);
      if (scrub) {
        const gate=frames.scrubGate=pending.catch(()=>{});
        gate.then(()=>{ if (frames.scrubGate===gate) frames.scrubGate=null; });
      }
      await pending;
    }
  } catch (error) {
    if (current()) {
      seekTarget(null);
      toast(error.message);
    }
    return;
  }
  if (!current()) return;
  state.frame = index;
  seekTarget(null);
  if (rebuild) render();
  else showFrame();
}

function bindResultChart(svg, rows, first, start, l, xs, reset) {
  const nearest = e => nearestTime(rows,start+(e.clientX-svg.getBoundingClientRect().left-l)/xs);
  svg.onpointerdown = e => {
    if (!e.isPrimary || e.button!==0) return;
    svg.setPointerCapture(e.pointerId);
    reset();
    seekResult(first+nearest(e),false,true);
  };
  svg.onpointermove = e => {
    const i = nearest(e);
    if (svg.hasPointerCapture(e.pointerId)) {
      if ((state.resultFrames.target ?? state.frame) !== first+i) seekResult(first+i,false,true);
      return;
    }
    const row = rows[i], x = (row[0]-start)*xs;
    $("hover").style.display = "";
    $("hover").setAttribute("transform","translate("+x+",0)");
    const tip = $("tip");
    if (state.tab === "trace") {
      tip.textContent = row[0]+" s  ·  "+fieldNumber(row[1],view.selection.channel.unit);
      tip.hidden = false;
      tip.style.left = Math.max(0,Math.min(l+x+10,svg.clientWidth-tip.offsetWidth))+"px";
    } else {
      tip.textContent = row[0]+" s  ·  "+row.slice(1).map(v=>fieldNumber(v)).join(" / ");
    }
  };
  svg.onpointercancel = svg.onlostpointercapture = reset;
}
