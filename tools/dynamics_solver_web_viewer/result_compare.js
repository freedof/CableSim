// A supplies the clock. Each other run keeps its own samples, mesh and input snapshot.
const comparisonStyles = [
  {id:"A", color:"#4ce4bf", light:"#008477", dash:[]},
  {id:"B", color:"#ffb55c", light:"#bb5100", dash:[10,5]},
  {id:"C", color:"#86adff", light:"#235bbd", dash:[4,4]},
  {id:"D", color:"#ff93bd", light:"#bc275e", dash:[12,4,3,4]},
];

const comparisonHistories = [
  {key:"fairlead",label:"缆口张力",unit:"N",read:f=>f.fairlead},
  ...["z","x","y"].map(axis=>({key:"tip"+axis,label:"末端 "+axis.toUpperCase(),unit:"m",read:f=>f.nodes.at(-1)[axis]})),
  {key:"minZ",label:"最低点 Z",unit:"m",read:f=>f.nodes.reduce((v,n)=>Math.min(v,n.z),Infinity)},
  {key:"speed",label:"末端速度模长",unit:"m/s",read:f=>f.nodes.at(-1).speed},
  {key:"length",label:"在水参考长度",unit:"m",read:f=>profileStations(f)?.at(-1)},
];

function comparisonItem(run,frames,name,style) {
  const fields = [...resultFields(frames[0].rod),{key:"z",label:"高程 Z",unit:"m",edge:false}];
  return {
    ...style, name, run, frames, visible:true,
    fields:fields.filter(f=>fieldRange(frames,f)),
    histories:comparisonHistories.filter(h=>frames.remote ? frames.remote.histories.includes(h.key)
      : frames.some(f=>Number.isFinite(h.read(f)))),
  };
}

// Do not hold an expired trajectory, interpolate a topology change, or use matching frame numbers.
// For paired observations at an event, use the side shown by A; otherwise prefer the post-event row.
function comparisonIndex(frames,time,before=false) {
  if (time<frames[0].time || time>frames.at(-1).time) return -1;
  let a=0, b=frames.length-1;
  while (a<b) {
    const mid=(a+b)>>>1;
    if (frames[mid].time<time) a=mid+1;
    else b=mid;
  }
  if (a && time-frames[a-1].time <= frames[a].time-time) a--;
  if (frames[a].time===time && !before)
    while (frames[a+1]?.time===time) a++;
  return a;
}

function comparisonFields(items,spatial) {
  const map=new Map();
  for (const item of items)
    for (const field of spatial ? item.fields : item.histories)
      if (!map.has(field.key)) map.set(field.key,field);
  return [...map.values()];
}

function comparisonMatchIndex(frames,primary,index) {
  const time=primary[index].time;
  if (frames===primary) return index;
  return comparisonIndex(frames,time,primary[index+1]?.time===time);
}

function comparisonFrame(item,primary,index,window) {
  const frame=item.frames[comparisonMatchIndex(item.frames,primary,index)];
  return frame && window && (frame.time<window.start || frame.time>window.end) ? null : frame;
}

// The same distance can lie on different elements. Re-locate it on each frame,
// including after a release, rather than carrying an index across the event.
function comparisonSample(frame,channel,distance,s=profileStations(frame)) {
  if (!channel || !s || !Number.isFinite(distance) || distance<0 || distance>s.at(-1)) return null;
  const {edge,key}=channel;
  const i=profileIndex(s,distance,edge);
  const value=(edge ? frame.edges : frame.nodes)[i]?.[key];
  return {i,edge,start:s[i],end:edge ? s[i+1] : s[i],value};
}

function comparisonSeries(item,model,primary) {
  const {field,mode,distance}=model;
  const channel=item.fields.find(f=>f.key===field.key);
  if (mode!=="history" && !channel) return null;
  if (mode!=="profile") {
    const start=model.window?.start ?? primary[0].time, end=model.window?.end ?? primary.at(-1).time;
    const s=[], values=[];
    for (const f of item.frames) {
      if (f.time<start || f.time>end) continue;
      s.push(f.time);
      values.push(mode==="station" ? comparisonSample(f,channel,distance)?.value : field.read(f));
    }
    return {s,values,edge:false};
  }
  const frame=item.frame;
  const s=frame && profileStations(frame);
  if (!s) return null;
  const {edge,key}=channel;
  const rows=edge ? frame.edges : frame.nodes;
  const values=Array.from({length:s.length-Number(edge)},(_,i)=>rows[i]?.[key]);
  return {s,values,edge};
}

function comparisonGeometry(c) {
  const g=geometryOf(c);
  const type=base(c);
  const consistent=get(c,"model.mass_discretization")==="consistent" || get(c,"model.consistent_mass_enabled");
  const label=type==="centerline-lumped" && consistent ? "直线 · 一致质量" : names[type] || type;
  const element=label + (bilinear(c) ? " · 双线性" : "");
  const mesh=route(c)==="dry" ? g.count+" 跨，首跨 "+fieldNumber(g.first,"m") :
    isPolyline(c) ? "外部折线 · "+g.count+" 单元 · "+enums["geometry.initial.rest_mode"][c.geometry.initial.rest_mode] :
    (g.graded ? "渐变 · " : "")+"ds "+fieldNumber(val(c,"geometry.ds"),"m");
  return element+"　"+mesh+"　Δt "+fieldNumber(val(c,"time.dt")*1000,"ms");
}

function newComparison(run,frames,name) {
  return {items:[comparisonItem(run,frames,name,comparisonStyles[0])],
    mode:frames.length===1 ? "profile" : "history",historyKey:"fairlead",profileKey:"tension",distance:0,
    difference:false, exact:false, window:null};
}

function comparisonSlot(model,run) {
  if (run.status!=="completed" || !run.config) throw Error("只能对比已完成且有输入快照的运行");
  if (model.items.some(r=>r.run.case_id===run.case_id && r.run.run_id===run.run_id))
    throw Error("该运行已在对比中");
  const slot=comparisonStyles.find(s=>!model.items.some(r=>r.id===s.id));
  if (!slot) throw Error("最多同时对比四次运行");
  return slot;
}
