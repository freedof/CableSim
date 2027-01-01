// Only the originating tab selects file bytes. Library uploads require separate confirmation.
const openCodeEngineering = (() => {
  async function pinned(kind,project,pin) {
    const item=kind==="geometry" ? await sourceFile(project,pin.version_id) :
      {row:await api("projects/"+project+"/materials/"+pin.version_id)};
    if (item.row.project_id!==project || !Object.keys(pin).every(k=>item.row[k]===pin[k]))
      throw Error("工程资源与审批版本不符。");
    return item;
  }

  function validate(c,notes) {
    const issues=inputChecks(c,state.files);
    const error=issues.find(i=>i.level==="fail");
    if (error) throw Error(error.message);
    for (const i of issues.filter(i=>i.level==="warn").slice(0,3)) notes.push("注意："+i.message);
  }

  function publication(project,{id,args},file) {
    const {base,name}=args;
    const notes=[base ? "基版："+base.name+" · v"+base.version : "新建工程资源",
      "只更新本工程资源库，不修改草稿、历史工况或计算结果。"];
    const path="projects/"+project+"/materials";
    const update=base ? {resource_id:base.resource_id,base_version:base.version_id} : {};
    if (id==="material.archive") {
      const op=args.archived?"归档":"恢复";
      notes.push(op+"该材料的全部版本。");
      return {notes,publish:async()=>{
        const row=await api(path+"/"+base.resource_id,{base_version:base.version_id,archived:args.archived},"PATCH");
        if (row.project_id!==project || row.version_id!==base.version_id || row.archived!==args.archived)
          throw Error("请核对材料归档状态。");
        return "已"+op+"工程材料「"+row.name+"」。";
      }};
    }
    if (id==="geometry.publish.file") return geometryUpload(project,args,file,notes);
    const cfg=state.modeling ? MaterialEditor.blankConfig() : state.draft;
    const def=MaterialLibrary.current(cfg,state.materialRecipe,!!state.modeling,state.materialCsv);
    if (isAxialCurve(def.EA)) checkCurveModel(cfg);
    notes.push("材料："+name);
    if (def.mode==="solid") notes.push(solidLabel(def),"选用时按工况水密度重新换算。");
    else for (const [k,v] of Object.entries(def)) {
      if (k==="mode") continue;
      if (k==="csv") notes.push("曲线原件："+v.name);
      else if (isAxialCurve(v)) notes.push("拉力曲线："+v.points.length+" 点");
      else notes.push(info("line."+k)[0]+"："+v+" "+info("line."+k)[1]);
    }
    if (cfg.line?.sections) notes.push("只发布基础材料，不含分段覆盖值。");
    return {notes,curve:isAxialCurve(def.EA)?def.EA:null,publish:async()=>{
      const row=await api(path,{name,definition:def,...update});
      if (row.project_id!==project || row.name!==name || (base && row.resource_id!==base.resource_id))
        throw Error("请核对工程材料版本。");
      return "工程材料「"+name+"」已入库 · v"+row.version+"，当前草稿未切换。";
    }};
  }

  async function geometryUpload(project,args,file,notes) {
    const source=await Centerline.read(file);
    const tow=state.modeling ? blankPosition.map(p=>state.modeling.values[p]) :
      state.draft.boundary?.tow_point?.position || [0,0,0];
    const ds=state.modeling ? state.modeling.values["geometry.ds"] : val(state.draft,"geometry.ds");
    const t=Centerline.recipe({"geometry.ds":ds,...args.fields},tow);
    const g=Centerline.reproduce(source,t);
    notes.push("文件："+source.name+" · "+t.unit+" · "+blankChoices["geometry.head"][t.head]+" · "+
      blankChoices["geometry.frame"][t.frame],"拖点 "+tow.join(", ")+" m · 间距上限 "+t.ds+" m",
      (t.rest_mode==="specified"?"指定原长":"无初始应变")+" · "+fmt(g.line_length,8)+" m · "+
      (g.initial.positions.length-1)+" 单元");
    return {notes,publish:async()=>{
      const row=await publishGeometry(project,{name:source.name,file,transform:t,base:args.base});
      if (row.project_id!==project || (args.base && row.resource_id!==args.base.resource_id))
        throw Error("请核对工程几何版本。");
      return "工程几何「"+row.name+"」已入库 · v"+row.version+"，当前草稿未切换。";
    }};
  }

  function solidLabel(def) {
    return "均质实心圆 · "+def.rho+" kg/m³ · 直径 "+def.diameter_mm+" mm · 模量 "+def.modulus_gpa+" GPa";
  }

  async function projectAttachment(project,{id,args},file) {
    const kind=id.split(".")[0],grid=kind==="seabed";
    const path="projects/"+project+"/attachments/"+kind;
    const field=grid ? "environment.seabed.grid_path" : M+".csv";
    if (id.endsWith(".file")) {
      const payload=await attachment(file),base=args.base;
      const name=base?.name || file.name;
      const notes=[grid?"海床规则网格":"拖点运动轨迹",file.name+" · "+parseAsset(field,payload.data).desc,
        base?"更新 "+name+" · 基版 v"+base.version:"新建工程附件","只上传到当前工程，不更改草稿。"];
      return {notes,publish:async()=>{
        const row=await api(path,{name,data:payload.data,resource_id:base?.resource_id,base_version:base?.version_id});
        if (row.project_id!==project || row.name!==name || (base && row.resource_id!==base.resource_id))
          throw Error("请核对工程附件版本。");
        return "工程附件「"+row.name+"」已入库 · v"+row.version+"，当前草稿未切换。";
      }};
    }
    const files={...state.files},previous=fileName(state.draft,field);
    if (previous) delete files[previous];
    const result=await composeResourceDraft(project,{attachment_versions:{[kind]:args.version_id},files});
    const name=fileName(result.config,field),ref=result.attachment_refs[name];
    if (!Object.keys(args).every(k=>ref[k]===args[k])) throw Error("工程附件与审批版本不符。");
    const data=result.files[name];
    const notes=[grid?"海床规则网格":"拖点运动轨迹",sourceLabel(ref)+" → "+name,parseAsset(field,data).desc,
      ...result.reviews.map(r=>r.title),"工况保存附件快照，资源更新后不会自动替换。"];
    if (previous) notes.push("替换原附件："+previous);
    return {c:result.config,files:{...files,[name]:data},notes};
  }

  async function geometry(project,{id,args},file) {
    if (id==="geometry.library" && !state.modeling) {
      const {config:c,editor}=await composeResourceDraft(project,{geometry_version:args.version_id});
      const ref=editor.centerline,mesh=editor.remesh || null;
      if (!Object.keys(args).every(k=>ref[k]===args[k])) throw Error("工程几何与审批版本不符。");
      const g=geometryOf(c),t=ref.transform;
      const notes=[sourceLabel(ref),t.unit+" · "+blankChoices["geometry.head"][t.head]+" · "+blankChoices["geometry.frame"][t.frame],
        "原长 "+fmt(geometryOf(state.draft).length,8)+" → "+fmt(g.length,8)+" m · "+g.count+" 单元",
        "间距上限 "+t.ds+" m · "+(t.rest_mode==="specified"?"指定原长":"无初始应变")];
      for (const [k,v] of Object.entries(mesh?.bindings || {})) notes.push(k+" → 节点 "+v.node+" · "+v.s+" m");
      validate(c,notes);
      return {c,mesh,ref,notes};
    }
    const resource=id==="geometry.library" ? await pinned("geometry",project,args) : null;
    const row=resource?.row, source=await Centerline.read(resource?.file || file);
    const notes=[row ? sourceLabel(row) : source.name+" · 保存工况时才将原件存入工程库"];
    const fields=row ? null : args.fields;
    if (state.modeling) {
      const changes={"geometry.initial.kind":"xyz",...(row ? geometryFields(row,state.modeling) : fields)};
      const edit=prepareBlankEdit(changes,row?"resource":"file",row?{...source,resource:row}:source);
      const result=inspectBlank(edit.modeling.values,edit.modeling.centerline,Centerline);
      const bad=Object.keys(result.problems).find(k=>k.startsWith("geometry."));
      if (bad || !result.preview?.count) throw Error(bad ? blankLabel(bad)+"："+result.problems[bad] : "请先填写拖点和网格间距。");
      notes.push(...edit.warnings, ...Object.keys(changes).map(k=>blankLabel(k)+"："+blankValue(k,changes[k])),
        result.preview.count+" 单元 · 折线长 "+fmt(result.preview.length,8)+" m");
      if (state.modeling.centerline) notes.push("将替换原中心线。");
      return {edit,notes,apply:()=>commitBlankEdit(edit)};
    }
    const before=state.draft;
    if (!canRemesh(before) || !state.geometryLibrary) throw Error("外部缆形要求工程几何库和固定拖点的定长直线单元。");
    const tow=before.boundary?.tow_point?.position || [0,0,0], ds=val(before,"geometry.ds");
    const t=row ? {...row.transform,tow,ds} : Centerline.recipe({"geometry.ds":ds,...fields},tow);
    delete t.mesh;
    if (row && isPolyline(before)) {
      t.rest_mode=before.geometry.initial.rest_mode;
      if (t.rest_mode==="specified") t.rest_length=before.geometry.line_length;
      else delete t.rest_length;
    }
    let c, mesh=null;
    if (state.remesh || before.line?.sections || Object.values(before.loads || {}).some(v=>v?.length)) {
      const plan=planRemesh(before,t.ds,state.remesh?.policy || {kind:"uniform"},
        state.remesh?.bindings || {},source,t);
      c=plan.config;
      mesh={policy:state.remesh?.policy || {kind:"uniform"},bindings:plan.bindings};
      Object.assign(t,plan.recipe);
      verifyMeshInfo(c,mesh);
      for (const [k,v] of Object.entries(mesh.bindings)) notes.push(k+" → 节点 "+v.node+" · "+v.s+" m");
    } else {
      c={...before,geometry:Centerline.reproduce(source,t)};
    }
    const ref=row ? geometryBinding(row,t) : {name:source.name,file:source.file,transform:t};
    const g=geometryOf(c);
    notes.push(t.unit+" · "+blankChoices["geometry.head"][t.head]+" · "+blankChoices["geometry.frame"][t.frame],
      "原长 "+fmt(geometryOf(before).length,8)+" → "+fmt(g.length,8)+" m · "+g.count+" 单元",
      "间距上限 "+t.ds+" m · "+(t.rest_mode==="specified"?"指定原长":"无初始应变"));
    validate(c,notes);
    return {c,mesh,ref,notes};
  }

  async function material(project,{id,args},file) {
    const baseConfig=state.modeling ? MaterialEditor.blankConfig() : state.draft;
    const notes=[];
    let source=null, recipe=null, line, csv=null;
    let serverConfig;
    if (!state.modeling && (id==="material.solid" || id==="material.library")) {
      const result=await composeResourceDraft(project,id==="material.solid"?{solid:args}:{material_version:args.version_id});
      serverConfig=result.config;
      source=result.editor.material.source || null;
      if (id==="material.library" && !Object.keys(args).every(k=>source?.[k]===args[k]))
        throw Error("工程材料与审批版本不符。");
      recipe=result.editor.material.recipe || null;
      line=materialTarget(baseConfig,source?.definition || {mode:"solid",...args}).line;
      csv=source?.definition.csv || null;
      if (source) notes.push(source.name+" · v"+source.version);
    } else if (id==="material.solid") {
      ({line,recipe}=materialTarget(baseConfig,{mode:"solid",...args}));
    } else if (id==="material.library") {
      source=(await pinned("material",project,args)).row;
      ({line,recipe}=materialTarget(baseConfig,source.definition));
      csv=source.definition.csv || null;
      notes.push(source.name+" · v"+source.version);
    } else if (id==="curve.file") {
      const result=await AxialCurveEditor.read(file);
      line={EA:result.next};
      csv=result.source;
      notes.push(csv.name);
    } else {
      line={EA:axialTable(args.points.map(p=>[p.strain_percent,p.force_N]))};
    }
    if (recipe) notes.push(solidLabel(recipe),...(recipe.route==="dry"?[]:["水密度 "+recipe.water_density+" kg/m³"]));
    if (isAxialCurve(line.EA)) {
      checkCurveModel(baseConfig,true);
      if (AxialCurveEditor.enableIteration(baseConfig)) notes.push("同时启用 IMEX 非线性迭代。");
    }
    for (const [k,v] of Object.entries(line)) {
      if (k==="EA" && isAxialCurve(v)) {
        const end=v.points.at(-1);
        notes.push("拉力曲线 · "+v.points.length+" 点 · 末点 "+fmt(end.strain*100,8)+"% / "+end.force_N+" N");
      } else notes.push(info("line."+k)[0]+"："+v+" "+info("line."+k)[1]);
    }
    if (baseConfig.line?.sections) notes.push("分段已覆盖的属性不随基础材料改变。");
    if (state.materialSource && !source) notes.push("脱离原材料库版本，保留库内原件。");
    const candidate=MaterialEditor.prepare(recipe,source,line,csv);
    if (serverConfig && json(candidate.c)!==json(serverConfig)) throw Error("页面与后端材料换算结果不一致。");
    if (candidate.c) validate(candidate.c,notes);
    return {...candidate,notes,curve:isAxialCurve(line.EA)?line.EA:null};
  }

  async function preview(project,cmd,file) {
    const {id,args}=cmd;
    if (id.startsWith("seabed.") || id.startsWith("trajectory.")) return projectAttachment(project,cmd,file);
    if (["material.publish","material.archive","geometry.publish.file"].includes(id))
      return publication(project,cmd,file);
    if (id.startsWith("geometry.")) return geometry(project,cmd,file);
    if (id==="material.library" || id==="material.solid" || id.startsWith("curve.")) return material(project,cmd,file);
    if (id.startsWith("editor.")) {
      if (["editor.schedule","editor.payout"].includes(id) &&
          (isAxialCurve(state.draft.line?.EA) || state.draft.line?.sections || isPolyline(state.draft)))
        throw Error("外部折线、分段材料和拉力曲线要求定长，不能直接切换收放缆。");
      const grid=id==="editor.seabed" && args.kind==="grid" ? await attachment(file) : null;
      const edit=agentEditor.prepare(id,args,grid);
      if (id==="editor.history") {
        const target=(args.action==="undo"?state.history:state.redo).at(-1);
        edit.c=target.draft;
        edit.historyValues=target.modeling?.values;
        edit.apply=()=>{
          if ((args.action==="undo"?state.history:state.redo).at(-1)!==target)
            throw Error("草稿历史已变化。");
          restoreDraftStep(args.action);
          if (state.draft!==target.draft || state.modeling!==target.modeling)
            throw Error("恢复的草稿与审批目标不符。");
        };
      }
      return {...edit,notes:[edit.text]};
    }
    const next=await agentModeling.preview({id,args,project});
    if (id==="boundary.trajectory") {
      const asset=await attachment(file), key=M+".csv", name=fileName(next.c,key);
      const {rows,desc}=parseAsset(key,asset.data);
      if (+rows[0].time>0 || +rows.at(-1).time<val(next.c,"time.t_end")) throw Error("轨迹未覆盖完整计算时段。");
      if (!name || name.includes("..") || /[:\\]|^\//.test(name) ||
          name===fileName(next.c,"environment.seabed.grid_path")) throw Error("轨迹附件名称不可用。");
      next.files={...state.files,[name]:asset.data};
      next.notes.push((state.files[name]?"替换":"绑定")+"轨迹："+asset.name+" · "+desc);
      const failure=inputChecks(next.c,next.files).find(x=>x.level==="fail");
      if (failure) throw Error(failure.message);
    }
    return next;
  }

  async function attachment(file) {
    if (!file || file.size>16*1024*1024) throw Error("请选择不超过 16 MiB 的文件。");
    return {name:file.name,data:encode(new Uint8Array(await file.arrayBuffer()))};
  }
  return {preview};
})();
