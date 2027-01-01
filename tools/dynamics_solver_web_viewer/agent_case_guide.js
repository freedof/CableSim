// "library" is a picker, not a new solver geometry. Both sources use the XYZ contract.
function guideShapes() {
  return {...blankChoices["geometry.initial.kind"],xyz:"从文件导入 · CSV / TXT",
    ...(state.geometryLibrary ? {library:"从工程几何库选择"} : {})};
}

// Project names, file contents and form values remain in the workbench, not the model context.
async function agentCaseGuide({decision,confirmChange,check,seed,resume,interpret}) {
  const back={id:"guideBack",label:"上一步",value:"back"};
  const next=(label,read)=>({id:"guideNext",label,primary:true,read});
  const created=[];
  let target=seed.target || (state.projectId && state.projectId!=="legacy" ?
    {project_id:state.projectId,name:projectLabel()} : null);
  let showingPreview=false;
  let methodHint=seed.method;
  const notice=()=>created.length ? "已确认创建的工程仍保留："+created.join("、")+"。" : "";
  const cancelled=()=>({message:"已取消，未替换或保存工况。"+notice()});
  const nameField=(label,value="",hint="")=>'<label>'+label+
    '<input id="guideName" maxlength="80" autocomplete="off" placeholder="'+esc(hint)+'" value="'+esc(value)+'"></label>';
  const select=(id,label,items)=>'<label>'+label+'<select id="'+id+'"><option value="">请选择</option>'+
    options(items)+'</select></label>';
  const required=(id,message)=>{
    const field=$(id), value=field.value.trim();
    if (!value) { field.focus(); throw Error(message); }
    return value;
  };
  // Only a question with an explicit resolver may take a conversational reply.
  // Approval cards keep their original buttons and can never consume chat text.
  async function ask(title,html,actions,question=null) {
    let message="";
    for (;;) {
      check();
      const header=target?'<p class="guideTarget">'+esc(target.name)+' · '+esc(short(target.project_id))+'</p>':"";
      const response=await decision(title,header+'<div class="guideFields">'+html+
        '</div><div role="alert" class="guideError">'+esc(message)+'</div>',
        [...actions,{id:"agentDismiss",label:"取消",value:null}],null,interpret && question?.hint);
      check();
      if (!response?.utterance) return response;
      try {
        const reply=await interpret(question.slot,title,response.utterance);
        if (reply?.method==="cancel") return null;
        if (reply?.method==="back" && actions.includes(back)) return "back";
        if (reply) {
          const value=question.resolve(reply);
          if (value!==undefined) return value;
        }
        message="还没确定这一步。请补充回答或点选，取消后可开始其他任务。";
      } catch (e) {
        check();
        message=e.message;
      }
    }
  }
  function rememberMethod(reply) {
    methodHint=reply.method;
    if (reply.method==="blank") {
      if (reply.name) seed.name=reply.name;
      seed.fields={...seed.fields,...reply.fields};
    }
  }

  async function project() {
    const projects=(await listProjects()).filter(p=>p.project_id!=="legacy");
    let error="";
    for (;;) {
      const recent=agentThreads.recentProject;
      const choices=Object.fromEntries(projects.map(p=>[p.project_id,p.name+" · "+short(p.project_id)+
        (p.project_id===recent?" · 上次创建":"")]));
      const pick=await ask("新工况放在哪个工程？",
        (projects.length ? select("guideProject","已有工程",choices) : "<p>还没有可选的工程，请先新建一个。</p>")+
        (error?'<p class="guideError">'+esc(error)+'</p>':""),
        [...(projects.length?[next("使用此工程",()=>required("guideProject","请选择目标工程。"))]:[]),
         {id:"guideCreate",label:"新建工程",value:"new",primary:!projects.length}],
        {slot:"case.project",hint:"输入已有工程名称，或新建工程",resolve:reply=>{
          if (reply.method==="new") return "new";
          if (reply.method==="project") {
            const matches=projects.filter(p=>p.name===reply.name);
            if (matches.length===1) return matches[0].project_id;
            throw Error("未找到唯一的可用工程，请在列表中选择。");
          }
          if (["blank","template","copy","import"].includes(reply.method)) {
            rememberMethod(reply);
            throw Error("已记下创建方式。请先选择目标工程，或新建工程。");
          }
        }});
      if (!pick) return null;
      if (pick==="new") {
        const name=await ask("新建工程",nameField("工程名称")+
          "<p>确认后立即创建空工程。取消后续建模不会删除工程。</p>",[back,next("确认新建工程",()=>{
            const name=required("guideName","请输入工程名称。");
            if (projects.some(p=>p.name===name)) throw Error("已有同名工程，请返回选择或换一个名称。");
            return {name};
          })]);
        if (!name) return null;
        if (name==="back") continue;
        const saved=await createWorkspaceProject(name.name);
        created.push(saved.name);
        check();
        const rows=await listProjects();
        const access=await api("projects/"+saved.project_id+"/access");
        if (!rows.some(p=>p.project_id===saved.project_id && p.name===saved.name) || access.role!=="owner")
          throw Error("新工程归属未核实，请检查工程列表。");
        return saved;
      }
      const row=projects.find(p=>p.project_id===pick);
      if (row && await writableProject(pick)) return row;
      error="该工程只读。请选择可写工程，或新建一个。";
    }
  }

  async function copy() {
    const pid=target.project_id;
    const cases=(await api("projects/"+pid+"/cases")).items.filter(c=>c.revision_id);
    if (!cases.length) return ask("从已有工况复制","<p>本工程没有已保存的工况版本。</p>",[back]);
    for (;;) {
      const id=await ask("复制哪个工况？",select("guideSource","源工况",
        Object.fromEntries(cases.map(c=>[c.case_id,c.name+" · "+short(c.case_id)]))),
        [back,next("选择版本",()=>required("guideSource","请选择源工况。"))]);
      if (!id || id==="back") return id;
      const source=cases.find(c=>c.case_id===id);
      const path="cases/"+id+"/revisions";
      const versions=(await api(path)).items;
      const pick=await ask("核对副本来源",select("guideRevision","源版本 · "+esc(source.name),
        Object.fromEntries(versions.map(r=>[r.revision_id,short(r.revision_id)+" · "+at(r.created)])))+
        nameField("副本名称",source.name+" 副本"),[back,next("创建副本草稿",()=>({
          rid:required("guideRevision","请选择源版本。"),name:required("guideName","请输入副本名称。")
        }))]);
      if (pick==="back") continue;
      if (!pick) return null;
      const rev=await api(path+"/"+pick.rid);
      if (rev.case_id!==id || rev.revision_id!==pick.rid || source.project_id!==pid)
        throw Error("源工况或版本已变化，未复制。");
      return ()=>copyDraft(source,rev,pick.name,true);
    }
  }

  async function template() {
    const pick=await ask("选用哪一个模板？",select("guideTemplate","工况模板",templateNames)+
      nameField("工况名称","","留空沿用模板名"),[back,next("创建模板草稿",()=>{
        const key=required("guideTemplate","请选择模板。");
        if (!Object.hasOwn(templateNames,key)) throw Error("模板不可用。");
        return {key,name:$("guideName").value.trim() || templateNames[key]};
      })]);
    if (!pick || pick==="back") return pick;
    return ()=>newDraft(pick.key,target.project_id,pick.name,true);
  }

  async function blank() {
    const values={...seed.fields};
    delete values.defaults;
    let name=seed.name || "";
    const sources=seed.sources || Object.fromEntries(Object.keys(values).map(k=>[k,"user"]));
    const kind="geometry.initial.kind";
    let source=resume ? state.modeling.centerline : null;
    let library=seed.shape==="library" || !!source?.resource;
    const external=()=>values[kind]==="xyz";
    const endpoints=()=>values[kind]==="endpoints";
    const inspect=()=>inspectBlank(values,source,Centerline);
    function suggest(fields) {
      for (const [key,value] of Object.entries(fields)) {
        if (Object.hasOwn(values,key)) continue;
        values[key]=value;
        sources[key]="default";
      }
    }
    function initGeometry() {
      suggest(blankSuggestions("boundary",values));
      if (endpoints()) suggest({[lengthMode]:values["geometry.line_length"]!=null?"specified":"auto"});
      if (!external()) return;
      suggest(initialCenterlineFields);
      if (!library) suggest({"geometry.ds":defaults.geometry.ds});
    }
    initGeometry();
    const drawPreview=(result=inspect())=>{
      check();
      if (state.draft || state.result) return;
      showingPreview=true;
      renderBlankScene(values,result,source);
      if (resume) renderDock(result.issues.filter(i=>i.path.startsWith("geometry.") ||
        blankPosition.includes(i.path)),true);
      draw();
    };
    const s=guideCandidate(values,target.project_id);
    s.materialRecipe=resume && MaterialEditor.matches(s.c,state.materialRecipe)?state.materialRecipe:null;
    s.materialSource=resume?MaterialEditor.snapshot(s.c,s.materialRecipe,state.materialSource)?.source:null;
    s.materialCsv=resume?state.materialCsv:null;
    s.suggestions=new Set();
    s.suggest=path=>{
      if (get(s.c,path)!=null) return;
      put(s.c,path,get(defaults,path));
      s.suggestions.add(path);
    };
    function drawCandidate(issues) {
      check();
      if (state.draft || state.result) return;
      const c=s.c, dry=route(c)==="dry";
      if (!s.geometryReady && !dry) return drawPreview();
      let preview;
      try {
        const g=geometryOf(c);
        const mesh=initialPositions(c,s.files);
        if (dry) {
          const points=c.geometry.initial.positions;
          if (points.length<2 || !points.every(p=>Array.isArray(p) && p.length===3 && p.every(Number.isFinite)))
            throw Error("请填写采样点");
          preview={start:points[0],end:points.at(-1),points,count:0,length:g.length};
        } else {
          preview={start:mesh.at(0),end:mesh.at(g.count),count:g.count,h:g.h,length:g.length};
          if (isPolyline(c)) {
            const curve=s.curve;
            Object.assign(preview,{points:curve?.points || c.geometry.initial.positions,nodes:c.geometry.initial.positions,
              length:curve?.length ?? g.meshLength,meshLength:g.meshLength,loss:Math.max(0,(curve?.length ?? g.meshLength)-g.meshLength)});
          } else if (g.graded && g.count<=100000)
            preview.nodes=Array.from({length:g.count+1},(_,i)=>mesh.at(i));
        }
        if (!Number.isFinite(preview.length) || preview.length<=0 || preview.count>1e6) preview=null;
      } catch { preview=null; }
      showingPreview=true;
      renderBlankScene(values,{preview,resolved:true},s.source);
      if (resume) renderDock(issues || inputChecks(c,s.files),true);
      draw();
    }
    function acceptGeometry(result) {
      const c=s.c, {preview}=result;
      const geometry=external()?{line_length:preview.restLength,ds:values["geometry.ds"],initial:{
        kind:"polyline",rest_mode:values["geometry.rest_mode"],positions:preview.nodes
      }}:endpoints()?{line_length:result.endpoint.length,ds:values["geometry.ds"],initial:result.endpoint.initial}:
        {line_length:values["geometry.line_length"],ds:values["geometry.ds"],initial:{kind:values[kind]}};
      if (!external() && !endpoints() && !s.endpoint && route(c)==="line" && c.geometry.initial.tip_offset)
        geometry.initial.tip_offset=c.geometry.initial.tip_offset;
      const changed=s.geometryReady && JSON.stringify(c.geometry)!==JSON.stringify(geometry);
      if (changed && (c.line.sections || meshPointLoads(c).length))
        throw Error("请先移除材料分段和节点载荷再改变网格，或在生成草稿后使用「重划网格与载荷绑定」。");
      if (external() && (moving(c) || motion(c)!=="fixed"))
        throw Error("外部折线要求定长和固定拖点，请先恢复相应设置。");
      s.source=external()?source:null;
      s.endpoint=result.endpoint || null;
      s.curve=s.source?preview:null;
      s.ref=null;
      const tow=blankPosition.map(k=>values[k]);
      if (towPositionLabel(c)) put(c,"boundary.tow_point.position",tow);
      if (s.source) {
        const transform=Centerline.recipe(values,tow);
        s.ref=source.resource?geometryBinding(source.resource,transform):{name:source.name,file:source.file,transform};
      }
      c.geometry=geometry;
      s.geometryReady=true;
      s.remesh=null;
    }
    const finish=(config,files)=>()=>{
      if (!resume) blankDraft(target.project_id,name,true);
      const material=MaterialEditor.snapshot(config,s.materialRecipe,s.materialSource,s.materialCsv);
      applyBlankInput(config,{files,geometryRef:s.ref,plan:s.plan,remesh:s.remesh,
        materialRecipe:material?.recipe || null,materialSource:material?.source || null,materialCsv:MaterialEditor.csvOf(material)});
    };
    const title=i=>(i+1)+" / "+guidePanels.length+" · "+guidePanels[i][1];
    let step=resume?0:-1;
    while (step>=-1) {
      if (step===-1) {
        const pick=await ask("空白工况",nameField("工况名称",name,"未命名工况")+
          "<p>选择模型后分步配置。最后确认生成草稿，保存和计算需单独操作。</p>",
          [back,next("分步填写",()=>({name:$("guideName").value.trim()})),
           {label:"先建草稿，手动填写",id:"guideManual",read:()=>({manual:true,name:$("guideName").value.trim()})}],
          {slot:"case.name",hint:"输入新工况名称，例如：静水测试",resolve:reply=>{
            if (reply.method!=="blank" || !reply.name) return;
            Object.assign(values,reply.fields);
            Object.assign(seed.fields,reply.fields);
            applyGuideValues(s.c,reply.fields);
            for (const path of Object.keys(reply.fields)) sources[path]="user";
            return {name:reply.name};
          }});
        if (!pick || pick==="back") return pick;
        name=pick.name || "未命名工况";
        if (pick.manual) {
          const fields={...seed.fields};
          delete fields.defaults;
          return ()=>blankDraft(target.project_id,name,true,{values:fields,sources:seed.sources ||
            Object.fromEntries(Object.keys(fields).map(k=>[k,"user"]))});
        }
        step++;
        continue;
      }
      const [key]=guidePanels[step];
      if (s.resetRoute) {
        s.curve=null;
        s.resetRoute=false;
        s.geometryReady=false;
        s.suggestions.clear();
        s.endpoint=null;
        if (route(s.c)!=="line" && (external() || endpoints())) {
          source=null;
          library=false;
          delete values[kind];
        }
      }
      if (key==="review") {
        drawCandidate();
        const files=guideFiles(s);
        const issues=inputChecks(s.c,files);
        let checked;
        if (!issues.some(i=>i.level==="fail")) {
          try {
            inputPackage(s.c,files);
            checked=await validateBlankInput(s.c,files);
            issues.push(...(checked.issues || []));
          } catch (e) { issues.push({level:"fail",message:e.message}); }
        }
        const failed=issues.filter(i=>i.level==="fail");
        const warnings=[...guideLoadChanges(s),...new Set(issues.filter(i=>i.level!=="fail").map(i=>i.message))];
        const revisit=guidePanels.slice(0,-1).map(([,name],i)=>[i,(i+1)+" · "+name]);
        const targetPanel=failed[0]?.path && guidePanels.findIndex(([k])=>k===panelFor(failed[0].path));
        const actions=[back,{id:"guideEdit",label:"返回修改",read:()=>Number($("guideJump").value)}];
        if (checked && !failed.length) actions.push(next("确认生成草稿",()=>true));
        const choice=await ask(title(step),"<p>"+esc(name)+" · 不保存、不计算</p>"+
          failed.map(i=>'<p class="guideError">'+esc(i.message)+'</p>').join("")+
          warnings.map(m=>note(esc(m))).join("")+guideReview(s)+
          '<label>修改步骤<select id="guideJump">'+options(Object.fromEntries(revisit),targetPanel)+'</select></label>',actions);
        if (choice===null) return null;
        if (choice===true) return finish(checked.config,files);
        step=choice==="back"?step-1:choice;
        continue;
      }
      if (key!=="geometry" || route(s.c)==="dry" || s.remesh) {
        if (key==="material" && route(s.c)!=="dry") s.suggest("line.damping_per_length");
        if (key==="water" && route(s.c)!=="dry")
          for (const path of ["environment.water.rho","line.Cd_n","line.Cd_t","line.added_mass_enabled"]) s.suggest(path);
        const pending=ask(title(step),'<div id="guideForm"></div>',[
          ...(resume && !step?[]:[back]),next(key==="time"?"核对输入":"下一步",()=>{
            verify();
            if (key==="geometry") s.geometryReady=true;
            return "next";
          })]);
        const form=$("guideForm");
        let verify;
        if (key==="geometry" && s.remesh) {
          form.innerHTML=note("网格已按材料分界重划。修改网格请在生成草稿后使用「重划网格与载荷绑定」。")+
            summary({单元数:geometryOf(s.c).count,材料总长:s.c.geometry.line_length+" m"});
          verify=()=>{};
        } else verify=guidePanel(s,key,form,check,drawCandidate);
        $("agentLog").scrollTop=$("agentDecision").offsetTop-8;
        const direction=await pending;
        if (!direction) return null;
        if (key==="boundary" && towPositionLabel(s.c)) {
          // The boundary panel can edit the same vector after the geometry step.
          blankPosition.forEach((path,i)=>{
            const v=s.c.boundary.tow_point.position[i];
            if (values[path]!==v) { values[path]=v; sources[path]="user"; }
          });
        }
        step+=direction==="back"?-1:1;
        continue;
      }
      const allowExternal=route(s.c)==="line" && !moving(s.c) && motion(s.c)==="fixed";
      const allowEnds=supportsEndpointEdit(s.c) || allowExternal;
      const shapes=allowExternal?guideShapes():{...enums[kind],...(allowEnds?{endpoints:blankChoices[kind].endpoints}:{})};
      let versions;
      const tip=G+".tip_offset";
      const tipErrors=new Set();
      const offset=()=>!external() && !endpoints() && route(s.c)==="line" && values[kind];
      const towLabel=towPositionLabel(s.c);
      function paths({groups}) {
        if (endpoints()) return [kind,...blankPosition,...groups.geometry.slice(1)];
        return towLabel?groups.geometry.concat(blankPosition):groups.geometry;
      }
      function fileField() {
        if (!library) return '<div class="guideSource"><button type="button" id="guideFile" class="border">'+
          icon("Upload")+(source?"替换文件":"选择 CSV / TXT")+'</button><span>'+
          esc(source?.name || "XYZ 三列 · UTF-8")+'</span></div>';
        if (!versions) return '<p id="guideLoading" role="status">正在读取工程几何库…</p>';
        const items=Object.fromEntries(versions.map(row=>[row.version_id,
          sourceLabel(row)+" · "+row.points+" 点 · "+short(row.resource_id)]));
        return '<label>几何版本<select id="guideVersion"'+(versions.length?'':' disabled')+'><option value="">'+
          (versions.length?"请选择":"本工程暂无几何")+'</option>'+
          options(items,source?.resource?.version_id)+'</select></label>';
      }
      function fieldsForStep() {
        const fields=paths(inspect());
        const controls=fields.map(k=>{
          if (k==="geometry.file") return fileField();
          const choices=k===kind?shapes:blankChoices[k], unit=choices?"":blankUnit(k);
          const title=blankLabel(k)+(choices || !unit?"":" · "+unit);
          const attrs=' data-guide="'+k+'" aria-label="'+esc(title)+'"';
          let control;
          if (choices) {
            const selected=k===kind && library?"library":values[k];
            control='<select'+attrs+'><option value="">请选择</option>'+options(choices,selected)+'</select>';
          } else control='<input type="number" step="any"'+attrs+' value="'+esc(values[k])+'">';
          if (blankPosition.includes(k) || blankEnd.includes(k)) {
            const end=blankEnd.includes(k), i=(end?blankEnd:blankPosition).indexOf(k);
            return (i===0?'<div class="towTitle">'+(end?"末端初始位置（全局）":towLabel)+'</div><div class="guideTow">':'')+
              '<label>'+"XYZ"[i]+' · m'+control+'</label>'+(i===2?'</div>':'');
          }
          return '<label><span>'+esc(title)+(sources[k]==="default"?" <small>建议</small>":"")+'</span>'+control+'</label>';
        }).join("");
        const tail=endpoints()?'<div id="guideEnds" aria-live="polite"></div>':
          offset()?'<div id="guideEnds" aria-live="polite"></div>'+tipAdjustment(s.c,true):"";
        return controls+tail+(!allowExternal?note("外部中心线仅适用于固定拖点的定长直线单元。"):"")+(external()?'<div id="guideMesh" aria-live="polite"></div>':"");
      }
      const prompt=ask(title(step),
        '<div id="guideParams"></div>',[back,next("下一步",()=>{
          if (tipErrors.size && offset()) throw Error("请完整填写末端偏移的三个分量。");
          if (endpoints() && !allowEnds) throw Error("指定两端坐标需要固定或匀速拖点。");
          const result=inspect();
          const bad=paths(result).find(p=>result.problems[p]);
          if (bad) {
            if (bad==="geometry.file") {
              $(library?"guideVersion":"guideFile")?.focus();
              if (library && !source) throw Error("请选择当前工程的几何版本，或改为从文件导入。");
            } else box.querySelector('[data-guide="'+bad+'"]').focus();
            throw Error(blankLabel(bad)+"："+result.problems[bad]);
          }
          acceptGeometry(result);
          return "next";
        })]);
      const box=$("guideParams");
      const error=$("agentDecision").querySelector(".guideError");
      function refresh() {
        const result=inspect(), {preview,problems}=result;
        if (endpoints()) {
          $("guideEnds").innerHTML=endpointMetrics(result.endpoint);
          drawPreview({...result,resolved:true});
          if (result.endpoint && box.contains(document.activeElement)) {
            const log=$("agentLog"), panel=$("agentDecision");
            const spill=panel.getBoundingClientRect().bottom-log.getBoundingClientRect().bottom+8;
            if (spill>0) log.scrollTop+=Math.max(0,Math.min(spill,panel.offsetTop-log.scrollTop-6));
          }
        } else if (offset()) {
          let shape=preview;
          if (tipErrors.size) shape=null;
          else if (preview && (motion(s.c)!=="fixed" || s.c.geometry.initial.tip_offset)) {
            const geometry={line_length:preview.length,ds:preview.h || preview.length,
              initial:{kind:values[kind],tip_offset:s.c.geometry.initial.tip_offset}};
            const candidate={...s.c,geometry,boundary:{...s.c.boundary,
              tow_point:{...s.c.boundary.tow_point,position:preview.start}}};
            try {
              const points=initialPositions(candidate,s.files);
              shape={...preview,start:points.at(0),end:points.at(points.count)};
            } catch { shape=null; }
          }
          $("guideEnds").innerHTML=shape?endCoordinates(shape.start,shape.end,!towLabel || motion(s.c)==="sinusoidal"):"";
          drawPreview({...result,resolved:true,preview:shape});
        } else drawPreview(result);
        const mesh=$("guideMesh");
        if (!mesh) return;
        const rows=[];
        if (values["geometry.line_length"]>0 && !values["geometry.rest_mode"])
          rows.push(note("原标称缆长 "+esc(values["geometry.line_length"])+" m。要沿用此长度，请选「指定材料原长」。"));
        if (preview) {
          const info=summary({原始点数:preview.points.length,缆口:preview.start.map(lineNumber).join(", ")+" m"});
          rows.push(preview.nodes?'<details'+(mesh.querySelector("details")?.open?" open":"")+'><summary>'+
            esc(blankMeshStats(preview))+'</summary>'+info+centerlineAudit(preview)+'</details>':info);
          if (preview.gap>0 || preview.gap==null)
            rows.push('<button type="button" class="border" id="guideAlign">'+icon("MapPin")+'以缆口坐标设置拖点</button>');
          for (const warning of preview.warnings) rows.push(note(esc(warning)));
        }
        if (source) {
          const issue=problems["geometry.file"] || problems["geometry.frame"] || problems["geometry.ds"];
          if (issue) rows.push('<p class="guideError">'+esc(issue)+'</p>');
        }
        mesh.innerHTML=rows.join("");
        if ($("guideAlign")) {
          $("guideAlign").onclick=()=>{
            blankPosition.forEach((k,i)=>{ values[k]=preview.start[i]; sources[k]="file"; });
            renderFields();
          };
          icons();
        }
      }
      function renderFields(focus) {
        error.textContent="";
        box.innerHTML=fieldsForStep();
        $("guideNext").disabled=false;
        if ($("guideFile")) {
          const button=$("guideFile");
          button.onclick=()=>{
            button.disabled=$("guideNext").disabled=true;
            error.textContent="";
            pickCenterline(file=>{
              if (!button.isConnected) return;
              check();
              source=file;
              renderFields();
            },message=>{
              if (!button.isConnected) return;
              button.disabled=$("guideNext").disabled=false;
              error.textContent=message+(source?" 当前仍使用 "+source.name+"。":"");
            });
          };
          icons();
        }
        if ($("guideLoading") || $("guideVersion")) bindLibrary($("guideLoading") || $("guideVersion"));
        if (focus) box.querySelector('[data-guide="'+focus+'"]')?.focus({preventScroll:true});
        refresh();
        $("agentLog").scrollTop=$("agentDecision").offsetTop-8;
      }
      async function bindLibrary(picker) {
        const pid=target.project_id;
        // Each rebuild detaches the old picker. Ignore reads from a previous choice or step.
        if (!versions) {
          $("guideNext").disabled=true;
          try {
            const {items}=await api(geometryPath(pid));
            if (!picker.isConnected) return;
            check();
            versions=items;
            renderFields();
          } catch (e) {
            if (picker.isConnected) {
              picker.textContent="几何库不可用";
              error.textContent=e.message;
            }
          }
          return;
        }
        picker.onchange=async()=>{
          const id=picker.value;
          const selected=versions.find(item=>item.version_id===id);
          source=null;
          error.textContent="";
          refresh();
          if (!selected) return;
          picker.disabled=$("guideNext").disabled=true;
          try {
            const {row,file}=await sourceFile(pid,id);
            const loaded=await Centerline.read(file);
            if (!picker.isConnected) return;
            check();
            if (row.project_id!==pid || row.version_id!==id || row.sha256!==selected.sha256)
              throw Error("几何版本不一致，请重新选择。");
            const prior=Object.fromEntries(Object.entries(values).filter(([k])=>sources[k]==="user" || sources[k]==="file"));
            const changes=geometryFields(row,{values:prior});
            if (prior["geometry.ds"]!=null) delete changes["geometry.ds"];
            for (const [k,v] of Object.entries(changes)) { values[k]=v; sources[k]="resource"; }
            source={...loaded,resource:row};
            renderFields();
          } catch (e) {
            if (!picker.isConnected) return;
            picker.disabled=$("guideNext").disabled=false;
            picker.value="";
            error.textContent=e.message;
          }
        };
      }
      renderFields();
      box.oninput=e=>{
        const field=e.target, k=field.dataset.guide;
        if (!k) return;
        if (k===tip) {
          try {
            put(s.c,tip,fieldValue(field,s.c,k));
            tipErrors.delete(field);
            error.textContent=tipErrors.size?"请完整填写末端偏移的三个分量。":"";
            refresh();
          } catch (e) {
            tipErrors.add(field);
            error.textContent=e.message;
            refresh();
          }
          return;
        }
        if (k===kind && endpoints() && field.value!=="endpoints") {
          const prior=inspect().endpoint;
          if (values[lengthMode]==="auto" && prior?.preview) values["geometry.line_length"]=prior.length;
          for (const p of [lengthMode,...blankEnd]) { delete values[p]; delete sources[p]; }
          delete s.c.geometry.initial.tip_offset;
        }
        values[k]=field.value===""?null:field.type==="number"?field.valueAsNumber:
          k==="line.added_mass_enabled"?field.value==="true":field.value;
        sources[k]="user";
        field.closest("label").querySelector("small")?.remove();
        error.textContent="";
        if (k===kind) {
          tipErrors.clear();
          library=field.value==="library";
          if (library) values[kind]="xyz";
          source=null;
          for (const name of Object.keys(blankLineLabels)) { delete values[name]; delete sources[name]; }
          for (const name of [...blankPosition,"geometry.ds"]) if (sources[name]==="resource") {
            delete values[name]; delete sources[name];
          }
          initGeometry();
        }
        if (k==="geometry.rest_mode" && field.value==="specified" && values["geometry.line_length"]>0)
          suggest({"geometry.rest_length":values["geometry.line_length"]});
        if (k===lengthMode && values[k]==="specified" && values["geometry.line_length"]==null) {
          const d=inspect().endpoint?.distance;
          if (d>0 && Number.isFinite(d)) suggest({"geometry.line_length":d});
        }
        if ([kind,"geometry.rest_mode",lengthMode].includes(k))
          renderFields(k);
        else if (k.startsWith("geometry.") || blankPosition.includes(k)) refresh();
        else if (resume) renderDock(inspect().issues,true);
      };
      const action=await prompt;
      if (!action) return null;
      step+=action==="back"?-1:1;
    }
  }

  const recheck=async()=>{
    check();
    if (!await writableProject(target.project_id)) throw Error("目标工程已不可写，未生成草稿。");
    check();
  };
  function receipt() {
    return {applied:true,message:"工程「"+target.name+"」 · 工况「"+state.name+"」\n"+
      (state.modeling?"已建立空白草稿，可继续补充建模参数。":
        "已生成草稿，请核对参数。")+"尚未保存或提交计算。"};
  }
  try {
    if (resume) {
      if (!target || !state.modeling || state.result)
        throw Error("请先打开空白草稿。");
      await recheck();
      const apply=await blank();
      if (!apply) return cancelled();
      await recheck();
      apply();
      return receipt();
    }
    if (target && !await writableProject(target.project_id)) target=null;
    for (;;) {
      if (!target) target=await project();
      if (!target) return cancelled();
      let method=methodHint;
      methodHint=null;
      if (!["blank","template","copy"].includes(method)) method=await ask("如何创建工况？",
        method==="import"?"<p>请点击「从配置文件导入」选择 JSON 或 ZIP。</p>":"",[
        back,{id:"guideBlank",label:"空白工况",value:"blank"},
        {id:"guideFromTemplate",label:"从模板创建",value:"template"},
        {id:"guideCopy",label:"从已有工况复制",value:"copy"},
        {id:"guideImport",label:"从配置文件导入",value:"import"}
      ],{slot:"case.method",hint:"例如：从空白开始、用模板、复制已有工况",resolve:reply=>{
        if (reply.method==="import") throw Error("请点击「从配置文件导入」选择本机文件。");
        if (["blank","template","copy"].includes(reply.method)) {
          rememberMethod(reply);
          methodHint=null;
          return reply.method;
        }
      }});
      if (!method) return cancelled();
      if (method==="back") { target=null; continue; }
      if (method==="import") {
        const ok=await new Promise((finish,fail)=>upload(null,target.project_id,null,check,
          {accept:".json,.zip",finish,fail,confirmChange}));
        if (!ok) continue;
      } else {
        const apply=await ({blank,template,copy})[method]();
        if (apply==="back") {
          clearPreview();
          continue;
        }
        if (!apply) return cancelled();
        await recheck();
        if (!await confirmDraftReplacement(confirmChange,recheck)) return cancelled();
        check();
        apply();
      }
      return receipt();
    }
  } catch (error) {
    throw Error(notice()+error.message);
  } finally {
    clearPreview();
  }
  function clearPreview() {
    if (!showingPreview || state.draft || state.result) return;
    showingPreview=false;
    renderBlankScene();
    renderDock();
    draw();
  }
}
