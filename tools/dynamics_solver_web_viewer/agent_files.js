// File handles, result selectors and downloads stay in this tab, never in model output.
const agentFiles=(()=>{
  const path="agent/file-commands/";
  const ticket=({project,preview_id,plan_digest})=>({project,preview_id,plan_digest});
  const keys={import_motion:M+".csv",import_grid:"environment.seabed.grid_path"};
  const kinds={curve_png:"png",curve_svg:"svg",curve_csv:"csv",report_html:"html",results_zip:"zip"};

  function matches(text) {
    if (/批量|参数扫描|中心线|初始缆形|初始几何|几何文件|导入缆形/.test(text)) return false;
    if (/导入|上传|绑定|加载/.test(text) && !/导出|下载/.test(text))
      return /海床|地形|海底|轨迹文件|轨迹附件|轨迹\s*csv|csv\s*轨迹|case\.json|json|zip|配置文件|输入包|工况文件|算例文件/i.test(text);
    return /导出|下载|打包/.test(text) ||
      /生成|出一份|做一份|保存|另存/.test(text) && /报告|曲线|文件|图片|png|svg|csv|zip|json|html/i.test(text);
  }

  async function prepare(request,confirm,guard,choice) {
    if (state.playing || state.busy) throw Error("请暂停回放并等待当前操作完成后再导入或导出。");
    const project=state.projectId, case_id=state.caseId??null;
    if (!project || project==="legacy") throw Error("请先打开目标工程。");
    const revision_id=state.result?state.record.revision_id:state.revision_id??null;
    const data=state.result?resultExportData():null;
    const sources=(data?.items||[]).map(({run:{case_id,run_id,revision_id}})=>({case_id,run_id,revision_id}));
    const original=state.original, record=state.record, tab=state.tab;
    const capture=()=>JSON.stringify([viewportCommands.scene(),state.result?view.cloud?.bounds:null]);
    const frozen=capture();
    const check=()=>{
      guard();
      if (state.busy || state.playing || state.tab!==tab || state.original!==original ||
          state.record!==record || frozen!==capture() || $("dialog").open)
        throw Error("当前工况、运行或视图已变化，请重新确认文件操作。");
    };
    const preview=await api(path+"preview",{request,project,case_id,revision_id,sources,selection:choice?.selection});
    check();
    const allowed=preview.outbound.fields;
    if (allowed.import_case && state.monitor)
      throw Error("请先结束当前操作再导入。");
    if (!choice && !await confirm({fileCommand:true,outbound:preview.outbound})) return null;
    check();
    const plan=choice ? preview.plan : await api(path+"interpret",ticket(preview));
    check();
    const action=plan.values.file, key=keys[action], importing=action.startsWith("import_");
    if (!Object.hasOwn(allowed,action)) throw Error("未识别的文件操作");
    if (key && (!state.draft || state.modeling || !fileKeys(state.draft).includes(key)))
      throw Error("请先在草稿配置对应的外部文件路径："+key+"，本次未更改海床或边界。");
    if (action==="original" && !original) throw Error("当前草稿没有导入原文，未用草稿替代。");
    if (action.startsWith("curve_") && !data?.svg) throw Error("请先打开需要导出的曲线。");
    if (action.startsWith("curve_")) {
      const field=["张力","速度","位移","曲率","弯矩","应变","沿缆","高程"].find(
        field=>request.includes(field) && !(data.curve.title+" "+data.curve.subtitle).includes(field));
      if (field || /(?:节点|单元|采样点)\s*(?:#|第|编号)?\s*\d/.test(request))
        throw Error("当前曲线为「"+data.curve.title+"」。请先选好目标对象和曲线，再导出当前曲线。");
    }
    if (!importing && !data && (!state.draft || state.modeling) && action!=="revision_zip")
      throw Error("请先完成草稿建模再导出。");
    const source=data?data.items.map(r=>r.id+" · "+r.name+" · 运行 "+short(r.run.run_id)+
      " · 版本 "+short(r.run.revision_id)).join("\n"):"当前草稿 · "+state.name;
    const accept=action==="import_motion"?".csv":key?".txt,.csv,.dat,.grid":
      /zip/i.test(request)?".zip":/json/i.test(request)?".json":".json,.zip";
    const detail=importing?(key?"绑定 "+fileName(state.draft,key):"作为新草稿打开")+" · "+accept+"，不保存、不计算。":
      action==="revision_zip"?"已保存版本 "+short(revision_id)+"，不含未保存的修改。":
      action==="original"?"仅导入时的 case.json 原文，不含编辑和附件。":
      action==="results_zip"?"所有可见运行的完整输入和输出，不按时间窗口裁剪。":
      kinds[action]?[data.svg?data.curve.title:"无曲线",data.curve?.subtitle,
        data.tab==="trace"?data.curve?.lines[0].label:null,
        "回放 "+data.start+" 至 "+data.end+" s","帧时刻 "+data.base.frame.time+" s"].filter(Boolean).join(" · "):
      (data?"仅基准运行的输入快照":"当前建模输入")+(action==="input_json"?"，不含附件。":"，含关联资源。");
    return {plan,check,action,key,accept,data,importing,case_id,revision_id,
      text:allowed[action]+"\n"+source+"\n"+detail};
  }

  async function execute({plan,check,action,key,accept,data,case_id,revision_id,importing},onPick,confirmChange) {
    check();
    const result=await api(path+"check",ticket(plan));
    check();
    if (result.values.file!==action) throw Error("文件操作已变化，请重新规划。");
    if (importing) {
      onPick();
      const changed=await new Promise((finish,fail)=>{
        upload(key||null,plan.project,null,check,{accept,finish,fail,confirmChange});
      });
      return changed?{imported:true,text:(key?"附件已绑定至草稿":"已作为新草稿打开")+"，未保存或启动计算。"}:
        {cancelled:true,text:"已取消，草稿未改变。"};
    }
    let receipt;
    if (action==="input_json" || action==="input_zip" || action==="original") {
      receipt=download(action==="input_zip",action==="original");
    } else {
      let file,name;
      if (action==="revision_zip") {
        const response=await fetch("/api/v2/cases/"+case_id+"/revisions/"+revision_id+"/export",
          {headers:WorkbenchClient.sessionHeaders()});
        if (!response.ok) throw Error("无法读取已保存版本，请核对访问权限。");
        file=await response.blob();
        name="case.zip";
      } else {
        const kind=kinds[action];
        if (!kind) throw Error("未知导出格式");
        file=await exportArtifact(data,kind,()=>{});
        name=exportName(data,kind);
      }
      check();
      if (!file?.size) throw Error("未生成有效文件。");
      downloadFile(name,file);
      receipt={name,bytes:file.size};
    }
    return {text:"已生成 "+receipt.name+"（"+receipt.bytes+" 字节），已请求浏览器下载。请在下载记录中确认是否保存。"};
  }
  return {matches,prepare,execute};
})();
