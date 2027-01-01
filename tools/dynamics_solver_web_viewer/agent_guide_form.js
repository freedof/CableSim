// Each guide owns a private candidate. Field types, edits and solver checks are the
// same as in the property editor; nothing here commits, saves or runs a case.
const guidePanels = [
  ["model","模型选择"],["geometry","几何与网格"],["material","材料属性"],
  ["boundary","边界条件"],["water","水动力环境"],["seabed","海床与接触"],
  ["loads","外部载荷"],["payout","收放缆控制"],["time","求解与输出"],["review","整体检查与确认"]
];

function guideCandidate(values, project) {
  const c={
    model:{element:"der-axial",integrator:"imex-axial",compression:"tension-only"},
    topology:{kind:"fixed-length"},line:{EI:0},time:{},output:{},geometry:{initial:{}},
    boundary:{kind:"fixed",tow_point:{position:vec0,motion:{kind:"fixed"}}},
    environment:{water:{current:{velocity:vec0}},seabed:{enabled:false}}
  };
  applyGuideValues(c,values);
  return {c,project,files:{},materials:null,plan:null,remesh:null,ref:null,source:null};
}

function applyGuideValues(c,values) {
  for (const [k,v] of Object.entries(values)) {
    if (k.startsWith("geometry.") || v==null) continue;
    if (blankPosition.includes(k) || blankCurrent.includes(k)) {
      const path=k.slice(0,-2), xyz=[...get(c,path)];
      xyz[Number(k.at(-1))]=v;
      put(c,path,xyz);
    } else put(c,k,v);
  }
}

function guideFiles(s) {
  return Object.fromEntries(fileKeys(s.c).map(k=>fileName(s.c,k)).filter(k=>Object.hasOwn(s.files,k))
    .map(k=>[k,s.files[k]]));
}

function guideButton(action,title,symbol,cls="border") {
  return '<button type="button" class="'+cls+'" data-guide-action="'+esc(action)+'">'+icon(symbol)+esc(title)+'</button>';
}

function guideLoadChanges(s) {
  if (!s.loadMesh) return [];
  const g=geometryOf(s.c), prev=s.loadMesh;
  if (!g.station || !prev.station) return [];
  const moved=[];
  for (const {node,type,i} of meshPointLoads(s.c)) {
    if (node>g.count || node>prev.count || !Number.isInteger(node)) continue;
    const a=prev.station(node), b=g.station(node);
    const wasEnd=node===prev.count, atEnd=node===g.count;
    if (Math.abs(a-b)<1e-10 && wasEnd===atEnd) continue;
    moved.push(loadNames[type]+" "+(i+1)+" 仍在 #"+node+"，距口 "+fmt(a,7)+" m"+(wasEnd?"（末端）":"")+
      " → "+fmt(b,7)+" m"+(atEnd?"（末端）":wasEnd?"（现为中间节点）":"")+"。请核对第 7 步。");
  }
  return moved;
}

