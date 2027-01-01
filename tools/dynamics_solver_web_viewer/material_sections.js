// The dialog owns a private copy until both the sections and any new grid are accepted.
const sectionColors = ["#59ddbf","#f2b55a","#79bcff","#eb8aa6","#c0d881","#b7a3fb"];
const sectionTone = i => sectionColors[i%sectionColors.length];
let materialEdit;

function sectionBar(rows) {
  return '<div class="sectionBar">'+rows.map(({start,end,material,index})=>
    '<span style="flex:'+Number(end-start)+';background:'+sectionTone(index)+'" title="'+
    esc(material+" · "+fmt(start,8)+" 至 "+fmt(end,8)+" m")+'"></span>').join("")+'</div>';
}

function materialPanel(c) {
  const edit = btn("materials", c.line?.sections ? "编辑材料分段" : "设置分段材料","Layers3","border");
  if (!c.line?.sections) return edit;
  try {
    const g=geometryOf(c);
    checkSections(c,g,false);
    const {mass,weight,ranges}=sectionSummary(c);
    const profileIndex=new Map(c.line.materials.map((p,i)=>[p.name,i]));
    return sectionBar(ranges.map(r=>({...r,index:profileIndex.get(r.material)})))+
      summary({"材料 / 分段":c.line.materials.length+" / "+ranges.length,结构质量:fmt(mass,8)+" kg",全缆湿重:fmt(weight,8)+" N"})+
      ranges.map(r=>'<div class="sectionFact"><i style="background:'+sectionTone(profileIndex.get(r.material))+'"></i>'+
        '<span>'+esc(r.material)+'</span><small>'+fmt(r.start,7)+' 至 '+fmt(r.end,7)+' m</small></div>').join("")+edit;
  } catch (e) { return note(esc(e.message))+edit; }
}

function editSections() {
  const c=state.draft;
  if (!canRemesh(c) || state.result || !state.meshRebinding) throw Error("请在新版工作台使用固定拖点定长直线模型");
  materialEdit=sectionDraft(c);
  displaySections();
}

function sectionDraft(c) {
  const g=geometryOf(c);
  if (!Number.isFinite(g.length) || !(g.length>0)) throw Error("请先填写有效缆长");
  const materials=structuredClone(c.line?.materials || [{name:"材料 A"}]);
  const index=new Map(materials.map((p,i)=>[p.name,i]));
  const sections=(c.line?.sections || [{end:g.length,material:materials[0].name}])
    .map(({end,material})=>({end,index:index.get(material)}));
  return {c,g,materials,sections,active:0};
}

