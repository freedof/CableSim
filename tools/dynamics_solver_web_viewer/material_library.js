// Project-scoped library. Selection previews never change the draft or the saved version.
const MaterialLibrary=(()=>{
  const mode=def=>def.mode==="solid"?"实心圆":isAxialCurve(def.EA)?"拉力曲线":"工程等效";
  const number=v=>Number(v.toPrecision(7));
  const label=row=>row.name+" · v"+row.version;
  function current(c,recipe,explicit,csv) {
    if (recipe) {
      const {rho,diameter_mm,modulus_gpa}=recipe;
      return {mode:"solid",rho,diameter_mm,modulus_gpa};
    }
    const def={mode:"equivalent"};
    const fields=["mass_per_length","EA"];
    if (route(c)!=="dry") fields.push("diameter","wet_weight_per_length");
    if (route(c)!=="line" || base(c)==="der-axial-bending") fields.push("EI");
    for (const k of fields) def[k]=explicit?c.line[k]:val(c,"line."+k);
    if (isAxialCurve(def.EA) && csv) def.csv=csv;
    checkMaterialDefinition(def);
    return def;
  }
  function preview(c,def) {
    const {line,recipe}=materialTarget(c,def);
    const rows=recipe?{"体密度":def.rho+" kg/m³","实心直径":def.diameter_mm+" mm",
      "弹性模量":def.modulus_gpa+" GPa"}:{};
    for (const [k,v] of Object.entries(line)) {
      const [name,unit]=info("line."+k);
      if (k==="EA" && isAxialCurve(v)) rows["轴向材料"]=axialLabel(v);
      else rows[k==="diameter"?"水动力直径":name]=number(v)+" "+unit;
    }
    if (def.csv) rows["来源"]=def.csv.name;
    return summary(rows)+(isAxialCurve(line.EA)?AxialCurveEditor.chart(line.EA):"")+
      (recipe?.water_density?note("湿重按本工况水密度 "+recipe.water_density+" kg/m³ 换算。"):"")+
      (c.line.sections?note("只替换基础属性，已定义的分段覆盖值不变。"):"");
  }
  function bind(panel,{project,config,recipe,source,apply,explicit,csv}) {
    const el=panel.querySelector(".materialLibrary"), path="projects/"+project+"/materials";
    const button=(op,title,symbol,cls="border")=>'<button type="button" class="'+cls+'" data-library="'+op+'">'+
      icon(symbol)+esc(title)+'</button>';
    el.innerHTML='<details><summary>工程材料库'+(source?'<span>已绑定 · '+esc(label(source))+'</span>':'')+
      '</summary><div class="matLibraryBody"></div><div role="status" class="matLibraryStatus"></div></details>';
    const body=el.querySelector(".matLibraryBody"), details=el.querySelector("details"), msg=el.querySelector('[role="status"]');
    const get=selector=>body.querySelector(selector);
    let rows=[], writable=false, archive=false, busy=false, loaded=false;
    const target=()=>rows.find(row=>row.version_id===get("[data-version]")?.value);
    const head=id=>rows.find(row=>row.resource_id===id);
    const assertReady=()=>{
      if (panel.dataset.pending==="true") throw Error("请先应用或撤销材料预览。");
      if (state.busy || state.result && panel.closest("#props")) throw Error("请先返回可编辑草稿。");
    };
    function pick() {
      const selected=target(), area=get(".matPick");
      msg.textContent="";
      area.replaceChildren();
      if (!selected) return;
      const latest=head(selected.resource_id);
      let content="";
      try {
        content=preview(config(),selected.definition);
        const curve=isAxialCurve(selected.definition.EA);
        if (curve) checkCurveModel(config(),true);
        if (!archive) content+=button("use",curve && AxialCurveEditor.enableIteration(config())?
          "选用并开启非线性迭代":"选用此版本","Check","primary");
      } catch (e) { content+=note(esc(e.message)); }
      if (writable && selected===latest) {
        if (!archive) content+=button("update","发布新版","Pencil");
        content+=button("archive",archive?"恢复材料":"归档","Archive");
      }
      area.innerHTML=content;
      icons();
    }
    function versions() {
      const id=get("[data-resource]").value;
      const list=rows.filter(row=>row.resource_id===id);
      get(".matVersions").innerHTML=list.length ?
        '<label>预览版本<select data-version>'+options(Object.fromEntries(list.map((r,i)=>
          [r.version_id,"v"+r.version+(i===0?" · 最新":"")+" · "+mode(r.definition)+" · "+r.name])),list[0].version_id)+'</select></label>':"";
      if (list.length) get("[data-version]").onchange=pick;
      pick();
    }
    function filter() {
      const text=get("[data-search]").value.trim().toLowerCase();
      const optionsById=new Map();
      for (const r of rows) {
        if (optionsById.has(r.resource_id)) continue;
        optionsById.set(r.resource_id,r);
      }
      const list=[...optionsById.values()].filter(r=>r.archived===archive && r.name.toLowerCase().includes(text));
      const id=list.find(r=>r.resource_id===source?.resource_id)?.resource_id || list[0]?.resource_id;
      get("[data-resource]").innerHTML=list.length?options(Object.fromEntries(list.map(r=>[r.resource_id,r.name])),id):
        "<option value=''>"+(text?"没有匹配的材料":archive?"暂无归档材料":"暂无材料")+"</option>";
      get("[data-resource]").disabled=!list.length;
      versions();
    }
    function render() {
      msg.textContent="";
      body.innerHTML='<div class="matActions">'+(writable?button("new","新建材料","Plus"):"")+
        button("toggle",archive?"返回在用":"已归档","Archive")+button("reload","刷新","RefreshCw")+'</div>'+
        (source?'<div class="matLink">已绑定 · '+esc(label(source))+
          (head(source.resource_id)?.version>source.version?" · 有新版":"")+
          (head(source.resource_id)?.archived?" · 已归档":"")+button("unlink","解除关联","X")+'</div>':"")+
        '<input type="search" data-search aria-label="搜索工程材料" placeholder="搜索材料名称">'+
        '<select data-resource aria-label="选择工程材料"></select><div class="matVersions"></div><div class="matPick"></div>'+
        note("选用只修改当前草稿。阻尼、水阻和分段覆盖值保留。");
      get("[data-search]").oninput=filter;
      get("[data-resource]").onchange=versions;
      filter();
      icons();
    }
    async function load() {
      const result=await api(path);
      writable=await writableProject(project);
      if (!panel.isConnected) return;
      rows=result.items;
      loaded=true;
      render();
    }
    function confirm(op,row) {
      const moving=op==="archive", creating=op==="new";
      const def=moving?null:current(config(),recipe,explicit,csv);
      if (isAxialCurve(def?.EA)) checkCurveModel(config());
      const title=moving?(archive?"确认恢复":"确认归档"):creating?"保存并选用":"发布并选用新版";
      body.innerHTML='<strong>'+esc(creating?"新增工程材料":label(row))+'</strong>'+
        (moving?note("不删除历史版本，不影响已保存工况。"):
          '<label>材料名称<input maxlength="80" data-name value="'+esc(row?.name || "")+'"></label>'+
          note("将草稿的"+mode(def)+"参数立即存入工程材料库。工况需另行保存，取消建模不会撤销发布。")+preview(config(),def))+
        '<div class="matActions">'+button("cancel","取消","X")+button("publish",title,"Check","primary")+'</div>';
      icons();
      get("[data-library=publish]").onclick=()=>run(async()=>{
        assertReady();
        const epoch=draftEpoch;
        if (moving) {
          await api(path+"/"+row.resource_id,{base_version:row.version_id,archived:!archive},"PATCH");
          return load();
        }
        if (json(current(config(),recipe,explicit,csv))!==json(def)) throw Error("材料已改变，请重新预览。");
        const name=get("[data-name]").value.trim();
        if (!name) throw Error("请填写材料名称。");
        const saved=await api(path,{name,definition:def,...(creating?{}:{
          resource_id:row.resource_id,base_version:row.version_id})});
        if (!panel.isConnected) return;
        if (epoch!==draftEpoch || saved.project_id!==project || json(current(config(),recipe,explicit,csv))!==json(def))
          throw Error("材料已发布，但当前草稿已变化，请刷新后重新选用。");
        use(saved);
      });
    }
    function use(row) {
      assertReady();
      const {recipe,line}=materialTarget(config(),row.definition);
      if (isAxialCurve(line.EA)) checkCurveModel(config(),true);
      apply(recipe,row,line,row.definition.csv || null);
    }
    async function run(fn) {
      if (busy) return;
      busy=true;
      body.inert=true;
      body.setAttribute("aria-busy","true");
      msg.textContent="";
      try { await fn(); }
      catch(e) { msg.textContent=e.message; }
      finally { busy=false; body.inert=false; body.removeAttribute("aria-busy"); }
    }
    details.ontoggle=()=>{ if (details.open && !loaded) run(load); };
    body.onclick=e=>{
      const op=e.target.closest("[data-library]")?.dataset.library;
      if (!op || op==="publish") return;
      run(async()=>{
        if (op==="reload") return load();
        if (op==="toggle") { archive=!archive; return render(); }
        if (op==="cancel") return render();
        assertReady();
        if (op==="unlink") return apply(recipe,null,null,csv);
        const selected=target();
        if (op==="use") {
          const epoch=draftEpoch,version=await api(path+"/"+selected.version_id);
          if (!panel.isConnected) return;
          if (epoch!==draftEpoch || selected!==target() || version.project_id!==project || version.version_id!==selected.version_id)
            throw Error("草稿或材料已变化，请刷新后重新选用。");
          use(version);
        } else confirm(op,selected);
      });
    };
  }
  return {bind,current};
})();
