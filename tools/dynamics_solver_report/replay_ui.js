const $=id=>document.getElementById(id), P=DATA.presentation||{};
const frames=HAS_HISTORY?HISTORY_FRAMES:[activeFrame()];
const number=v=>Number.isFinite(+v)&&v!=null?String(+Number(v).toPrecision(5)):'未记录';
const modeLabels={tension:'张力 (N)',strain:'应变',contact:'接触力 (N)',curvature:'曲率 (1/m)'};
const colors=['#00766a','#b35229','#425fb5'], tm=(P.material||P.useMs)?1000:1, timeUnit=tm===1000?'ms':'s';
const origin=P.eventOrigin||0,preIdx=P.eventPre??0;
const xTime=t=>(t-origin)*tm, xLabel=(origin?'相对事件时间':'时间')+' ('+timeUnit+')';
function bounds(visit){
  const lo=[Infinity,Infinity,Infinity],hi=[-Infinity,-Infinity,-Infinity];
  visit(n=>['x','y','z'].forEach((k,i)=>{lo[i]=Math.min(lo[i],+n[k]);hi[i]=Math.max(hi[i],+n[k]);}));
  return {center:{x:(hi[0]+lo[0])/2,y:(hi[1]+lo[1])/2,z:(hi[2]+lo[2])/2},span:Math.max(...hi.map((v,i)=>v-lo[i]),1e-6)};
}
const sceneBox=bounds(add=>frames.forEach(f=>f.line.forEach(add)));
function inletBounds(line){const limit=+line[line.length-1].s*.25;return bounds(add=>{let i=0;do{add(line[i++]);}while(i<line.length && (+line[i].s<=limit || i<2));});}
function safe(v){return String(v).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));}
const checksZh={'required files':'输入文件齐全','run completion':'计算完成','line rows finite':'节点数据有限','edge rows finite':'单元数据有限','edge/node count':'节点和单元数量','edge connectivity':'单元连接关系','non-negative tension':'张力非负','reasonable strain':'应变范围','positive edge lengths':'单元长度为正','steady-like speed':'末态速度与稳态标记一致','tow moment recovered':'端弯矩传递','contact force non-negative':'接触力非负','contact penetration non-negative':'穿透量非负','history frames':'已保存轨迹帧','history dynamic topology':'变节点数的连接关系','history shape':'固定拓扑的节点数','history time order':'帧时间顺序','still-water analytic tension':'静水解析张力对照','current case settled':'来流工况稳态速度','current case in tension':'来流工况保持受拉'};
const terms={FixedPoint:'固定拖点',PrescribedMotion:'规定运动',Pinned:'铰接',AppliedBendingMoment:'施加端弯矩',TensionOnly:'只受拉',PayoutRetrieval:'收放缆',FixedLength:'定长缆',Flat:'平面',RegularGrid:'规则网格','fixed inlet, free tip':'固定导缆口、自由末端',DerAxialBending:'轴向与弯曲单元（DER）',DerAxial:'轴向单元（DER）',ImexAxial:'轴向隐显式积分（IMEX）',CenterlineLumped:'中心线集中质量',SemiImplicitEuler:'半隐式欧拉积分'};
const val=x=>x==null?'未记录':Array.isArray(x)?x.map(number).join('，'):typeof x==='boolean'?(x?'是':'否'):(terms[x]||String(x));
function table(rows){return '<table>'+rows.map(([k,v])=>'<tr><th>'+safe(k)+'</th><td>'+safe(val(v))+'</td></tr>').join('')+'</table>';}
const c=DATA.case,s=DATA.summary,b=DATA.boundary_info,bed=b.seabed;
const configRows=[['数据目录',P.source],['单元模型',s.element_model||c.element_model],['积分方法',s.integrator||c.integrator],['拓扑',c.topology],['参考缆长 (m)',c.line_length],['积分步长 (s)',s.dt||c.dt],['末帧时间 (s)',frames.at(-1).time],['已保存帧数',frames.length],['边界条件',b.boundary],['端部连接',b.tow_connection],['轴向受压处理',b.compression],['拖点初始位置 (m)',b.tow_point],['来流速度 (m/s)',b.current_velocity],['端部施加弯矩 (N·m)',b.tow_applied_moment],['海床',bed.enabled?val(bed.kind):'未启用']];
if(bed.enabled){
  configRows.push(['海床高程 (m)',bed.z]);
  configRows.push(['接触位置',c.contact_geometry==='surface'?'缆索外表面（按床面法向）':'中心线（按竖向）']);
  if(c.contact_geometry==='surface'){
    configRows.push(['接触半径',c.line?.sections?.length?'相邻缆段最大外径的一半':Number(c.line.diameter*500).toPrecision(6)+' mm']);
  }
  if(bed.contact_normal_basis==='per-reference-length'){
    configRows.push(['单位长度法向刚度 (N/m²)',bed.contact_stiffness_per_length],['单位长度法向阻尼 (N·s/m²)',bed.contact_damping_per_length]);
  }else{
    configRows.push(['节点法向刚度 (N/m)',bed.contact_stiffness],['节点法向阻尼 (N·s/m)',bed.contact_damping]);
  }
  configRows.push(['摩擦',bed.friction_enabled],['静摩擦系数',bed.static_friction_coefficient],['动摩擦系数',bed.dynamic_friction_coefficient]);
}
$('parameters').innerHTML=table(configRows);
const detailsZh={'case.json, summary.json, line.csv, edges.csv found':'配置、摘要、节点和单元结果均已找到','expected edge e to connect node e -> e+1':'各单元均应连接相邻节点','all length/rest_length > 0':'所有当前长度与参考长度应大于零','summary steady_like':'末态近稳标记',true:'是',false:'否',True:'是',False:'否',completed:'完成',incomplete:'未完成',failed:'失败',status:'状态',final_time:'末帧时刻',message:'说明',rows:'行数',edges:'单元',nodes:'节点',min:'最小值',max:'最大值',max_abs:'最大绝对值',max_speed:'最大速度',error:'误差',applied_norm:'施加幅值',frames:'帧数',node_counts:'节点数',edge_counts:'单元数',first:'起点',last:'终点',max_error:'最大误差'};
function checkDetail(detail){let t=detailsZh[detail]||detail;return t.replace(/summary steady_like|[A-Za-z_]+/g,k=>detailsZh[k]||k);}
$('checks').innerHTML='<table><tr><th>检查项</th><th>结果</th><th>依据</th></tr>'+DATA.checks.map(x=>'<tr><td>'+safe(checksZh[x.name]||x.name)+'</td><td class="'+(x.passed?'pass':'fail')+'">'+(x.passed?'通过':'未通过')+'</td><td>'+safe(checkDetail(x.detail))+'</td></tr>').join('')+'</table>';
const failed=DATA.checks.filter(x=>!x.passed).length;
$('status').textContent=(s.run_status?val(({completed:'计算完成',failed:'计算失败',incomplete:'计算未完成'})[s.run_status]):'结果回放')+' · '+(failed?failed+' 项检查未通过':'基础检查通过');
if(failed)$('status').style.color='#ad301c';
function series(name,points,color){return {name,points,color};}
const point=(x,y)=>({x:+x,y:+y});
// Project the recorded node force onto the plane normal to the current first edge.
function inletBending(frame){
  const [a,b]=frame.line,force=[a?.bending_fx,a?.bending_fy,a?.bending_fz];
  const vector=force.every(Number.isFinite);
  const norm=Number.isFinite(a?.bending_force)?a.bending_force:vector?Math.hypot(...force):null;
  if(!vector || !b)return {norm,normal:null};
  const edge=['x','y','z'].map(k=>b[k]-a[k]),length=Math.hypot(...edge);
  if(!(length>0))return {norm,normal:null};
  const t=edge.map(v=>v/length),along=force.reduce((sum,v,i)=>sum+v*t[i],0);
  return {norm,normal:Math.hypot(...force.map((v,i)=>v-along*t[i]))};
}
const bendSamples=(s.element_model||c.element_model)==='DerAxialBending'?frames.map(inletBending):[];
const bendSets={};
for(const [key,label] of [['norm','弯曲恢复力大小'],['normal','垂直首边的弯曲力大小']]){
  if(bendSamples.length && bendSamples.every(p=>Number.isFinite(p[key])))
    bendSets[key]=[series(label,frames.map((f,i)=>point(xTime(f.time),bendSamples[i][key])),'#914b25')];
}
$('bendPanel').hidden=!bendSets.norm;
$('bendMode').hidden=!bendSets.normal;
const firstTime=frames[0].time,lastTime=frames.at(-1).time;
for(const sec of [60,10,1,.1,.01,.001]){
  if(sec<lastTime-firstTime)$('timeSpan').add(new Option(sec>=1?sec+' s':sec*1000+' ms',sec));
}
$('timeTools').hidden=firstTime===lastTime;
let windowStart=null;
function frameDomain(t){
  const span=+$('timeSpan').value;
  if(!span)return null;
  if(windowStart===null || t<windowStart || t>windowStart+span)
    windowStart=Math.max(firstTime,Math.min(lastTime-span,t-span/2));
  return [xTime(windowStart),xTime(windowStart+span)];
}
function timeTicks(lo,hi,width){
  const target=(hi-lo)/Math.max(2,Math.min(12,Math.floor(width/82)));
  const base=10**Math.floor(Math.log10(target));
  const step=([1,2,5,10].find(k=>k*base>=target)||10)*base;
  const digits=Math.max(0,-Math.floor(Math.log10(step)+1e-9)),ticks=[];
  for(let k=Math.ceil(lo/step-1e-9);k<=Math.floor(hi/step+1e-9);k++)
    ticks.push([k*step,(k*step).toFixed(Math.min(15,digits))]);
  return ticks;
}
// Set the SVG viewBox to its rendered width so tick labels remain readable on phones.
const staticStart=['static','static-still-water'].includes(s.initialization?.mode);
function plot(el,sets,unit,xUnit,now=null,domain=null){
  const W=Math.max(240,el.clientWidth||400),H=el.clientHeight||190,L=52,R=28,T=20,B=32;
  const eventPoints=origin && P.event?[sets[0].points[preIdx],sets[0].points[preIdx+1]]:[];
  if(domain)sets=sets.map(s=>({...s,points:s.points.filter(p=>p.x>=domain[0]-1e-10 && p.x<=domain[1]+1e-10)}));
  let x0=Infinity,x1=-Infinity,y0=Infinity,y1=-Infinity;
  sets.forEach(s=>s.points.forEach(p=>{x0=Math.min(x0,p.x);x1=Math.max(x1,p.x);y0=Math.min(y0,p.y);y1=Math.max(y1,p.y);}));
  if(!Number.isFinite(x0)){el.innerHTML='';return;}
  if(domain)[x0,x1]=domain;
  const timeTrace=el.id==='liveChart'||el.id==='bendChart';
  if(x0===x1){x1=x0+1;}const pad=Math.max((y1-y0)*.08,Math.abs(y0)*1e-4,1e-8);
  if(timeTrace && y0>=0){y0=Math.max(0,y0-pad);y1=y1===0?1:y1+pad;}else{y0-=pad;y1+=pad;}
  const X=x=>L+(x-x0)/(x1-x0)*(W-L-R),Y=y=>H-B-(y-y0)/(y1-y0)*(H-B-T);
  const txt=(x,y,s,anchor='start')=>'<text x="'+x+'" y="'+y+'" text-anchor="'+anchor+'" font-size="11" fill="#556971">'+safe(s)+'</text>';
  let g=txt(3,13,unit)+txt(W-R,H-1,xUnit,'end');
  const digits=timeTrace && staticStart && y1-y0<.01*Math.abs(y1)?5:3;
  for(let i=0;i<=3;i++){const y=y0+(y1-y0)*i/3;g+='<path d="M'+L+' '+Y(y)+'H'+(W-R)+'" stroke="#dce5e4"/>'+txt(L-5,Y(y)+3,Number(y.toPrecision(digits)),'end');}
  if(timeTrace){
    for(const [x,label] of timeTicks(x0,x1,W-L-R))g+='<path d="M'+X(x)+' '+T+'V'+(H-B)+'" stroke="#edf1f2"/>'+txt(X(x),H-16,label,'middle');
  }else for(let i=0;i<=3;i++){const x=x0+(x1-x0)*i/3;g+=txt(X(x),H-16,Number(x.toPrecision(3)),'middle');}
  sets.forEach((s,i)=>{const color=s.color||colors[i%3],d=s.points.map((p,j)=>(j?'L':'M')+X(p.x).toFixed(2)+','+Y(p.y).toFixed(2)).join('');g+='<path d="'+d+'" fill="none" stroke="'+color+'" stroke-width="2" '+(i===1?'stroke-dasharray="6 3"':'')+'/>';if(s.points.length===1){const p=s.points[0];g+='<circle cx="'+X(p.x)+'" cy="'+Y(p.y)+'" r="3" fill="'+color+'"/>';}});
  if(now!==null)g+='<path d="M'+X(now)+' '+T+'V'+(H-B)+'" stroke="#495565" stroke-dasharray="2 3"/>';
  if(timeTrace && P.releaseMarks)P.releaseMarks.forEach((m,i)=>{
    if(xTime(m.t)<x0||xTime(m.t)>x1)return;
    const x=X(xTime(m.t));g+='<path d="M'+x+' '+T+'V'+(H-B)+'" stroke="#876a99" stroke-dasharray="4 3"/>'+txt(x,13,'放 '+(i+1),i?'middle':'start');
  });
  if(origin && timeTrace && x0<=0 && x1>=0){
    g+='<path d="M'+X(0)+' '+T+'V'+(H-B)+'" stroke="#876a99" stroke-dasharray="4 3"/>'+txt(X(0),13,P.event?'拆合 0 ms':'对照 0 ms','middle');
    const color=sets[0].color||colors[0];
    eventPoints.forEach((p,j)=>{g+='<circle cx="'+X(0)+'" cy="'+Y(p.y)+'" r="3.5" fill="'+(j?color:'white')+'" stroke="'+color+'"/>';});
  }
  el.setAttribute('viewBox','0 0 '+W+' '+H);el.innerHTML=g;
  el.plotTime=e=>x0+((e.clientX-el.getBoundingClientRect().left)*W/el.clientWidth-L)/(W-L-R)*(x1-x0);
}
function legend(sets){return sets.map((s,i)=>'<span><i style="border-color:'+(s.color||colors[i%3])+';border-top-style:'+(i===1?'dashed':'solid')+'"></i>'+safe(s.name)+'</span>').join(' ');}
function nearest(t){let idx=0;for(let i=1;i<frames.length;i++)if(Math.abs(frames[i].time-t)<Math.abs(frames[idx].time-t))idx=i;return idx;}
function chart(parent,id,title,sets,unit,xUnit){
  let el=$(id);
  if(!el){const item=document.createElement('div');item.className='chart';item.innerHTML='<h3>'+safe(title)+'</h3><svg id="'+id+'"></svg><div class="legend"></div>';parent.append(item);el=$(id);}
  plot(el,sets,unit,xUnit);el.nextElementSibling.innerHTML=legend(sets);
}
function secondary(){
  if($('arc').open){const f=seriesFrom(currentLine(),currentEdges());
    for(const [key,title,unit] of [['tension','张力','N'],['strain','轴向应变','无量纲'],['curvature','曲率','1/m'],['bending_force','弯曲力','N'],['contact_force','接触力','N'],['speed','节点速度','m/s'],['length_error','当前长度减参考长度','m']]){
      const sets=[series('本帧',f[key])];if(key==='tension'&&DATA.still_water_overlay.length)sets.push(series('静水解析值',DATA.still_water_overlay));
      chart($('arcPlots'),'chart_'+key,title,sets,unit,'弧长 (m)');}}
  if($('payoutHistorySection').open){for(const [id,title,unit,keys] of [
    ['payout_tension','缆口与邻边张力','N',[['首边','edge0_tension'],['第二边','edge1_tension'],['全缆最大','max_tension']]],
    ['payout_length','水中参考长度与首边长度','m',[['水中参考长度','deployed_length'],['首边','first_edge_rest_length']]],
    ['payout_nodes','活动节点数','个',[['节点','node_count']]],['payout_events','拓扑事件','次',[['释放','release_count'],['回收','retrieval_count']]]]){
    chart($('payoutPlots'),'chart_'+id,title,keys.map(([n,k])=>series(n,PAYOUT_POINTS.map(p=>point(xTime(p.time),p[k])))),unit,xLabel);}}
}
let cachedBand=null,liveSets=[];
function readFrame(){
  const i=VIEW.frameIndex,f=frames[i],band=+$('band').value;
  const domain=frameDomain(f.time),extent=domain||[xTime(firstTime),xTime(lastTime)];
  $('timeExtent').textContent=extent.map(v=>Number(v.toFixed(9))).join(' 至 ')+' '+timeUnit;
  if(cachedBand!==band){cachedBand=band;
    liveSets=P.material?[series('本方案',frames.map((f,j)=>point(xTime(f.time),P.material[j][band]))),series('同材料细网格',frames.map((f,j)=>point(xTime(f.time),P.reference[j][band])))]:[series('缆口首边',frames.map(f=>point(xTime(f.time),f.edges[0]?.tension||0)))];
    $('liveLegend').innerHTML=legend(liveSets);}
  plot($('liveChart'),liveSets,'N',xLabel,xTime(f.time),domain);
  const instant=P.event && (i===preIdx||i===preIdx+1)?(i===preIdx?' · 事件前':' · 事件后'):'';
  $('clock').textContent=(origin?'相对事件时间 ':'时间 ')+number(xTime(f.time))+' '+timeUnit+instant;
  $('frameReadout').textContent=HAS_HISTORY?'第 '+(i+1)+' / '+frames.length+' 帧':'末态快照 · 无历史帧';
  const rows=P.material?[['本方案平均张力',number(P.material[i][band])+' N'],['细网格平均张力',number(P.reference[i][band])+' N']]:[['首边张力',number(f.edges[0]?.tension)+' N']];
  const bend=bendSets[$('bendMode').value];
  if(bend){
    plot($('bendChart'),bend,'N',xLabel,xTime(f.time),domain);
    $('bendLegend').innerHTML=legend(bend);
    rows.push([bend[0].name,number(bend[0].points[i].y)+' N']);
  }
  rows.push(['节点数',f.line.length],['末端高程',number(f.line.at(-1)?.z)+' m']);
  if(staticStart && f.time===0 && Array.isArray(s.initialization.support_reaction_N))
    rows.push(['初始支反力大小',number(Math.hypot(...s.initialization.support_reaction_N))+' N']);
  $('metrics').innerHTML=rows.map(([k,v])=>'<div><small>'+k+'</small><strong>'+safe(v)+'</strong></div>').join('');
  $('materialReadout').textContent=P.material?(band?'远段：初始距口 0.25–0.75 m。':('近口段：初始距口 '+(P.action==='merge'?'0.005':'0')+'–0.25 m。'))+'两条曲线跟踪相同材料，取已保存帧。':'缆口读数取当前首条单元，不代表全缆平均张力。';
  if(staticStart && f.time===0 && !P.material)
    $('materialReadout').textContent='首边张力取第一段的轴向内力；支反力还计入固定节点本身承受的外载。';
  $('prev').disabled=i===0;$('next').disabled=i===frames.length-1;
}
function setFrame(index){VIEW.frameIndex=Math.min(frames.length-1,Math.max(0,index));$('frameSlider').value=VIEW.frameIndex;readFrame();render3D();secondary();}
function stopPlayback(){clearTimeout(VIEW.timer);VIEW.playing=false;$('playPause').textContent='播放';}
function startPlayback(){if(!HAS_HISTORY)return;VIEW.playing=true;$('playPause').textContent='暂停';function tick(){VIEW.timer=setTimeout(()=>{setFrame((VIEW.frameIndex+1)%frames.length);tick();},VIEW.frameIndex===frames.length-1?3000:+$('playSpeed').value);}tick();}
const jump=i=>{stopPlayback();setFrame(i);};
function mark(name,idx){const btn=document.createElement('button');btn.textContent=name;btn.onclick=()=>jump(idx);$('marks').append(btn);}
if(origin)mark('−10 ms',0);
if(P.releaseMarks)P.releaseMarks.forEach((m,i)=>mark('释放 '+(i+1),m.index));
if(P.event){mark('事件前',preIdx);mark('事件后',preIdx+1);}
if(P.material){$('traceTitle').textContent='材料段张力对照';$('band').hidden=false;mark('53.5 ms',nearest(origin+.0535));}
if(P.cases){const nav=$('cases');nav.hidden=false;const select=document.createElement('select');P.cases.forEach(c=>select.add(new Option(c.label,c.path,false,c.path===P.self)));
  if(P.freshWindow){const label=document.createElement('label');label.append('释放窗口',select);$('traceNav').append(label);}
  else{select.setAttribute('aria-label','切换对照算例');nav.append('对照算例 ',select);}
  if(P.alternate){const link=document.createElement('a');link.href=P.alternate.path;link.textContent=P.alternate.label;nav.append(link);}
  select.onchange=()=>{location.href=select.value+(P.freshWindow?'':'#t='+frames[VIEW.frameIndex].time+'&post='+(P.event && VIEW.frameIndex===preIdx+1?1:0)+'&band='+$('band').value);};}