function displaySections(edit=materialEdit, host=null) {
  const {c,g,materials,sections,active}=edit, p=materials[active];
  const opt=Object.fromEntries(materials.map((p,i)=>[i,p.name]));
  const plus = (action,title,img) => '<button type="button" data-section="'+action+'" title="'+title+'" aria-label="'+title+'">'+icon(img)+'</button>';
  const rows=sections.map(({end,index},i)=>'<div class="rangeEdit">'+
    '<span data-start="'+i+'"></span><input type="number" step="any" aria-label="第 '+(i+1)+' 段终点" data-end="'+i+
    '" value="'+esc(end)+'" '+(i===sections.length-1?"readonly":"")+'>'+
    '<label><i style="background:'+sectionTone(index)+'"></i><select aria-label="第 '+(i+1)+' 段材料" data-range="'+i+'">'+options(opt,index)+'</select></label>'+
    (sections.length>1?plus("remove:"+i,"合并此段","Minus"):"")+'</div>').join("");
  const props=sectionKeys.map(key=>{
    const [name,unit]=info("line."+key);
    const label={EA:"拉伸刚度 EA",EI:"弯曲刚度 EI",wet_weight_per_length:"湿重",damping_per_length:"线性阻尼",
      Cd_n:"法向阻力 Cd_n",Cd_t:"切向阻力 Cd_t",Ca_n:"法向附加质量 Ca_n",Ca_t:"切向附加质量 Ca_t"}[key] || name;
    const inherited=val(c,"line."+key);
    if (key==="EA" && isAxialCurve(p.EA)) return '<div>'+axialLabel(p.EA)+
      '<button type="button" data-section="inherit">改为继承</button></div>';
    return '<label>'+esc(label)+(unit?' ('+esc(unit)+')':'')+'<input type="number" step="any" data-prop="'+key+
      '" placeholder="继承 '+esc(isAxialCurve(inherited)?axialLabel(inherited):inherited)+'" value="'+esc(p[key])+'"></label>';
  }).join("");
  const content='<section id="sectionEdit"><div id="sectionStrip"></div><div class="sectionEnds"><span>拖点 · 0 m</span>'+
    '<span>缆末端 · '+fmt(g.length,9)+' m</span></div><div class="sectionLayout"><div><div class="sectionHead"><strong>材料区间 (m)</strong>'+
    '<button type="button" data-section="split">'+icon("Plus")+'分段</button></div>'+
    '<div class="rangeEdit"><span>起点</span><span>终点</span><span>材料</span></div>'+rows+
    '<div class="sectionTotals" id="sectionTotals"></div></div><div><div class="sectionHead"><strong>材料与截面</strong>'+
    '<div>'+plus("copy","复制当前材料","Copy")+plus("add","新增材料","Plus")+plus("delete","移除未使用的材料","Trash2")+'</div></div>'+
    '<div class="profilePick"><select id="selectedMaterial" aria-label="编辑材料">'+options(opt,active)+'</select>'+
    '<input id="materialName" aria-label="材料名称" value="'+esc(p.name)+'"></div>'+
    '<div class="profileFields">'+props+'</div><small>附加质量：'+(val(c,"line.added_mass_enabled")?"已启用":"未启用")+'</small></div></div>'+
    '<div id="sectionStatus" role="status"></div><div class="draftActions">'+
    (host ? '<button type="button" data-guide-action="uniform" class="border">恢复均匀材料</button>' :
      (c.line?.sections?btn("uniformLine","恢复均匀材料","RotateCcw","border"):"")+
      btn("close","取消","X","border")+btn("useSections","应用到草稿","Check","primary"))+'</div></section>';
  if (host) { host.innerHTML=content; icons(); }
  else dialog("沿缆分段材料",content);
  const panel=$("sectionEdit");
  panel.oninput=e=>{
    const t=e.target;
    if (t.id==="materialName") {
      p.name=t.value;
      panel.querySelectorAll("select").forEach(s=>s.options[active].textContent=p.name);
    } else if (t.dataset.end!==undefined) sections[t.dataset.end].end=t.valueAsNumber;
    else if (t.dataset.prop) {
      if (t.value==="" && !t.validity.badInput) delete p[t.dataset.prop];
      else p[t.dataset.prop]=t.valueAsNumber;
    }
    reviewSections(edit);
  };
  panel.onchange=e=>{
    const t=e.target;
    if (t.id==="selectedMaterial") edit.active=+t.value;
    else if (t.dataset.range!==undefined) {
      sections[t.dataset.range].index=+t.value;
      edit.active=+t.value;
    } else return;
    displaySections(edit,host);
  };
  panel.onclick=e=>{
    const action=e.target.closest("[data-section]")?.dataset.section;
    if (!action) return;
    const [op,id]=action.split(":");
    if (op==="inherit") { delete p.EA; return displaySections(edit,host); }
    if (op==="split") {
      let i=0,max=0;
      sections.forEach((r,j)=>{
        const length=r.end-(j?sections[j-1].end:0);
        if (length>max) {i=j;max=length;}
      });
      if (!(max>0)) return;
      const row=sections[i];
      sections.splice(i,0,{end:row.end-max/2,index:row.index});
      row.index=active;
    } else if (op==="remove") {
      if (+id===sections.length-1) sections[+id-1].end=g.length;
      sections.splice(+id,1);
    } else if (op==="delete") {
      if (materials.length===1 || sections.some(r=>r.index===active)) {
        $("sectionStatus").textContent="请先将使用此材料的区间改为其他材料";
        return;
      }
      materials.splice(active,1);
      sections.forEach(r=>{if (r.index>active) r.index--;});
      edit.active=0;
    } else {
      let n=materials.length, name;
      do { name="材料 "+(n<26 ? String.fromCharCode(65+n) : n+1); n++; }
      while (materials.some(item=>item.name===name));
      materials.push({...op==="copy"?p:{},name});
      edit.active=materials.length-1;
    }
    displaySections(edit,host);
  };
  reviewSections(edit);
}

function reviewSections(edit=materialEdit) {
  const {c,g,materials,sections}=edit;
  const candidate={...c,line:{...c.line,materials,sections:sections.map(({end,index})=>({end,material:materials[index]?.name}))}};
  const button=$("sectionEdit").querySelector('[data-do="useSections"]');
  if (button) button.disabled=true;
  $("sectionEdit").querySelectorAll("[data-start]").forEach((el,i)=>el.textContent=i ? (Number.isFinite(sections[i-1].end) ? fmt(sections[i-1].end,8) : "待填") : "0");
  $("sectionStrip").innerHTML="";
  $("sectionTotals").innerHTML="";
  const status=$("sectionStatus");
  try {
    checkSections(candidate,g,false);
    const totals=sectionSummary(candidate);
    $("sectionStrip").innerHTML=sectionBar(totals.ranges.map((r,i)=>({...r,index:sections[i].index})));
    $("sectionTotals").innerHTML=summary({结构质量:fmt(totals.mass,8)+" kg",全缆湿重:fmt(totals.weight,8)+" N"});
    let regrid=false;
    try {checkSections(candidate,g);} catch {regrid=true;}
    if (button) {
      button.disabled=false;
      button.lastChild.textContent=regrid?"重划并复核":"应用到草稿";
    }
    status.textContent=regrid?(button?"材料分界与现有节点不重合，需重划网格并复核载荷。":"下一步将按材料分界重划网格，请核对单元数。"):"";
    return {candidate,regrid};
  } catch (error) {status.textContent=error.message;}
}

function saveSections(uniform=false) {
  if (!materialEdit || materialEdit.c!==state.draft || state.result) throw Error("草稿已变更，请重新核对");
  if (uniform) {
    const config=structuredClone(state.draft);
    delete config.line.materials;
    delete config.line.sections;
    return offer(config,"恢复均匀材料","保留当前网格，全部单元使用基础参数。");
  }
  const review=reviewSections();
  if (!review) return;
  const {candidate,regrid}=review;
  if (regrid) return openRemesh({candidate});
  const failure=inputChecks(candidate,state.files).find(x=>x.level==="fail");
  if (failure) { $("sectionStatus").textContent=failure.message; return; }
  closeDialog();
  commit(structuredClone(candidate));
  materialEdit=null;
}