function guideReview(s) {
  const {c,ref}=s, g=geometryOf(c), dry=route(c)==="dry";
  const rows={"计算路线":routes[route(c)],"单元类型":names[base(c)],"材料总长":fmt(g.length,7)+" m",
    [dry?"初始跨数":"初始单元数"]:g.count,"几何来源":ref?sourceLabel(ref):isPolyline(c)?"重划网格":
      dry?"材料采样表":enums[G+".kind"][get(c,G+".kind")],
    "材料":c.line.sections?c.line.sections.length+" 段":"均匀",
    "外部载荷":Object.values(c.loads || {}).reduce((n,items)=>n+items.length,0)+" 项",
    "时间":c.time.t_end+" s · 步长 "+c.time.dt+" s"};
  if (!dry) {
    rows["起算方式"]=enums["initialization.mode"][val(c,"initialization.mode")];
    if (route(c)==="line") {
      try {
        const mesh=initialPositions(c,s.files);
        rows["拖点初始位置"]=mesh.at(0).map(lineNumber).join(", ")+" m";
        rows["末端初始位置"]=mesh.at(mesh.count).map(lineNumber).join(", ")+" m";
      } catch { /* The review also lists input errors for incomplete geometry. */ }
    }
    rows["单位长度质量"]=c.line.mass_per_length+" kg/m";
    rows["单位长度湿重"]=c.line.wet_weight_per_length+" N/m";
    rows["来流 XYZ"]=get(c,water+".velocity").join(", ")+" m/s";
  }
  const groups=inputGroups(c);
  if (s.endpoint && !isPolyline(c)) {
    rows["几何来源"]="指定两端坐标";
    rows["初始轴向应变"]=lineNumber(s.endpoint.strain*100)+"%";
  }
  rows["材料来源"]=MaterialEditor.label(MaterialEditor.snapshot(c,s.materialRecipe,s.materialSource,s.materialCsv));
  const details=guidePanels.map(([panel,title])=>{
    if (!groups[panel]) return "";
    const lines=groups[panel].flatMap(group=>group.items.flatMap(item=>{
      const k=item.path;
      if (!k) return [];
      if (s.endpoint && k===G+".kind") return [summary({初始形态:"指定两端坐标"})];
      if (s.endpoint && k===G+".tip_offset") return [];
      const value=item.selected ?? get(c,k,item.fallback);
      if (value==null) return [];
      if (k==="line.EA" && isAxialCurve(value)) return [AxialCurveEditor.chart(value)];
      const [label,unit]=info(k);
      const choices=item.options || enums[fieldKey(k)];
      const shown=choices?.[value] ?? (typeof value==="boolean"?value?"开启":"关闭":
        Array.isArray(value) && typeof value[0]==="object"?value.length+" 行":String(value));
      const index=k.match(/^loads\.[^.]+\.(\d+)\./);
      const prefix=index?group.title+" "+(Number(index[1])+1)+" · ":"";
      const suffix=!choices && /^(三维 )?(m|N|s|kg|rad|Hz|步)/.test(unit)?" "+unit.replace("三维 ",""):"";
      return [summary({[prefix+(item.label || label)]:shown+suffix})];
    }));
    if (panel==="geometry" && ref) lines.unshift(geometryFacts(ref.transform));
    if (panel==="material" && c.line.sections)
      for (const r of sectionSummary(c).ranges)
        lines.push(summary({[r.material+" · "+fmt(r.start)+" 至 "+fmt(r.end)+" m"]:axialLabel(r.EA)+" · "+r.wet+" N/m"}));
    if (!lines.length) return "";
    return '<details><summary>'+title+'</summary>'+lines.join("")+'</details>';
  }).join("");
  const large=c.geometry.initial.positions?.length>1000;
  const snippet=large?JSON.stringify(c,(k,v)=>Array.isArray(v) && v.length>1000?"已省略 "+v.length+" 项":v,2):json(c);
  return summary(rows)+details+'<details><summary>'+(large?"输入摘要":"完整输入")+
    ' · case.json</summary><pre>'+esc(snippet)+'</pre></details>';
}

async function guideProfiles(project) {
  const {items}=await api("projects/"+project+"/cases");
  return items.filter(row=>row.project_id===project && row.revision_id);
}

