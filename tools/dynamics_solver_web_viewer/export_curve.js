// Share the chart data between the image, the CSV and the offline report.
// Never scrape rounded axis labels or rasterize the dock at its on-screen size.
function resultCurve(data) {
  const {base,comparison:m,tab}=data;
  const {frames,frame}=base;
  const clock="时间 (s)", station="距口参考长度 (m)";
  const line=(label,values,extra={})=>({label,s:frames.map(f=>f.time),values,...extra});
  const runs=data.items;
  if (m) {
    const spatial=comparisonIsSpatial(m), difference=comparisonDeltaMode(m), shape=m.mode==="shape";
    const title=shape ? "缆形偏差" : m.field.label+(difference ? "差值" : "对比");
    const subtitle=[m.mode==="station" ? "距口 "+fieldNumber(m.distance,"m") : "",
      spatial ? "基准时刻 "+fieldNumber(frame.time,"s") : "",
      difference ? (m.exact ? "仅同刻" : "最近帧") : ""].filter(Boolean).join("  /  ");
    const lines=[];
    for (const r of runs) {
      if (!r.plot) continue;
      const tag=r.id+(difference ? (shape ? " ↔ A" : " − A") : "");
      const label=tag+"  "+r.name+(spatial && r.frame ? " · "+fieldNumber(r.frame.time,"s") : "");
      const series={...r.plot,label,item:r};
      if (spatial) series.time=r.frame?.time;
      else if (difference) {
        series.matched=r.plot.s.map((_,i)=>{
          const f=comparisonFrame(r,frames,data.first+i,m.window);
          return f && comparableTime(frames[data.first+i].time,f.time,m.exact) ? f.time : null;
        });
      }
      if (shape) series.draw=x=>shapePlot(base,r,x);
      lines.push(series);
    }
    return {title,subtitle,unit:m.field.unit,axis:spatial ? station : clock,spatial,lines,
      limits:spatial ? null : [data.start,data.end],difference};
  }
  if (tab==="profile") {
    const field=view.cloud?.field || view.fields.find(f=>f.key===view.profileKey);
    const s=profileStations(frame);
    if (!field || !s) return null;
    const {edge,key}=field;
    const rows=edge ? frame.edges : frame.nodes;
    const values=Array.from({length:s.length-Number(edge)},(_,i)=>rows[i]?.[key]);
    return {title:field.label+"沿缆分布",unit:field.unit,axis:station,spatial:true,
      subtitle:fieldNumber(frame.time,"s"),lines:[{s,values,edge,time:frame.time,label:hitName(frame,field)+" · "+field.label}]};
  }
  if (tab==="trace") {
    const hit=data.selection ?? view.selection;
    if (!hit?.channel) return null;
    const rows=historyRows(frames,hit);
    if (rows[0][0]===rows.at(-1)[0]) return null;
    return {title:hit.channel.label+"时程",unit:hit.channel.unit,axis:clock,
      subtitle:"当前网格不变时段",lines:[{label:hitName(frame,hit)+" #"+hit.i,
        s:rows.map(r=>r[0]),values:rows.map(r=>r[1])}]};
  }
  if (tab==="events") {
    const e=view.events[view.eventIndex], radius=view.eventWindow;
    const rows=eventSamples(frames,e,radius);
    const series={label:"缆口张力",s:rows.map(r=>r.t),values:rows.map(r=>r.v),epochs:rows.map(r=>r.epoch)};
    const lines=[series];
    if (e.pair?.every(Number.isFinite))
      lines.push({label:"事件瞬间 · 空心为前，实心为后",s:[0,0],values:e.pair,jump:true});
    return {title:eventName(e)+" · 缆口张力",subtitle:e.source+"  /  "+eventTime(e),unit:"N",
      eventTime:e.time,axis:"相对时间 (s)",limits:[-radius,radius],lines};
  }
  if (tab!=="chart" || frames.length<2) return null;
  const rod=frame.rod;
  return {title:"张力时程",unit:"N",axis:clock,lines:[
    line("缆口张力",frames.map(f=>f.fairlead)),
    line(rod ? "首跨均值" : "最大边张力",frames.map(f=>rod ? f.mean : f.max))
  ].filter(r=>r.values.some(Number.isFinite))};
}

function csvValue(value) {
  if (value==null || (typeof value==="number" && !Number.isFinite(value))) return "";
  if (typeof value==="number") return String(value);
  const text=String(value);
  return '"'+(/^[\s]*[=+@-]/.test(text) ? "'" : "")+text.replaceAll('"','""')+'"';
}

function curveCsv(curve,base) {
  const rows=[["基准运行ID","运行ID","曲线","物理量","配对或范围","序号",curve.axis,"区间终点 (m)",
    "实际输出或事件时间 (s)","数值","单位","事件侧"].map(csvValue).join(",")];
  for (const line of curve.lines) {
    const run=(line.item || base).run;
    const prefix=[base.run.run_id,run.run_id,line.label,curve.title,curve.subtitle].map(csvValue).join(",");
    line.values.forEach((v,i)=>{
      const t=curve.spatial ? line.time : line.matched ? line.matched[i] :
        curve.eventTime!=null ? curve.eventTime+line.s[i] : line.s[i];
      rows.push(prefix+","+[i,line.s[i],line.edge ? line.s[i+1] : null,t,v,curve.unit,
        line.jump ? (i ? "后" : "前") : ""].map(csvValue).join(","));
    });
  }
  return "\uFEFF"+rows.join("\r\n")+"\r\n";
}

