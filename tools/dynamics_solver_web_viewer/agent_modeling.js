// Build an isolated F23 candidate. Only the originating page can apply it after approval.
const agentModeling = (() => {
  const mayMatch = text => /缆形|缆几何|中心线|几何库|几何版本|分段材料|均匀材料|第\d+段|网格|重划|加密|缆口渐变|集中力|点力|分布力|弹簧|缆口弯矩|缆口铰接|拖点|平台位姿/.test(text);
  const handles = id => /^(geometry|material|mesh|load|boundary)\./.test(id);
  const xyz = v => "("+v.join(", ")+")";
  const meshNames = {uniform:"均匀",local:"区间加密",graded:"缆口渐变",curvature:"曲率加密"};
  const types = {"load.point":"nodal_forces","load.distributed":"distributed_forces","load.spring":"spring_dampers"};

  function context(group) {
    if (state.result || state.busy || state.monitor) throw Error("请先回到可编辑的建模视图");
    if (group==="geometry" && state.modeling) return {};
    const c=state.draft;
    if (!c || state.modeling) throw Error("请先核对建模输入并生成草稿。");
    const g=geometryOf(c);
    const facts={route:route(c),element:base(c),length_m:g.length,ds_m:val(c,"geometry.ds"),elements:g.count};
    if (group==="case") {
      const flow=c.environment?.water?.current;
      if (!state.caseId || !state.revision_id || state.draftDirty || flow?.kind!=="constant")
        throw Error("请先打开已保存的均匀来流工况，或先处理未保存的草稿。");
      facts.velocity=flow.velocity;
    }
    if (["material","mesh"].includes(group) && c.line?.sections) {
      facts.sections=sectionSummary(c).ranges.map(({start,end,material,EA,wet})=>{
        const profile=c.line.materials.find(p=>p.name===material);
        const row={start,end,material,EA,wet_weight_per_length:wet};
        for (const k of ["EI","mass_per_length","diameter"]) row[k]=profile[k] ?? val(c,"line."+k);
        return row;
      });
    }
    if (["mesh","load","material"].includes(group)) {
      facts.loads=[];
      for (const type of Object.values(types)) {
        for (const [i,row] of (c.loads?.[type] || []).entries()) {
          if (type==="distributed_forces") {
            facts.loads.push({type,s0:row.s0,s1:row.s1,binding:row.reference || "fairlead",density:row.force_per_length});
          } else {
            const b=state.remesh?.bindings?.["loads."+type+"."+i];
            facts.loads.push({type,node:row.node,station_m:g.station(row.node),binding:b?.kind || "unresolved",
              force:row.force,anchor:row.anchor});
          }
        }
      }
    }
    if (group==="boundary") {
      const tow=c.boundary?.tow_point;
      Object.assign(facts,{motion:motion(c),position:tow?.position,velocity:tow?.motion?.velocity});
    }
    return facts;
  }

  function geometryPreview(item) {
    if (item.id==="geometry.import") {
      if (!state.modeling) throw Error("请在空白工况中导入中心线。已生成的工况可通过工程几何库切换版本。");
      const fields = {"geometry.initial.kind":"xyz","geometry.unit":"m","geometry.head":"first","geometry.frame":"global",...item.args.fields};
      const notes = ["由你选择 CSV 或 TXT 文件，导入后核对原长和网格。"];
      if (state.modeling.centerline) notes.push("将替换当前草稿的中心线。");
      if ("geometry.line_length" in state.modeling.values) notes.push("将移除原直线预设的缆长。");
      for (const [k,v] of Object.entries(fields)) notes.push(blankLabel(k)+"："+blankValue(k,v));
      return {fields,notes};
    }
    if (!state.geometryLibrary || (!state.modeling && !(state.draft && isPolyline(state.draft))))
      throw Error("请先打开本工程的空白工况或外部折线工况。");
    return sourceFile(item.project,item.args.version).then(async ({row,file})=>{
      if (row.sha256!==item.sha256 || row.project_id!==item.project || row.version_id!==item.args.version)
        throw Error("几何原件与请求版本不符。");
      const source = await Centerline.read(file);
      const notes=[sourceLabel(row)+" · "+row.points+" 个原始点"];
      if (!state.modeling) return {source,row,notes:[...notes,"打开网格差异对照，确认后才替换。"]};
      const fields = {"geometry.initial.kind":"xyz", ...geometryFields(row,state.modeling)};
      for (const [k,v] of Object.entries(fields)) notes.push(blankLabel(k)+"："+blankValue(k,v));
      return {source:{...source,resource:row},fields,notes};
    });
  }

  async function applyBlank(changes, origin, confirmChange, recheck, source) {
    const before=state.modeling, epoch=draftEpoch;
    if (!before || state.busy) throw Error("请先打开空白草稿。");
    const edit=prepareBlankEdit(changes,origin,source);
    if (source && before.centerline && origin==="file")
      edit.warnings.unshift("使用 "+source.name+" 替换草稿中的中心线？");
    if (edit.warnings.length) {
      if (!await confirmChange(source?"导入缆形":"调整草稿",edit.warnings.join(" "),"确认替换"))
        throw Error("已保留原草稿。");
      await recheck();
      if (epoch!==draftEpoch || state.modeling!==before || state.busy) throw Error("草稿已变化，请重新核对。");
    }
    commitBlankEdit(edit);
  }

  async function applySource(source, fields, confirmChange, recheck) {
    // The form initializes defaults on entering XYZ. Explicit units and alignment must follow that switch.
    const changes={"geometry.initial.kind":"xyz",...fields};
    const values={...state.modeling.values,...changes};
    delete values["geometry.line_length"];
    if (values["geometry.rest_mode"]!=="specified") delete values["geometry.rest_length"];
    const check = inspectBlank(values,source,Centerline);
    for (const key of ["geometry.file","geometry.frame","geometry.ds","geometry.rest_length"]) {
      if (check.problems[key] && check.problems[key]!=="未填写") throw Error(check.problems[key]);
    }
    if (!check.preview) throw Error("中心线预览未生成，请检查转换参数。");
    await applyBlank(changes,source.resource?"resource":"file",confirmChange,recheck,source);
    const preview=state.blankCheck.preview;
    if (state.modeling.centerline!==source || !preview || check.preview.length!==preview.length ||
        check.preview.count!==preview.count || json(check.preview.nodes)!==json(preview.nodes))
      throw Error("导入结果和预览不符，请撤销并检查转换参数。");
    const gaps=Object.keys(state.blankCheck.problems).map(blankLabel);
    return "已读入 "+source.name+" · 原折线 "+fmt(preview.length,8)+" m · "+preview.count+" 单元。"+
      (gaps.length ? "待补或修正："+gaps.join("、") : "可核对建模输入。");
  }

  async function remesh(next, args) {
    const {c,ref,notes} = next;
    if (!state.meshRebinding || !canRemesh(c)) throw Error("重划仅支持固定拖点、定长直线单元。");
    const ds = args.ds ?? val(c,"geometry.ds");
    const policy = {breaks:state.remesh?.policy?.breaks || [], ...args.policy};
    const choices=meshBindings(c,state.remesh?.bindings);
    const loads=meshPointLoads(c);
    for (const [key,b] of Object.entries(args.bindings || {})) {
      if (!loads.some(r=>r.key===key)) throw Error("指定的载荷序号不存在："+key);
      choices[key]=b;
    }
    for (const {key,type,i} of loads) {
      if (!choices[key]) throw Error(loadNames[type]+(i+1)+" 尚未指定绑定方式。请在重划指令后补充，例如：集中力1绑定末端，弹簧1绑定材料位置2.5 m。");
    }
    let source;
    if (ref) {
      const file = ref.file || (await sourceFile(ref.project_id,ref.version_id)).file;
      source = await Centerline.read(file);
    }
    const plan=planRemesh(c,ds,policy,choices,source,ref?.transform);
    next.c=plan.config;
    next.ref=ref ? {...ref,transform:plan.recipe} : null;
    next.mesh={policy,bindings:plan.bindings};
    notes.push(meshNames[policy.kind]+" · "+plan.before.count+" → "+plan.after.count+" 单元，原长 "+
      fmt(plan.before.length,8)+" → "+fmt(plan.after.length,8)+" m");
    for (const {key,type,i,node} of loads) {
      const b=plan.bindings[key];
      notes.push(loadNames[type]+(i+1)+" · "+bindingNames[b.kind]+"：#"+node+" → #"+b.node+
        "，原长位置 "+fmt(plan.before.station(node),8)+" → "+fmt(b.s,8)+" m");
    }
    for (const b of c.loads?.distributed_forces || [])
      notes.push((b.reference==="material"?"材料固定":"距口固定")+" "+b.s0+" 至 "+b.s1+" m 保留");
  }

  async function materials(next,item) {
    const {c,notes}=next;
    if (!state.meshRebinding || !canRemesh(c)) throw Error("分段材料仅支持固定拖点、定长直线单元。");
    if (item.id==="material.uniform") {
      if (!c.line?.sections) throw Error("当前已是均匀材料。");
      delete c.line.sections;
      delete c.line.materials;
      notes.push("移除全部材料分段，保留当前网格，使用基础参数。");
      return;
    }
    if (item.id==="material.change") {
      const {index,field,factor,value}=item.args;
      const section=c.line?.sections?.[index];
      if (!section) throw Error("未找到目标材料段。");
      const profiles=c.line.materials;
      let profile=profiles.find(p=>p.name===section.material);
      const old=profile[field] ?? val(c,"line."+field);
      const updated=value ?? old*factor;
      if (!Number.isFinite(updated) || old===updated) throw Error("参数无变化或超出范围。");
      if (c.line.sections.some(s=>s!==section && s.material===profile.name)) {
        const name=profile.name+" · 第"+(index+1)+"段";
        if (profiles.some(p=>p.name===name)) throw Error("独立材料名称已存在，请手动核对。");
        profile={...profile,name};
        profiles.push(profile);
        section.material=name;
        notes.push("原材料被其他段共用，仅为本段复制一份。");
      }
      profile[field]=updated;
      const [label,unit]=info("line."+field);
      notes.push("第"+(index+1)+"段 "+profile.name+" · "+label+" "+old+" → "+updated+" "+(unit || ""));
      checkSections(c,geometryOf(c));
      return;
    }
    c.line ??= {};
    Object.assign(c.line,item.args);
    const g=geometryOf(c);
    checkSections(c,g,false);
    const total=sectionSummary(c);
    notes.push("替换分段表，未指定的属性沿用基础值。总质量 "+fmt(total.mass,8)+" kg，湿重 "+fmt(total.weight,8)+" N");
    for (const [i,row] of c.line.sections.entries()) {
      const {name,...props}=c.line.materials.find(p=>p.name===row.material);
      notes.push((c.line.sections[i-1]?.end ?? 0)+" 至 "+row.end+" m："+name+" "+
        Object.entries(props).map(([k,v])=>k+"="+v+" "+info("line."+k)[1]).join("，"));
    }
    try { checkSections(c,g); }
    catch { await remesh(next,{policy:state.remesh?.policy || {kind:"uniform"}}); }
  }

  function stationNode(g,target) {
    if (target.kind==="tip") return g.count;
    if (target.kind==="head") return 0;
    if (target.kind==="node") return target.node;
    let lo=0, hi=g.count;
    while (hi-lo>1) {
      const mid=Math.floor((lo+hi)/2);
      if (g.station(mid)<target.s) lo=mid; else hi=mid;
    }
    const node=[lo,hi].find(i=>Math.abs(g.station(i)-target.s)<=Math.max(1e-12,1e-10*g.length));
    if (node==null) throw Error("该材料位置不在节点上，请先重划网格并保留分界 "+target.s+" m。");
    return node;
  }

  function load(next,{id,args}) {
    const {c,notes}=next;
    const type=id==="load.adjust" ? "nodal_forces" : types[id] || args.type;
    if (route(c)==="dry" || (route(c)==="wet" && type!=="nodal_forces")) throw Error("当前路线没有这种载荷。");
    const path="loads."+type, rows=get(c,path,[]), index=args.index ?? rows.length;
    if (args.index!=null && !rows[index]) throw Error("指定的载荷序号不存在。");
    const key=path+"."+index, title=loadNames[type]+(index+1);
    if (id==="load.adjust") {
      const row=rows[index], force=args.force ?? row.force.map(x=>x*args.factor);
      if (!force.every(Number.isFinite)) throw Error("集中力数值超出范围。");
      notes.push(title+" · 保留节点 #"+row.node+" 和原有绑定，基准力 "+xyz(row.force)+" → "+xyz(force)+" N");
      row.force=force;
      return;
    }
    if (id==="load.remove") {
      const old=rows.splice(index,1)[0];
      notes.push("移除"+title+"："+JSON.stringify(old));
      if (next.mesh && type!=="distributed_forces") next.mesh=removedBinding(c,path,index);
      return;
    }
    if (id==="load.scale") {
      const fn=args.function;
      put(c,key+".time_function",fn ?? undefined);
      notes.push(title+" · "+(fn ? kinds[fn.kind]+"："+JSON.stringify(fn) : "恢复基准值"));
      return;
    }
    const {index:ignored,target,...props}=args;
    const row=rows[index] ? {...rows[index]} : newLoad(c,type);
    if (target) {
      const g=geometryOf(c);
      if (target.kind==="material" && !canRemesh(c)) throw Error("材料位置绑定仅支持固定拖点定长直线单元。");
      const node=stationNode(g,target);
      if (!Number.isSafeInteger(node) || node<0 || node>g.count) throw Error("载荷节点超出当前网格。");
      row.node=node;
      notes.push(title+" · "+bindingNames[target.kind]+" #"+node+" · 距口 "+fmt(g.station(node),8)+" m");
      if (canRemesh(c)) {
        next.mesh={...next.mesh,bindings:{...next.mesh?.bindings,[key]:{kind:target.kind,node,s:g.station(node)}}};
      }
      if (type==="spring_dampers") {
        if (props.stiffness<0 || props.damping<0 || props.rest_length<0) throw Error("弹簧刚度、阻尼和自由长度不能为负。");
        props.anchor_velocity ??= row.anchor_velocity ?? [0,0,0];
        notes.push("锚点 "+xyz(props.anchor)+" m，阻尼参考速度 "+xyz(props.anchor_velocity)+" m/s",
          "弹簧自由长度 "+(props.rest_length ?? row.rest_length ?? 0)+" m，刚度 "+props.stiffness+" N/m，阻尼 "+props.damping+" N·s/m");
      } else notes.push("基准力 "+xyz(props.force)+" N");
    } else {
      notes.push(title+" · "+(props.reference==="material"?"材料固定":"距口固定")+"，"+
        props.s0+" 至 "+props.s1+" m，基准合力 "+xyz(props.force_per_length.map(x=>x*(props.s1-props.s0)))+" N");
    }
    if (row.time_function) notes.push("保留原有时间函数。");
    rows[index]=Object.assign(row,props);
    put(c,path,rows);
  }

  function boundary(next,{id,args}) {
    const {c,notes}=next;
    if (route(c)!=="line") throw Error("当前路线不支持直线单元的拖点边界设置。");
    if (id==="boundary.connection") {
      prepareField(c,"tow_connection.kind",args.moment?"applied-bending-moment":"pinned");
      if (args.moment) put(c,"tow_connection.applied_moment",args.moment);
      notes.push(args.moment ? "给定弯矩 "+xyz(args.moment)+" N·m" : "铰接，不施加端弯矩。");
      return;
    }
    if (isPolyline(c)) throw Error("外部折线的固定拖点由缆口位置决定，请在几何转换中核对。");
    const {motion:q={kind:"csv"},position}=args;
    const old=motion(c);
    if (q.kind!=="fixed" && (c.line?.sections || next.mesh?.policy))
      throw Error("当前分段材料或重划策略要求固定拖点。");
    if (old==="platform-pose" || old==="csv") {
      if (!position && !["platform-pose","csv"].includes(q.kind)) throw Error("从轨迹切换时请先指定固定拖点坐标。");
    }
    prepareField(c,M+".kind",q.kind);
    if (position) put(c,"boundary.tow_point.position",position);
    for (const [k,v] of Object.entries(q)) if (k!=="kind") prepareField(c,M+"."+k,v);
    notes.push("拖点运动："+old+" → "+q.kind+"，替换原运动参数。");
    if (q.kind==="csv") notes.push("由你选择拖点轨迹 CSV，需覆盖整个计算时段。");
    else if (q.kind==="platform-pose") notes.push("平台位姿 "+q.samples.length+" 帧，安装偏移 "+xyz(q.offset_body)+" m");
    else notes.push("基准位置 "+xyz(c.boundary.tow_point.position)+" m");
    if (!canRemesh(c) && next.mesh) {
      notes.push("切换后保留节点编号，清除仅适用固定拖点的重划绑定。");
      next.mesh=null;
    }
  }

  async function preview(item) {
    if (state.result || state.projectId!==item.project) throw Error("请回到目标工程建模视图。");
    if (item.id.startsWith("geometry.")) return geometryPreview(item);
    if (!state.draft || state.modeling) throw Error("请先核对建模输入并生成工况草稿。");
    const next={c:structuredClone(state.draft),ref:state.geometryRef,mesh:state.remesh,notes:[]};
    if (item.id==="mesh.remesh") await remesh(next,item.args);
    else if (item.id.startsWith("material.")) await materials(next,item);
    else if (item.id.startsWith("load.")) load(next,item);
    else if (item.id.startsWith("boundary.")) boundary(next,item);
    else throw Error("没有对应的建模动作。");
    if (item.id==="boundary.trajectory") return next;
    if (next.mesh) verifyMeshInfo(next.c,next.mesh);
    const issues=inputChecks(next.c,state.files);
    const failure=issues.find(x=>x.level==="fail");
    if (failure) throw Error(failure.message);
    for (const warning of issues.filter(x=>x.level==="warn").slice(0,3)) next.notes.push("注意："+warning.message);
    if (json(state.draft)===json(next.c) &&
        json(state.remesh)===json(next.mesh) && json(state.geometryRef)===json(next.ref))
      throw Error("与当前输入一致，未修改。");
    return next;
  }

  function pickTrajectory(candidate,recheck,notify) {
    const input=document.createElement("input");
    input.type="file";
    input.accept=".csv";
    input.oncancel=()=>notify("已取消选择，保留原草稿。",true);
    input.onchange=async()=>{
      try {
        const file=input.files[0];
        if (!file || file.size>16*1024*1024) throw Error("请提供不超过 16 MiB 的轨迹文件。");
        const bytes=encode(new Uint8Array(await file.arrayBuffer()));
        await recheck();
        const {c,ref,mesh}=candidate;
        const key=M+".csv", name=fileName(c,key);
        const {rows,desc}=parseAsset(key,bytes);
        if (+rows[0].time>0 || +rows.at(-1).time<val(c,"time.t_end"))
          throw Error("轨迹未覆盖完整计算时段。");
        const files={...state.files,[name]:bytes};
        const failure=inputChecks(c,files).find(x=>x.level==="fail");
        if (failure) throw Error(failure.message);
        if (state.files[name] && state.files[name]!==bytes) {
          if (!await assistant.confirmAction("替换拖点轨迹","使用 "+file.name+" 替换草稿中的拖点轨迹？","确认替换"))
            throw Error("已取消替换。");
          await recheck();
        }
        commit(c,files,state.plan,ref,mesh);
        if (state.files[name]!==bytes || motion(state.draft)!=="csv") throw Error("轨迹回读失败。");
        notify("已绑定 "+file.name+" · "+desc+"，未保存或计算。");
      } catch (e) { notify(e.message,true); }
    };
    input.click();
  }

  async function apply({item,candidate},recheck,notify,confirmChange) {
    if (item.id==="boundary.trajectory") {
      pickTrajectory(candidate,recheck,notify);
      return {waiting:true,text:"请选择包含 time,x,y,z 的 CSV 轨迹。"};
    }
    if (item.id==="geometry.import") {
      pickCenterline(async source=>{
        await recheck();
        notify(await applySource(source,candidate.fields,assistant.confirmAction,recheck));
      },message=>notify(message,true));
      return {waiting:true,text:"请在文件窗口选择 CSV 或 TXT，尚未导入。"};
    }
    if (item.id==="geometry.use") {
      if (candidate.row) {
        await compareGeometry(candidate.source,geometryBinding(candidate.row));
        return {text:"已打开几何对照，尚未应用。"};
      }
      return {text:await applySource(candidate.source,candidate.fields,confirmChange,recheck)};
    }
    // The host rechecked the input snapshot, actor, grant and case revision after approval.
    const {c,mesh,ref}=candidate;
    commit(c,state.files,state.plan,ref,mesh);
    if (state.draft!==c || state.remesh!==mesh || state.geometryRef!==ref) throw Error("草稿回读未通过，请核对。");
    const g=geometryOf(state.draft);
    return {text:"已应用到草稿："+item.label+" · "+g.count+" 单元 · 原长 "+fmt(g.length,8)+" m。未保存或计算。"};
  }
  return {handles,mayMatch,context,preview,apply,applyBlank};
})();