function guidePanel(s,key,box,check,preview) {
  const error=$("agentDecision").querySelector('[role="alert"]');
  const invalid=new Map();
  const dry=()=>route(s.c)==="dry";
  const explicit=new Set(["line.mass_per_length","line.EA","time.dt","time.t_end",H,
    ...(!dry()?["line.diameter","line.wet_weight_per_length",water+".kind","environment.water.rho","line.Cd_n","line.Cd_t"]:
      ["line.EI",P+".speed",P+".min_first_edge_length","geometry.material_knots",G+".positions",G+".material_velocities"])]);
  const hint={
    boundary:"二次杆的缆口由当前路线固定，不能指定平台运动。湿缆末端力在外部载荷中设置。",
    water:"无水载二次杆不装配湿重、阻力或附加质量。",
    seabed:"二次杆暂不支持海床接触及摩擦。",
    loads:"无水载放缆路线不支持外部载荷。",
    payout:"定长湿缆二次杆不支持收放缆或节点拆合。"
  };
  let profileRows, profileLabel="", pendingRoute=null, refreshMaterial;
  const notify=message=>{
    error.textContent=message;
    if (message) error.scrollIntoView({block:"nearest"});
  };
  function chooseModel(target) {
    const c=s.c, prev=route(c);
    if (prev===target) return;
    const next=guideCandidate({},s.project).c;
    if (target!=="line") {
      next.model={element:"quadratic-rod"};
      delete next.boundary;
      if (target==="dry") {
        delete next.environment;
        next.geometry={material_knots:[],initial:{kind:"greville-samples",positions:[],material_velocities:[]}};
        next.topology={kind:"payout-retrieval",payout_retrieval:{}};
        next.output.material_bands=[];
      } else {
        next.model.mass_discretization="consistent";
        delete next.environment.seabed;
        next.environment.water.current.kind="still";
      }
    }
    for (const k of ["line.mass_per_length","line.EA","time.dt","time.t_end",H])
      if (get(c,k)!=null) put(next,k,get(c,k));
    Object.assign(s,{c:next,files:{},materials:null,plan:null,remesh:null,ref:null,source:null,curve:null,resetRoute:true,materialRecipe:null,materialSource:null,materialCsv:null,loadMesh:null});
    pendingRoute=null;
  }
  function changeRoute(target) {
    if (s.geometryReady || !s.resetRoute && s.c.line.mass_per_length!=null) pendingRoute=target;
    else chooseModel(target);
  }
  function materialTools() {
    return '<details class="guideTools"><summary>从已保存工况复制参数</summary>'+
        '<div id="guideProfiles">'+guideButton("profiles","读取本工程材料","Library")+'</div></details>'+
      (profileLabel?note(esc(profileLabel)):"");
  }
  function slot({slot,data}) {
    const c=s.c;
    switch(slot) {
      case "steps": return '<div id="guideStepAdvice"></div>';
      case "sections": return '<div id="guideSections">'+guideButton("sections","设置分段材料","Layers")+'</div>';
      case "plan": return '<details class="guideTools"><summary>生成收放时序</summary>'+
        note("替换速度曲线并更新结束时间，启用材料输运，含回收时启用双向输运。")+
        speedPlanFields(s.plan || defaultPlan)+guideButton("schedule","生成速度曲线","ChartLine")+'</details>';
      case "add": return guideButton("add:"+data.path,"添加"+data.title,"Plus");
      case "remove": return '<div class="guidePair">第 '+(data.i+1)+' 项'+guideButton("remove:"+data.k,"移除","Trash2")+'</div>';
      case "tip": return guideButton("tip:"+data,"选末端 #"+geometryOf(c).count,"MapPin");
      case "material": return materialLabel(c,data);
      case "pose": return note("每行：时间 (s)，X、Y、Z (m)，横摇、纵摇、艏摇 (rad)。");
      case "greville": return note("材料分界 K 行；初始位置和材料速度分别 K+1 行，每行 XYZ 三列。");
      case "wet": return note("固定长度、静水，仅支持末端集中力。积分器由二次杆内部指定。");
      case "polylineTow": return note("外部网格要求固定拖点。坐标："+esc(c.geometry.initial.positions[0].join(", "))+" m");
      case "control": return note("恒张力与给定速度互斥。控制器自动启用双向材料输运。");
      case "transport": return note("正速度放缆，负速度收缆。");
      case "friction": return summary({有效静摩擦:friction(c)[0].join(" · "),有效动摩擦:friction(c)[1].join(" · ")});
      default: return "";
    }
  }
  function renderItem(item) {
    if (item.slot) return slot(item);
    const c=s.c, k=item.path, line=route(c)==="line";
    if (k==="route") return "";
    if (k==="boundary.tow_point.position")
      return s.endpoint?endCoordinates(c.boundary.tow_point.position,s.endpoint.preview.end,true):
        field(c,k,{guide:true,label:towPositionLabel(c)});
    if (s.endpoint && k===M+".kind")
      item={...item,options:Object.fromEntries(["fixed","constant-velocity"].map(m=>[m,enums[k][m]]))};
    if (k==="model.element") return "";
    if (c.line.sections && k===M+".kind") return note("分段材料仅支持固定拖点，不能指定运动轨迹。");
    if (c.line.sections && k==="topology.kind")
      item={...item,options:{"fixed-length":"固定长度"}};
    if (k==="model.imex_axial_nonlinear_enabled" &&
      ((base(c)==="centerline-lumped" && moving(c)) || c.model.integrator!=="imex-axial")) return "";
    if (k==="line.EI" && line && base(c)!=="der-axial-bending" && !c.line.EI) return "";
    if (k==="tow_connection.kind" && (base(c)!=="der-axial-bending" || c.model.integrator!=="imex-axial")
        && !c.tow_connection?.applied_moment && get(c,k)!=="applied-bending-moment")
      item={...item,options:{pinned:enums[k].pinned}};
    if (k===water+".velocity" && get(c,water+".kind")!=="constant") return "";
    if (!line && k===water+".kind") return note("定长湿缆二次杆仅支持静水。");
    if (!line && k===V+".kind") return "";
    if (info(k)[1]==="文件选择")
      return guideButton("asset:"+k,get(c,k) && s.files[get(c,k)]?"替换文件":"绑定文件","Upload")+
        note(esc(s.files[get(c,k)]?get(c,k):"未绑定 · "+info(k)[0]));
    const suggested=s.suggestions.has(k)?" · 建议":"";
    return field(c,k,{...item,guide:true,explicit:explicit.has(k),label:(item.label || info(k)[0])+suggested});
  }
  function render() {
    const c=s.c,r=route(c), line=r==="line";
    let groups=inputGroups(c)[key] || [];
    let head="";
    if (key==="model") {
      head=field(c,"model.element",{guide:true,selected:base(c),options:names})+
        (line?"":field(c,"route",{guide:true,label:"二次杆路线",selected:r,options:{wet:routes.wet,dry:routes.dry}}));
      if (pendingRoute) head+='<div class="guideError">切换路线将重置当前引导中的专用参数、载荷和附件。保留质量、EA、时间步及输出间隔。</div>'+
        guideButton("switch","确认切换","Check")+guideButton("keep","保留当前路线","X");
      if (r==="dry") head+=note("无水载放缆使用材料采样表和内部积分器，不接受湿缆设置。");
    }
    if (key==="material") {
      const controls=new Map(groups.flatMap(g=>g.items).filter(x=>x.path).map(x=>[x.path,x]));
      head=MaterialEditor.html(c,s.materialRecipe,k=>controls.has(k)?renderItem(controls.get(k)):"")+materialTools();
      groups=groups.filter(g=>g.items.some(i=>i.slot==="sections"));
      if (!canRemesh(c)) head+=note("分段材料需要定长、固定拖点的直线单元。");
    }
    if (key==="boundary" && line) {
      head=note("末端默认为自由端。末端牵引、弹簧和阻尼在外部载荷中设置。");
      if (base(c)!=="der-axial-bending" || c.model.integrator!=="imex-axial")
        head+=note("施加端弯矩需要弯曲 DER 与 IMEX。");
    }
    if (key==="payout" && (isPolyline(c)||c.line.sections))
      head=note("外部折线和分段材料目前仅支持定长、固定拖点。");
    if (key==="loads" && r==="wet") head=note("仅允许末端集中力，不支持分布载荷或弹簧。");
    if (key==="time" && r!=="dry") head=note("静力平衡只影响起始状态。输出间隔按主时间步数填写。");
    if (key==="water" && s.materialRecipe && !dry()) head='<div id="guideWetWeight"></div>';
    if (key==="payout" && s.loadMesh) head+='<div id="guideLoadCheck"></div>';
    box.innerHTML=head+(groups.length?groups.map(({title,items})=>{
      const content=items.map(renderItem).join("")+
        (items.some(i=>i.path==="initialization.mode") ? EquilibriumView.panel(c) : "");
      return content?block(title,content):"";
    }).join(""):key==="material"?"":note(hint[key] || "此路线不适用。"));
    if (key==="material") bindMaterial();
    if (key==="time") EquilibriumView.bind(box,s.project,()=>s.c,verify,()=>s.files);
    if (key==="material" && s.materials && $("guideSections")) {
      s.materials.c=c;
      s.materials.g=geometryOf(c);
      displaySections(s.materials,$("guideSections"));
    }
    icons();
    refresh();
  }
  function bindMaterial() {
    refreshMaterial=MaterialEditor.bind(box,{
      config:()=>s.c,recipe:s.materialRecipe,project:s.project,source:s.materialSource,explicit:true,
      csv:s.materialCsv,apply:(recipe,source=null,line=null,csv=null)=>{
        check();
        if (invalid.size) throw Error(invalid.values().next().value);
        if (recipe) {
          MaterialEditor.write(s.c,recipe);
          s.suggestions.delete("environment.water.rho");
          profileLabel="";
        }
        if (line) {
          Object.assign(s.c.line,line);
          if (isAxialCurve(line.EA) && AxialCurveEditor.enableIteration(s.c)) s.c.model.imex_axial_nonlinear_enabled=true;
          profileLabel="";
        }
        s.materialRecipe=recipe;
        s.materialSource=source;
        s.materialCsv=csv;
        s.massAcknowledged=null;
        render();
      }
    });
  }
  function refresh() {
    if (!box.isConnected) return;
    const c=s.c;
    if ($("guideWetWeight")) $("guideWetWeight").textContent=
      "实心圆截面换算 · 湿重随水密度更新："+lineNumber(c.line.wet_weight_per_length)+" N/m";
    if ($("guideLoadCheck")) $("guideLoadCheck").innerHTML=guideLoadChanges(s).map(m=>note(esc(m))).join("");
    const steps=box.querySelector("#guideStepAdvice");
    if (steps) steps.innerHTML=timeStepPanel(c,timeStepAdvice(c,true));
    const issues=inputChecks(c,s.files);
    const message=issues.find(i=>i.level==="fail" && panelFor(i.path)===key);
    if (invalid.size || message) error.textContent=invalid.values().next().value || message.message;
    else error.textContent="";
    preview(issues);
  }
  function edit(target) {
    const c=s.c,k=target.dataset.guide;
    if (!k) return;
    const v=fieldValue(target,c,k);
    invalid.delete(target);
    s.suggestions.delete(k);
    if (k==="route") changeRoute(v);
    else if (k==="model.element" && v==="quadratic-rod") changeRoute("wet");
    else {
      if (k==="model.element" && route(c)!=="line") {
        changeRoute("line");
        if (pendingRoute) { pendingRoute=v; render(); return; }
      }
      if (k===P+".speed" || k.startsWith(V+".") || k==="topology.kind" || k==="regulation") s.plan=null;
      const change=prepareField(s.c,k,v);
      if (change) s.c=change.config;
      if (k==="model.element" && v!=="centerline-lumped" && s.c.model.mass_discretization==="lumped")
        delete s.c.model.mass_discretization;
      if ((base(s.c)==="centerline-lumped" && moving(s.c)) || s.c.model.integrator!=="imex-axial")
        delete s.c.model.imex_axial_nonlinear_enabled;
      if (k===water+".kind" && v==="constant" && !get(c,water+".velocity")) put(c,water+".velocity",vec0);
      if (k==="line.added_mass_enabled" && v)
        for (const path of blankAdded) s.suggest(path);
      if (k==="model.element" && s.materialRecipe && base(s.c)!==s.materialRecipe.element)
        s.materialRecipe=null;
      if (k==="line.mass_per_length") s.massAcknowledged=null;
      if (k==="environment.water.rho" && s.materialRecipe && v>0) {
        const data=MaterialEditor.withWater(s.materialRecipe,v);
        MaterialEditor.write(s.c,data);
        s.materialRecipe=data;
      }
      if (s.materialSource && (k==="model.element" || k.startsWith("line."))) {
        if (!MaterialEditor.snapshot(s.c,s.materialRecipe,s.materialSource)?.source) {
          s.materialSource=null;
          box.querySelector(".materialLibrary details")?.removeAttribute("open");
          if (key==="material") bindMaterial();
        }
      }
    }
    if (target.tagName==="SELECT" || target.type==="checkbox") {
      if (invalid.size) throw Error("请先修正当前输入。");
      render();
    } else {
      target.closest(".line").querySelector("label").textContent=target.getAttribute("aria-label").replace(/ · 建议$/,"");
      refreshMaterial?.();
      refresh();
      if (key==="material" && s.materials) reviewSections(s.materials);
    }
  }
  box.oninput=e=>{
    const target=e.target;
    if (!target.dataset.guide) return;
    EquilibriumView.invalidate(box);
    try {
      if (!invalid.has(target) && invalid.size && (target.tagName==="SELECT" || target.type==="checkbox")) {
        if (target.type==="checkbox") target.checked=!target.checked;
        else target.value=target.querySelector("[selected]")?.value || "";
        throw Error("请先修正当前输入。");
      }
      edit(target);
    } catch (e) {
      if (target.tagName!=="SELECT" && target.type!=="checkbox") invalid.set(target,e.message);
      error.textContent=e.message;
    }
  };
  async function action(button) {
    check();
    if (invalid.size) throw Error(invalid.values().next().value);
    const [op,path]=button.dataset.guideAction.split(":");
    const c=s.c;
    if (op==="switch") {
      const target=pendingRoute;
      chooseModel(names[target]?"line":target);
      if (names[target]) s.c.model.element=target;
    } else if (op==="keep") pendingRoute=null;
    else if (op==="add") {
      const items=get(c,path,[]);
      put(c,path,[...items,newLoad(c,path.split(".")[1])]);
    } else if (op==="remove") {
      const items=get(c,path.slice(0,path.lastIndexOf(".")));
      items.splice(Number(path.split(".").at(-1)),1);
    } else if (op==="tip") put(c,path+".node",geometryOf(c).count);
    else if (op==="schedule") {
      const plan=Object.fromEntries([...box.querySelectorAll("[data-plan]")].map(input=>
        [input.dataset.plan,input.tagName==="SELECT"?input.value:input.valueAsNumber]));
      const built=planSpeed(plan);
      applySpeedPlan(c,built);
      put(c,P+".material_transport_enabled",true);
      if (plan.back>0) put(c,P+".bidirectional_transport_enabled",true);
      s.plan=plan;
    } else if (op==="asset") {
      const selected=await new Promise((finish,fail)=>upload(null,s.project,null,check,
        {accept:path.endsWith("csv")?".csv":".txt,.csv,.dat,.grid",previewOnly:true,finish,fail}));
      if (!selected || !button.isConnected) return;
      check();
      parseAsset(path,selected.data);
      const name=path.endsWith("csv")?"motion.csv":"seabed.txt";
      put(c,path,name);
      s.files[name]=selected.data;
    } else if (op==="sections") s.materials=sectionDraft(c);
    else if (op==="uniform") {
      delete c.line.materials;
      delete c.line.sections;
      s.materials=null;
    } else if (op==="profiles") {
      const rows=await guideProfiles(s.project);
      if (!button.isConnected) return;
      check();
      profileRows=rows;
      $("guideProfiles").innerHTML=rows.length?
        '<label>已保存工况<select id="guideProfileCase">'+options(Object.fromEntries(rows.map((row,i)=>
          [i,row.name+" · "+short(row.revision_id)])))+'</select></label>'+
        guideButton("readProfile","查看材料","Search")+'<div id="guideProfileList"></div>':note("本工程暂无已保存工况。");
      icons();
      return;
    } else if (op==="readProfile") {
      const row=profileRows[Number($("guideProfileCase").value)];
      const rev=await api("cases/"+row.case_id+"/revisions/"+row.revision_id);
      if (!button.isConnected || profileRows[Number($("guideProfileCase").value)]!==row) return;
      check();
      if (rev.case_id!==row.case_id || rev.revision_id!==row.revision_id) throw Error("工况版本不符。");
      const profiles=[{name:"基础材料"},...(rev.config.line?.materials || [])];
      const keys=dry() || route(rev.config)==="dry"?["mass_per_length","EA","EI"]:sectionKeys;
      const copyKeys=p=>keys.filter(k=>!["Ca_n","Ca_t"].includes(k) ||
        p[k]!=null || rev.config.line?.[k]!=null || rev.config.line?.added_mass_enabled);
      const list=$("guideProfileList");
      list.innerHTML=profiles.map((p,i)=>{
        const data=Object.fromEntries(copyKeys(p).map(k=>[k,p[k]??val(rev.config,"line."+k)]));
        const label=row.name+" · "+short(row.revision_id)+" · "+p.name;
        const curve=isAxialCurve(data.EA);
        let action='<button type="button" class="border" data-material="'+i+'">'+
          (curve && AxialCurveEditor.enableIteration(c)?"采用并开启非线性迭代":"采用此材料")+'</button>';
        if (curve) {
          try { checkCurveModel(c,true); } catch (e) { action=note(esc(e.message)); }
        }
        return '<div>'+esc(label)+summary(Object.fromEntries(Object.entries(data).map(([k,v])=>
          [info("line."+k)[0],isAxialCurve(v)?axialLabel(v):v+" "+info("line."+k)[1]])))+
          (curve?AxialCurveEditor.chart(data.EA):"")+action+'</div>';
      }).join("");
      $("guideProfileCase").onchange=()=>list.replaceChildren();
      list.onclick=e=>{
        const index=e.target.dataset.material;
        if (index==null) return;
        const p=profiles[index];
        const curve=isAxialCurve(p.EA??rev.config.line?.EA);
        if (curve) {
          checkCurveModel(c,true);
          if (AxialCurveEditor.enableIteration(c)) c.model.imex_axial_nonlinear_enabled=true;
        }
        for (const k of copyKeys(p)) {
          c.line[k]=structuredClone(p[k]??val(rev.config,"line."+k));
          s.suggestions.delete("line."+k);
        }
        profileLabel="材料来自 "+row.name+" · "+short(row.revision_id)+" · "+p.name;
        s.materialRecipe=null;
        s.materialSource=null;
        s.materialCsv=curve && !p.EA ? MaterialEditor.csvOf(rev.editor?.material) : null;
        render();
      };
      return;
    }
    render();
  }
  box.onclick=e=>{
    const button=e.target.closest("[data-guide-action]");
    if (!button || button.disabled) return;
    button.disabled=true;
    action(button).catch(e=>{if (button.isConnected) notify(e.message);}).finally(()=>{button.disabled=false;});
  };
  function verify() {
    if (box.querySelector('.matLibraryBody[aria-busy="true"]')) throw Error("请等待材料库操作完成。");
    if (box.querySelector('.materialMode[data-pending="true"]'))
      throw Error("请先应用换算结果或拉力曲线，或撤销预览。");
    if (pendingRoute) throw Error("请确认切换路线，或保留当前路线。");
    if (invalid.size) throw Error(invalid.values().next().value);
    if (box.querySelector("[data-guide-action]:disabled")) throw Error("请等待文件或资料读取完成。");
    const c=s.c;
    for (const input of box.querySelectorAll("[data-guide]")) {
      const k=input.dataset.guide, v=get(c,k);
      if (k==="line.EA" && isAxialCurve(v)) continue;
      if (explicit.has(k) && (v==null || v==="" || (blankPositive.has(k) && !(v>0)))) {
        input.focus();
        throw Error(info(k)[0]+(v==null?"：请填写或选择。":"：必须大于零。"));
      }
    }
    if (key==="material" && s.materials) {
      const result=reviewSections(s.materials);
      if (!result) throw Error($("sectionStatus").textContent);
      if (result.regrid) {
        if (meshPointLoads(c).length) throw Error("已有节点载荷，请先移除载荷再调整分界。");
        const policy={kind:"uniform",breaks:[]};
        const plan=planRemesh(result.candidate,c.geometry.ds,policy,{},s.source,s.ref?.transform);
        s.remesh={policy,bindings:plan.bindings};
        if (s.ref) s.ref={...s.ref,transform:plan.recipe};
        s.c=plan.config;
        s.materials=sectionDraft(s.c);
      } else s.c=result.candidate;
    }
    const failure=inputChecks(s.c,s.files).find(i=>{
      if (i.level!=="fail" || panelFor(i.path)!==key) return false;
      if (i.path===M+".samples" && i.message.includes("覆盖至") && !s.c.time.t_end) return false;
      if ([water+".kind",bottom+".enabled"].includes(i.path)) return false;
      return true;
    });
    if (failure) throw Error(info(failure.path)[0]+"："+failure.message);
    if (key==="payout" && s.endpoint && moving(c) &&
        Math.abs(geometryOf(c).length-s.endpoint.length)>1e-12*s.endpoint.length)
      throw Error("首单元初始长度改变了在水缆长，末端将偏离指定坐标。请恢复默认首单元长度或改用其他初始形态。");
    if (key==="loads") s.loadMesh=meshPointLoads(c).length?geometryOf(c):null;
    if (key==="material" && s.c.line.mass_per_length>=1000 && s.massAcknowledged!==s.c.line.mass_per_length) {
      s.massAcknowledged=s.c.line.mass_per_length;
      throw Error("这是每米 "+s.c.line.mass_per_length+" kg，不是 kg/m³。若确认是线密度，请再次点下一步。");
    }
  }
  render();
  return verify;
}