function curveSvg(curve,base) {
  if (!curve) return null;
  let min=Infinity,max=-Infinity,left=Infinity,right=-Infinity;
  for (const r of curve.lines) {
    if (!r.s.length) continue;
    left=Math.min(left,r.s[0]);
    right=Math.max(right,r.s.at(-1));
    for (const v of r.values) if (Number.isFinite(v)) {
      min=Math.min(min,v);
      max=Math.max(max,v);
    }
  }
  if (!Number.isFinite(min)) return null;
  if (curve.limits) [left,right]=curve.limits;
  if (curve.difference) { min=Math.min(min,0); max=Math.max(max,0); }
  if (!(right>left)) {left-=0.5;right+=0.5;}
  const pad=(max-min)*0.07 || Math.abs(min)*0.05 || 1;
  min-=pad;
  max+=pad;
  const x=t=>126+(t-left)*1028/(right-left), y=v=>476-(v-min)*328/(max-min);
  const text=(a,b,s,anchor="start",size=16,fill="#415668",weight=400)=>
    '<text x="'+a+'" y="'+b+'" text-anchor="'+anchor+'" font-size="'+size+'" fill="'+fill+
    '" font-weight="'+weight+'">'+esc(s)+'</text>';
  const title=curve.title+(curve.unit==="1" ? "" : " ("+curve.unit+")");
  let svg='<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="560" viewBox="0 0 1200 560" '+
    'font-family="Segoe UI, Microsoft YaHei, sans-serif"><title>'+esc(title)+'</title>'+
    '<rect width="1200" height="560" fill="#fff"/><rect x="36" y="28" width="5" height="29" fill="#008477"/>'+
    text(55,52,title,"start",25,"#132d39",650)+
    text(1154,49,[curve.subtitle,"运行 "+short(base.run.run_id)].filter(Boolean).join("  /  "),"end",16);
  for (let i=0;i<=8;i++) {
    const v=left+(right-left)*i/8;
    svg+='<path d="M'+x(v)+' 148V476" stroke="#e2e9ee"/>'+text(x(v),504,fieldNumber(v),"middle");
  }
  for (let i=0;i<=5;i++) {
    const v=min+(max-min)*i/5;
    svg+='<path d="M126 '+y(v)+'H1154" stroke="#d7e1e7"/>'+text(115,y(v)+5,fieldNumber(v),"end");
  }
  if (max>0 && min<0) svg+='<path d="M126 '+y(0)+'H1154" stroke="#8398a4" stroke-dasharray="5 4"/>';
  if (curve.eventTime!=null) svg+='<path d="M'+x(0)+' 148V476" stroke="#a44a09" stroke-dasharray="4 4"/>';
  curve.lines.forEach((r,i)=>{
    const style=r.item || comparisonStyles[i];
    const color=style.light, dash=style.dash.join(" ") || "none";
    const lx=80+(i%2)*550, ly=89+Math.floor(i/2)*31;
    const name=r.label.length>27 ? r.label.slice(0,15)+"…"+r.label.slice(-10) : r.label;
    svg+='<path d="M'+lx+' '+ly+'h43" stroke="'+color+'" stroke-width="3" stroke-dasharray="'+dash+'"/>'+
      text(lx+55,ly+5,name,"start",16,"#183444",600);
    if (r.jump) {
      const [a,b]=r.values.map(y);
      svg+='<g stroke="'+color+'" stroke-width="3"><path d="M'+x(0)+' '+a+'V'+b+'"/>'+
        '<circle cx="'+x(0)+'" cy="'+a+'" r="7" fill="white"/><circle cx="'+x(0)+'" cy="'+b+'" r="4" fill="'+color+'"/></g>';
      return;
    }
    let {s,values,edge}=r.draw ? r.draw(x) : r;
    if (r.epochs) {
      // A gap here is visual only. Keep original CSV rows and the separate event pair.
      s=[]; values=[];
      r.epochs.forEach((epoch,j)=>{
        if (j && r.epochs[j-1]!==epoch) {s.push(r.s[j]);values.push(null);}
        s.push(r.s[j]); values.push(r.values[j]);
      });
    }
    svg+=profilePath(s,values,edge,x,y,"series"+i,color,dash);
  });
  return svg+text(640,540,curve.axis,"middle",17,"#213747",600)+"</svg>";
}

async function curvePng(svg) {
  const image=new Image();
  const url=URL.createObjectURL(new Blob([svg],{type:"image/svg+xml;charset=utf-8"}));
  try {
    image.src=url;
    await image.decode();
    const canvas=document.createElement("canvas");
    canvas.width=2400;
    canvas.height=1120;
    canvas.getContext("2d").drawImage(image,0,0,canvas.width,canvas.height);
    const blob=await new Promise(resolve=>canvas.toBlob(resolve,"image/png"));
    if (!blob) throw Error("无法生成 PNG");
    return blob;
  } finally { URL.revokeObjectURL(url); }
}
