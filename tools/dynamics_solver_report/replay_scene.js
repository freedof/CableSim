const DATA = JSON.parse(document.getElementById('report-data').textContent);
const HISTORY_FRAMES = DATA.history && DATA.history.available ? DATA.history.frames : [];
const HAS_HISTORY = HISTORY_FRAMES.length > 0;
const PAYOUT_POINTS = DATA.payout_history && DATA.payout_history.available ? DATA.payout_history.points : [];
const VIEW = { frameIndex: 0, yaw: -0.75, pitch: 0.58, zoom: 1.0, playing: false, timer: null };
function fmt(v) { return Number.isFinite(+v) ? Number(v).toPrecision(6) : String(v); }
function activeFrame() { return HAS_HISTORY ? HISTORY_FRAMES[VIEW.frameIndex] : {step: DATA.summary.step_count || 0, time: DATA.summary.final_time || 0, line: DATA.line, edges: DATA.edges, summary: DATA.summary}; }
function currentLine() { return activeFrame().line || DATA.line; }
function currentEdges() { return activeFrame().edges || DATA.edges; }
function minmax(values) { let mn = Infinity, mx = -Infinity; for (const v of values) { if (Number.isFinite(+v)) { mn = Math.min(mn, +v); mx = Math.max(mx, +v); } } if (!Number.isFinite(mn) || !Number.isFinite(mx)) return [0, 1]; if (Math.abs(mx - mn) < 1e-12) return [mn - 0.5, mx + 0.5]; return [mn, mx]; }
function colorRamp(t) { t = Math.max(0, Math.min(1, t)); const r = Math.round(40 + 210*t); const g = Math.round(90 + 90*(1-Math.abs(t-0.5)*2)); const b = Math.round(190 - 150*t); return 'rgb(' + r + ',' + g + ',' + b + ')'; }
function vectorNorm(row) { return Math.hypot(+row.vx || 0, +row.vy || 0, +row.vz || 0); }
function bendingNorm(row) { if (Number.isFinite(+row.bending_force)) return +row.bending_force; return Math.hypot(+row.bending_fx || 0, +row.bending_fy || 0, +row.bending_fz || 0); }
function contactNorm(row) { if (Number.isFinite(+row.contact_force)) return +row.contact_force; return Math.hypot(+row.contact_fx || 0, +row.contact_fy || 0, +row.contact_fz || 0); }
function seriesFrom(line, edges) { return { speed: line.map(r => ({x:+r.s || 0, y: vectorNorm(r)})), curvature: line.map(r => ({x:+r.s || 0, y:+r.curvature || 0})), bending_force: line.map(r => ({x:+r.s || 0, y:bendingNorm(r)})), contact_force: line.map(r => ({x:+r.s || 0, y:contactNorm(r)})), tension: edges.map(e => ({x:+e.s_mid || 0, y:+e.tension || 0})), strain: edges.map(e => ({x:+e.s_mid || 0, y:+e.strain || 0})), length_error: edges.map(e => ({x:+e.s_mid || 0, y:(+e.length || 0)-(+e.rest_length || 0)})) }; }
function render3D() { const canvas = document.getElementById('view3d');
  const ctx = canvas.getContext('2d');
  const lineRows = currentLine();
  const nodes = lineRows.map(r => ({x:+r.x || 0, y:+r.y || 0, z:+r.z || 0, curvature:+r.curvature || 0, contact_force:contactNorm(r)}));
  const edges = currentEdges(); if (!nodes.length) return;
  const rect=canvas.getBoundingClientRect();
  const ratio=Math.min(window.devicePixelRatio||1,2);
  const w=Math.max(1,Math.round(rect.width*ratio)),h=Math.max(1,Math.round(rect.height*ratio)); if(canvas.width!==w||canvas.height!==h){canvas.width=w;canvas.height=h;} ctx.setTransform(ratio,0,0,ratio,0,0);
  const boundary = DATA.boundary_info || {tow_point:[0,0,0], fixed_nodes:[], current_velocity:[0,0,0]};
  const xs = nodes.map(p=>p.x), ys = nodes.map(p=>p.y), zs = nodes.map(p=>p.z);
  const local=document.getElementById('camera').value==='inlet';
  const box=local ? inletBounds(lineRows) : sceneBox;
  const {center,span}=box; function project(p) { let x=p.x-center.x, y=p.y-center.y, z=p.z-center.z;
  const cy=Math.cos(VIEW.yaw), sy=Math.sin(VIEW.yaw), cp=Math.cos(VIEW.pitch), sp=Math.sin(VIEW.pitch);
  const x1=cy*x-sy*y;
  const y1=sy*x+cy*y;
  const screenY=z*cp+y1*sp;
  const depth=y1*cp-z*sp;
  const scale=Math.min(rect.width, rect.height)*0.72/span*VIEW.zoom; return {x:rect.width/2+x1*scale, y:rect.height/2-screenY*scale, depth:depth}; }
  function arrow(a,b,color,label) { const pa=project(a), pb=project(b);
  const dx=pb.x-pa.x, dy=pb.y-pa.y, len=Math.max(Math.hypot(dx,dy),1e-9), ux=dx/len, uy=dy/len; ctx.strokeStyle=color; ctx.fillStyle=color; ctx.lineWidth=2.5; ctx.beginPath(); ctx.moveTo(pa.x,pa.y); ctx.lineTo(pb.x,pb.y); ctx.stroke(); ctx.beginPath(); ctx.moveTo(pb.x,pb.y); ctx.lineTo(pb.x-12*ux+6*uy,pb.y-12*uy-6*ux); ctx.lineTo(pb.x-12*ux-6*uy,pb.y-12*uy+6*ux); ctx.closePath(); ctx.fill(); if(label) ctx.fillText(label,pb.x+8,pb.y+4); }
  function edgeColorValue(edge, mode) { if (mode === 'strain') return +edge.strain || 0; if (mode === 'contact') { const ni = nodes[+edge.node_i] || {contact_force:0};
  const nj = nodes[+edge.node_j] || {contact_force:0}; return 0.5 * ((+ni.contact_force || 0) + (+nj.contact_force || 0)); } if (mode === 'curvature') { const ni = nodes[+edge.node_i] || {curvature:0};
  const nj = nodes[+edge.node_j] || {curvature:0}; return 0.5 * ((+ni.curvature || 0) + (+nj.curvature || 0)); } return +edge.tension || 0; }
  function drawPlane(z,color,stroke,label){ const xMin=Math.min(...xs)-span*0.08, xMax=Math.max(...xs)+span*0.08;
  const yWidth=Math.max(Math.max(...ys)-Math.min(...ys), span*0.9);
  const yMin=center.y-yWidth*0.5, yMax=center.y+yWidth*0.5;
  const corners=[{x:xMin,y:yMin,z:z},{x:xMax,y:yMin,z:z},{x:xMax,y:yMax,z:z},{x:xMin,y:yMax,z:z}].map(project); ctx.save(); ctx.fillStyle=color; ctx.strokeStyle=stroke; ctx.lineWidth=1.5; ctx.beginPath(); ctx.moveTo(corners[0].x,corners[0].y); for(let i=1;i<corners.length;i++) ctx.lineTo(corners[i].x,corners[i].y); ctx.closePath(); ctx.fill(); ctx.stroke();
  const text=project({x:xMin,y:yMax,z:z}); ctx.fillStyle=stroke; ctx.font='13px system-ui'; ctx.fillText(label, text.x+6, text.y-6); ctx.restore(); }
  function drawSeaSurface() { drawPlane(0,'rgba(14,165,233,0.10)','rgba(2,132,199,0.55)','零高程参考面 z=0'); }
  function drawSeabedSurface(){ const seabed=boundary.seabed||{}; if(!seabed.enabled) return;
  const grid=seabed.grid||null; if(grid && Array.isArray(grid.points) && grid.points.length){ const projectedGrid=grid.points.map(project); ctx.save(); ctx.strokeStyle='rgba(120,113,108,0.88)'; ctx.fillStyle='rgba(120,113,108,0.12)'; ctx.lineWidth=1.2; for(let iy=0; iy<grid.ny-1; iy++){ for(let ix=0; ix<grid.nx-1; ix++){ const a=projectedGrid[iy*grid.nx+ix], b=projectedGrid[iy*grid.nx+ix+1], c=projectedGrid[(iy+1)*grid.nx+ix+1], d=projectedGrid[(iy+1)*grid.nx+ix]; ctx.beginPath(); ctx.moveTo(a.x,a.y); ctx.lineTo(b.x,b.y); ctx.lineTo(c.x,c.y); ctx.lineTo(d.x,d.y); ctx.closePath(); ctx.fill(); ctx.stroke(); } } const p0=project(grid.points[0]); ctx.fillStyle='rgba(120,113,108,0.95)'; ctx.font='14px Segoe UI'; ctx.fillText('网格海床', p0.x+6, p0.y-6); ctx.restore(); return; } if(seabed.z === null || seabed.z === undefined || !Number.isFinite(+seabed.z)) return; drawPlane(+seabed.z,'rgba(120,113,108,0.16)','rgba(120,113,108,0.85)','海床 z='+fmt(seabed.z)); }
  ctx.clearRect(0,0,canvas.width,canvas.height); ctx.fillStyle='#fff'; ctx.fillRect(0,0,canvas.width,canvas.height); if(document.getElementById('plane').checked) drawSeaSurface(); drawSeabedSurface(); ctx.font='13px system-ui';
  const axisLen=span*0.18; arrow(center,{x:center.x+axisLen,y:center.y,z:center.z},'#b42318','x'); arrow(center,{x:center.x,y:center.y+axisLen,z:center.z},'#027a48','y'); arrow(center,{x:center.x,y:center.y,z:center.z+axisLen},'#175cd3','z');
  const moving=boundary.boundary==='PrescribedMotion', tow=moving ? [nodes[0].x,nodes[0].y,nodes[0].z] : (boundary.tow_point||[0,0,0]), p=project({x:+tow[0],y:+tow[1],z:+tow[2]}); ctx.strokeStyle='#b42318'; ctx.fillStyle='#b42318'; ctx.lineWidth=3; ctx.beginPath(); ctx.arc(p.x,p.y,15,0,Math.PI*2); ctx.stroke(); ctx.beginPath(); ctx.moveTo(p.x-9,p.y); ctx.lineTo(p.x+9,p.y); ctx.moveTo(p.x,p.y-9); ctx.lineTo(p.x,p.y+9); ctx.stroke(); ctx.fillText(moving?'运动导缆口':'导缆口',p.x+18,p.y-10); for (const idx of (boundary.fixed_nodes||[])) { if (!nodes[idx]) continue;
  const q=project(nodes[idx]); ctx.strokeRect(q.x-10,q.y-10,20,20); if(idx!==0)ctx.fillText('约束节点 '+idx,q.x+16,q.y+18); } const cur=boundary.current_velocity||[0,0,0], cn=Math.hypot(+cur[0],+cur[1],+cur[2]); if (cn>1e-12) { const a={x:center.x-span*0.38,y:center.y+span*0.32,z:center.z+span*0.2}; arrow(a,{x:a.x+(+cur[0]/cn)*span*0.28,y:a.y+(+cur[1]/cn)*span*0.28,z:a.z+(+cur[2]/cn)*span*0.28},'#175cd3','来流 '+cn.toPrecision(3)+' m/s'); } const mode=document.getElementById('colorMode').value;
  const vals=edges.map(e => edgeColorValue(e, mode));
  const shared=mode==='tension' && P.tensionScale;
  const mm=shared || (vals.length ? [Math.min(...vals),Math.max(...vals)] : [0,0]);
  document.getElementById('rangeInfo').innerHTML = mode==='none' ? '' : (shared?'统一色标 · ':'本帧色标 · ')+modeLabels[mode]+'：'+number(mm[0])+'<i class="colorbar"></i>'+number(mm[1]);
  const projected=nodes.map(project); for (let i=0;i<edges.length;i++) { const e=edges[i], a=projected[+e.node_i], b=projected[+e.node_j]; if (!a||!b) continue;
  const t=mm[1]===mm[0] ? 0.5 : ((vals[i]-mm[0])/(mm[1]-mm[0])); ctx.strokeStyle = mode==='none' ? '#155eef' : colorRamp(t); ctx.lineWidth=4; ctx.beginPath(); ctx.moveTo(a.x,a.y); ctx.lineTo(b.x,b.y); ctx.stroke(); }
  ctx.fillStyle='#111827'; ctx.font='12px system-ui';
  const markerStride=Math.max(1,Math.ceil(nodes.length/20)); projected.forEach((pt,i)=>{ if(i%markerStride && i!==nodes.length-1 && !nodes[i].contact_force) return; ctx.beginPath(); ctx.arc(pt.x,pt.y,5,0,Math.PI*2); ctx.fill(); if(i && (nodes.length<24 || i===nodes.length-1))ctx.fillText(String(i),pt.x+7,pt.y-7); if((nodes[i].contact_force||0)>0){ ctx.strokeStyle='#ea580c'; ctx.fillStyle='#ea580c'; ctx.lineWidth=2; ctx.beginPath(); ctx.arc(pt.x,pt.y,9,0,Math.PI*2); ctx.stroke(); if(!i || !nodes[i-1].contact_force)ctx.fillText('接触',pt.x+11,pt.y+11); ctx.fillStyle='#111827'; } });
  const p0=projected[0]; ctx.strokeStyle='#b42318'; ctx.lineWidth=2; ctx.beginPath(); ctx.arc(p0.x,p0.y,12,0,Math.PI*2); ctx.stroke(); ctx.fillStyle='#b42318';  }
