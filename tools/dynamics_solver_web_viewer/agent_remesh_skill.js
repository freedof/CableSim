// One page-local transaction. The server resolves the action but never receives the draft or its files.
const agentRemeshSkill = (() => {
  const id="remesh-cable";
  const matches=text=> !/怎么|如何|什么|能否|是否|不要|不许|取消|[?？]/.test(text) &&
    /(?:均分|均匀划分)(?:成|为|到)?\s*\d+\s*(?:段|个?单元)|(?:重划网格|网格重划).*(?:\d+\s*段|重绑|重新绑定)/.test(text);
  const serialize=JSON.stringify;
  const near=(a,b)=>Number.isFinite(a) && Math.abs(a-b)<=Math.max(1e-12,Math.abs(b)*1e-10);
  const station=s=>fmt(s,9)+" m";

  // Only accept a complete request. An unparsed qualifier could describe a different load.
  function parse(text) {
    const [command,...clauses]=text.replace(/\s+/g,"").replace(/[。.]$/,"").split(/[,，;；]/);
    const core=command.replace(/^(?:请)?(?:帮我)?(?:把|将)?(?:这根|当前)?/,"");
    const m=core.match(/^(?:(\d+(?:\.\d+)?)(?:米|m))?(?:缆索?(?:网格)?|网格)?(?:(?:均分|均匀划分|重划网格|网格重划|重划|等分|细分)(?:成|为|到|至)?|[分切划][成为])(\d+)(?:段|个?单元)$/);
    const h=core.match(/^(?:均匀)?(?:重划网格|网格重划)(?:为|到|至|间距)?(\d+(?:\.\d+)?)(?:米|m)$/);
    if (!m && !h) throw Error("请给出均分段数或最大间距，例如“均分成 40 段，自动重绑载荷”。");
    const request={target:m?{segments:Number(m[2])}:{max_ds_m:Number(h[1])}};
    if (m?.[1]) request.length=Number(m[1]);
    for (const clause of clauses) {
      if (/^(?:并)?(?:自动)?(?:重绑载荷|重新绑定载荷|载荷重绑|保留(?:原有|所有|原)?载荷(?:位置)?)$/.test(clause)) continue;
      const force=clause.match(/^保留(?:缆)?末端向下(\d+(?:\.\d+)?)(?:N|牛顿)的?(?:集中力|力|点力)$/i);
      const spring=clause.match(/^弹簧(?:仍)?(?:绑在|绑定|保留在)(?:距拖点)?(?:原长|材料位置)?(\d+(?:\.\d+)?)(?:m|米)处?$/);
      if (force && request.force==null) request.force=Number(force[1]);
      else if (spring && request.spring==null) request.spring=Number(spring[1]);
      else throw Error("尚不能确认这项附加要求：“"+clause+"”。请核实后再预览，未修改草稿。");
    }
    return request;
  }

  function bindings(c,g,request) {
    if (state.remesh) verifyMeshInfo(c,state.remesh);
    const choices=meshBindings(c,state.remesh?.bindings), inferred=[];
    const forces=c.loads?.nodal_forces || [], springs=c.loads?.spring_dampers || [];
    if (request.length!=null && !near(request.length,g.length)) throw Error("描述的缆长与当前草稿不符。");
    if (request.force!=null) {
      if (forces.length!==1) throw Error("集中力不唯一或不存在，无法确定所指载荷。");
      const f=forces[0];
      if (f.node!==g.count || serialize(f.force)!==serialize([0,0,-request.force]) || request.force<=0)
        throw Error("末端集中力的节点、方向或基值不符。重划不会修改力值。");
    }
    if (request.spring!=null) {
      if (springs.length!==1) throw Error("弹簧不唯一或不存在，无法确定所指弹簧。");
      if (!near(g.station(springs[0].node),request.spring)) throw Error("弹簧原长位置与描述不符。");
    }
    for (const {key,node} of meshPointLoads(c)) {
      if (!Number.isSafeInteger(node) || node<0 || node>g.count) throw Error("原载荷节点超出网格范围。");
      if (choices[key]) continue;
      const kind=node===0?"head":node===g.count?"tip":"material";
      choices[key]={kind,s:g.station(node)};
      inferred.push(key);
    }
    return {choices,inferred};
  }

  function verify(c,next,choices,target) {
    const before=geometryOf(c), after=geometryOf(next.c);
    if (!near(after.length,before.length)) throw Error("重划会改变原长，请改用手动重划核对几何。");
    verifyMeshInfo(next.c,next.mesh);
    // Reconstruct the only permitted configuration differences from the old input.
    const expected=structuredClone(c);
    expected.geometry=next.c.geometry;
    const rows=[];
    for (const {key,type,i,node} of meshPointLoads(c)) {
      const b=next.mesh.bindings[key], s=before.station(node);
      const name=loadNames[type]+" "+(i+1);
      if (!b || b.kind!==choices[key].kind || !near(after.station(b.node),s) || (b.kind==="node" && node!==b.node))
        throw Error(name+" 的固定编号与原位置冲突，请先手动确认绑定方式。");
      put(expected,key+".node",b.node);
      const item=get(c,key);
      const label=type==="nodal_forces"?"基值 ("+item.force.join(", ")+") N":"锚点 ("+item.anchor.join(", ")+") m";
      rows.push({name,key,detail:label,kind:bindingNames[b.kind],s,node,to:b.node});
    }
    if (serialize(expected)!==serialize(next.c)) throw Error("除网格和载荷节点外还有其他参数变化，已停止。");
    if (state.geometryRef && (next.ref?.version_id!==state.geometryRef.version_id || next.ref?.sha256!==state.geometryRef.sha256))
      throw Error("原几何版本已改变。");
    let uneven=false;
    for (let i=1;i<=after.count;i++) {
      const h=after.station(i)-after.station(i-1);
      if (!near(h,after.length/after.count)) uneven=true;
    }
    const conflict=!!target.segments && (after.count!==target.segments || uneven);
    return {before,after,rows,conflict,uneven};
  }

  function show(host,step,report,inferred,target) {
    const {before,after,rows,conflict,uneven}=report, {candidate,action}=step, c=candidate.c;
    const breaks=[...new Set([...(candidate.mesh.policy.breaks || []),...(c.line?.sections || []).slice(0,-1).map(r=>r.end)])];
    const bands=(c.loads?.distributed_forces || []).map((b,i)=>"分布力 "+(i+1)+" · "+
      (b.reference==="material"?"材料固定":"距口固定")+" · "+station(b.s0)+" 至 "+station(b.s1)+" · ("+b.force_per_length.join(", ")+") N/m");
    const notes=[...bands,...candidate.notes.filter(t=>t.startsWith("注意："))];
    if (breaks.length) notes.unshift("保留分界："+breaks.map(station).join("、"));
    if (state.geometryRef) notes.unshift("几何："+sourceLabel(state.geometryRef));
    const checks=[];
    if (inferred.length) checks.push(["meshAcceptBindings","确认标为“建议”的绑定按当前原长位置保留"]);
    if (conflict) checks.push(["meshAcceptCount","接受实际 "+after.count+" 段"+(uneven?"非等长":"")+"方案，保留原有分界和载荷位置"]);
    const offset=breaks.find(s=>!near(s,Math.round(s/action.args.ds)*action.args.ds));
    const cause=offset==null?"当前几何、分界及载荷约束":"保留 "+station(offset)+" 分界";
    host.innerHTML='<div class="skillFooter"><strong>'+before.count+' → '+after.count+' 个单元 · '+(uneven?"非等长":"等长")+
      '</strong><span>原长 '+esc(station(before.length))+' · 目标间距 '+esc(station(action.args.ds))+'</span></div>'+
      (conflict?'<p class="meshConflict">无法同时满足均分 '+target.segments+' 段和'+esc(cause)+'。</p>':'')+
      (rows.length?'<div class="meshMap">'+rows.map(r=>'<div><span>'+esc(r.name)+'<small>'+esc(r.detail)+'</small></span>'+
        '<span>'+esc(r.kind)+(inferred.includes(r.key)?' · 建议':'')+'<small>'+esc(station(r.s))+'</small></span>'+
        '<strong>#'+r.node+' → #'+r.to+'</strong></div>').join("")+'</div>':'')+
      notes.map(t=>'<div>'+esc(t)+'</div>').join("")+
      '<small>材料、载荷参数、时间函数及附件均未变更 · 输入校验无错误</small>'+
      '<details><summary>查看配置差异</summary><div></div></details>'+
      checks.map(([key,label])=>'<label class="meshConsent"><input type="checkbox" id="'+key+'">'+esc(label)+'</label>').join("")+
      '<div class="skillFooter"><small>仅修改当前草稿，不保存、不计算</small>'+
      '<button type="button" data-do="close">取消</button>'+
      '<button type="button" id="meshSkillApply" class="primary"><i data-lucide="Check"></i>确认应用到草稿</button></div>';
    const details=host.querySelector("details"), previous=state.draft;
    details.ontoggle=()=>{
      if (!details.open || details.lastElementChild.childElementCount) return;
      const changes=inputChanges(previous,c);
      details.lastElementChild.innerHTML=diffRows(changes);
    };
    icons();
    const approve=$("meshSkillApply"), accepted=()=>checks.every(([key])=>host.querySelector("#"+key)?.checked);
    for (const [key] of checks) $(key).onchange=()=>{approve.disabled=!accepted();};
    approve.disabled=!accepted();
    return {approve,accepted};
  }

  function mount(host,item,active,onApplied) {
    host.innerHTML='<div class="meshTarget"><select id="meshSkillMode" aria-label="目标类型"><option value="segments">均分段数</option>'+
      '<option value="max_ds_m">最大间距 (m)</option></select><input type="number" step="any" min="0" aria-label="重划目标" id="meshSkillValue">'+
      '<button type="button" class="primary" id="meshSkillPreview"><i data-lucide="List"></i>预览重划</button></div>'+
      '<div id="meshSkillReport" role="status"></div>';
    const report=$("meshSkillReport"), mode=$("meshSkillMode"), value=$("meshSkillValue"), preview=$("meshSkillPreview");
    let ticket=0, request={};
    function invalidate() {
      ++ticket;
      report.replaceChildren();
      preview.disabled=false;
    }
    mode.onchange=()=>{value.value="";invalidate();};
    value.oninput=invalidate;
    icons();
    async function build(text) {
      invalidate();
      const n=ticket;
      const valid=()=>n===ticket && report.isConnected && active();
      try {
        agentModeling.context("mesh");
        if (!state.projectId || !state.meshRebinding || !canRemesh(state.draft))
          throw Error("请在工程中打开固定拖点、定长直线单元的草稿。");
        if (text) {
          request=typeof text==="string" ? parse(text) : text;
          mode.value=Object.keys(request.target)[0];
          value.value=request.target[mode.value];
        }
        const target={[mode.value]:value.valueAsNumber};
        if (!value.value || !value.validity.valid || !(value.valueAsNumber>0)) throw Error("请输入正的段数或最大间距。");
        const original=snapshot(), epoch=draftEpoch, history=state.history, originalText=serialize(original);
        const {projectId:project,caseId:cid,revision_id:rev,name}=state, g=geometryOf(original.draft);
        const {choices,inferred}=bindings(original.draft,g,request);
        const data={project,case_id:cid??null,revision_id:rev??null,id,version:item.version,
          workflow_version:item.workflow_version,digest:item.digest,target,length_m:g.length};
        const guard=()=>{
          if (!valid() || state.busy || state.monitor || state.result || epoch!==draftEpoch || history!==state.history ||
              !state.meshRebinding ||
              project!==state.projectId || cid!==state.caseId || rev!==state.revision_id || name!==state.name ||
              original.draft!==state.draft || original.files!==state.files || serialize(snapshot())!==originalText ||
              value.valueAsNumber!==target[mode.value]) throw Error("工况、草稿或附件已变化，请重新预览。");
        };
        preview.disabled=true;
        report.textContent="正在核对工程权限、网格与载荷…";
        const resolve=()=>api("agent/skills/draft-preview",data);
        const permit=await resolve();
        guard();
        const action=permit.action;
        if (action.id!=="mesh.remesh" || action.version!==1 || permit.digest!==item.digest) throw Error("请重新加载技能目录。");
        const candidate=await agentModeling.preview({...action,args:{...action.args,bindings:choices}});
        guard();
        const result=verify(original.draft,candidate,choices,target);
        const approved=serialize({...original,draft:candidate.c,geometryRef:candidate.ref,remesh:candidate.mesh});
        const {approve,accepted}=show(report,{action,candidate},result,inferred,target);
        let used=false;
        approve.onclick=async()=>{
          if (used || !valid() || !accepted()) return;
          used=true;
          approve.disabled=true;
          preview.disabled=true;
          try {
            guard();
            const fresh=await resolve();
            guard();
            if (!accepted() || serialize(fresh)!==serialize(permit)) throw Error("工程授权或版本已变，请重新预览。");
            const backup={...original,history:[...history],redo:state.redo};
            try {
              commit(candidate.c,original.files,original.plan,candidate.ref,candidate.mesh);
              if (serialize(snapshot())!==approved) throw Error("草稿回读与预览不符。");
            } catch (e) {
              restore(backup);
              throw e;
            }
            ++ticket;
            closeDialog();
            const message="网格重划 "+g.count+" → "+result.after.count+" 段，已核对 "+result.rows.length+
              " 项节点载荷。仅更新草稿，可撤销，未保存或计算。";
            toast(message,true);
            onApplied?.(message,"draft");
          } catch(e) {
            if (valid()) { report.textContent=e.message; preview.disabled=false; }
          }
        };
        return "待确认："+name+" · "+g.count+" → "+result.after.count+" 段。仅预览，尚未修改草稿。";
      } catch(e) {
        if (valid()) report.textContent=e.message;
        return e.message;
      } finally { if (valid()) preview.disabled=false; }
    }
    preview.onclick=()=>build("");
    return build;
  }
  async function previewDraft(action,target) {
    const c=state.draft;
    if (!c || !state.meshRebinding || !canRemesh(c)) throw Error("重划技能要求固定拖点、定长直线单元。");
    const {choices,inferred}=bindings(c,geometryOf(c),{});
    const next=await agentModeling.preview({...action,args:{...action.args,bindings:choices}});
    const result=verify(c,next,choices,target);
    if (result.conflict) throw Error("均分段数与载荷或分段分界冲突，请核对网格或改用最大间距。");
    if (inferred.length) next.notes.push("按原位置推断 "+inferred.length+" 项绑定，请核对上方节点变化。");
    return next;
  }
  return {id,matches,mount,previewDraft};
})();
