// Result controls use the active tab. Never open an ID or a file supplied by the model.
const openCodeResults = (() => {
  function display() {
    const trace=state.tab==="trace" ? view.selection?.channel?.key : undefined;
    return {tab:state.tab, cloud:$("cloudField").value || "off", rate:+$("rate").value, trace};
  }

  function comparison() {
    const m=view.comparison;
    if (!m || !m.field) return;
    const items=m.items.map(({id,visible,run:{case_id,run_id,revision_id}})=>
      ({id,visible,case_id,run_id,revision_id}));
    return {items,query:comparisonQuery(m,state.frame),difference:m.difference};
  }

  function signature() {
    return JSON.stringify([state.tab, !!state.playing, $("rate").value, viewportCommands.scene(),
      view.cloud?.bounds, state.record?.revision_id]);
  }

  function target(v) {
    const run = state.record;
    if (!state.result || state.playing || state.monitor || (state.tab==="compare" && !v.roster) || $("dialog").open ||
        !run || run.archive || run.status!=="completed" || state.projectId!==v.project.project_id ||
        run.case_id!==v.case.case_id || state.caseId!==run.case_id || state.resultCaseId!==run.case_id ||
        run.run_id!==v.run_id || run.revision_id!==v.base_revision)
      throw Error("请在当前工程打开单个已完成的运行，暂停播放后重新提问。");
    if (v.roster) {
      const items=comparison()?.items || [{id:"A",visible:true,case_id:run.case_id,run_id:run.run_id,revision_id:run.revision_id}];
      if (items.length!==v.roster.length || items.some((item,i)=>
          Object.keys(item).some(k=>item[k]!==v.roster[i][k]))) throw Error("对照来源已变化，请重新提问。");
      if (v.page_command.id==="result.report" && state.tab!=="compare") throw Error("请重新打开对比视图。");
    }
    return {run_id:run.run_id,revision_id:run.revision_id};
  }

  function peakText(p) {
    const object=p.scope==="fairlead" ? "缆口" : "全缆 · "+(p.kind==="edge"?"单元":"采样点")+" #"+p.index;
    const phase=p.phase ? (p.phase==="retrieval"?"收缆":"放缆")+" · "+p.peak_interval_s.join("–")+" s · " : "";
    return phase+object+"峰值 "+fieldNumber(p.tension_N,"N")+" · 第 "+p.frame_number+" 帧 · "+p.time_s+" s";
  }

  function checkOpen(v) {
    const {run_id,revision_id}=v.page_command.args;
    if (!canOpenSavedResult() || state.result || document.querySelector("dialog[open]") ||
        state.projectId!==v.project.project_id || state.caseId!==v.case.case_id ||
        !run_id || run_id!==v.run_id || revision_id!==v.base_revision || revision_id!==state.revision_id)
      throw Error("页面已变化，请重新打开结果。");
  }

  async function preview(v) {
    if (v.page_command.id==="result.open") {
      checkOpen(v);
      const notes=["运行 "+short(v.run_id)+" · 已完成","仅打开已有结果，不提交计算。"];
      if (state.draftDirty) notes.push("保留未保存的修改，回放使用已保存版本。");
      return {result:true,notes,command:JSON.stringify(v.page_command),target:v};
    }
    const ref=target(v), {id,args}=v.page_command;
    const frames=state.resultFrames, index=state.frame, initial=signature();
    let report;
    const notes=["运行 "+short(v.run_id)+" · "+frames.length+" 个保存帧"+
      (state.loadedResultMeta?.stale ? " · 使用运行输入，非当前草稿" : "")];
    for (const r of v.roster || [])
      notes.push(r.id+" · "+r.name+" · "+short(r.run_id)+(r.visible?"":"（隐藏）"));
    if (id==="result.compare") {
      notes.push(agentView.describe(args));
      for (const r of args.sources || [])
        notes.push("加入 "+r.id+" · "+r.name+" · "+(r.latest?"最新成功 ":"")+short(r.ref.run_id)+" · 版本 "+short(r.ref.revision_id));
    } else if (id==="result.report") {
      // Resolve an explicitly requested trace without changing the user's live selection.
      const current=()=>frames===state.resultFrames && index===state.frame && initial===signature();
      if (args.trace) {
        const plot=await viewportCommands.prepareCurve(args,frames,index,current);
        if (!current()) throw Error("视图已变化，请重新生成报告预览。");
        report={tab:plot.selected ? "trace" : "chart",selection:plot.selected || null};
      }
      const data=resultExportData(report);
      if (data.tab==="trace" && !data.svg) throw Error("指定时程不可用，未生成报告。");
      if (v.roster) notes.push(data.items.length+" 组可见运行 · "+data.start+" 至 "+data.end+" s");
      notes.push("下载中文 HTML 报告 · "+data.base.frame.time+" s",
        data.svg ? (data.tab==="trace" ? data.curve.lines[0].label+" · " : "")+data.curve.title : "当前面板没有曲线");
    } else if (id==="result.peak") {
      const frame=frames[args.frame_number-1];
      if (frame?.time!==args.time_s || (args.scope==="fairlead" ? frame.fairlead!==args.tension_N :
          args.phase ? frame.max!==args.tension_N :
          !view.fields.some(f=>f.key==="tension" && f.range?.high===args.tension_N &&
            runLimitFrame(frames,f,"high")===args.frame_number-1)))
        throw Error("页面与保存帧的峰值索引不一致，请重新打开结果。");
      notes.push(peakText(args),args.scope==="fairlead" ? "显示缆口张力时程" : "显示张力云图并选中峰值对象");
    } else {
      viewportCommands.check({...args,...ref});
      const i=viewportCommands.locate(args,frames,0,frames.length-1);
      notes.push(agentView.describe(args));
      if (i!==null) notes.push("第 "+(i+1)+" 帧 · "+frames[i].time+" s");
    }
    return {result:true,notes,command:JSON.stringify(v.page_command),target:v,signature:initial,
      frames,index,report};
  }

  async function apply(approved,receipt) {
    if (receipt.page_command.id==="result.open") {
      checkOpen(approved.target);
      const count=await openSavedResult(approved.target.run_id);
      return "已打开运行 "+short(approved.target.run_id)+" · "+count+" 个保存帧，未重新计算。";
    }
    const {frames,index}=approved;
    const check=()=>{
      const ref=target(approved.target);
      if (approved.signature!==signature() || frames!==state.resultFrames || index!==state.frame)
        throw Error("视图或帧已改变，请重新确认。");
      return ref;
    };
    const ref=check(), {id,args}=receipt.page_command;
    if (id==="result.compare") {
      const result=await viewportCommands.apply({...ref,comparison:args});
      return agentView.describe(args)+"\n"+result.comparison;
    }
    if (id==="result.report") {
      const data=resultExportData(approved.report), name=exportName(data,"html");
      const file=await exportArtifact(data,"html",text=>$("ocStatus").textContent=text);
      check();
      downloadFile(name,file);
      return "已生成中文分析报告 · "+name+" · "+Math.ceil(file.size/1024)+" KB";
    }
    if (id==="result.peak") {
      const i=args.frame_number-1;
      if (args.scope==="fairlead") {
        await seekResult(i);
        if (frames!==state.resultFrames || state.frame!==i) throw Error("未能定位峰值帧。");
        await act("tab:chart");
      } else {
        if (args.phase) {
          await seekResult(i);
          if (frames!==state.resultFrames || state.frame!==i || frames[i].edges[args.index]?.tension!==args.tension_N)
            throw Error("未能定位指定阶段的峰值帧。");
        }
        const result=await viewportCommands.apply({ ...ref,cloud:"tension",
          ...(args.phase ? {pick:args.kind+":"+args.index} : {extreme:"run_max",extreme_kind:args.kind})});
        if (result.index!==i || result.inspection.index!==args.index || result.inspection.reading!==args.tension_N)
          throw Error("峰值对象与保存帧不一致，请重新打开结果。");
      }
      return "已定位 · "+peakText(args)+"（保存帧）";
    }
    return agentView.describeResult(args,await viewportCommands.apply({...args,...ref}));
  }
  return {display,comparison,signature,preview,apply};
})();
