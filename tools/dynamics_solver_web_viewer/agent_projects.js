// Local, single-action proposals. Neither private names nor file bytes are model context.
const agentProjects = (() => {
  const previewPath = "agent/actions/preview";
  let lastCopy;
  const replaces = new Set(["project.open","case.open","draft.blank","draft.template","draft.copy","draft.import"]);
  const mayMatch = text => /工程|项目|工况|算例|案例|草稿|模板|版本|建模|操作目录|另存为|导入|新建|创建|建立|建个|建一个/.test(text) ||
    agentModeling.mayMatch(text) || !!state.modeling;
  function draftFacts() {
    if (state.modeling) {
      const values = Object.entries(state.modeling.values).map(([k,v]) => blankLabel(k)+"："+blankValue(k,v));
      const missing = Object.keys(state.blankCheck.problems).map(blankLabel);
      return [state.name+" · 空白草稿", ...values,
        missing.length ? "待补或修正："+missing.join("、") :
          state.blankCheck.config ? "输入完整，可核对建模输入。" : "输入仍需修正。"].join("\n");
    }
    if (!state.draft) return "尚未建立工况。可新建空白工况、选择模板、复制已有版本或导入文件。";
    const c=state.draft, g=geometryOf(c);
    return [state.name+" · "+(state.draftDirty?"未保存":"版本 "+short(state.revision_id)),
      routes[route(c)]+" · "+fmt(g.length)+" m · "+g.count+" 单元",
      ...checks().filter(i=>i.level==="fail").map(i=>i.message)].join("\n");
  }

  // These defaults are route-specific; they must not populate an editable draft.
  const dryDefaults={"time.max_iterations":100,"time.max_retry_halvings":0,
    "time.raw_tolerance_ms2":1e-7,"time.relax_reversals":false,"time.reversal_weight":0.5};
  function parameterText(c, field) {
    const {path,unit,choices,label}=field;
    const explicit=get(c,path)!=null;
    let value=field.value, origin=explicit?"":"（表单默认）";
    if (route(c)==="dry" && !explicit) {
      if (path in dryDefaults) {
        value=dryDefaults[path];
        origin="（求解器默认）";
      } else if (["time.dt","time.t_end",H].includes(path)) value=null;
    }
    if (route(c)==="wet" && !explicit && path===H) value=null;
    if (path==="time.max_steps" && !explicit) return "最大步数：自动（未指定）";
    if (path==="time.history_interval") origin="（兼容字段 time.history_interval）";
    if (path===H && get(c,"time.history_interval")!=null) origin="（优先于 time.history_interval）";
    if (value==null && path.endsWith("_history_window_s")) {
      value=0;
      origin="（求解器默认）";
    }
    if (field.type==="boolean" && value==null) value=false;
    const name=path.startsWith("loads.") ? path+" "+label : label;
    if (value==null) return name+"：未设置";
    if (path==="line.EA") return name+"："+axialLabel(value)+origin;
    const text=choices?.[value] ?? (typeof value==="boolean" ? (value?"开启":"关闭") :
      Array.isArray(value) ? "["+value.join(", ")+"]" : String(value));
    const suffix=["number","integer","vector3"].includes(field.type) && !["整数","数值",""].includes(unit) ?
      " "+unit.replace(/^三维 /,"") : "";
    return name+"："+text+suffix+origin;
  }

  function parameterGroups(c,sections) {
    const fields=inputParameters(c), groups=inputGroups(c), lines=[];
    for (const key of sections) {
      const rows=[];
      if (key==="geometry") {
        const {count}=geometryOf(c);
        if (Number.isSafeInteger(count) && count>0) rows.push("初始网格："+count+" 单元");
      }
      for (const group of groups[key==="output"?"time":key] || []) {
        for (const {path} of group.items) {
          if (!path) continue;
          if ((key==="output" || key==="time") &&
              (path.startsWith("output.") || path==="time.history_interval")!==(key==="output")) continue;
          if (fields.has(path)) rows.push(parameterText(c,fields.get(path)));
          else if (path==="output.material_bands") {
            const bands=get(c,path);
            rows.push("材料观测区间："+(bands ? JSON.stringify(bands.slice(0,32))+" m"+
              (bands.length>32?"（仅前 32 个）":"") : "未设置"));
          } else if (Array.isArray(get(c,path))) rows.push(info(path)[0]+"："+get(c,path).length+" 行");
        }
      }
      if (key==="time" && route(c)!=="dry") rows.push("每步迭代上限、残差门槛和失败减半次数不对当前路线开放。");
      if (key==="material" && c.line?.sections?.length) rows.push("以上为基础属性，另有 "+c.line.sections.length+" 段分段材料覆盖。");
      if (key==="seabed" && sea(c)!=="none" && get(c,F+".enabled")) {
        const [s,d]=friction(c);
        rows.push("有效静 / 动摩擦系数："+s[0]+"（"+s[1]+"） / "+d[0]+"（"+d[1]+"）");
      }
      const heading=key==="output"?"历史输出":key==="time"?"时间推进":panels[key][0];
      lines.push(heading+"："+(rows.length ? "\n"+rows.slice(0,40).join("\n") : "无已配置项或本路线不适用"),
        ...(rows.length>40?["共 "+rows.length+" 项，仅列前 40 项。"]:[]));
    }
    return lines.join("\n");
  }

  async function inspectDraft(query) {
    const {source="draft",sections=[],field,section}=query;
    const c=state.draft;
    if (!c || source!=="draft" || state.result || state.modeling) {
      if (field || section) throw Error("请在当前工况建模页查询具体参数或材料段。");
      return {answer:await inspect(query)};
    }
    const material=()=>MaterialEditor.label(MaterialEditor.snapshot(c,state.materialRecipe,state.materialSource,state.materialCsv));
    const segmented=!!c.line.sections?.length;
    if (section) {
      if (!segmented || section>c.line.sections.length) return {question:"当前工况没有第 "+section+" 段材料，请核对段号。"};
      checkSections(c,geometryOf(c),false);
      const row=sectionSummary(c).ranges[section-1], profile=c.line.materials.find(m=>m.name===row.material);
      const rows=sectionKeys.map(key=>{
        const path="line."+key, [name,unit]=info(path), value=profile[key] ?? val(c,path);
        return name+"："+(key==="EA"?axialLabel(value):value+" "+unit)+(profile[key]==null?"（沿用基础值）":"");
      });
      return {answer:"第 "+section+" 段 · "+row.material+" · "+row.start+" 至 "+row.end+" m\n"+rows.join("\n"),
        subject:{section}};
    }
    if (field) {
      if (segmented && field.startsWith("line."))
        return {question:"当前为分段材料，请说明要看第几段材料，或明确查询基础材料。"};
      const entry=inputParameters(c).get(field);
      if (!entry) return {question:"当前模型未开放这个参数，请核对单元类型及设置。"};
      const line=field.startsWith("line.");
      return {answer:"当前草稿 · "+(line?material()+" · ":"")+parameterText(c,entry),
        subject:{fields:[field],section:line?0:undefined}};
    }
    const answer=await inspect(query);
    if (sections.length===1 && sections[0]==="material")
      return {answer:material()+"\n"+answer+(segmented?"\n请指定段号查看该段实际属性。":""),
        subject:segmented?{}:{section:0}};
    return {answer,subject:{}};
  }

  async function inspect({source="draft",sections=[]}) {
    const comparing=source.endsWith("_diff"), run=source.startsWith("result");
    if (state.modeling && source==="draft") return draftFacts();
    if (state.modeling || !state.draft) throw Error("请先打开完整工况。");
    let c=state.draft, title="当前草稿"+(state.draftDirty?"（未保存）":"（已保存）");
    if (run) {
      if (!state.record?.run_id || state.resultCaseId!==state.caseId || !state.loadedResultConfig)
        throw Error("请先打开本工况的计算结果，不会用当前草稿替代。");
      c=state.loadedResultConfig;
      title="运行 "+short(state.record.run_id)+" 的输入快照"+(state.loadedResultMeta?.stale?"（与当前版本或草稿不同）":"");
    } else if (source!=="draft") {
      if (!state.saved || !state.revision_id) throw Error("草稿没有已保存的基版，不能与保存版本核对。");
      c=state.saved;
      title="已保存基版 "+short(state.revision_id);
    }
    if (comparing) {
      let rows;
      if (run) {
        const {revision_id,case_id}=state.record;
        if (!revision_id || !case_id || state.record.archive) throw Error("该结果没有可核对附件的原始版本。");
        const rev=await api("cases/"+case_id+"/revisions/"+revision_id);
        if (rev.case_id!==case_id || rev.revision_id!==revision_id || changes(rev.config,c).length)
          throw Error("运行快照与原版本不一致，无法核对。");
        rows=inputChanges(c,state.draft,rev.files || {},state.files);
      } else rows=draftChanges();
      return [title+" → 当前草稿（"+rows.length+" 处差异）",
        rows.length ? agentEditor.diffText(rows) : "没有配置差异。"].join("\n");
    }
    if (source==="draft" && state.name) title+=" · "+state.name;
    return [title+" · "+routes[route(c)],parameterGroups(c,sections.length ? sections : ["geometry","model","time","output"])].join("\n");
  }

  function blankEdits(item) {
    const fresh = item.id==="draft.blank";
    if (!fresh && (!state.modeling || state.result))
      throw Error("请先打开空白草稿。");
    const existing = fresh ? {} : state.modeling.values;
    const {defaults,...entries}=item.args.fields;
    if (existing["geometry.initial.kind"]==="endpoints" &&
        ("geometry.initial.kind" in entries || existing[lengthMode]==="auto" && "geometry.line_length" in entries))
      throw Error("当前按两端坐标建模。请在几何页切换缆形或改用手动指定原长。");
    const source = fresh ? null : state.modeling.centerline;
    if (existing["geometry.initial.kind"]==="xyz" && ("geometry.line_length" in entries || "geometry.initial.kind" in entries))
      throw Error("外部缆形由原件和材料原长决定，不能同时使用直线预设。");
    const suggestions={};
    if (defaults) {
      for (const key of ["material","boundary","water"])
        Object.assign(suggestions,blankSuggestions(key,{...existing,...entries}));
    }
    const changes={...entries,...suggestions};
    const values = {...existing,...changes};
    if (blankCurrent.some(k=>Object.hasOwn(entries,k)) && values["environment.water.current.kind"]!=="constant")
      throw Error("填写流速分量时请明确选择定常来流。");
    if (blankAdded.some(k=>Object.hasOwn(entries,k)) && !values["line.added_mass_enabled"])
      throw Error("填写附加质量系数时请先开启附加质量。");
    const check = inspectBlank(values,source,Centerline);
    for (const k of Object.keys(changes)) {
      if (check.problems[k]) throw Error(blankLabel(k)+"："+check.problems[k]);
    }
    return {entries,suggestions,changes};
  }

  async function prepare(request, scope, recent, semantic=false,choice,modelTurn) {
    const input={request,scope,project:state.projectId || null,recent,case_id:state.caseId,
      revision_id:state.revision_id,blank:!!state.modeling,run_id:state.result ? state.record?.run_id : null};
    if (modelTurn) input.model_turn=modelTurn;
    if (choice?.tool==="case.list" && lastCopy?.project===state.projectId &&
        lastCopy.link.copy_id===state.caseId && lastCopy.link.copy_revision===state.revision_id)
      input.copy_source=lastCopy.link;
    const item=await api(previewPath,choice ? {...input,selection:choice.selection} : semantic ? {...input,semantic:true} : input);
    if (choice && item.id && item.id!==choice.tool) throw Error("预览操作与所选工具不一致。");
    if (choice && item.recheck) {
      input.selection=item.recheck;
      delete item.recheck;
    }
    if (item.unmatched || item.question || item.answer || item.guide) return item;
    if (item.version!==1) throw Error("工作台建模接口已更新，请刷新页面。");
    const {id,args}=item;
    if (id==="case.list" && item.read_flows) {
      const lines=await Promise.all(item.read_flows.map(async ref=>{
        const rev=await api("cases/"+ref.case_id+"/revisions/"+ref.revision_id);
        const flow=rev.config?.environment?.water?.current;
        if (rev.case_id!==ref.case_id || rev.revision_id!==ref.revision_id || flow?.kind!=="constant")
          throw Error("版本或来流类型不一致，未比较。");
        const v=flow.velocity, i=v.findIndex(x=>x!==0);
        const direction=i<0 ? "静水" : v.filter(x=>x!==0).length===1 ? "沿 "+(v[i]>0?"+":"-")+"XYZ"[i] : "XYZ 分量 ("+v.join(", ")+") m/s";
        return ref.name+"："+Number(Math.hypot(...v).toPrecision(12))+" m/s · "+direction+" · 版本 "+short(ref.revision_id);
      }));
      return {answer:lines.join("\n")};
    }
    if (id==="draft.inspect") return item.inspection ? inspectDraft(item.inspection) : {answer:draftFacts(),subject:{}};
    if (state.busy || state.monitor) throw Error("请先完成当前操作");
    const notes=[];
    if (item.project) notes.push("目标工程："+item.project_name+" · "+short(item.project));
    if (item.case_id) notes.push("工况："+item.case_name+" · "+short(item.case_id));
    if (item.revision_id) notes.push("来源版本："+short(item.revision_id));
    if (item.run_id) notes.push("运行："+short(item.run_id));
    if (agentModeling.handles(id)) {
      const candidate=await agentModeling.preview(item);
      notes.push(...candidate.notes,"仅改当前草稿，不保存或计算。");
      return {step:{tool:id,item,input,candidate,note:notes.join(" · ")}};
    }
    if (args.name) notes.push("名称："+args.name);
    if (id==="project.create") {
      if (item.duplicates.length) notes.push("已有同名工程，确认后另建一份。");
      notes.push("仅新建空工程，不切换或保存当前草稿。");
    }
    if (id==="draft.template") {
      const cfg = createCase(args.template);
      notes.push(item.template_name+" · "+fmt(geometryOf(cfg).length)+" m · "+cfg.time.t_end+" s · "+
        (cfg.loads?.nodal_forces?.length || 0)+" 项点力");
    }
    if (id==="draft.blank" || id==="draft.fill") {
      const edits=blankEdits(item);
      for (const [k,v] of Object.entries(edits.changes))
        notes.push(blankLabel(k)+"："+blankValue(k,v)+(Object.hasOwn(edits.suggestions,k)?"（建议值）":""));
    }
    if (id==="draft.import") notes.push("由你选择 JSON 或 ZIP；取消选取不会替换草稿。");
    if (id==="draft.review" && !state.blankCheck?.config) return {question:draftFacts()};
    if (id==="case.save" || id==="case.save_as") {
      if (!state.draft || state.result) throw Error("请先完成建模输入并回到建模视图。");
      let candidate=state.draft;
      if (id==="case.save_as" && item.changes) {
        if (state.draftDirty || state.caseId!==item.case_id || state.revision_id!==item.revision_id ||
            JSON.stringify(item.current_before)!==JSON.stringify(state.draft.environment.water.current.velocity))
          throw Error("基准已变化，请重新打开已保存的版本。");
        candidate=structuredClone(state.draft);
        const v=item.changes["environment.water.current.velocity"];
        candidate.environment.water.current.velocity=v;
        notes.push("仅修改副本的来流 (X, Y, Z)：("+item.current_before.join(", ")+") → ("+v.join(", ")+") m/s，原件保持不变。");
      }
      const error=checks(candidate).find(i=>i.level==="fail");
      if (error) throw Error(error.message);
      if (id==="case.save" && state.caseId && args.name) throw Error("追加版本不改名，请单独改名或另存为。");
      notes.push(id==="case.save" && state.caseId ? "基版："+short(state.revision_id)+"，仅追加有变化的版本。" :
        "创建新工况："+(args.name || state.name));
      if (item.changes) return {step:{tool:id,item,input,candidate,note:notes.join(" · ")}};
    }
    if (replaces.has(id) && unsavedEdits()) notes.push("当前有未保存的修改，替换前将再次询问。");
    if (id.startsWith("draft.")) notes.push("仅操作草稿，不保存或计算。");
    return {step:{tool:id,item,input,note:notes.join(" · ")}};
  }

  async function apply(step, check, imported, confirmChange) {
    const {item,input}=step;
    if (state.busy || state.monitor || document.querySelector("dialog[open]")) throw Error("请先完成当前操作");
    const recheck=async()=>{
      const fresh=await api(previewPath,input);
      check();
      if (JSON.stringify(fresh)!==JSON.stringify(item)) throw Error("目标、权限或版本已变化，请重新规划。");
    };
    await recheck();
    const {id,project,case_id,revision_id,args}=item;
    if (agentModeling.handles(id)) return agentModeling.apply(step,recheck,imported,confirmChange);
    if (["draft.blank","project.open","case.open","draft.template","draft.copy"].includes(id) &&
        !await confirmDraftReplacement(confirmChange,recheck)) throw Error("已保留原草稿。");
    check();
    if (project) projectNames.set(project,item.project_name);
    if (id==="draft.import") {
      upload(null,project,imported,check);
      return {text:"已请求选择文件，尚未导入。"};
    }
    if (id==="draft.review") {
      await reviewBlank();
      if (!state.blankReview) throw Error("输入未通过核对");
      return {text:"已打开核对窗口，确认后才生成工况输入。"};
    }
    if (id==="draft.fill" || id==="draft.blank") {
      const {entries,suggestions,changes}=blankEdits(item);
      if (id==="draft.blank") blankDraft(project,args.name,true);
      if (Object.keys(entries).length) await agentModeling.applyBlank(entries,"user",confirmChange,recheck);
      if (Object.keys(suggestions).length) editBlank(suggestions,"default");
      if (Object.entries(changes).some(([k,v])=>state.modeling.values[k]!==v)) throw Error("未应用全部变更，请核对草稿。");
      if (!state.blankCheck.imported && !state.blankCheck.config) {
        const mesh=view.blankPreview;
        const progress=mesh?.count ? mesh.length+" m · "+mesh.count+" 个单元 · "+(mesh.count+1)+" 个节点。" : "";
        const message=!state.modeling.values["geometry.initial.kind"] ?
          (mesh?"当前仅按水平示意，初始方向待补。":"初始方向待补。") :
          "还有参数待补，可以继续分步填写。";
        return {text:"「"+state.name+"」草稿已"+(id==="draft.blank"?"创建":"更新")+"，未保存。\n"+progress+message};
      }
      return {text:draftFacts()};
    }
    const receipt=await locked(async()=>{
      switch (id) {
        case "project.create": {
          const saved=await createWorkspaceProject(args.name);
          const projects=await listProjects();
          const path="projects/"+saved.project_id;
          const access=await api(path+"/access"), cases=await api(path+"/cases");
          if (!projects.some(p=>p.project_id===saved.project_id && p.name===args.name) || access.role!=="owner")
            throw Error("工程归属未核实，请查看工程列表。");
          return {recent:saved.project_id,text:"工程「"+saved.name+"」 · "+short(saved.project_id)+
            " · 你是负责人 · "+cases.items.length+" 个工况。当前草稿未切换。"};
        }
        case "project.open":
          openWorkspace(project,true);
          return {text:"已进入工程「"+item.project_name+"」"};
        case "case.open":
          await loadSavedCase(case_id,item,true);
          if (state.caseId!==case_id || state.revision_id!==revision_id) throw Error("未切换工况。");
          return {text:draftFacts()};
        case "draft.template":
          newDraft(args.template,project,args.name,true);
          return {text:draftFacts()};
        case "draft.copy":
        case "draft.restore":
        case "draft.from_run": {
          const rev=await api("cases/"+case_id+"/revisions/"+revision_id);
          check(true);
          requireEditable(rev.editor);
          if (id==="draft.copy") {
            copyDraft({project_id:project,case_id,name:item.case_name},rev,args.name,true);
          } else {
            if (id==="draft.from_run" && (!state.result || item.run_id!==state.record.run_id ||
                state.record.case_id!==case_id || revision_id!==state.record.revision_id))
              throw Error("请先打开所属工况和指定运行");
            const source=id==="draft.from_run" ? {...state.record,files:state.record.resources || {},editor:rev.editor} : rev;
            offerRevision(source,"核对恢复的输入");
            return {text:"已打开差异核对窗口，应用变更后才替换草稿。"};
          }
          return {text:draftFacts()};
        }
        case "case.rename": {
          await renameCurrentCase(args.name,{name:item.case_name,revision_id:item.head});
          const meta=await api(endpoint());
          if (meta.name!==args.name || meta.revision_id!==item.head) throw Error("工况已更新，请核对名称。");
          return {text:"工况已改名为「"+meta.name+"」，版本未变。"};
        }
        case "case.save":
        case "case.save_as": {
          const source=state.projectId===project && state.caseId && state.revision_id && !state.draftDirty ?
            {case_id:state.caseId,revision_id:state.revision_id} : null;
          if (!await save(id==="case.save_as",args.name || state.name,project,true,step.candidate)) throw Error("未保存。");
          const saved=await api(endpoint()+"/revisions/"+state.revision_id);
          if (saved.case_id!==state.caseId || state.projectId!==project || saved.revision_id!==state.revision_id ||
              inputChanges(state.draft,saved.config,state.files,saved.files).length)
            throw Error("未能核对保存的输入，请查看版本记录。");
          lastCopy=id==="case.save_as" && source && source.case_id!==saved.case_id ?
            {project,link:{...source,copy_id:saved.case_id,copy_revision:saved.revision_id}} : null;
          return {text:"已保存「"+state.name+"」 · 版本 "+short(saved.revision_id)+"，未启动计算。"};
        }
        default: throw Error("未注册的工程操作");
      }
    });
    if (!receipt) throw Error("工作台繁忙，操作未完成。");
    return receipt;
  }
  return {prepare,apply,mayMatch,reset(){lastCopy=null;}};
})();
