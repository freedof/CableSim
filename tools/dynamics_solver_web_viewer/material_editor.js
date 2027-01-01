// The solver only sees equivalent values; the revision stores the definition and pinned source.
const MaterialEditor = (() => {
  const waterPath = "environment.water.rho";
  const num = n => Number.isFinite(n) ? String(Number(n.toPrecision(6))) : "待填写";
  const meanings = {
    mass_per_length:"每米缆的质量，决定惯性。不是材料体密度。",
    wet_weight_per_length:"自重减浮力。正值下沉，负值上浮，零为中性。",
    diameter:"水动力直径，用于水阻和附加质量。",
    EA:"数值越大，相同拉力下伸长越小。",
    EI:"数值越大，越难弯曲。",
    damping_per_length:"按缆的运动速度额外耗能，不是水阻。填 0 关闭。"
  };
  const bodyFields = {
    rho:["材料体密度","kg/m³"], diameter_mm:["实心直径","mm"],
    modulus_gpa:["弹性模量","GPa"], water_density:["水密度","kg/m³"]
  };
  function blankConfig(values=state.modeling.values) {
    const c = {line:{},geometry:{},model:{element:"der-axial",integrator:"imex-axial"}};
    for (const [k,v] of Object.entries(values))
      if (k.startsWith("line.") || k === waterPath || k === "model.element") put(c,k,v);
    c.geometry.line_length = state.blankCheck?.preview?.restLength ?? values["geometry.line_length"];
    if (isAxialCurve(c.line.EA)) c.model.imex_axial_nonlinear_enabled=true;
    return c;
  }
  function definition(c, values) {
    return {element:base(c),route:route(c),...values};
  }
  function matches(c, recipe) {
    if (!recipe || !c || recipe.element !== base(c) || recipe.route !== route(c)) return false;
    return (recipe.route === "dry" || recipe.water_density === get(c,waterPath)) &&
      Object.entries(solidMaterial(recipe)).every(([k,v]) => c.line[k] === v);
  }
  function snapshot(c,recipe,source,csv=null) {
    const material=matches(c,recipe) ? {recipe} : {};
    if (source && c) {
      try {
        verifyMaterialSnapshot(c,{...material,source});
        material.source=source;
      } catch { /* An independent edit detaches the old library version. */ }
    }
    if (csv && c && !material.source && !material.recipe && isAxialCurve(c.line?.EA)) {
      try { verifyAxialCsv(csv,c.line.EA); material.csv=csv; }
      catch { /* A manually edited curve no longer represents the uploaded file. */ }
    }
    return Object.keys(material).length ? material : null;
  }
  function label(material) {
    const ref=material?.source;
    const file=material?.csv || ref?.definition.csv;
    return (material?.recipe?"基础材料":file || isAxialCurve(ref?.definition.EA)?"拉力曲线":"工程等效参数")+
      (ref?" · "+ref.name+" v"+ref.version:"")+(file?" · "+file.name:"");
  }
  function write(c, recipe) {
    Object.assign(c.line,solidMaterial(recipe));
    if (recipe.route !== "dry") put(c,waterPath,recipe.water_density);
  }
  function withWater(recipe, rho) {
    return recipe && recipe.route !== "dry" && Number.isFinite(rho) && rho>0 ?
      {...recipe,water_density:rho} : null;
  }
  function describe(c, line, derived, modulusGPa = null) {
    const dry = route(c)==="dry", rows = {};
    if (derived) {
      rows["每米质量"] = num(line.mass_per_length)+" kg/m";
      if (!dry) rows["每米湿重"] = num(line.wet_weight_per_length)+" N/m";
      rows["拉伸刚度 EA"] = line.EA>=1e6 ? num(line.EA/1e6)+" MN" : num(line.EA)+" N";
      if (line.EI != null) rows["弯曲刚度 EI"] = num(line.EI)+" N·m²";
    }
    if (c.line.sections) return summary(rows)+note("仅修改分段的基础值，分段已指定的属性优先。整缆统计见分段表。");
    const L = dry ? c.geometry.material_knots?.at(-1)-c.geometry.material_knots?.[0] : c.geometry.line_length;
    const m = line.mass_per_length, w = line.wet_weight_per_length;
    if (Number.isFinite(L) && L>0) {
      if (Number.isFinite(m) && m>0) rows["总质量 · "+num(L)+" m"] = num(m*L)+" kg";
      if (!dry && Number.isFinite(w)) rows["水中净重"] = num(Math.abs(w*L))+" N"+(w>0?" 向下":w<0?" 向上":" 中性");
      const strain=strainAtForce(line.EA,100);
      if (strain!=null) rows["均匀拉力 100 N 下伸长"] = num(strain*L*1000)+" mm";
      else if (isAxialCurve(line.EA)) rows["均匀拉力 100 N 下伸长"]="超出量程，不外推";
    }
    return (Object.keys(rows).length ? summary(rows) : "") +
      materialWarnings(line,L,dry,modulusGPa).map(i=>'<div class="matWarning">'+esc(i.message)+'</div>').join("");
  }
  function html(c, recipe, control, advancedOpen=false) {
    const dry=route(c)==="dry", source=recipe || {};
    const inputs = Object.entries(bodyFields).filter(([k])=>!dry || k!=="water_density").map(([k,[title,unit]])=>{
      const v=source[k] ?? (k==="water_density"?val(c,waterPath):k==="diameter_mm" &&
        Number.isFinite(c.line.diameter)?c.line.diameter*1000:"");
      return '<label class="matInput"><span>'+title+'</span><span class="unit"><input type="number" min="0" step="any" '+
        'aria-label="'+title+'" data-solid="'+k+'" value="'+esc(v)+'"><span>'+unit+'</span></span></label>';
    }).join("");
    const item=k=>{
      const input=control("line."+k);
      if (k==="EI" && route(c)==="line" && base(c)!=="der-axial-bending")
        return c.line.EI ? input+note("当前单元不计算弯曲，请核对 EI。") : '<div hidden>'+input+'</div>';
      return input ? '<div class="matProp">'+input+'<div class="matHint">'+meanings[k]+'</div></div>' : "";
    };
    return '<div class="materialMode"><div class="materialLibrary"></div>'+
      '<div class="matModes" role="group" aria-label="材料定义方式">'+
      '<button type="button" data-mode="equivalent">工程等效参数</button>'+
      '<button type="button" data-mode="solid">基础材料</button></div>'+
      '<div data-fields="solid">'+
        '<div class="matHint">均质实心圆截面'+(dry?" · 无水载":" · 完全浸没")+'。编织、护套缆宜用实测等效值。</div>'+
        inputs+'<div class="matPreview" aria-live="polite"></div>'+
        '<button type="button" class="primary matApply">'+icon("Calculator")+'应用换算结果</button>'+
        '<div class="matFeedback" role="status"></div></div>'+
      '<div data-fields="equivalent"><h4>'+(dry?"质量":"质量与浮力")+'</h4>'+item("mass_per_length")+
        (dry?"":item("wet_weight_per_length")+item("diameter"))+
        '<h4>力学性能</h4>'+AxialCurveEditor.html(c,isAxialCurve(c.line?.EA)?"":item("EA"))+
        item("EI")+'<div class="matEquivalent"></div></div>'+
      (dry?"":'<details class="matAdvanced"'+(advancedOpen?" open":"")+'><summary>高级动力学 · 线性阻尼</summary>'+
        item("damping_per_length")+'</details>')+'</div>';
  }
  function bind(root, {config,recipe,source,project,apply,explicit,csv=null}) {
    const panel=root.querySelector(".materialMode");
    if (!panel) return;
    const solid=panel.querySelector('[data-fields="solid"]'), equivalent=panel.querySelector('[data-fields="equivalent"]');
    const button=panel.querySelector(".matApply"), feedback=panel.querySelector(".matFeedback");
    const refreshCurve=AxialCurveEditor.bind(panel,{config,apply,csv});
    const read=()=>definition(config(),Object.fromEntries([...solid.querySelectorAll("[data-solid]")].map(x=>
      [x.dataset.solid,x.valueAsNumber])));
    function refresh() {
      const c=config();
      if (solid.hidden) {
        refreshCurve();
        const line = explicit ? c.line : {...defaults.line,...c.line};
        // Shorten only the unfocused display. Keep the original input and its full precision.
        for (const input of equivalent.querySelectorAll(".unit input")) {
          const unit=input.closest(".unit");
          if (input.value.length>11 && Number.isFinite(Number(input.value))) {
            unit.dataset.compact=num(Number(input.value));
            input.title=input.value;
          } else {
            delete unit.dataset.compact;
            input.removeAttribute("title");
          }
        }
        panel.querySelector(".matEquivalent").innerHTML=describe(c,line,false);
        return;
      }
      const preview=solid.querySelector(".matPreview");
      let line;
      try { line=solidMaterial(read()); } catch (e) { preview.textContent=e.message; }
      const pending=!recipe || Object.entries(read()).some(([k,v])=>recipe[k]!==v);
      if (line) preview.innerHTML=describe(c,line,true,read().modulus_gpa);
      button.disabled=!line || !pending;
      feedback.textContent=pending?"预览尚未应用，当前草稿不变。":"已应用 · 保存工况版本时一并保留材料定义。";
      panel.dataset.pending=String(pending);
    }
    function show(mode) {
      solid.hidden=mode!=="solid";
      equivalent.hidden=!solid.hidden;
      panel.dataset.pending="false";
      for (const b of panel.querySelectorAll("[data-mode]")) b.setAttribute("aria-pressed",String(b.dataset.mode===mode));
      for (const x of equivalent.querySelectorAll("input")) x.readOnly=equivalent.hidden;
      refresh();
    }
    for (const b of panel.querySelectorAll("[data-mode]")) b.onclick=()=>{
      try {
        if (b.dataset.mode==="equivalent" && recipe) return apply(null);
        show(b.dataset.mode);
      } catch (e) { feedback.textContent=e.message; }
    };
    solid.oninput=refresh;
    button.onclick=async()=>{
      const data=read(), epoch=draftEpoch;
      button.disabled=true;
      feedback.textContent="正在核对换算结果…";
      try {
        const result=await api("inputs/material",data);
        if (!panel.isConnected || solid.hidden || json(data)!==json(read())) return;
        if (epoch!==draftEpoch) throw Error("草稿已变化，请重新核对。");
        if (json(result.line)!==json(solidMaterial(data))) throw Error("换算结果不一致，未写入草稿。");
        apply(data);
      } catch (e) {
        if (!panel.isConnected) return;
        button.disabled=false;
        feedback.textContent=e.message;
      }
    };
    show(recipe?"solid":"equivalent");
    if (project && project!=="legacy")
      MaterialLibrary.bind(panel,{project,config,recipe,source,apply,explicit,csv});
    return refresh;
  }
  function prepare(recipe,source=null,line=null,csv=null) {
    if (state.modeling) {
      const changes = {};
      if (recipe) changes[waterPath]=recipe.water_density;
      for (const [k,v] of Object.entries(line || (recipe?solidMaterial(recipe):{}))) changes["line."+k]=v;
      const edit=prepareBlankEdit(changes,"derived");
      return {edit,apply:()=>commitBlankEdit(edit,false,recipe,source,csv)};
    }
    const c=structuredClone(state.draft);
    if (recipe) write(c,recipe);
    if (line) Object.assign(c.line,line);
    if (isAxialCurve(line?.EA) && AxialCurveEditor.enableIteration(c)) c.model.imex_axial_nonlinear_enabled=true;
    return {c,apply:()=>commit(c,state.files,state.plan,state.geometryRef,state.remesh,null,recipe,source,csv)};
  }
  function bindManual() {
    const config=()=>state.modeling?blankConfig():state.draft;
    return bind($("props"),{config,recipe:state.materialRecipe,source:state.materialSource,
      project:state.projectId,csv:state.materialCsv,explicit:!!state.modeling,apply:(recipe,source=null,line=null,csv=null)=>{
      if (state.busy || state.result) throw Error("草稿已变化，请重新核对。");
      prepare(recipe,source,line,csv).apply();
    }});
  }
  const csvOf=material=>material?.source?.definition.csv || material?.csv || null;
  function fieldHelp(path) {
    if (path.startsWith("solid.")) {
      const spec=bodyFields[path.slice(6)];
      return spec && spec.join(" · ")+"。仅用于均质实心圆截面换算，应用后才更新等效参数。";
    }
    if (path.startsWith("line.")) return meanings[path.slice(5)];
  }
  return {html, bind, bindManual, prepare, blankConfig, matches, write, withWater, snapshot, label,csvOf,fieldHelp};
})();
