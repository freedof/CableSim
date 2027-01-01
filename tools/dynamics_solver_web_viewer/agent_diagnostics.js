// Findings are from the shared input contract, not free-form model output.
const agentDiagnostics = (() => {
  function matches(text) {
    const question=text.trim().replace(/\s+/g," ");
    return /^诊断[一下。！？\s]*$/.test(question) ||
      /诊断.{0,12}(?:草稿|输入|工况|参数|模型|建模|算例|报错|校验|步数|流速|刚度|配置|质量|载荷)/.test(question) ||
      /(?:草稿|工况|输入|参数|模型|算例|配置|建模).{0,12}(?:诊断|哪里.{0,3}(?:问题|不对)|报错|修正建议|校验失败|校验不通过)/.test(question) ||
      /(?:校验|验证|检查).{0,12}(?:失败|不通过|没通过|报错|修正建议)/.test(question) ||
      /(?:检查|看看|帮我查).{0,8}(?:草稿|输入|工况|参数|模型|算例|配置|建模).{0,12}(?:错误|冲突|不合理|问题|修正)/.test(question) ||
      /(?:步数预算|静水|一致质量|弯曲刚度).{0,12}(?:报错|警告|修正建议|怎么改)/.test(question);
  }

  function source() {
    const files = {};
    for (const key of fileKeys(state.draft)) {
      const path = fileName(state.draft,key);
      if (Object.hasOwn(state.files,path)) files[path] = state.files[path];
    }
    return {kind:"input",config:state.draft,files};
  }

  function describe(issues, findings=[], focus=null) {
    if (!issues.length) return "当前输入校验通过。还需根据实际工况核实材料、单位和边界，校验通过不代表计算已收敛。";
    const fields = state.draft && inputParameters(state.draft);
    const errors = issues.filter(x=>x.level==="fail").length;
    const lines = issues.map(({level,path,message},i)=>{
      const row = findings[i], f = fields?.get(path);
      const title = f?.label || (state.modeling && Object.hasOwn(state.blankCheck.problems,path)
        ? blankLabel(path) : info(path)[0]);
      const unit = path==="time.max_steps" ? "步" : f && ["number","integer","vector3"].includes(f.type) &&
        !["整数","1"].includes(f.unit) ? f.unit.replace("三维 ","") : "";
      const display = f?.choices?.[f.value] ?? JSON.stringify(f?.value);
      const value = f?.value != null ? " = "+display+(unit?" "+unit:"") : "";
      const field = (title && title!==path ? title+" · " : "")+path+value;
      const tag = row && focus===row.id && issues.length>1 ? "优先核对 · " : "";
      return tag+(level==="fail"?"错误":"提醒")+" "+(i+1)+"  "+field+"\n"+message+
        (row?.hint ? "。"+row.hint : "");
    });
    return errors+" 项错误，"+(issues.length-errors)+" 项提醒。\n\n"+lines.join("\n\n");
  }

  const ticket = row => ({project:state.projectId,preview_id:row.preview_id,plan_digest:row.plan_digest});
  const signatures = issues => JSON.stringify(issues.map(i=>[i.level,i.path,i.message]));
  const differences = rows => JSON.stringify(rows.map(i=>[i.path,i.before,i.after]));

  async function inspect(request,mode,confirm,guard,choice) {
    if (state.result) throw Error("结果是只读快照，请切回建模后再诊断草稿。");
    if (!state.draft && !state.modeling) throw Error("请先打开要诊断的工况。");
    const epoch=draftEpoch, saved=JSON.stringify(snapshot());
    function check() {
      guard();
      if (epoch!==draftEpoch || state.busy || state.monitor || saved!==JSON.stringify(snapshot()))
        throw Error("草稿、附件或任务状态已变化，请重新诊断。");
    }
    check();
    const local = checks();
    if (state.modeling) {
      const missing=Object.entries(state.blankCheck.problems).map(([path,message])=>({path,message,level:"fail"}));
      const issues=missing.length ? [...missing,...local.filter(i=>i.level!=="fail")] : local;
      return {text:describe(issues)+"\n请先补齐并确认建模输入。"};
    }
    if (!state.draft || !state.projectId || state.projectId==="legacy")
      return {text:describe(local)+"\n只读检查，未修改输入。"};
    const base=state.caseId && state.revision_id ? {case_id:state.caseId,revision_id:state.revision_id} : null;
    const report=await api("agent/diagnostics/preview",{project:state.projectId,base,request,mode,source:source(),selection:choice?.selection});
    check();
    if (signatures(local)!==signatures(report.issues))
      throw Error("页面与后端校验结果不同，未生成修正，请刷新后复查。");
    let decision=report, evidence="输入校验 · 未调用模型";
    if (report.outbound && await confirm({diagnostics:true,outbound:report.outbound})) {
      check();
      decision=await api("agent/diagnostics/interpret",ticket(report));
      check();
      evidence=decision.focus ? "输入校验 · 模型核对 1 次" : "模型未给出有效选择 · 仅显示校验结果";
    }
    const repair=decision.proposal;
    const text=describe(local,report.findings,decision.focus);
    if (!repair) return {text:text+"\n\n未修改草稿。",evidence};
    return {text:text+"\n\n建议："+repair.title+"。仅修改当前草稿，不保存、不启动计算。",evidence,
      repair,check};
  }

  function compare(repair, steps) {
    if (steps.length!==1 || steps[0].tool!=="update_parameters" || steps[0].preview.reviews.length ||
        differences(steps[0].preview.changes)!==differences(repair.diff) ||
        signatures(steps[0].preview.issues)!==signatures(repair.issues) ||
        JSON.stringify(steps[0].args.changes)!==JSON.stringify(repair.changes))
      throw Error("表单与诊断预览不一致，已停止。");
  }

  async function verify({repair,check},steps) {
    check();
    const verified=await api("agent/diagnostics/check",{...ticket(repair),source:source(),confirmed:true});
    check();
    if (verified.digest!==repair.digest) throw Error("修正内容已变化，请重新诊断。");
    compare(verified,steps);
  }

  return {matches,inspect,compare,verify,describe};
})();
