// All time ranges refer to the selected baseline run, never the editable draft.
function comparisonWindow(frames,start,end) {
  if (!Number.isFinite(start) || !Number.isFinite(end) || start>=end ||
      start<frames[0].time || end>frames.at(-1).time)
    throw Error("起止时间须在基准输出范围内，且结束时间大于开始时间");
  const first=frames.findIndex(f=>f.time>=start);
  let last=frames.length-1;
  while (frames[last].time>end) last--;
  if (last<first) throw Error("该区间没有基准输出帧");
  return {start,end,first,last};
}

function comparisonPresets(frames,events) {
  const start=frames[0].time, end=frames.at(-1).time;
  const presets=[{name:"全程",start,end}];
  const phases=events.filter(e=>e.type==="phase");
  phases.forEach((e,i)=>{
    const stop=phases[i+1]?.time ?? end;
    if (stop>e.time) presets.push({name:e.name,start:e.time,end:stop});
  });
  for (const e of events) if (e.mesh) {
    presets.push({name:eventName(e)+(e.source==="相邻帧" ? " 定位帧" : "")+" ±100 ms",
      start:Math.max(start,e.time-0.1),end:Math.min(end,e.time+0.1)});
  }
  return presets;
}

function comparisonIsSpatial(m) {
  return m.mode==="profile" || m.mode==="shape";
}

function comparisonDeltaMode(m) {
  return m.mode==="shape" || m.difference;
}

function comparableTime(a,b,exact) {
  // Tolerance for decimal-to-binary roundoff only; not a fraction of the solver step.
  return !exact || Math.abs(a-b)<=16*Number.EPSILON*Math.max(1,Math.abs(a),Math.abs(b));
}

function comparisonSubtract(value,reference) {
  return Number.isFinite(value) && Number.isFinite(reference) ? value-reference : null;
}

// Match by A's output times. Keep both rows of an event. Missing observations
// break the line and never contribute to statistics, including at a window boundary.
function historyDelta(base,item,m) {
  const a=base.series, b=item.series;
  if (!a || !b || !b.s.length) return null;
  const first=m.window?.first ?? 0;
  const offset=m.window ? item.frames.findIndex(f=>f.time>=m.window.start) : 0;
  let maxLag=0;
  const values=a.s.map((time,i)=>{
    const j=comparisonMatchIndex(item.frames,base.frames,i+first)-offset;
    if (j<0 || j>=b.s.length || !comparableTime(time,b.s[j],m.exact)) return null;
    const diff=comparisonSubtract(b.values[j],a.values[i]);
    if (diff!=null) maxLag=Math.max(maxLag,Math.abs(time-b.s[j]));
    return diff;
  });
  return {s:a.s,values,edge:false,maxLag};
}

// Spatial scalar readings have the same support as the inspection tool:
// an edge owns its interval; a point owns the region closest to that sample.
function scalarBreaks(series) {
  const {s,edge}=series;
  if (edge) return s;
  return [0,...s.slice(1).map((v,i)=>(s[i]+v)/2),s.at(-1)];
}

function sharedStations(a,b) {
  const end=Math.min(a.at(-1),b.at(-1));
  return [...new Set([...a,...b].filter(v=>v<=end))].sort((x,y)=>x-y);
}

function profileDelta(a,b) {
  const s=sharedStations(scalarBreaks(a),scalarBreaks(b));
  const values=s.slice(1).map((v,i)=>{
    const mid=(v+s[i])/2;
    const read=r=>r.values[profileIndex(r.s,mid,r.edge)];
    return comparisonSubtract(read(b),read(a));
  });
  return {s,values,edge:true};
}

// Piecewise-linear geometry of the exported polyline, not a new cable solution.
function comparisonPosition(frame,s,distance) {
  if (!s || distance<0 || distance>s.at(-1)) return null;
  const i=profileIndex(s,distance,true);
  const t=s[i+1]===s[i] ? 0 : (distance-s[i])/(s[i+1]-s[i]);
  const a=frame.nodes[i], b=frame.nodes[i+1];
  const xyz=["x","y","z"].map(k=>a[k]+t*(b[k]-a[k]));
  return {i,t,xyz};
}

