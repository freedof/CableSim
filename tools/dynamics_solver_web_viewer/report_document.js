// Only numbers, fixed series styles and frame indices cross into the offline player.
// Reuse the workbench's matching rule, including duplicate times at topology events.
function reportPlaybackData(data) {
  const {items,base,first,last,index,comparison}=data;
  const runs=items.map(item=>{
    const frames=[],lookup=[], seen=new Map();
    for (let i=first;i<=last;i++) {
      const frame=comparisonFrame(item,base.frames,i,comparison?.window);
      if (!frame) { lookup.push(-1); continue; }
      if (!seen.has(frame)) {
        seen.set(frame,frames.length);
        frames.push([frame.time,frame.fairlead,frame.nodes.map(n=>[n.x,n.y,n.z])]);
      }
      lookup.push(seen.get(frame));
    }
    return {id:item.id,color:item.light,dash:item.dash,frames,lookup};
  });
  return {runs,index:index-first};
}

// This function is copied into the report. Keep it independent of the workbench.
function playOfflineReport() {
  const el=id=>document.getElementById(id);
  const {runs,index}=JSON.parse(el("playbackData").textContent);
  const canvas=el("projection"), ctx=canvas.getContext("2d");
  const slider=el("timeline"), axes=el("axes"), button=el("start");
  const lo=[Infinity,Infinity,Infinity], hi=lo.map(()=>-Infinity);
  for (const run of runs) for (const frame of run.frames)
    for (const p of frame[2]) for (let i=0;i<3;i++) {
      lo[i]=Math.min(lo[i],p[i]); hi[i]=Math.max(hi[i],p[i]);
    }
  const count=runs[0].lookup.length;
  const fmt=x=>Number(x.toPrecision(6));
  let timer;
  function stop() {
    clearInterval(timer); timer=null; button.textContent=document.documentElement.lang==="en" ? "Play" : "播放";
  }
  function draw() {
    const pos=Number(slider.value);
    const snapshot=axes.value==="scene";
    el("snapshot").hidden=!snapshot; canvas.hidden=snapshot;
    const en=document.documentElement.lang==="en";
    el("stamp").textContent=(pos+1)+" / "+count+(en ? " frames" : " 帧");
    const pair=snapshot ? "XZ" : axes.value;
    const [u,v]=Array.from(pair,k=>"XYZ".indexOf(k));
    const scale=Math.min(1060/Math.max(hi[u]-lo[u],1e-8),360/Math.max(hi[v]-lo[v],1e-8));
    const x=n=>625+(n-(lo[u]+hi[u])/2)*scale;
    const y=n=>212-(n-(lo[v]+hi[v])/2)*scale;
    ctx.clearRect(0,0,1200,460);
    ctx.font="18px Segoe UI, sans-serif"; ctx.fillStyle="#405664";
    ctx.setLineDash([]); ctx.strokeStyle="#d7e2e6"; ctx.lineWidth=1;
    for (let j=0;j<=4;j++) {
      const a=95+j*265,b=32+j*90;
      ctx.beginPath();ctx.moveTo(a,32);ctx.lineTo(a,392);ctx.moveTo(95,b);ctx.lineTo(1155,b);ctx.stroke();
      ctx.textAlign="center";ctx.fillText(fmt((a-625)/scale+(lo[u]+hi[u])/2),a,416);
      ctx.textAlign="right";ctx.fillText(fmt((212-b)/scale+(lo[v]+hi[v])/2),80,b+6,74);
    }
    ctx.textAlign="center";ctx.fillText(pair[0]+" (m)",625,450);ctx.fillText(pair[1]+" (m)",52,18);
    for (const r of runs) {
      const f=r.frames[r.lookup[pos]];
      el("read"+r.id).textContent=f ? f[0]+" s · "+(f[1]==null ? (en ? "Not recorded" : "未输出") : fmt(f[1])+" N") : (en ? "No matching frame" : "无对应帧");
      if (!f || snapshot) continue;
      ctx.beginPath();ctx.setLineDash(r.dash);ctx.lineWidth=3;ctx.strokeStyle=r.color;
      for (const p of f[2]) ctx.lineTo(x(p[u]),y(p[v]));
      ctx.stroke();ctx.fillStyle=r.color;
      for (const p of [f[2][0],f[2][f[2].length-1]]) {
        ctx.beginPath();ctx.arc(x(p[u]),y(p[v]),5,0,2*Math.PI);ctx.fill();
      }
    }
  }
  function project() {
    if (axes.value==="scene") axes.value="XZ";
    draw();
  }
  axes.onchange=()=>{stop();if (axes.value==="scene") slider.value=index;draw();};
  slider.oninput=()=>{stop();project();};
  button.onclick=()=>{
    if (timer) return stop();
    if (+slider.value===count-1) slider.value=0;
    project();button.textContent=document.documentElement.lang==="en" ? "Pause" : "暂停";
    timer=setInterval(()=>{
      slider.stepUp();draw();
      if (+slider.value===count-1) stop();
    },75);
  };
  draw();
}

