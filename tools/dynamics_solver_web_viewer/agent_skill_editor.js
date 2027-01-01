// Personal definitions contain typed defaults only. A run selection belongs to a single preview.
const agentSkillEditor=(()=>{
  const ref=({id,version,digest})=>({id,version,digest});
  const base="agent/skills/personal/";
  const unit=q=>q==="fairlead_tension"?"N":"m";

  function describe(defaults,quantity) {
    const {time_s,quantity:q,tolerance}=defaults;
    return [q && quantity[q], time_s!=null && time_s+" s", tolerance!=null && "差值 ≤ "+tolerance+" "+unit(q)]
      .filter(Boolean).join(" · ") || "无默认参数";
  }

  async function history(item,quantity,list) {
    list.textContent="正在读取版本…";
    try {
      const rows=item.releases ? [...item.releases].reverse() : (await api(base+item.id+"/versions")).items;
      if (!list.isConnected) return;
      list.replaceChildren();
      for (const row of rows) {
        const line=document.createElement("div");
        const text=row.definition ? row.definition.title+" · "+describe(row.definition.defaults,quantity) :
          row.note+(row.enabled?"":" · 已停用："+row.retired_reason);
        line.textContent="v"+row.version+" · "+text+" · "+short(row.digest);
        line.title=row.digest;
        list.append(line);
      }
    } catch(e) { list.textContent=e.message; }
  }

  function edit(mode,item,quantity,back,active) {
    const editing=mode==="edit", copying=mode==="copy", removing=mode==="archive";
    const label=editing?"发布新版本":removing?"确认移除":"确认注册";
    dialog(removing?"移除个人技能":editing?"编辑个人技能":copying?"另存为我的技能":"新建个人技能",
      '<section id="skillPanel">'+(removing ? '<div id="skillRemove"></div>' :
      '<section id="skillDefinition" class="reviewFields">'+
      '<label>名称<input id="skillName" maxlength="60" required></label>'+
      '<label>核对操作<select id="skillOp"><option value="evidence.review_mesh">网格收敛性分析</option></select></label>'+
      '<label class="skillWide">适用说明（可选）<input id="skillDesc" maxlength="240"></label>'+
      '<label>默认物理量<select id="skillDefault"><option value="">预览时选择</option></select></label>'+
      '<label>默认时刻 (s)<input id="skillAt" placeholder="预览时填写" type="number" min="0" step="any"></label>'+
      '<label><span id="skillUnits"></span><input id="skillMax" type="number" min="0" step="any" placeholder="不限制"></label>'+
      '<small id="skillOrigin"></small></section>')+
      '<div id="skillSummary" role="status"></div><div class="skillFooter">'+
      '<button id="skillBack" class="border"><i data-lucide="ArrowLeft"></i>返回目录</button>'+
      '<button id="skillSave" class="primary"></button></div></section>');
    const root=$("skillPanel"), summary=$("skillSummary"), save=$("skillSave");
    const live=()=>root.isConnected && $("dialog").open && active();
    let proof=null, generation=0;
    if (removing) {
      $("skillRemove").textContent="将「"+item.title+"」v"+item.version+" 移出我的技能？历史版本保留，已有工况和结果不变。";
      save.textContent=label;
    } else {
      const q=$("skillDefault"), defaults=item?.defaults || {};
      Object.keys(quantity).forEach(key=>q.add(new Option(quantity[key],key)));
      q.value=defaults.quantity || "";
      $("skillAt").value=defaults.time_s ?? "";
      $("skillMax").value=defaults.tolerance ?? "";
      $("skillName").value=copying?(item.title.slice(0,54)+" · 副本"):item?.title || "";
      $("skillDesc").value=item?.description || "";
      const origin=item?.source==="builtin"?item:item?.origin;
      $("skillOrigin").textContent=(origin?"来源："+origin.id+" v"+origin.version+" · ":"")+"仅本人可见 · 只读 · 不绑定工程";
      function reset() {
        ++generation;
        proof=null;
        save.disabled=false;
        save.textContent="预览定义";
        summary.replaceChildren();
        $("skillMax").disabled=!q.value;
        $("skillUnits").textContent="默认绝对差上限"+(q.value?" ("+unit(q.value)+")":"");
      }
      $("skillDefinition").oninput=reset;
      q.onchange=()=>{ $("skillMax").value=""; reset(); };
      reset();
      $("skillName").focus();
    }
    $("skillBack").onclick=()=>back(item?.id).catch(e=>summary.textContent=e.message);
    save.onclick=async()=>{
      const seq=++generation;
      save.disabled=true;
      try {
        let response;
        if (removing) {
          response=await api(base+"archive",{confirmed:true,skill:ref(item)});
        } else {
          for (const el of root.querySelectorAll("input")) if (!el.reportValidity()) return;
          const defaults={};
          if ($("skillDefault").value) defaults.quantity=$("skillDefault").value;
          if ($("skillAt").value) defaults.time_s=$("skillAt").valueAsNumber;
          if ($("skillMax").value) defaults.tolerance=$("skillMax").valueAsNumber;
          const draft={title:$("skillName").value,description:$("skillDesc").value,
            operation:$("skillOp").value,defaults};
          if (copying) draft.copy_from=ref(item);
          if (editing) draft.edit=ref(item);
          if (!proof) {
            const result=await api(base+"preview",{draft});
            if (!live() || seq!==generation) return;
            proof=result.preview_digest;
            summary.textContent=result.definition.title+" · v"+result.version+" · "+describe(defaults,quantity)+
              "。核对 2 至 3 档历史网格，不启动求解。";
            save.textContent=label;
            return;
          }
          response=await api(base+"register",{draft,preview_digest:proof,confirmed:true});
        }
        if (!live()) return;
        await back(removing?"personal":response.id);
      } catch(e) {
        if (live() && seq===generation) summary.textContent=e.message;
      } finally { if (live() && seq===generation) save.disabled=false; }
    };
  }

  return {edit,history};
})();
