// Unapplied controls and file-bound operations stay local. Synced edits use the host's candidate.
const openCodePage = (() => {
  // Describe applied choices only. Never serialize a recipe, library record, curve or pending control.
  function physics(c) {
    const segmented=!!c.line?.sections?.length;
    const material=segmented?"sections":MaterialEditor.matches(c,state.materialRecipe)?"solid":"equivalent";
    const axial=segmented?"by_section":isAxialCurve(c.line?.EA)?"curve":
      Number.isFinite(c.line?.EA)?"constant":"unset";
    const result={material,axial,route:route(c)};
    const mass=c.model?.mass_discretization;
    if (mass==="lumped" || mass==="consistent") result.mass=mass;
    return result;
  }

  function editor(withHints=false) {
    if (state.result || state.monitor || !state.projectId ||
        state.projectId === "legacy") return;
    if (state.modeling) {
      const info={blank:true, missing:Object.keys(state.blankCheck.problems),ready:!!state.blankCheck.config};
      if (withHints) {
        info.physics=physics(MaterialEditor.blankConfig());
        info.defaults=Object.keys(state.modeling.values).filter(k=>state.modeling.sources?.[k]==="default");
        const dt=(state.blankCheck.stepAdvice || (info.ready && timeStepAdvice(state.blankCheck.config)))?.recommended;
        if (Number.isFinite(dt) && dt>0) info.suggested_dt=dt;
      }
      return info;
    }
    if (!state.draft) return;
    try {
      const g = geometryOf(state.draft), counts = {};
      for (const type of ["nodal_forces","distributed_forces","spring_dampers"])
        counts[type] = state.draft.loads?.[type]?.length || 0;
      if (Number.isFinite(g.length) && g.length > 0 && Number.isSafeInteger(g.count) && g.count > 0)
        return {length_m:g.length,elements:g.count,counts,physics:physics(state.draft)};
    } catch { /* Incomplete geometry remains queryable, but cannot be edited here. */ }
  }

  function ensureTarget(v) {
    if (state.monitor || document.querySelector("dialog[open]") ||
        $("props").querySelector('.materialMode[data-pending="true"],.matLibraryBody[aria-busy="true"]'))
      throw Error("请先完成当前页面的操作或材料预览。");
    if (v.page_command.id==="blank.start" || v.page_command.id==="reference.copy") {
      if (v.page_command.id==="reference.copy" && v.project.project_id!==state.projectId)
        throw Error("请重新选择目标工程。");
      if (state.result || unsavedEdits()) throw Error("请先回到建模视图，保存或手动关闭未保存的草稿。");
      return;
    }
    if (!editor() || v.project.project_id !== state.projectId ||
        (v.case?.case_id ?? null) !== (state.caseId || null) ||
        v.base_revision !== (state.revision_id || null))
      throw Error("当前不是提议对应的建模草稿。");
    requireEditable(state.savedEditor);
  }

  const group={geometry:"几何与网格",material:"材料",model:"单元",boundary:"边界",water:"水动力",time:"求解与输出"};
  function progress(check) {
    const pending=Object.keys(check.problems);
    if (check.config) return "参数已齐，可继续核对并生成建模草稿。";
    if (!pending.length) return check.issues.find(i=>i.level==="fail")?.message || "请检查建模输入。";
    const [key,paths]=Object.entries(check.groups).find(([,paths])=>paths.some(k=>pending.includes(k)));
    return "下一步 · "+group[key]+"："+paths.filter(k=>pending.includes(k)).map(blankLabel).join("、");
  }

  // Unconfirmed fields never enter state.modeling or a question's context.
  let formOwner;
  function clearGuide() {
    formOwner=null;
    $("ocGuide").hidden=true;
    $("ocStep").replaceChildren();
    $("ocStep").onsubmit=null;
  }
  function guide(panel, keys, busy, submit) {
    const form=$("ocStep"), owner=state.modeling;
    if (formOwner===owner && form.firstChild) {
      form.firstChild.disabled=busy;
      return;
    }
    formOwner=owner;
    const base=owner.values, check=state.blankCheck, steps=Object.keys(check.groups);
    const current=steps.find(k=>check.groups[k].some(path=>Object.hasOwn(check.problems,path)));
    const title=panel.querySelector("summary");
    const controls=document.createElement("fieldset");
    form.replaceChildren(controls);
    controls.disabled=busy;
    const entries=draftCards.resume(current);
    const edits=Object.fromEntries(Object.entries(entries).map(([k,v])=>[k,blankCardValue(k,v.raw)]));
    const card={version:1,guide:"blank",step:current,fields:entries};
    function edit(k,raw,source) {
      if (raw==="") { delete edits[k]; delete entries[k]; return; }
      edits[k]=blankCardValue(k,raw);
      entries[k]={raw,source,unit:blankChoices[k]?"":blankUnit(k)};
    }
    function status(k) {
      const en=document.documentElement.lang==="en", item=entries[k];
      const info=item ? [item.source==="default" ? (en?"Suggested · Pending":"建议 · 待确认") :
        (en?"Pending":"待确认")] : [];
      if (Object.hasOwn(base,k)) info.push((en?"Applied: ":"已生效：")+blankValue(k,base[k]));
      return '<small class="'+(item?"pending":"")+'">'+esc(info.join(" · "))+'</small>';
    }
    const vector=k=>[blankPosition,blankEnd,blankCurrent].find(arr=>arr.includes(k));
    function renderStep() {
      const values={...base,...edits};
      const paths=current ? inspectBlank(values,owner.centerline,Centerline).groups[current] : [];
      for (const k of Object.keys(entries)) if (!paths.includes(k)) edit(k,"");
      const suggestions=blankSuggestions(current,values);
      title.textContent=current ? "第 "+(steps.indexOf(current)+1)+"/"+steps.length+" 步 · "+group[current] :
        check.config ? "参数已齐 · 最终核对" : "请检查建模输入";
      const rows=[];
      for (const k of paths) {
        const key=vector(k)?k.slice(0,-2):k;
        if (!keys[key] || (key==="line.EA" && isAxialCurve(base[key])) ||
            (key==="geometry.initial.kind" && base[key]==="xyz")) continue;
        const opts=blankChoices[k], v=values[k], unit=opts?"":blankUnit(k);
        const tip=Object.hasOwn(suggestions,k)?"<small>建议 "+esc(blankValue(k,suggestions[k]))+"</small>":"";
        const attr='data-step="'+esc(k)+'" aria-label="'+esc(blankLabel(k))+'"';
        const input=opts?'<select '+attr+'><option value="">请选择</option>'+
          options(Object.fromEntries(Object.entries(opts).filter(([id])=>id!=="xyz")),v)+'</select>':
          '<input '+attr+' inputmode="decimal" autocomplete="off" placeholder="未填写" value="'+esc(entries[k]?.raw??v??"")+'">';
        rows.push('<label><span>'+esc(blankLabel(k)+(unit?" · "+unit:""))+tip+status(k)+'</span>'+input+'</label>');
      }
      const defaults=Object.keys(suggestions).length>0;
      const action=current?"核对本步":"核对并生成草稿";
      const dt=current==="time" && check.stepAdvice?.recommended;
      controls.innerHTML=(dt?'<small>建议试算 '+esc(dt)+' s · 减半复核 '+esc(dt/2)+' s</small>':"")+
        rows.join("")+'<div role="alert"></div><footer>'+
        (defaults?'<button type="button" class="border">填入建议值</button>':'<span></span>')+
        '<button type="submit" class="primary">'+action+'</button></footer>';
      const warn=controls.querySelector("[role=alert]");
      if (!current) warn.textContent=progress(check);
      if (defaults) controls.querySelector("button").onclick=()=>{
        const fill=blankSuggestions(current,{...base,...edits});
        for (const [key,value] of Object.entries(fill)) edit(key,String(value),"default");
        renderStep();
        draftCards.changed(card);
      };
      for (const input of controls.querySelectorAll("[data-step]")) {
        const k=input.dataset.step;
        input.oninput=()=>{
          edit(k,input.value,"user");
          input.parentElement.querySelector("span").lastElementChild.outerHTML=status(k);
          if (!blankChoices[k]) draftCards.changed(card);
          warn.textContent="";
        };
        if (blankChoices[k]) input.onchange=()=>{ renderStep(); draftCards.changed(card); };
      }
      form.onsubmit=e=>{
        e.preventDefault();
        if (formOwner!==owner || state.modeling!==owner || controls.disabled) return;
        if (!current) {
          if (check.config) submit(action,{});
          return;
        }
        try {
          const {fields,...step}=blankCardStep(base,card,true,owner.centerline,Centerline);
          if (Object.keys(fields).length)
            step.fields=Object.fromEntries(Object.entries(fields).map(([path,v])=>[keys[path],v]));
          submit("核对"+group[current]+"参数",step);
        } catch (error) { warn.textContent=error.message; }
      };
    }
    renderStep();
    panel.scrollTop=0;
  }

  function invalid(message,reviewTitle="参数校验未通过") {
    throw Object.assign(Error(message),{reviewTitle});
  }

  async function blank({id,args}, project) {
    const notes=[];
    if (id==="blank.build") {
      const config=state.blankCheck?.config;
      if (!config) invalid("请先补齐并检查空白表单。");
      const reply=await validateBlankInput(config);
      const g=geometryOf(config);
      notes.push("定长 · 纯轴向 DER · IMEX · 只受拉","固定拖点 · 自由末端 · 无海床",
        g.length+" m · "+g.count+" 单元 · 主时间步 "+config.time.dt+" s · 结束 "+config.time.t_end+" s",
        ...(reply.issues || []).map(i=>i.message));
      return {c:reply.config,notes,apply:()=>applyBlankInput(reply.config)};
    }
    const fresh=id==="blank.start", previous=fresh?{}:state.modeling.values;
    const {edit,values,next}=proposedBlankFields(fresh?null:state.modeling,args,state.blankCheck?.endpoint,blankValue);
    let recipe=fresh?null:state.materialRecipe;
    if (recipe && "environment.water.rho" in values) {
      recipe=MaterialEditor.withWater(recipe,values["environment.water.rho"]);
      if (recipe) {
        if ("line.wet_weight_per_length" in values) invalid("基础材料湿重由水密度换算，不能同时指定。");
        next["line.wet_weight_per_length"]=solidMaterial(recipe).wet_weight_per_length;
      }
    }
    const check=inspectBlank(next,edit.modeling.centerline,Centerline);
    for (const [k,msg] of Object.entries(check.problems))
      if (k in values || !["未填写","请选择"].includes(msg) && k!=="geometry.file")
        invalid(blankLabel(k)+"："+msg);
    notes.push(...edit.warnings);
    for (const [k,v] of Object.entries(next)) {
      if (previous[k]===v) continue;
      notes.push(blankLabel(k)+"："+(previous[k]!=null?blankValue(k,previous[k])+" → ":"")+
        blankValue(k,v)+(edit.modeling.sources[k]==="default"?"（建议值）":""));
    }
    if (!fresh && !notes.length) throw Error("表单内容未变化。");
    if (check.preview?.count) notes.push(check.preview.count+" 单元");
    notes.push(progress(check),"仅更新空白表单，不保存或计算。");
    const paths=new Set([...Object.keys(previous),...Object.keys(next)]);
    return {edit,notes,complete:!!check.config,fieldPaths:[...paths].filter(k=>previous[k]!==next[k]),
      apply:()=>fresh?blankDraft(project,args.name,true,edit.modeling):
      commitBlankEdit(edit,false,recipe)};
  }

  async function preview(v,file,reference,server) {
    ensureTarget(v);
    const {id,args} = v.page_command, notes = [];
    let candidate;
    if (id==="reference.copy") {
      const {config:c,files} = reference, g=geometryOf(c);
      notes.push(v.reference.title+" · v"+v.reference.version+" · "+v.reference.assets_required+" 个附件",
        v.reference.summary,g.length+" m · "+g.count+" 单元 · 结束 "+c.time.t_end+" s",
        "仅创建新草稿，不复制历史结果，不保存或计算。");
      candidate={c,files,apply:()=>resetDraft(c,args.name,files,{project_id:v.project.project_id},null,true)};
    } else if (id.startsWith("blank.")) {
      candidate=await blank(v.page_command,v.project.project_id);
      notes.push(...candidate.notes);
    } else if (id==="mesh.remesh" && v.skill?.mode==="draft") {
      candidate=await agentRemeshSkill.previewDraft({...v.page_command,project:v.project.project_id},v.target);
      notes.push(...candidate.notes);
    } else if (id === "parameters" && server) {
      for (const change of server.changes) notes.push(assistant.describeChange(change));
      for (const item of [...server.reviews,...server.issues]) notes.push(item.message || item.title);
      candidate = {c:server.candidate.config};
    } else if (id === "parameters" || id==="copy") {
      const rows = id==="parameters"?args.changes.slice():args.velocity?
        [{path:"environment.water.current.velocity",value:args.velocity}]:[];
      const flow = "environment.water.current.";
      if (rows.some(r=>r.path===flow+"velocity") && val(state.draft,flow+"kind")!=="constant")
        rows.unshift({path:flow+"kind", value:"constant"});
      if (rows.some(r=>["geometry.line_length","geometry.ds"].includes(r.path)) &&
          (state.remesh || state.geometryRef || meshPointLoads(state.draft).length || state.draft.line.sections?.length))
        throw Error("已有材料、几何或载荷绑定，请先复核重划方案。");
      const result = previewInput(state.draft,rows,state.files);
      const failure = result.issues.find(i=>i.level==="fail");
      if (failure) invalid(failure.message);
      if (!result.changes.length && id!=="copy") throw Error("参数与当前草稿一致。");
      if (id==="copy") notes.push("另存为「"+args.name+"」，创建首版，保留原工况，不提交计算。");
      for (const change of result.changes) notes.push(assistant.describeChange(change));
      for (const item of [...result.reviews,...result.issues]) notes.push(item.message || item.title);
      candidate = {c:result.config};
    } else if (id==="save" || id==="run") {
      const failure = checks(state.draft).find(i=>i.level==="fail");
      if (failure) invalid(failure.message);
      if (id==="save") {
        if (!state.draftDirty || !state.name?.trim()) throw Error("没有待保存的改动或缺少工况名。");
        notes.push(state.revision_id ? "追加新版本，保留原版本和计算结果。" :
          state.caseId ? "为当前工况保存首版。" : "在此工程新建工况并保存首版。");
        if (state.saved) notes.push("相对当前保存版本："+draftChanges().length+" 项差异");
      } else {
        if (!state.revision_id || state.draftDirty || draftChanges().length)
          throw Error("请先保存全部改动，不能提交旧版本。");
        notes.push("提交一次计算，完成后打开结果。");
      }
      const g = geometryOf(state.draft);
      notes.push(g.length+" m · "+g.count+" 单元 · 主时间步 "+val(state.draft,"time.dt")+" s · 结束 "
        +val(state.draft,"time.t_end")+" s");
    } else {
      candidate = await openCodeEngineering.preview(state.projectId,v.page_command,file);
      notes.push(...candidate.notes);
    }
    if (candidate && !candidate.publish && !candidate.edit && !candidate.text && id!=="reference.copy" && id!=="copy")
      notes.push("只修改当前草稿，可撤销，不保存或计算。");
    if (server) {
      const ref=draftWorkspace.assistantRef(), form=candidate.edit?.modeling;
      const sameFields=(a,b)=>Object.keys(a).length===Object.keys(b).length &&
        Object.keys(a).every(k=>json(a[k])===json(b[k]));
      if (!ref || !["draft_id","seq","digest"].every(k=>ref[k]===server[k]) ||
          (form ? !sameFields(form.values,server.candidate.blank) || !sameFields(form.sources,server.candidate.sources)
                : inputChanges(candidate.c,server.candidate.config,{},{}).length))
        throw Error("草稿或候选内容已变化，请重新核对。");
      notes.unshift("个人草稿「"+server.name+"」 · 序号 "+ref.seq+" · 确认后同步，不发布版本");
    }
    return {candidate,notes,command:JSON.stringify(v.page_command),target:v,server:!!server};
  }

  async function apply(approved, receipt, ticket) {
    ensureTarget(approved.target);
    if (approved.candidate?.publish) return approved.candidate.publish();
    const {id} = receipt.page_command;
    if (id==="copy") {
      const name=receipt.page_command.args.name;
      if (!await save(true,name,state.projectId,true,approved.candidate.c)) throw Error("未保存副本。");
      return "已另存为「"+state.name+"」· 版本 "+short(state.revision_id);
    }
    if (id==="save") {
      if (!state.draftDirty || !await save(false,state.name,state.projectId,true))
        throw Error("未保存版本。");
      return "已保存「"+state.name+"」· 版本 "+short(state.revision_id);
    }
    if (id==="run") {
      if (state.draftDirty || draftChanges().length) throw Error("当前草稿与审批版本不符。");
      await runSavedVersion(receipt.run_request || "oc-"+ticket, approved.target.base_revision);
      if (!state.result || state.record?.revision_id!==approved.target.base_revision)
        throw Error("请核对计算任务记录。");
      return "计算完成 · 运行 "+short(state.record.run_id);
    }
    const {c,ref,mesh} = approved.candidate;
    if (approved.candidate.apply) {
      await approved.candidate.apply();
      if (id==="reference.copy") {
        if (state.draft!==c || state.caseId || !state.draftDirty) throw Error("请核对新建的参考草稿。");
        return "已复制到「"+state.name+"」· 未保存，未计算。";
      }
      if (id==="editor.history") return "已恢复草稿编辑状态，未保存。";
      if (approved.candidate.edit) {
        if (state.modeling!==approved.candidate.edit.modeling) throw Error("未能核实空白草稿。");
        return "已更新「"+state.name+"」空白表单，未保存。"+progress(state.blankCheck);
      }
    } else if (id==="parameters") commit(c);
    else commit(c,approved.candidate.files || state.files,state.plan,ref,mesh);
    if (state.draft!==c) throw Error("未能核实草稿，请检查当前页面。");
    return "已更新当前草稿 · "+geometryOf(c).count+" 单元，未保存。";
  }
  return {editor,preview,apply,guide,clearGuide};
})();