function reportScene(data,snapshot) {
  const {index,runs}=reportPlaybackData(data), total=runs[0].lookup.length;
  const legend=data.items.map(r=>'<span>'+comparisonKey(r)+'<b id="read'+r.id+'"></b></span>').join("");
  const disabled=total===1 ? " disabled" : "";
  const {field,bounds}=data.cloud || {};
  const colors=bounds ? '<span class="scale">'+esc(field.label)+' '+fieldNumber(bounds.low)+
    '<i style="background:linear-gradient(90deg,'+rampColors.map(c=>"rgb("+c+")").join(",")+')"></i>'+
    fieldNumber(bounds.high,field.unit)+'</span>' : "";
  const image=snapshot ? '<img alt="导出时的三维缆形" src="'+snapshot+'">'+colors : "";
  const scene=snapshot ? '<option value="scene">导出时三维视图</option>' : "";
  return '<div id="snapshot">'+image+'</div>'+
    '<canvas hidden id="projection" width="1200" height="460"></canvas>'+
    '<div class="controls"><select id="axes" aria-label="投影平面">'+scene+
    '<option>XZ</option><option>XY</option><option>YZ</option></select>'+
    '<button id="start"'+disabled+'>播放</button><input id="timeline" type="range" aria-label="回放帧" min="0" max="'+
    (total-1)+'" value="'+index+'"'+disabled+'><span id="stamp"></span></div>'+
    '<div class="compareRoster">实际时刻 · 缆口张力 '+legend+'</div>'+
    '<p>投影按基准输出逐帧回放，坐标轴等比例。'+(runs.length>1 ?
      '缆形取最近有效输出帧；差值统计按表中配对方式计算。' : '')+'</p>'+
    '<script id="playbackData" type="application/json">'+JSON.stringify({runs,index}).replaceAll("<","\\u003c")+'</script>'+
    '<script>('+playOfflineReport.toString()+')()</script>';
}

function reportOverview(data) {
  const rows=data.items.map(item=>{
    let peak=null, low=Infinity, count=0;
    for (const f of item.frames) {
      if (f.time<data.start || f.time>data.end) continue;
      count++;
      if (Number.isFinite(f.fairlead) && (!peak || f.fairlead>peak.fairlead)) peak=f;
      for (const n of f.nodes) low=Math.min(low,n.z);
    }
    return '<tr><th>'+comparisonKey(item)+esc(item.name)+'</th><td>'+esc(comparisonGeometry(item.run.config))+
      '</td><td>'+count+'</td><td>'+fieldNumber(peak?.fairlead)+'</td><td>'+fieldNumber(peak?.time)+
      '</td><td>'+fieldNumber(low)+'</td></tr>';
  });
  return comparisonTable(["算例","单元 / 网格 / 时间步","输出帧","缆口峰值 (N)","峰时 (s)","最低 Z (m)"],rows)+
    '<p>按各组在所选区间内的原始输出统计，不插值。峰值取首次最大值，最低高程取输出节点或采样点。</p>';
}

