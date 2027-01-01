// Shared by the preview and the service. No user-defined object paths.
const sweepLimit=32;
const flowPath="environment.water.current.velocity";

function sweepFields(c) {
  const dry=route(c)==="dry", line=route(c)==="line";
  const list=[];
  function add(key,label,unit,value=val(c,key)) {
    const [title,symbol]=info(key);
    if (key.startsWith("line.") && Array.isArray(c.line?.sections) && Array.isArray(c.line.materials)) {
      const profiles=new Map(c.line.materials.map(p=>[p.name,p]));
      const overrides=c.line.sections.map(s=>Object.hasOwn(profiles.get(s.material) || {},key.slice(5)));
      if (overrides.every(Boolean)) return;
      if (overrides.some(Boolean)) label="基础"+(label || title)+"（仅继承段）";
    }
    list.push({key,label:label || title,unit:unit ?? symbol,value});
  }
  if (line) {
    for (const [i,a] of ["X","Y","Z"].entries())
      add(flowPath+"."+i,"来流 "+a,"m/s",val(c,flowPath)[i]);
  }
  if (!dry && !isPolyline(c)) add("geometry.ds","网格尺寸","m");
  add("time.dt","时间步","s");
  add("time.t_end","计算时长","s");
  if (!hasAxialCurve(c)) add("line.EA","轴向刚度 EA","N");
  if (!line || base(c)==="der-axial-bending") add("line.EI","弯曲刚度 EI","N·m²");
  add("line.mass_per_length");
  if (!dry) {
    for (const key of ["wet_weight_per_length","diameter","Cd_n","Cd_t","damping_per_length"]) add("line."+key);
    if (c.line?.added_mass_enabled) {
      add("line.Ca_n"); add("line.Ca_t");
    }
    add("environment.water.rho");
  }
  if (moving(c) && !control(c)) add(P+".speed","收放基准速度","m/s");
  if (line && sea(c)!=="none") {
    const suffix = c.contact?.normal?.basis === "per-reference-length" ? "_per_length" : "";
    for (const k of ["contact.normal.stiffness"+suffix,"contact.normal.damping"+suffix,F+".static_coefficient",F+".dynamic_coefficient"])
      if (Number.isFinite(get(c,k))) add(k);
  }
  // Never stretch a bound material interval or move a load as a side effect.
  if (line && canRemesh(c) && !isPolyline(c) && !c.line?.sections &&
      !meshPointLoads(c).length && !c.loads?.distributed_forces?.length &&
      ["horizontal-x","vertical-down"].includes(c.geometry?.initial?.kind))
    add("geometry.line_length","缆长","m");
  return list;
}

function sweepValues(text) {
  const parts=text.trim().split(/[\s,，;；]+/);
  if (parts.some(v=>!/^[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:e[-+]?\d+)?$/i.test(v) || !Number.isFinite(+v)))
    throw Error("请填写数值，多个值用逗号分隔");
  return parts.map(Number);
}

function sweepPlan(source,axes,remesh) {
  const fields=sweepFields(source);
  if (!Array.isArray(axes) || !axes.length || axes.length>3) throw Error("可选 1 至 3 个扫描参数");
  const keys=new Set();
  let groups=[[]];
  for (const {key,values} of axes) {
    if (!fields.some(f=>f.key===key)) throw Error("当前模型不支持该扫描参数："+key);
    if (keys.has(key)) throw Error("扫描参数不能重复");
    keys.add(key);
    if (!Array.isArray(values) || !values.length || !values.every(Number.isFinite)) throw Error("扫描值须为有限数值");
    if (new Set(values).size!==values.length) throw Error("同一参数的取值不能重复");
    if (groups.length*values.length>sweepLimit) throw Error("每批最多 "+sweepLimit+" 组组合");
    groups=groups.flatMap(row=>values.map(v=>[...row,v]));
  }
  if (keys.has("geometry.line_length") && remesh) throw Error("含重划绑定的工况请先单独核对缆长");
  const oldCount=geometryOf(source).count;
  return groups.map((values,index)=>{
    const config=JSON.parse(JSON.stringify(source));
    const names=[], notes=[];
    axes.forEach(({key},i)=>{
      const {label,unit}=fields.find(f=>f.key===key);
      names.push(label+"="+values[i]+(unit==="1" ? "" : unit));
      if (key.startsWith(flowPath+".")) {
        const vector=[...val(config,flowPath)];
        vector[Number(key.at(-1))]=values[i];
        put(config,flowPath,vector);
        put(config,"environment.water.current.kind",vector.some(v=>v!==0) ? "constant" : "still");
      } else put(config,key,values[i]);
    });
    // A fixed line with only a legacy node number needs an explicit decision.
    let error="", info=remesh;
    const fixedScan = canRemesh(source) && (remesh || source.line?.sections || meshPointLoads(source).length || source.loads?.distributed_forces?.length);
    if (keys.has("geometry.ds") && val(config,"geometry.ds")>0 && fixedScan) {
      try {
        const policy=remesh?.policy || {kind:"uniform",breaks:[]};
        const plan=planRemesh(source,val(config,"geometry.ds"),policy,meshBindings(source,remesh?.bindings));
        config.geometry=plan.config.geometry;
        if (source.line?.sections) config.line.sections=plan.config.line.sections;
        if (source.loads) config.loads=plan.config.loads;
        info={policy,bindings:plan.bindings};
        notes.push("复核绑定 · "+plan.after.count+" 单元");
      } catch (e) { error=e.message; }
    } else if (keys.has("geometry.ds") && val(config,"geometry.ds")>0) {
      const count=geometryOf(config).count;
      if (count!==oldCount) {
        const loads=config.loads || {};
        for (const item of [...(loads.nodal_forces || []),...(loads.spring_dampers || [])]) {
          if (item.node===oldCount) {
            item.node=count;
            if (!notes.length) notes.push("末端 #"+oldCount+" → #"+count);
          } else if (item.node!==0) error="内部节点 #"+item.node+" 的载荷或弹簧需重新定位";
        }
      }
    }
    const issues=validateSolverCase(config);
    const fail=issues.find(x=>x.level==="fail"), warn=issues.find(x=>x.level==="warn");
    if (!error && fail) error=fail.path+"："+fail.message;
    if (warn) notes.push(warn.message);
    return {config,values,error,...(info ? {remesh:info} : {}),note:notes.join(" · "),name:String(index+1).padStart(2,"0")+" · "+names.join(" / ")};
  });
}