const datumOnly=P.material||P.zeroDatumOnly;
$('plane').checked=!datumOnly;$('planeNote').textContent=datumOnly?'零高程面是坐标基准，不是水面。':'z 轴向上';
$('frameSlider').max=frames.length-1;$('frameSlider').disabled=$('playPause').disabled=$('playSpeed').disabled=!HAS_HISTORY;
$('frameSlider').oninput=e=>jump(+e.target.value);$('prev').onclick=()=>jump(VIEW.frameIndex-1);$('next').onclick=()=>jump(VIEW.frameIndex+1);
$('playPause').onclick=()=>VIEW.playing?stopPlayback():startPlayback();$('band').onchange=readFrame;
$('bendMode').onchange=readFrame;
$('timeSpan').onchange=()=>{windowStart=null;readFrame();};
for(const el of [$('liveChart'),$('bendChart')])el.onclick=e=>{if(HAS_HISTORY)jump(nearest(origin+el.plotTime(e)/tm));};
$('payoutHistorySection').hidden=!PAYOUT_POINTS.length;
[$('arc'),$('payoutHistorySection')].forEach(el=>el.ontoggle=secondary);
function preset(){const v=$('camera').value;VIEW.yaw=v==='side'||v==='top'?0:-.75;VIEW.pitch=v==='side'?0:v==='top'?Math.PI/2:.58;VIEW.zoom=1;render3D();}
$('camera').onchange=preset;$('colorMode').onchange=$('plane').onchange=render3D;
const canvas=$('view3d');let drag=null;
canvas.onpointerdown=e=>{canvas.setPointerCapture(e.pointerId);drag=[e.clientX,e.clientY];};canvas.onpointermove=e=>{if(!drag)return;VIEW.yaw+=(e.clientX-drag[0])*.008;VIEW.pitch=Math.max(-Math.PI/2,Math.min(Math.PI/2,VIEW.pitch-(e.clientY-drag[1])*.008));drag=[e.clientX,e.clientY];render3D();};canvas.onpointerup=canvas.onpointercancel=()=>drag=null;
canvas.addEventListener('wheel',e=>{e.preventDefault();VIEW.zoom=Math.max(.2,Math.min(8,VIEW.zoom*Math.exp(-Math.sign(e.deltaY)*.13)));render3D();},{passive:false});
const hash=new URLSearchParams(location.hash.slice(1));let initial=nearest(Number(hash.get('t'))||0);
if(initial===preIdx&&P.event&&hash.get('post')==='1')initial=preIdx+1;if(hash.get('band')==='1')$('band').value='1';
setFrame(initial);window.addEventListener('resize',()=>setFrame(VIEW.frameIndex));window.addEventListener('hashchange',()=>{if(location.hash==='#payoutHistorySection')$('payoutHistorySection').open=true;});
if(location.hash==='#payoutHistorySection')$('payoutHistorySection').open=true;