function reportInputs(items) {
  return items.map(r=>{
    const {config:c,run_id,revision_id,case_id}=r.run;
    const dry=route(c)==="dry";
    const bed=sea(c), velocity=val(c,"environment.water.current.velocity");
    const tow=enums[M+".kind"][motion(c)] || motion(c);
    const loads=Object.entries(loadNames).filter(([key])=>c.loads?.[key]?.length)
      .map(([key,label])=>label+" × "+c.loads[key].length);
    const entries=[
      ["缆长 / 网格",fieldNumber(geometryOf(c).length,"m")+" · "+comparisonGeometry(c)],
      ["拖点",tow],...(c.line?.sections ? [
        ["全缆湿重",fieldNumber(sectionSummary(c).weight,"N")],
        ...sectionSummary(c).ranges.map(r=>[r.start+" 至 "+r.end+" m",r.material+" · "+axialLabel(r.EA)+" · "+r.wet+" N/m"])
      ] : [["湿重",dry ? "不适用" : fieldNumber(val(c,"line.wet_weight_per_length"),"N/m")]]),
      ["来流 XYZ",dry ? "不适用" : "["+velocity.join(", ")+"] m/s"],
      ["海床",bed==="plane" ? "平面 Z = "+fieldNumber(c.environment.seabed.z,"m") : bed==="grid" ? "网格" : "未启用"],
      ["附加载荷",loads.join("，") || "未配置"],
    ];
    return '<article><h3>'+comparisonKey(r)+esc(r.name)+'</h3><p>算例 '+esc(case_id)+' · 版本 '+esc(revision_id)+
      ' · 运行 '+esc(run_id)+'</p><dl>'+entries.map(([k,v])=>'<dt>'+k+'</dt><dd>'+esc(v)+'</dd>').join("")+
      '</dl><details><summary>运行输入 · case.json</summary><pre>'+esc(json(c))+'</pre></details></article>';
  }).join("");
}

const reportStyle = `
*{box-sizing:border-box}
body{margin:0;background:#fff;color:#172f3d;font:15px/1.6 "Segoe UI","Microsoft YaHei",sans-serif;font-variant-numeric:tabular-nums}
main{max-width:1140px;margin:auto;padding:38px 32px;overflow-wrap:anywhere}
header{border-top:5px solid #007665;padding-top:20px}h1{font-size:28px;margin:0}
h2{margin:36px 0 14px;font-size:20px;border-bottom:1px solid #cfdee3;padding-bottom:8px}
h3,h4{font-size:16px;margin:18px 0 9px}h2 span,summary{color:#007665}h2 span{margin-right:14px;font-size:15px}
p{margin:8px 0 14px;color:#536a78;font-size:13px}
img,canvas,.chart svg{width:100%;height:auto;vertical-align:top}
canvas,.chart{border:1px solid #dce5e8}.chart,.compareScroll,pre{overflow:auto}
table{width:100%;border-collapse:collapse;text-align:left;font-size:14px;font-variant-numeric:tabular-nums}
th,td{padding:10px 12px;border-bottom:1px solid #dce5e8;white-space:nowrap}
th{font-weight:600}thead th{background:#edf4f5;color:#294959}
.changed{background:#fff4e7;color:#8c3a09}.omitted{color:#627381}
#compareParameters td{white-space:normal;min-width:108px}code{display:block;font-size:12px;color:#516674}
.compareRoster,.controls,.scale{display:flex;gap:10px 24px;flex-wrap:wrap;align-items:center;font-size:14px;margin:12px 0}
.compareKey{display:inline-flex;align-items:center;gap:5px;font-weight:700;margin-right:9px}
.compareKey svg{width:24px;height:5px} .scale i{width:94px;height:7px}
.compareKey{color:var(--series)}
.controls{gap:10px}select,button{padding:6px 10px;font:inherit;border-radius:4px;border:1px solid #bbcbd0;background:#fff;color:inherit}
button{color:white;border-color:#007665;background:#007665;cursor:pointer}button:disabled{opacity:.55}
input{min-width:105px;flex:1;accent-color:#007665}#stamp{min-width:92px;text-align:right}
dl{display:grid;grid-template-columns:110px 1fr;font-size:14px;gap:4px}dt{color:#526975}dd{margin:0}
article+article{border-top:1px solid #dce5e8;margin-top:20px}pre{background:#f2f6f7;padding:12px;font-size:13px}
summary{cursor:pointer}footer{border-top:1px solid #cfdee3;color:#526975;font-size:12px;padding-top:10px;margin-top:28px}
@media(max-width:650px){main{padding:18px 14px}h1{font-size:22px}.controls input{order:5;flex-basis:100%}dl{grid-template-columns:90px 1fr}}
@media print{main{padding:0}.controls,details{display:none}h2,h3,h4{break-after:avoid}tr,img,.chart{break-inside:avoid}
th,td{white-space:normal;font-size:10px;padding:4px}.chart svg{min-width:0}code{white-space:normal}#compareParameters td{min-width:0}}
`;

