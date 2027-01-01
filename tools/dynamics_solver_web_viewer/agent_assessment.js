// All readings and decisions come from the backend. This panel only selects a scope.
const agentAssessment = (() => {
  const sampling = {saved_frames:"保存帧",accepted_steps:"每个接受步",steps_and_merges:"每个接受步及合边前"};
  const axes = {same:"相同输入",ds:"网格由粗到细",dt:"时间步由大到小",current:"均匀来流速度"};
  const tools = {review_tension:"张力核对", review_shape:"缆形",review_displacement:"节点位移",
    review_energy:"能量收支",review_mesh:"网格收敛性"};
  const quantities = {tip_z:"末端 Z",min_z:"最低点 Z",fairlead_tension:"缆口张力"};
  const unit = q=>q==="fairlead_tension"?"N":"m";
  const number = n => Number(n.toPrecision(7)).toString();
  const xyz = v=>"("+v.map(number).join(", ")+") m";
  const options = map => Object.entries(map).map(([k,v])=>'<option value="'+k+'">'+v+'</option>').join("");

  function values(r,q) {
    if (r.missing) return '<span class="notice">'+esc(r.missing)+'</span>';
    const small = s=>'<small>'+esc(s)+'</small>';
    const main = s=>'<strong>'+esc(s)+'</strong>';
    if (q.tool==="review_shape") return main("最低 Z "+number(r.min_z_m)+" m")+
      small("距末端 "+number(r.min_from_tip_m)+" m · "+r.points+(r.sampled?" 个采样点":" 个节点"))+
      small("缆口 "+xyz(r.inlet_m))+small("末端 "+xyz(r.tip_m))+
      small("折线长 "+number(r.polyline_m)+" m · 参考长 "+number(r.reference_m)+" m")+
      (r.max_gap_m!=null?small("与前档最大距离 "+number(r.max_gap_m)+" m，距末端 "+number(r.gap_from_tip_m)+
        " m · 均方根 "+number(r.rms_gap_m)+" m"):"");
    if (q.tool==="review_displacement") return main("净位移大小 "+number(r.net_m)+" m")+
      small("距末端 "+number(r.material_from_tip_m)+" m · 位移 XYZ "+xyz(r.vector_m))+
      small("起点 "+xyz(r.start_m))+small("终点 "+xyz(r.end_m))+
      (r.vertical ? small(r.vertical.points.map(p=>p.time_s+" s: "+number(p.z_m)+" m").join(" · "))+
        small("相邻保存帧 Z：上升 "+r.vertical.up_steps+" · 下降 "+r.vertical.down_steps+" · 不变 "+r.vertical.flat_steps) : "")+
      small("最大 "+number(r.peak_m)+" m · "+r.at_s+" s · "+r.samples+" 帧，空间插值 "+r.interpolated+" 帧")+
      (r.delta_net_m!=null?small("净位移大小较前档 "+number(r.delta_net_m)+" m"):"");
    if (q.tool==="review_energy") return main("期末残差 "+number(r.residual_J)+" J")+
      (r.detailed?small("储能 "+number(r.start_J)+" → "+number(r.end_J)+" J")+
        small("储能变化 "+number(r.change_J)+" J · 净外功 "+number(r.net_work_J)+" J")+
        small(r.relative_pct==null?"归一化分母为零":"期末相对残差 "+number(r.relative_pct)+"%"):small("仅有已记录残差"))+
      small("最大绝对残差 "+number(r.max_abs_residual_J)+" J · "+r.at_s+" s · "+r.samples+" 帧")+
      (r.delta_residual_J!=null?small("期末残差较前档 "+number(r.delta_residual_J)+" J"):"");
    if (q.tool==="review_mesh") return main(quantities[q.quantity]+" "+number(r.value)+" "+unit(q.quantity))+
      (r.delta!=null?small("较前一档 "+number(r.delta)+" "+unit(q.quantity)):"");
    return main(number(r.peak_N)+" N")+" · "+esc(r.at_s)+" s"+
      (r.line_length_m!=null?small("缆长 "+r.line_length_m+" m"):"")+
      (r.end_tip_z_m!=null?small("窗口结束时末端 Z "+number(r.end_tip_z_m)+" m"):"")+
      (r.source==="before_merge"?" · 合边前":"")+(r.boundary?" · 窗口边界":"")+
      small(r.samples+" 个样本"+(r.extra_merges?"，另加 "+r.extra_merges+" 个合边前值":"")+
        (r.delta_N!=null?" · 较前一档 "+number(r.delta_N)+" N，峰时差 "+number(r.lag_s)+" s":""));
  }

  function report({query:q,runs,checks,refinement:f},origins=[]) {
    const where = q.material_interval_m ? "距末端 "+q.material_interval_m.join(" 至 ")+" m · 区间平均" : "缆口";
    return '<div class="reviewSummary">'+esc([tools[q.tool]||tools.review_tension,
      (!q.tool||q.tool==="review_tension")&&where, q.start_node!=null&&"首组起始节点 #"+q.start_node,
      q.material_from_tip_m!=null&&"距末端 "+q.material_from_tip_m+" m",
      (q.window_s?q.window_s.join(" 至 "):q.time_s)+" s",sampling[q.sampling],quantities[q.quantity],
      q.tolerance!=null && (q.tool==="review_energy"?"最大绝对残差 ≤ "+q.tolerance+" J":"最细两档差 ≤ "+q.tolerance+" "+unit(q.quantity)),
      runs.length>1 && (q.axis==="overview"?"历史与当前":axes[q.axis]), q.peak_limit_N!=null && "峰值 ≤ "+q.peak_limit_N+" N",
      q.difference_limit_N!=null && "相邻峰差 ≤ "+q.difference_limit_N+" N"].filter(Boolean).join(" · "))+'</div>'+
      runs.map((r,i)=>'<div class="reviewReading"><b>'+esc(r.alias)+'</b><div>'+
        (origins[i]?'<small>'+esc(origins[i])+'</small>':"")+
        values(r,q)+
        '<small>'+esc([r.ds_m!=null && "网格 "+r.ds_m+" m",r.dt_s!=null && "步长 "+r.dt_s+" s",
          r.velocity_m_s && "来流 ("+r.velocity_m_s.join(", ")+") m/s","末帧 "+r.final_s+" s"].filter(Boolean).join(" · "))+'</small>'+
        (r.length_delta_m!=null?'<small>末帧参考长度 '+number(r.final_reference_m)+' m · 与指令差 '+number(r.length_delta_m)+' m</small>':"")+
        '</div></div>').join("")+
      (f?'<div class="reviewSummary">加密比 '+number(f.ratio)+' · 观测阶 '+number(f.order)+
        ' · 外推值 '+number(f.extrapolated)+' '+unit(q.quantity)+' · 最细档估计偏差 '+number(f.estimate)+' '+unit(q.quantity)+'</div>':"")+
      checks.map(c=>'<div class="reviewCheck"><b>'+esc(c.item)+'</b><span class="'+
        (c.status==="通过"?"verified":c.status==="未通过"?"notice":"")+'">'+esc(c.status)+
        '</span><small>'+esc(c.reason)+'</small></div>').join("");
  }

  function open(items, select) {
    const project=state.projectId, runs=items.map(i=>i.ref), pair=runs.length>1;
    const field=(label,id,value="")=>'<label>'+label+'<input type="number" min="0" step="any" id="rv'+id+'" value="'+value+'"></label>';
    dialog("结果分析",'<section id="reviewPanel" class="refCase">'+items.map((item,i)=>
      '<div class="reviewOrigin">@'+(i+1)+' · '+esc(item.name)+' · 运行 '+esc(short(item.ref.run_id))+'</div>').join("")+
      '<details id="rvConditions" open><summary>核对条件</summary><div class="reviewFields">'+
      '<label>分析项目<select id="rvTool">'+options(tools)+'</select></label>'+
      '<label>对比物理量<select id="rvQuantity">'+options(quantities)+'</select></label>'+
      '<label>跟踪位置<select id="rvTrack"><option value="material_from_tip_m">距末端的材料位置</option><option value="start_node">首组起始帧节点</option></select></label>'+
      field("距末端 (m)","Station",0)+field("起始节点编号（从 0 起）","Node",0)+
      field("保存时刻 (s)","At",items[0].facts.window_s[1])+
      '<label><span id="rvTolLabel"></span><input id="rvTolerance" type="number" min="0" step="any"></label>'+
      '<label>采样方式<select id="rvSampling">'+options(sampling)+'</select></label>'+
      '<label>读取位置<select id="rvLocation"><option value="inlet">缆口</option><option value="band">材料区间平均</option></select></label>'+
      field("起始时间 (s)","Start",items[0].facts.window_s[0])+field("结束时间 (s)","End",items[0].facts.window_s[1])+
      field("距末端起点 (m)","From")+field("距末端终点 (m)","To")+
      (pair?'<label>对照条件<select id="rvAxis">'+options(axes)+'</select></label>':"")+
      field("张力上限 (N，可选)","Limit")+(pair?field("相邻峰差上限 (N，可选)","Diff"):"")+
      '</div></details><div class="refActions"><button id="rvRead" class="primary"><i data-lucide="ChartNoAxesCombined"></i>核对</button>'+
      '<button id="rvUse" class="border" hidden>用于问答</button></div><div id="rvResult" aria-live="polite"></div></section>');
    const root=$("reviewPanel"), result=$("rvResult"), button=$("rvRead"), use=$("rvUse");
    if (!pair) $("rvTool").querySelector('[value="review_mesh"]').disabled=true;
    $("rvNode").step="1";
    const show=(key,on)=>{$("rv"+key).parentElement.hidden=!on;};
    const resetTolerance=()=>{$("rvTolerance").value="";};
    $("rvTool").oninput=$("rvQuantity").oninput=resetTolerance;
    let ticket=0;
    function changed() {
      ++ticket;
      button.disabled=false;
      use.hidden=true;
      result.replaceChildren();
      const name=$("rvTool").value, tension=name==="review_tension", mesh=name==="review_mesh";
      const band=tension && $("rvLocation").value==="band", motion=name==="review_displacement";
      const single=mesh || name==="review_shape";
      show("At",single);
      show("Start",!single);
      show("End",!single);
      show("Quantity",mesh);
      show("Track",motion);
      show("Node",motion && $("rvTrack").value==="start_node");
      show("Station",motion && $("rvTrack").value==="material_from_tip_m");
      show("Tolerance",mesh || name==="review_energy");
      $("rvTolLabel").textContent=mesh?"最细两档绝对差上限 ("+unit($("rvQuantity").value)+"，可选)":"最大绝对残差上限 (J，可选)";
      for (const key of ["Sampling","Location","Limit"]) show(key,tension);
      if (pair) {
        show("Axis",!mesh);
        show("Diff",tension);
      }
      show("From",band);
      show("To",band);
      if (band) $("rvSampling").value="saved_frames";
      $("rvSampling").disabled=band;
    }
    root.oninput=changed;
    changed();
    button.onclick=async ()=>{
      changed();
      const n=ticket, active=()=>root.isConnected && $("dialog").open && n===ticket && state.projectId===project;
      const tool=$("rvTool").value, mesh=tool==="review_mesh";
      const q={tool,sampling:"saved_frames",axis:mesh?"ds":pair?$("rvAxis").value:"same"};
      if (mesh||tool==="review_shape") q.time_s=$("rvAt").valueAsNumber;
      else q.window_s=[$("rvStart").valueAsNumber,$("rvEnd").valueAsNumber];
      if (tool==="review_tension") {
        q.sampling=$("rvSampling").value;
        if ($("rvLocation").value==="band") q.material_interval_m=[$("rvFrom").valueAsNumber,$("rvTo").valueAsNumber];
        if ($("rvLimit").value) q.peak_limit_N=$("rvLimit").valueAsNumber;
        if (pair && $("rvDiff").value) q.difference_limit_N=$("rvDiff").valueAsNumber;
      }
      if (tool==="review_displacement") {
        const key=$("rvTrack").value;
        q[key]=$(key==="start_node"?"rvNode":"rvStation").valueAsNumber;
      }
      if (mesh) q.quantity=$("rvQuantity").value;
      if ((mesh||tool==="review_energy") && $("rvTolerance").value) q.tolerance=$("rvTolerance").valueAsNumber;
      const source={runs,query:q};
      button.disabled=true;
      result.textContent="正在核对已发布的结果…";
      try {
        const {facts,digest}=await api("agent/experience/review",{project,source});
        if (!active()) return;
        result.innerHTML=report(facts);
        $("rvConditions").open=false;
        $("body").scrollTop=0;
        use.hidden=false;
        use.onclick=()=>{ if (active()) {select({source,digest}); closeDialog();} };
      } catch(e) {
        if (active()) result.textContent=e.message;
      } finally { if (active()) button.disabled=false; }
    };
  }
  return {open, report};
})();