function shapeDistance(a,b) {
  if (!a || !b) return null;
  return Math.hypot(...a.xyz.map((v,i)=>v-b.xyz[i]));
}

function shapeDistanceAt(a,b,d) {
  return shapeDistance(comparisonPosition(a.frame,a.series.s,d),comparisonPosition(b.frame,b.series.s,d));
}

// Distance between two straight pieces need not be linear: they may cross.
// Refine display only, keeping the statistical samples independent of viewport size.
function shapePlot(base,item,x) {
  const knots=item.delta.s, s=[knots[0]], values=[item.delta.values[0]];
  for (let i=1;i<knots.length;i++) {
    const a=knots[i-1], b=knots[i], steps=Math.ceil((x(b)-x(a))/3);
    for (let j=1;j<steps;j++) {
      const d=a+(b-a)*j/steps;
      s.push(d);
      values.push(shapeDistanceAt(base,item,d));
    }
    s.push(b);
    values.push(item.delta.values[i]);
  }
  return {s,values,edge:false};
}

function spatialDelta(base,item,m) {
  if (!base.series || !item.series || !comparableTime(base.frame.time,item.frame.time,m.exact)) return null;
  if (m.mode!=="shape") return profileDelta(base.series,item.series);
  const s=sharedStations(base.series.s,item.series.s);
  const values=s.map(d=>shapeDistanceAt(base,item,d));
  return {s,values,edge:false};
}

// Interval-valued fields use reference-length weights. Else each output sample
// counts once, so a reported sample RMSE is not a time integral.
function comparisonStats(series) {
  if (!series) return null;
  let max=-1, index=-1, count=0, abs=0, square=0, total=0;
  const {s,values,edge}=series;
  for (let i=0;i<values.length;i++) {
    if (!Number.isFinite(values[i])) continue;
    const v=Math.abs(values[i]), weight=edge ? s[i+1]-s[i] : 1;
    if (v>max) {max=v; index=i;}
    count++;
    abs+=v*weight;
    square+=v*v*weight;
    total+=weight;
  }
  if (!count) return null;
  return {count,total,index,max,at:edge ? (s[index]+s[index+1])/2 : s[index],
    mae:abs/total,rmse:Math.sqrt(square/total)};
}

// Peaks are taken independently on both native histories in their common
// time interval, not on the potentially much sparser set of paired frames.
function comparisonPeaks(a,b) {
  if (!a?.s.length || !b?.s.length) return null;
  const start=Math.max(a.s[0],b.s[0]), end=Math.min(a.s.at(-1),b.s.at(-1));
  function peak({s,values}) {
    let best=null;
    for (let i=0;i<s.length;i++) {
      if (s[i]<start || s[i]>end || !Number.isFinite(values[i])) continue;
      if (!best || values[i]>best.value) best={time:s[i],value:values[i]};
    }
    return best;
  }
  const ref=peak(a), other=peak(b);
  return ref && other ? {start,end,ref,other,delta:other.value-ref.value,lag:other.time-ref.time} : null;
}

function comparisonParameters(items) {
  const runs=items.map(item=>item.run), ref=runs[0];
  const rows=new Map();
  for (const run of runs.slice(1)) {
    for (const {path} of inputChanges(ref.config,run.config,ref.resources || {},run.resources || {})) {
      if (rows.has(path)) continue;
      const [key,...resource]=path.split(" · ");
      const lookup=key.replace(/\[(\d+)\]/g,".$1");
      const values=runs.map(r=>get(r.config,lookup));
      if (resource.length) {
        const name=resource.join(" · ");
        const files=runs.map((r,i)=>typeof values[i]==="string" && fileName(r.config,key)===name ?
          r.resources?.[name] : undefined);
        // Only expose equivalence, never the contents of a terrain or trajectory file.
        rows.set(path,files.map(data=>data==null ? "无快照" : "文件 "+items[files.indexOf(data)].id));
      } else rows.set(path,values);
    }
  }
  return [...rows].map(([path,values])=>({path,values}));
}
