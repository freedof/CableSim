// One conversation per tab. Only a typed projection of the page draft may leave the browser.
const openCodeChat = (() => {
  let chat = null, serial = 0, current, review, running = false, failed = false;
  let fields, identity = [], epoch = 0, reviewEpoch;
  let blankFields;
  let pageTools, resultTools, comparisonTools, taskTools, prepared;
  let resumeKey, recentSeq=0;
  let allowRecovery=false, interrupted=null;
  const names = {propose_project:"新建工程", propose_case:"新建工况", propose_edit:"修改独立草稿",
    propose_page_blank:"新建空白工况", propose_page_fill:"填写空白表单", propose_page_build:"生成建模草稿",
    propose_page_model:"调整单元与模型", propose_page_boundary:"配置拖点边界", propose_page_seabed:"配置海床与接触",
    propose_page_solver:"配置求解与输出", propose_page_history:"更改草稿历史", propose_page_defaults:"恢复参数默认值",
    propose_page_edit:"修改当前草稿", propose_page_mesh:"重划当前网格", propose_page_load:"配置当前载荷",
    propose_page_save:"保存当前工况", propose_page_run:"计算当前版本", propose_page_copy:"另存为新工况",
    propose_task_retry:"重试失败项",
    propose_page_resource:"选用工程资源", propose_page_geometry:"导入缆形", propose_page_curve:"设置拉力曲线",
    propose_page_solid:"换算并应用实心圆材料",propose_page_publish:"发布工程材料",
    propose_page_archive:"更改材料归档状态",propose_draft_resource:"选用独立草稿资源",
    propose_page_upload:"上传工程附件",
    propose_page_sections:"调整分段材料", propose_page_payout:"配置收放控制", propose_page_schedule:"调整收放时序",
    propose_result_open:"打开已有结果", propose_result_peak:"定位张力峰值", propose_result_view:"调整视图与回放",
    propose_result_cloud:"调整云图与选择", propose_result_curve:"绘制曲线", propose_result_report:"下载分析报告",
    propose_comparison:"调整算例对比",
    propose_scan:"参数扫描", propose_batch:"批量计算",
    propose_page_reference:"复制参考算例", propose_page_skill_mesh:"重划草稿网格",
    propose_mesh_review:"核对历史网格", propose_mesh_study:"生成待审计划", propose_verification:"生成待审验证方案",
    propose_save:"保存版本", propose_run:"提交一次计算"};
  const route = "agent/opencode/";
  let warmUntil = 0;
  function prepare() {
    if (performance.now()<warmUntil || chat || running || review || $("openCodePanel").hidden) return;
    warmUntil = performance.now()+90000;
    api(route+"prepare",{}).catch(() => { warmUntil=performance.now()+5000; });
  }
  function attachedTask() {
    const task=agentTasks.current;
    return taskTools && agentTasks.managing && task?.project_id===state.projectId ? task?.ref.task_id : undefined;
  }
  function pageActive() {
    return pageTools && (!current?.project || ((state.modeling || state.draft) &&
      current.project.project_id===state.projectId && (!current.case || current.case.case_id===state.caseId)));
  }
  function vacant() {
    return pageTools && state.origin==="workspace" && !state.busy && !state.monitor &&
      !state.caseId && !state.draft && !state.modeling && !state.result && !unsavedEdits() &&
      !document.querySelector("dialog[open]");
  }
  async function followCreatedProject(receipt,sentAt) {
    const {project_id:id,name} = receipt;
    const en = document.documentElement.lang==="en";
    const label = name+" · "+short(id);
    const ready = () => {
      sync();
      return epoch===sentAt && current?.project?.project_id===id &&
        !state.busy && !state.monitor && !state.playing && !state.lineRequest &&
        !document.querySelector("dialog[open]") && !draftWorkspace.outdated() &&
        !draftCards.hasInput() && (!state.draftDirty || draftWorkspace.assistantRef());
    };
    try {
      const projects = await listProjects();
      if (!pageTools) return;
      // Recheck after both awaits. Never use discard() for an automatic navigation.
      if (projects.some(p=>p.project_id===id && p.name===name) && ready() &&
          await draftWorkspace.leave() && ready() && !draftWorkspace.warn()) {
        openWorkspace(id,true);
        line("p",(en ? "Opened project: " : "已切换到新工程：")+label,"ocEvidence");
        return;
      }
    } catch {
      line("p",en ? "Could not refresh the project list or verify draft sync." :
        "工程列表刷新或草稿同步核对失败。","failed");
    }
    line("p",en ? "Project created: "+label+". Not switched automatically. Check your edits and open it from Projects." :
      "已创建工程「"+label+"」，未自动切换。请核对当前草稿和卡片输入后，从工程列表打开新工程，无需重复创建。","ocEvidence");
  }
  function parameters() {
    const values = {};
    for (const [path,type] of Object.entries(fields)) {
      const flat = state.modeling?.values;
      const v = state.draft ? get(state.draft,path) : type === "vector"
        ? [0,1,2].map(i => flat?.[path+"."+i]) : flat?.[path];
      if (Array.isArray(type) ? type.includes(v) : type === "number" ? Number.isFinite(v)
          : type === "boolean" ? typeof v === "boolean"
          : type === "vector" && Array.isArray(v) && v.length === 3 && v.every(Number.isFinite))
        values[path] = v;
    }
    return values;
  }
  function sync() {
    if (!fields) return;
    const task=attachedTask(), linked=taskTools && agentTasks.managing && agentTasks.attached;
    $("ocTask").hidden=!taskTools || !state.projectId || state.projectId==="legacy" || $("recoveryManage").hidden;
    $("ocTaskLabel").hidden=$("ocTaskDetach").hidden=!linked;
    $("ocTaskLabel").textContent=!linked ? "" : task ? "已关联任务 · "+short(task)
      : agentTasks.current ? "所选任务属于另一工程，未同步" : "尚未取得任务状态";
    const frame = state.result && state.resultFrames[state.frame];
    const hit = frame && state.tab !== "compare" && view.selection;
    const key = [state.projectId, state.caseId, state.revision_id, state.name, draftEpoch, state.draft,
      state.draftDirty, state.modeling, state.record?.run_id, state.attempt?.run_id, !!frame,
      state.tab === "compare", state.frame, hit?.edge, hit?.i, state.files, state.geometryRef, state.remesh,
      state.plan, state.materialRecipe, state.materialSource, state.materialCsv, state.draftSource, !!state.monitor, attachedTask(),
      frame && resultTools && openCodeResults.signature()];
    if (key.some((v,i) => v !== identity[i])) {
      identity = key;
      ++epoch;
      const info = [projectLabel(), state.name && state.origin !== "workspace" && state.name];
      const result = [hit && (hit.edge ? "单元 " : frame.rod ? "采样点 " : "节点 ") + hit.i,
        frame && "第 " + (state.frame+1) + " 帧", frame && frame.time + " s",
        frame && "运行 " + short(state.record?.run_id)];
      const label = $("ocFocus"), selected = state.projectId && state.projectId !== "legacy";
      label.hidden = false;
      $("ocPage").textContent = selected ? (state.draftDirty ? "页面草稿 · 未保存 · " : "页面 · ")
        + info.filter(Boolean).join(" / ") : "页面 · 未关联可同步的工程";
      $("ocReading").hidden = !selected || !frame;
      $("ocReading").textContent = selected && frame ? result.filter(Boolean).join(" · ") : "";
      if (pageActive())
        $("ocName").textContent = frame ? (resultTools ? "结果分析 · 视图与报告" : "回放结果 · 只读") : selected && state.draft && !state.modeling
          ? "当前工况 · 逐项确认" : state.modeling ? "空白表单 · 逐项确认" : "未打开建模草稿";
      label.title = [$("ocPage").textContent, selected && state.revision_id && "版本 " + short(state.revision_id),
        $("ocReading").textContent].filter(Boolean).join(" / ");
    }
    const expired = !!review && (epoch !== reviewEpoch || (review.preview.page_command && draftWorkspace.outdated()));
    const guide=$("ocGuide");
    const target=blankFields && pageTools && draftWorkspace.cardTarget();
    draftCards.connect(target,running || state.busy || !!review || failed);
    guide.hidden=!(blankFields && pageTools && (chat || target) && !review && !failed && state.modeling &&
      !state.result && !state.monitor && state.projectId && state.projectId!=="legacy");
    if (!guide.hidden) openCodePage.guide(guide,blankFields,running || state.busy || target?.syncing || draftCards.waiting(),(message,blank_step)=>{
      if (running || review || failed || state.busy) return;
      line("p",document.documentElement.lang==="en" ? english(message) : message,"ocUser");
      return request("turn",{message,blank_step});
    });
    $("ocExpired").hidden = !expired;
    $("ocApprove").disabled = running || !review || expired ||
      (!!review.preview.page_command && (!prepared || state.busy));
  }
  function snapshot() {
    if (!fields || !state.projectId || state.projectId === "legacy") return null;
    const frame = state.result && state.resultCaseId === state.caseId && state.record?.run_id
      && state.resultFrames[state.frame];
    const run = frame ? state.record : state.attempt?.case_id === state.caseId ? state.attempt : null;
    const hit = frame && state.tab !== "compare" && view.selection;
    const editor=pageTools ? openCodePage.editor(!!blankFields) : undefined;
    return {project_id:state.projectId, case_id:state.caseId || null, revision_id:state.revision_id || null,
      editor, personal:editor ? draftWorkspace.assistantRef() : undefined, attached_task_id:attachedTask(),
      display:frame && resultTools ? openCodeResults.display() : undefined,
      comparison:frame && comparisonTools ? openCodeResults.comparison() : undefined,
      draft:state.draftDirty ? parameters() : null, run_id:run?.run_id || null,
      frame:frame ? state.frame : null, epoch,
      selection:hit ? {kind:hit.edge ? "edge" : frame.rod ? "sample" : "node", index:hit.i} : null};
  }
  function line(tag, text, css = "") {
    const node = document.createElement(tag);
    node.textContent = text;
    node.className = css;
    $("ocLog").append(node);
    $("ocLog").scrollTop = $("ocLog").scrollHeight;
  }
  function cancellation(action,previous) {
    if (action==="propose_page_fill") {
      const kept=previous?.fromGuide && previous.epoch===epoch && state.modeling;
      return (previous?.issue ? "已返回修改，表单参数未变。" : "已取消本次修改，表单参数未变。")+
        (kept ? "卡片里的输入仍可继续编辑。" : "");
    }
    if (["propose_page_run","propose_run","propose_scan","propose_batch","propose_task_retry"].includes(action))
      return "已取消「"+names[action]+"」，未提交新计算。";
    if (action==="propose_save" || action==="propose_page_save")
      return "已取消保存，未写入新版本。";
    if (action==="propose_edit" || action==="propose_page_edit")
      return "已取消本次修改，原参数保持不变。";
    return "已取消「"+(names[action] || "本次操作")+"」。";
  }
  function readout(row,active) {
    const lines=[];
    if (row.kind==="access") lines.push(row.can_run ? "当前工程无修改权限，可提交已保存版本的计算。" :
      "当前工程只读。编辑或计算请联系工程负责人授权。");
    if (row.kind==="task") {
      const reconnect=active && !review && row.mode!=="status" && row.task_id===attachedTask();
      const label=reconnect ? (row.mode==="track"?"跟踪":"接回") : "任务";
      lines.push(label+" · "+short(row.task_id));
      for (const s of row.steps) lines.push("第 "+s.number+" 项："+(statuses[s.status] || s.status)+
        (agentTasks.reason(s.reason)?" · "+agentTasks.reason(s.reason):""));
      if (reconnect) agentTasks.attach(row.task_id,true);
    }
    for (const x of row.items || []) {
      if (row.kind==="projects") lines.push(x.name+" · "+short(x.project_id)+(x.editable?" · 可编辑":" · 只读"));
      if (row.kind==="cases") lines.push(x.name+" · "+short(x.case_id));
      if (row.kind==="versions") lines.push(short(x.revision_id)+(x.latest?" · 最新版本":""));
      if (row.kind==="templates") lines.push(x.name);
      if (row.kind==="draft") lines.push(x.name+" · "+x.length_m+" m · "+x.elements+" 单元");
      if (row.kind==="flows") {
        const [a,b,c]=x.velocity;
        const flow=!b && !c ? (!a?"静水 0":(a>0?"+X ":"−X ")+Math.abs(a)) : "XYZ ("+x.velocity.join(", ")+")";
        lines.push(x.name+" · "+short(x.revision_id)+" · "+flow+" m/s");
      }
    }
    if (lines.length) line("p",lines.join("\n"),"ocEvidence");
  }
  function opened() {
    if ($("openCodePanel").hidden || running || review) return;
    prepare();
    sync();
    if (!chat && !resumeKey) recent(true);
    $("ocInput").focus();
  }
  function update(status) {
    $("ocOpen").disabled = $("ocNew").disabled = running || !!review;
    $("ocReject").disabled = $("ocApprove").disabled = running || !review;
    $("ocTask").disabled = $("ocTaskDetach").disabled =
    $("ocHistory").disabled = $("ocResume").disabled = $("ocForget").disabled =
      $("ocRecords").disabled = running || !!review;
    if ($("ocRecords").selectedOptions[0]?.dataset.stale==="true") $("ocResume").disabled=true;
    $("ocInput").disabled = running || failed;
    $("ocSend").disabled = running || failed || !$("ocInput").value.trim();
    $("ocRecover").hidden=!interrupted;
    $("ocRecover").disabled=running;
    $("ocStatus").textContent = status || (interrupted ? "回执待核对" : failed ? "对话已停止" : $("ocStatus").dataset.model || "");
    $("ocReview").hidden = !review;
    $("ocEditor").hidden = !!review;
    if (review) {
      const changes=review.preview.changes || review.preview.page_command?.args?.changes;
      const fields=prepared?.candidate?.fieldPaths || (Array.isArray(changes)?changes.map(c=>c.path):[]);
      cardHelp.open($("ocReview"),names[review.action] || "操作确认",fields);
    } else cardHelp.close($("ocReview"));
    const target = [current?.project?.name, current?.case?.name,
      current?.dirty ? "未保存" : current?.revision_id ? "版本 " + short(current.revision_id) : null];
    if (!pageActive())
      $("ocName").textContent = "独立建模 · " + (target.filter(Boolean).join(" / ") || "未创建");
    $("ocOpen").hidden = !current?.revision_id || current.dirty;
    $("ocOpen").textContent = current?.last?.run_id ? "查看运行" : "打开工况";
    sync();
  }
  async function showReview(file) {
    const {action,preview:v,config} = review;
    const grid=v.page_command?.id==="editor.seabed" && v.page_command.args.kind==="grid";
    const local=grid || v.page_command?.id==="boundary.trajectory" || v.page_command?.id.endsWith(".file");
    $("ocChoose").hidden=!local;
    if (!file) $("ocFile").value="";
    $("ocFile").accept=grid || v.page_command?.id==="seabed.publish.file"?".txt,.csv":
      v.page_command?.id.startsWith("geometry.")?".csv,.txt":".csv";
    $("ocCurve").hidden=true;
    $("ocCurve").replaceChildren();
    review.issue=null;
    $("ocReject").textContent="取消";
    const title=v.page_command?.id==="geometry.publish.file"?"发布工程几何":names[action];
    $("ocTitle").textContent = "待确认 · " + title;
    const lines = [v.project && "工程：" + v.project.name + " · " + short(v.project.project_id),
      v.case && "工况：" + v.case.name + " · " + short(v.case.case_id),
      v.name && "名称：" + v.name, v.template && "模板：" + v.template,
      v.template_parameters?.["time.dt"] && "模板主时间步：" + v.template_parameters["time.dt"] + " s",
      v.base_revision && "基准版本：" + short(v.base_revision)];
    if (action==="propose_project" && pageTools) lines.push(document.documentElement.lang==="en" ?
      "After confirmation, open the new project if the current draft is safe to leave. No version will be published." :
      "确认后将打开新工程。原草稿保留在原工程，不发布版本；有未同步的修改或待确认输入时不切换。");
    for (const change of v.changes || []) lines.push(assistant.describeChange(change));
    $("ocPreview").classList.toggle("ocBatchPlan",!!v.groups);
    if (v.groups) lines.push(...openCodeBatch.preview(v));
    if (v.skill) lines.push(v.skill.title+" · v"+v.skill.version);
    if (v.resource) lines.push("应用到独立草稿："+v.resource.name+" · v"+v.resource.version+"，不保存或计算。");
    if (v.verification) lines.push("原运行 "+short(v.run_id),v.verification,"仅生成待审方案，计算须另行批准。");
    if (v.retry) lines.push("任务 "+short(v.task_id)+" · 仅重试第 "+v.retry.number+" 项",
      "第 "+v.retry.attempt_no+" 次尝试："+(agentTasks.reason(v.retry.reason)||v.retry.status),
      "版本 "+short(v.retry.revision_id)+" · 按原输入重新计算一次，保留原记录。");
    if (v.runs===1) lines.push("按当前已保存版本计算一次。");
    if (Array.isArray(v.runs)) {
      lines.push("只读已完成运行，不新增计算。",v.query.time_s+" s · "+v.quantity_label+
        (v.query.tolerance==null?" · 未设容差":" · 容差 "+v.query.tolerance+" "+v.unit));
      for (const run of v.runs) lines.push(run.name+" · "+run.ds_m+" m · 运行 "+short(run.run_id));
    }
    if (v.sizes_m) lines.push("网格间距："+v.sizes_m.join(" / ")+" m · 预算 "+v.budget+" 次",
      v.tolerance_N!=null && "缆口峰值差上限："+v.tolerance_N+" N",
      "仅生成后台计划，须另行批准才开始计算。");
    for (const item of [...(v.issues || []), ...(v.reviews || [])])
      lines.push(item.message || JSON.stringify(item));
    if (v.page_command && epoch===reviewEpoch) {
      if (!v.case && !v.name) lines.push("当前草稿："+state.name);
      if (local && !file) lines.push("尚未选取文件。");
      else try {
        prepared = v.page_command.id.startsWith("result.") ? await openCodeResults.preview(v) :
          await openCodePage.preview(v,file,review.reference,review.draft_review);
        lines.push(...prepared.notes);
        if (prepared.candidate?.curve) {
          $("ocCurve").innerHTML=AxialCurveEditor.chart(prepared.candidate.curve);
          $("ocCurve").hidden=false;
        }
      } catch (error) {
        prepared = null;
        const title=error.httpStatus===403 ? "无操作权限" : error.reviewTitle || "暂时无法执行";
        review.issue=title+"："+error.message;
        $("ocTitle").textContent=title+" · "+names[action];
        if (action==="propose_page_fill") $("ocReject").textContent="返回修改";
        lines.unshift(error.message+(local?" 请重新选择文件或取消。":""));
      }
    }
    $("ocPreview").textContent = lines.filter(Boolean).join("\n");
    $("ocReviewBody").scrollTop = 0;
    $("ocPreview").scrollTop = 0;
    $("ocInspect").open = false;
    $("ocDetails").textContent = JSON.stringify({preview:v,
      config:prepared && !prepared.result ? prepared.candidate?.c || prepared.candidate?.historyValues ||
        prepared.candidate?.edit?.modeling.values || state.draft : config}, null, 2);
    $("ocApprove").textContent = "确认" + title;
    $("ocApprove").title = document.documentElement.lang==="en" ?
      "Approval expires after 5 minutes. Request a new review in this chat." :
      "确认有效期为 5 分钟，过期后可在本对话重新申请。";
  }
  function showRecent(show) {
    $("ocRecent").hidden=!show;
    $("ocHistory").setAttribute("aria-expanded",String(show));
  }
  async function recent(open) {
    const seq=++recentSeq;
    try {
      const {enabled,items}=await api(route+"recent",{});
      if (seq!==recentSeq) return;
      $("ocHistory").hidden=!enabled;
      const list=$("ocRecords");
      list.replaceChildren();
      for (const row of items) {
        const kind={project:"工程",case:"工况",run:"运行",batch:"批次",study:"后台计划"}[row.kind];
        const time=new Date(row.updated*1000);
        const title=[kind,row.project_name,row.case_name,time.toLocaleTimeString("zh-CN",{hour12:false})]
          .filter(Boolean).join(" · ");
        const option=new Option(title,row.key);
        option.dataset.detail=[row.stale?"版本已变化，需重新打开工况":null,
          row.revision_id && "版本 "+short(row.revision_id),
          row.frame_number && "第 "+row.frame_number+" 帧",
          time.toLocaleString("zh-CN",{hour12:false})].filter(Boolean).join(" · ");
        option.title=option.text;
        option.dataset.stale=String(!!row.stale);
        list.add(option);
      }
      list.onchange();
      showRecent(open && !!items.length);
      if (open && !items.length && enabled && chat) line("small","暂无可恢复的工作记录。");
    } catch {
      if (seq===recentSeq) showRecent(false);
    }
  }
  async function restore() {
    const key=$("ocRecords").value;
    if (running || review || !key) return;
    if (state.busy || state.monitor) {
      line("small","工作台正在处理其他任务，请稍后再恢复。","ocEvidence");
      return;
    }
    if (current?.dirty || unsavedEdits() || (state.projectId && state.draftDirty)) {
      line("p","当前有未保存的草稿，请先保存或手动关闭。","failed");
      return;
    }
    running=true;
    update("正在核对工作记录…");
    try {
      await locked(async()=>{
        const row=await api(route+"resume",{key});
        if (row.key!==key) throw Error("记录已变化。");
        if (row.case_id) {
          await loadSavedCase(row.case_id,{project:row.project_id,head:row.revision_id,case_name:row.case_name},true);
        } else openWorkspace(row.project_id,true);
        if (chat) await api(route+"close",{chat}).catch(()=>{});
        reset();
        line("p","已恢复 · "+[row.project_name,row.case_name,row.revision_id && "版本 "+short(row.revision_id)]
          .filter(Boolean).join(" / "),"ocReceipt");
        if (row.draft_skipped || row.pending_skipped)
          line("small","仅恢复已保存内容，未保存的草稿和待确认提议未恢复。","ocEvidence");
        if (row.fields?.length) line("small","上次核对："+row.fields.join("、"),"ocEvidence");
        if (row.run) {
          const run=await api(endpoint()+"/runs/"+row.run.run_id);
          if (run.case_id!==row.case_id || run.revision_id!==row.revision_id || run.run_id!==row.run.run_id)
            throw Error("原运行与版本不匹配。");
          line("p","连接原运行 "+short(run.run_id)+" · 未重新计算","ocReceipt");
          await watchRun(run);
          if (state.result && state.record?.run_id===run.run_id && row.frame_number) {
            const i=row.frame_number-1;
            if (i>=0 && i<state.resultFrames.length) await seekResult(i);
            if (state.frame!==i) throw Error("未能定位到原保存帧，请核对运行记录。");
            if (row.selection)
              selectResult({i:row.selection.index,edge:row.selection.kind==="edge"});
          }
        } else if (row.batch) openCodeBatch.show(row.batch);
        else if (row.study) {
          const plan=await api("agent/plans/"+row.study.plan_id);
          line("p","已关联原后台计划，未替你批准或提交计算。","ocReceipt");
          agentPlans.study(plan);
        }
        resumeKey=key;
      });
    } catch (error) {
      line("p",error.message || "恢复失败，未提交新计算。","failed");
    } finally {
      running=false;
      update();
    }
  }
  function reset() {
    warmUntil=0;
    ++recentSeq;
    interrupted=null;
    showRecent(false);
    resumeKey=null;
    openCodeBatch.reset();
    openCodePage.clearGuide();
    current = review = chat = prepared = null;
    identity = [];
    serial = 0;
    failed = false;
    $("ocLog").replaceChildren();
    $("ocInput").value = "";
    $("ocDetails").textContent = $("ocPreview").textContent = "";
    line("strong","智能助手");
    line("p",pageTools ? "建模视图 · 当前草稿可编辑，修改、保存和计算分别确认。" :
      "页面数据只读。修改、保存和计算仅限本对话新建的工况。");
    line("small",fields ? "提问时同步当前工程、草稿白名单参数与所选结果至当前模型，不发送附件。"
      : "只查询已保存的数据，未同步页面。");
    update();
  }
  async function exchange(action,body) {
    if (!allowRecovery) return api(route+action,body);
    const controller=new AbortController();
    const timer=setTimeout(()=>controller.abort(),action==="turn" ? 190000 : 45000);
    try {
      const result=await WorkbenchClient.request("/api/v2/"+route+action,{
        method:"POST",body:JSON.stringify(body),signal:controller.signal
      });
      if (result.serial!==body.serial+1 || typeof result.chat!=="string" ||
          (body.chat && result.chat!==body.chat) ||
          ((body.operation || action)==="decide" ? !result.receipt : typeof result.answer!=="string"))
        throw Error("回执不完整");
      return result;
    } finally { clearTimeout(timer); }
  }
  async function request(action, data) {
    const lookup=action==="recover" && interrupted;
    if (running || (failed && !lookup)) return;
    if (action === "turn" && state.playing) { pause(); render(); }
    sync();
    if (data.approve && reviewEpoch !== epoch) return;
    const sentAt = lookup ? lookup.epoch : epoch, sentSerial = serial, label = lookup ? lookup.label : $("ocFocus").title;
    const operation=lookup ? lookup.operation : action;
    const message=lookup ? lookup.message : data.message;
    if (allowRecovery && !lookup)
      data.exchange_id=Array.from(crypto.getRandomValues(new Uint8Array(16)),x=>x.toString(16).padStart(2,"0")).join("");
    const previous = review;
    const approved = data.approve && prepared;
    if (action==="turn") {
      if (document.documentElement.lang==="en") data.language="en";
      showRecent(false);
      ++recentSeq;
      if (resumeKey && !chat) data.resume=resumeKey;
    }
    running = true;
    let received=false;
    update(action === "turn" ? "正在查询与规划…" : "正在核对…");
    try {
      if (fields && data.approve !== false && !(lookup && operation==="decide")) {
        try {
          if (!lookup && pageTools) await draftWorkspace.beforeAssistant();
          if (data.blank_step && Object.keys(data.blank_step).length) data.card_ref=await draftCards.approval();
          sync();
          if (epoch!==sentAt) throw Error("页面已变化，请重新核对。");
          data.focus = snapshot();
        } catch (error) {
          line("p",error.message+" 未发送请求。","failed");
          if (action==="turn") $("ocInput").value=message;
          return;
        }
      }
      const result = await exchange(action,{chat,serial,...data});
      received=true;
      failed=false;
      interrupted=null;
      ({chat, serial, review, current} = result);
      if (lookup) {
        $("ocInput").value="";
        line("small","已找回原回执，未重发操作。","ocEvidence");
      }
      resumeKey=null;
      prepared = null;
      reviewEpoch = sentAt;
      sync();
      if (review) {
        review.fromGuide=!!data.blank_step;
        review.epoch=sentAt;
        await showReview();
        if (review.issue) result.answer=review.issue;
        else if (prepared?.candidate?.complete && !review.preview.page_command.args.suggestions)
          result.answer=document.documentElement.lang==="en" ?
            "All required fields are present in the preview. Review the changes before applying." :
            "预览中必填参数已齐，请核对本次修改。确认后再生成建模草稿。";
      }
      if (result.answer) {
        line("strong","智能助手");
        if (epoch !== sentAt) line("small","以下回复对应提问时的" + label);
        line("p",result.answer);
        for (const row of result.readouts || []) readout(row,epoch===sentAt);
        for (const item of result.citations || []) {
          const title = item.source?.includes(item.title) ? item.source : [item.source,item.title].filter(Boolean).join(" · ");
          line("small","来源："+title+(item.version ? " · v"+item.version : ""),"ocEvidence");
        }
      }
      const r = result.receipt;
      if (r?.state==="expired") {
        line("p",document.documentElement.lang==="en" ?
          "Approval expired after 5 minutes. Nothing was executed. Request a new review in this chat. Ref: "+r.diagnostic :
          "本次确认已超过 5 分钟，未执行。请在本对话重新申请并核对新确认卡。（诊断号 "+r.diagnostic+"）","ocEvidence");
      } else if (r?.draft_write) {
        if (epoch!==sentAt || r.state!=="accepted" || (!lookup && !approved?.server))
          throw Error("个人草稿回执与页面不一致，请重新打开核对。");
        line("p",await draftWorkspace.acceptAssistant(r.draft_write),"ocReceipt");
      } else if (lookup && result.browser_only) {
        line("p","后台已确认授权，但页面未收到原操作指令。未自动应用，请核对页面后重新提议。","ocEvidence");
      } else if (approved) {
        if (epoch!==sentAt) throw Error("页面已变化，未应用。");
        if (approved.server || r?.state!=="accepted" || approved.command!==JSON.stringify(r.page_command))
          throw Error("审批与预览内容不匹配。");
        line("p",approved.result ? await openCodeResults.apply(approved,r) :
          await openCodePage.apply(approved,r,data.ticket),"ocReceipt");
        if (result.track_saved && r.action==="propose_page_save") {
          sync();
          const ack=await api(route+"saved",{chat,serial,focus:snapshot()}).catch(()=>null);
          if (!ack || ack.memory_warning) line("small","版本已保存，但工作记录未更新。","ocEvidence");
        }
      } else if (r?.state==="accepted" && r.retried_task) {
        line("p","已提交一次重试 · 任务 "+short(r.retried_task),"ocReceipt");
        if (epoch===sentAt) agentTasks.attach(r.retried_task,true);
      } else if (r?.state==="accepted" && r.batch_id) {
        openCodeBatch.show(r);
      } else if (r?.state==="accepted" && r.mesh_review) {
        const m=r.mesh_review;
        line("p",m.query.time_s+" s · "+m.quantity_label+" · 未新增计算","ocReceipt");
        for (const run of m.runs) line("p",run.name+" · "+short(run.run_id)+" · "+run.ds_m+" m："+(run.value==null?"无读数":run.value+" "+m.unit));
        if (m.finest_abs_delta!=null) line("p","最细两档绝对差："+Number(m.finest_abs_delta.toPrecision(10))+" "+m.unit);
        for (const check of m.checks) line("small",check.item+" · "+check.status+"："+check.reason,"ocEvidence");
      } else if (r?.state==="accepted" && r.study_id) {
        line("p","已生成待审计划 · 未提交计算。可从「我的后台计划」继续。","ocReceipt");
        try { agentPlans.study(await api("agent/plans/"+r.study_id)); }
        catch { line("p","未打开审批页，请从后台计划核对，勿重复创建。","failed"); }
      } else if (r) {
        const text = r.state === "rejected" ? cancellation(r.action,previous) : r.run_id ? "已提交 · 任务 " + short(r.task_id)
          : r.revision_id ? "已保存 · 版本 " + short(r.revision_id) : "已确认 · " + names[r.action];
        line("p",text,"ocReceipt");
        if (r.state === "accepted" && r.action === "propose_project")
          await followCreatedProject(r,sentAt);
        if (r.state==="accepted" && r.action==="propose_case" && !lookup && epoch===sentAt &&
            previous?.config && current?.case?.case_id===r.case_id && vacant() &&
            (!state.projectId || state.projectId===current.project.project_id)) {
          resetDraft(previous.config,r.name,{},{
            project_id:current.project.project_id, case_id:r.case_id, origin:"template"
          },null,true);
        }
      }
      if (result.memory_warning) line("small","本次工作记录未更新。请按操作回执核对，勿重复提交。","ocEvidence");
    } catch (error) {
      const next=error.continuation;
      const status=error.httpStatus;
      const transport=!received && (!status || ([502,503,504].includes(status) && !error.code));
      failed=!(approved?.result && !review && serial===sentSerial+1);
      review = null;
      prepared=null;
      if (operation==="turn" && !received) $("ocInput").value=message;
      if (operation==="turn" && next && next.serial===sentSerial+1 && (!chat || chat===next.chat)) {
        ({chat,serial}=next);
        failed=false;
        interrupted=null;
        line("p",error.message+" 问题已保留，可在恢复后手动发送。","failed");
      } else if (allowRecovery && transport) {
        interrupted={operation,exchange_id:data.exchange_id,epoch:sentAt,label,message};
        const reason=error.name==="AbortError"?"等待工作台超时":"工作台连接中断或回执不完整";
        line("p",reason+"。连接恢复后请先核对回执，不会自动重发。","failed");
      } else if (lookup) {
        line("p",error.message+(error.code==="pending"?"":" 仍无法确认时请核对任务与工况，再新建对话。"),"failed");
      } else {
        line("p",status || approved?.result ? error.message : (approved ? error.message+" " : "")+
          "未收到完整回执。请先核对工况与任务状态，勿重复提交。","failed");
      }
    } finally {
      running = false;
      update();
      $("ocLog").scrollTop = $("ocLog").scrollHeight;
      if (!review) $("ocInput").focus();
    }
  }
  function send() {
    const message = $("ocInput").value.trim();
    if (!message || running || review || failed) return;
    $("ocInput").value = "";
    line("p",message,"ocUser");
    return request("turn",{message});
  }
  function decide(approve) {
    if (!review || running) return;
    const {ticket,digest} = review;
    if (approve && review.preview.page_command) {
      if (!prepared || state.busy || draftWorkspace.outdated()) return;
      return locked(()=>request("decide",{approve,ticket,digest}));
    }
    return request("decide",{approve,ticket,digest});
  }
  function enable(schema, allowPageTools, allowResultTools, allowComparison, allowTaskTools=false, recovery=false, steps=null) {
    if (!$("openCodePanel").hidden) return;
    fields = schema;
    $("ocModelSettings").hidden = false;
    $("ocModelSettings").onclick = () => openModelSettings(true);
    blankFields = steps;
    pageTools = allowPageTools;
    resultTools = allowResultTools;
    comparisonTools = allowComparison;
    taskTools = allowTaskTools && state.taskHistory;
    allowRecovery=recovery;
    $("ocRecover").onclick=()=>{
      if (interrupted && !running) request("recover",{operation:interrupted.operation,exchange_id:interrupted.exchange_id});
    };
    $("ocTask").onclick=()=>openTaskHistory("",id=>{
      if (!running && !review) agentTasks.attach(id,true);
    });
    $("ocTaskDetach").onclick=()=>$("recoveryClose").click();
    $("ocRecords").onchange=()=>{
      const item=$("ocRecords").selectedOptions[0];
      $("ocRecords").title=item?.text || "";
      $("ocRecordDetail").textContent=item?.dataset.detail || "";
      $("ocResume").disabled=running || !!review || !item || item.dataset.stale==="true";
    };
    $("ocResume").onclick=restore;
    $("ocHistory").onclick=()=>{
      if ($("ocRecent").hidden) recent(true);
      else showRecent(false);
    };
    $("ocForget").onclick=()=>safe(async()=>{
      const key=$("ocRecords").value;
      if (!key || review || running) return;
      await api(route+"forget",{key});
      if (resumeKey===key) resumeKey=null;
      await recent(true);
    });
    $("ocApprove").onclick = () => decide(true);
    $("ocFile").onchange = async e => {
      if (!review || running || reviewEpoch!==epoch) return;
      running=true;
      prepared=null;
      $("ocFile").disabled=true;
      update("正在核对文件…");
      try { await showReview(e.target.files[0]); }
      finally {
        running=false;
        $("ocFile").disabled=false;
        update();
        $("ocLog").scrollTop=$("ocLog").scrollHeight;
      }
    };
    $("ocReject").onclick = () => decide(false);
    $("ocInput").onfocus = prepare;
    $("ocInput").oninput = () => { prepare(); update(); };
    $("ocInput").onkeydown = e => {
      if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); send(); }
    };
    $("ocSend").onclick = send;
    $("ocNew").onclick = async () => {
      if (running || review) return;
      const draft=failed ? $("ocInput").value : "";
      if (current?.dirty && !pageActive() && !confirm("结束当前对话将丢弃未保存的独立草稿，已建工况不会删除。继续吗？")) return;
      running = true;
      update("正在结束会话…");
      if (chat) await api(route + "close",{chat}).catch(() => {});
      running = false;
      reset();
      $("ocInput").value=draft;
      update();
      prepare();
      $("ocInput").focus();
    };
    $("ocOpen").onclick = () => safe(async () => {
      if (running || review || state.busy || state.monitor) return;
      const {project,case:c,revision_id:head,last} = current;
      if (!await discard()) return;
      await locked(async () => {
        await loadSavedCase(c.case_id,{project:project.project_id,head,case_name:c.name},false);
        if (last?.run_id) await watchRun(await api(endpoint() + "/runs/" + last.run_id));
      });
    });
    window.addEventListener("pagehide", () => {
      openCodeBatch.reset();
      if (chat) WorkbenchClient.request("/api/v2/" + route + "close", {
        method:"POST", body:JSON.stringify({chat}), keepalive:true
      }).catch(() => {});
    });
    reset();
    $("agentBody").classList.add("ocActive");
    $("openCodePanel").hidden = false;
  }
  function switchModel() {
    const input = $("ocInput").value;
    reset();
    $("ocInput").value = input;
    sync();
    update();
  }
  return {enable,sync,opened,switchModel,working:()=>running,reviewing:()=>!!review || failed};
})();