function reportDocument(data,snapshot) {
  const {base,items,svg,curve,events,comparison:m}=data;
  const title="freedof CableSim · "+(items.length>1 ? "多算例对比报告" : "计算报告");
  let n=0;
  const heading=label=>'<h2><span>'+String(++n).padStart(2,"0")+'</span>'+esc(label)+'</h2>';
  const labels=items.map(r=>'.compareKey[style*="'+r.color+'"]{--series:'+r.light+'!important}').join("");
  let html='<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">'+
    '<meta name="viewport" content="width=device-width,initial-scale=1"><title>'+title+' · '+esc(base.name)+'</title>'+
    '<style>'+reportStyle+labels+'</style></head><body><main><header><h1>'+title+'</h1><p>基准 A · '+
    esc(base.name)+' · '+esc(short(base.run.run_id))+'　|　'+fieldNumber(data.start)+' – '+fieldNumber(data.end,"s")+
    '　|　生成于 '+esc(new Date().toLocaleString(typeof document!=="undefined" ? document.documentElement.lang : "zh-CN",{hour12:false}))+'</p></header>';
  html+=heading("结果摘要")+reportOverview(data)+heading("缆形与回放")+reportScene(data,snapshot);
  if (svg) html+=heading(curve.title)+'<div class="chart">'+svg+'</div>';
  if (items.length>1) {
    const stats=comparisonStatsContent(m), inputs=comparisonInputsContent(m);
    html+=heading("定量对比 · "+stats.field)+stats.html+heading("输入差异 · "+inputs.count+" 项")+inputs.html;
  }
  if (events.length) {
    html+=heading("基准 A · 收放缆事件")+comparisonTable(["事件","时间 (s)","来源","事件前 (N)","事件后 (N)","变化 (N)"],
      events.map(e=>{
        const [a,b]=e.pair || [];
        const jump=Number.isFinite(a) && Number.isFinite(b) ? b-a : null;
        return '<tr><th>'+esc(eventName(e))+'</th><td>'+esc(eventTime(e))+'</td><td>'+esc(e.source)+
          '</td><td>'+fieldNumber(a)+'</td><td>'+fieldNumber(b)+'</td><td>'+fieldNumber(jump)+'</td></tr>';
      }));
  }
  html+=heading("计算条件与运行记录")+reportInputs(items);
  html+='<footer>数据来源：已完成运行的输入快照与求解器输出。报告不包含外部输入文件和全量原始数据。</footer></main></body></html>';
  return typeof workbenchLanguage==="undefined" ? html : workbenchLanguage.report(html,items);
}
