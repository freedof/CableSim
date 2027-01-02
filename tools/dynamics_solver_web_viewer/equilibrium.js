// The two editors share a frame-zero view. A response belongs only to the
// mounted form that requested it, never to the main playback or run history.
const EquilibriumView = (() => {
  const num = v => Number(v.toPrecision(6)).toString();
  const sci = v => v === 0 ? "0" : v.toExponential(2);
  function panel(c) {
    if (!isStaticStart(c.initialization?.mode)) return "";
    return '<div class="equilibrium"><button type="button" class="border">'+icon("Activity")+
      '预览静力平衡</button><div role="status" aria-live="polite"></div></div>';
  }
  function chart(points, axis, spatial) {
    const xs=points.map(p=>p[0]), ys=points.map(p=>p[1]);
    let x=Math.min(...xs), y=Math.min(...ys), w=Math.max(...xs)-x, h=Math.max(...ys)-y;
    const width=212, height=92, left=75, bottom=108;
    if (spatial) {
      const scale=Math.max(w/width,h/height) || .01;
      x-=(scale*width-w)/2; y-=(scale*height-h)/2;
      w=scale*width; h=scale*height;
    } else {
      if (!w) { x-=.5; w=1; }
      const range=Math.max(h,Math.abs(y)*.01,1e-6);
      y-=(range-h)/2; h=range;
    }
    const xy=([u,v])=>[left+width*(u-x)/w, bottom-height*(v-y)/h].map(t=>t.toFixed(2));
    const text=(a,b,t,anchor="end")=>'<text x="'+a+'" y="'+b+'" text-anchor="'+anchor+'">'+esc(t)+'</text>';
    const label=v=>Number(v.toPrecision(4));
    const dot=(p,fill)=>{const [a,b]=xy(p);return '<circle cx="'+a+'" cy="'+b+'" r="3.6" fill="'+fill+'"/>';};
    return '<svg viewBox="0 0 308 134" role="img" aria-label="'+esc(axis)+'">'+
      '<path stroke="var(--divider)" stroke-width="1" d="M75 16H287M75 62H287M75 108H287M75 16V108M181 16V108M287 16V108" />'+
      text(69,20,label(y+h))+text(69,66,label(y+h/2))+text(69,111,label(y))+
      text(75,126,label(x),"start")+text(287,126,label(x+w))+
      '<polyline points="'+points.map(p=>xy(p).join(",")).join(" ")+'" fill="none" stroke="var(--accent)" stroke-width="2"/>'+
      dot(points[0],"var(--accent)")+dot(points.at(-1),"#ffae54")+'</svg>';
  }
  function display(box,{stats,positions,tensions,sampling,contact}) {
    const tip=positions.at(-1), origin=positions[0];
    const dx=Math.max(...positions.map(p=>Math.abs(p[1]-origin[1])));
    const dy=Math.max(...positions.map(p=>Math.abs(p[2]-origin[2])));
    const axis=dx>=dy?1:2;
    const plane="XYZ"[axis-1]+"Z";
    const reaction=stats.support_reaction_N;
    const sample=sampling==="point"?"缆口张力":"首边中点张力";
    const xyz=arr=>arr.map(num).join(", ");
    box.innerHTML='<strong class="eqOk">已收敛 · 第 0 帧 · '+stats.iterations+' 次迭代</strong>'+
      summary({"最大残力":sci(stats.max_residual_N)+" N","拖点支反力大小":num(Math.hypot(...reaction))+" N",
        [sample]:num(tensions[0][1])+" N"})+
      '<div class="eqTitle">平衡缆形 · 相对拖点 (m)<select aria-label="缆形投影">'+
      options({XZ:"XZ",YZ:"YZ",XY:"XY"},plane)+'</select></div><div class="eqShape"></div>'+
      '<div class="eqEnds"><span>拖点</span><span>末端</span></div>'+
      '<div class="eqTitle">张力 (N) · 距口材料长度 (m)</div>'+chart(tensions,"轴向张力分布",false)+
      '<details><summary>位置与收敛详情</summary>'+summary({
        "末端 XYZ (m)":xyz(tip.slice(1)),"支反力 XYZ (N)":xyz(reaction),
        ...(contact ? {"触床节点":contact.nodes,"粘着节点":contact.sticking,
          "最大穿透 (mm)":num(contact.penetration_m*1000)} : {}),
        "最大残力点":"#"+stats.worst_dof,"合力误差":sci(stats.balance_error_N)+" N",
        "末轮最大位移":sci(stats.max_update_m)+" m"})+'</details>';
    const select=box.querySelector("select");
    select.onchange=()=>{
      const [a,b]=[...select.value].map(k=>"XYZ".indexOf(k)+1);
      box.querySelector(".eqShape").innerHTML=chart(positions.map(p=>[p[a]-origin[a],p[b]-origin[b]]),
        "平衡缆形 "+select.value,true);
    };
    select.onchange();
  }
  function bind(container, project, current, verify, currentFiles) {
    const root=container.querySelector(".equilibrium");
    if (!root) return;
    const button=root.querySelector("button"), box=root.querySelector('[role="status"]');
    // Manual number edits commit on blur and replace the entire properties pane.
    // Keep the clicked button alive until click, then delegate to the new pane.
    const pending=()=>{
      const field=document.activeElement;
      return container.contains(field) && field.matches("input[data-path]") ? field : null;
    };
    button.onmousedown=e=>{ if (pending()) e.preventDefault(); };
    button.onclick=async()=>{
      if (button.disabled) return;
      const field=pending();
      if (field) {
        if (field.validity.badInput) return field.reportValidity();
        field.blur();
        if (!root.isConnected) return container.querySelector(".equilibrium button")?.click();
      }
      button.disabled=true;
      box.className="";
      box.textContent="正在求解初始平衡…";
      try {
        if (!project || project==="legacy") throw Error("请选择有计算权限的工程。");
        verify();
        const config=structuredClone(current());
        const names=fileKeys(config).map(k=>fileName(config,k));
        const files=Object.fromEntries(names.map(name=>[name,currentFiles()[name]]));
        const result=await api("projects/"+encodeURIComponent(project)+"/equilibrium",{config,files});
        if (!root.isConnected || !box.textContent || JSON.stringify(config)!==JSON.stringify(current()) ||
            names.some(name=>files[name]!==currentFiles()[name])) return;
        display(box,result);
      } catch(e) {
        box.className="problem fail";
        box.textContent=e.message;
      } finally { button.disabled=false; }
    };
  }
  function invalidate(container) {
    const box=container.querySelector('.equilibrium [role="status"]');
    if (box) box.replaceChildren();
  }
  return {panel,bind,invalidate};
})();
