// Each editor owns its own queue. A reply confirms only the edit generation it sent.
const draftWorkspace = (() => {
  let enabled = false, buffers = false, resources = false, notifications = false, session, editor, pointer = Promise.resolve();
  let mergeEnabled=false, historyEnabled=false;
  const path = pid => "projects/" + pid + "/drafts";
  const active = x => x && x === editor && session === WorkbenchClient.tag && x.pid === state.projectId;
  const visible = pid => enabled && pid && pid !== "legacy";
  const attached = () => Object.keys(state.files).length || state.geometryRef || state.modeling?.centerline ||
    state.modeling?.values["geometry.initial.kind"] === "xyz" || state.materialRecipe || state.materialSource ||
    state.materialCsv || state.plan || state.remesh || Object.keys(state.savedEditor || {}).length;
  const unsupported = () => !resources && attached();
  const pending = x => x && (x.tick !== x.confirmed || x.publish || x.write);
  const newer = x => x.remote > x.row?.seq;
  const outdated = () => active(editor) && (editor.conflict || editor.denied || newer(editor));
  function paint() {
    const x = editor, el = $("draftSync");
    el.hidden = !active(x) || state.result || (!x.row && !pending(x));
    if (el.hidden) return;
    let label = "草稿已同步", warning = true;
    if (x.denied) label = "草稿访问已失效";
    else if (x.publish) label = "版本待核对";
    else if (x.conflict) label = "草稿冲突";
    else if (newer(x) && !x.write && !x.flight) label = "其他页面已更新";
    else if (pending(x) && unsupported()) label = "含资源或编辑绑定，未同步";
    else if (x.error?.httpStatus === 403) label = "无写入权限";
    else if (x.error) label = navigator.onLine ? "未同步，重试" : "离线，未同步";
    else if (x.pointerError) label = "草稿已存，位置未同步";
    else if (x.row?.base_changed) label = "基版已变化";
    else {
      if (pending(x)) label = x.flight ? "同步中" : "待同步";
      warning = false;
    }
    el.classList.toggle("warn", warning);
    el.textContent = uiText(label);
    el.title = x.error?.message || x.pointerError?.message || uiText(x.row ?
      "我的草稿" : "同步草稿") + (x.row ? " · #" + x.row.seq + " · " + at(x.row.updated_at) : "");
  }
  function remember(x) {
    const panel = state.panel;
    pointer = pointer.then(async () => {
      if (!active(x) || !x.row) return;
      try {
        await api(path(x.pid)+"/workspace",{draft_id:x.row.draft_id,panel},"PATCH");
        x.lastPanel = panel;
        x.pointerError = null;
      } catch (error) { x.pointerError = error; }
      if (active(x)) paint();
    });
    return pointer;
  }
  function disconnect() {
    editor?.unwatch?.();
    clearTimeout(editor?.refresh);
    clearTimeout(editor?.timer);
  }
  function watch(x) {
    if (!notifications || !active(x) || !x.row || x.unwatch) return;
    x.unwatch = watchDraft(path(x.pid),x.row,{
      change:seq=>{
        if (!active(x) || seq<=x.row.seq) return;
        x.remote=seq;
        updateReview(x);
        refresh(x);
      },
      denied:()=>{
        if (!active(x)) return;
        x.denied=true;
        updateReview(x);
        clearTimeout(x.timer);
        paint();
        openCodeChat.sync();
      },
      reset:()=>{ if (active(x)) { x.conflict=true; paint(); } }
    });
  }
  function updateReview(x) {
    const compare=$("body").querySelector(".draftCompare:not(.historyReview)");
    if (!compare || !active(x) || !(x.denied || x.remote>Number(compare.dataset.seq))) return;
    const banner=compare.querySelector(".draftStale");
    compare.classList.add("stale");
    const merge=compare.querySelector('[data-merge="next"]') || compare.querySelector('[data-draft-action="merge"]');
    if (merge) merge.disabled=true;
    banner.hidden=false;
    banner.textContent=uiText(x.denied ? "草稿访问已失效" : "服务器草稿再次变化，请更新对比。");
    const replace=compare.querySelector('[data-draft-action="reload"]');
    if (replace) replace.disabled=true;
    compare.querySelector('[data-draft-action="refresh"]').hidden=x.denied;
    compare.querySelector('[data-draft-action="fork"]').disabled=!!x.denied;
  }
  function held() {
    return state.busy || state.monitor || state.result || state.lineRequest || document.querySelector("dialog[open]") ||
      document.activeElement?.matches("input, textarea, select, [contenteditable=true]") ||
      openCodeChat.working() || openCodeChat.reviewing() || (buffers && draftCards.hasInput());
  }
  function ready(x) {
    return active(x) && !x.conflict && !x.denied && !x.flight && !pending(x) && !held();
  }
  async function refresh(x) {
    clearTimeout(x.refresh);
    if (!active(x) || !newer(x) || x.denied || x.conflict || x.publish || x.write || x.loading) return;
    // A notification can beat the response to this tab's own PATCH or assistant approval.
    if (!x.flight && !openCodeChat.working() && pendingChanges(x)) {
      x.conflict=true;
      clearTimeout(x.timer);
      paint();
      return;
    }
    if (!ready(x)) {
      paint();
      if (openCodeChat.reviewing() && !openCodeChat.working()) openCodeChat.sync();
      x.refresh=setTimeout(()=>refresh(x),800);
      return;
    }
    x.loading=true;
    try {
      await open(x.pid,x.row.draft_id,state.panel,false,x);
    } catch (error) {
      if (active(x) && newer(x)) {
        x.error=error;
        x.conflict=true;
        paint();
      }
    } finally {
      x.loading=false;
      if (active(x) && newer(x) && !x.conflict && !x.denied) x.refresh=setTimeout(()=>refresh(x),800);
    }
  }
  function reset(row) {
    disconnect();
    editor = null;
    if (!visible(state.projectId) || state.origin === "workspace" || (state.caseId && !state.revision_id)) return;
    editor = {pid:state.projectId,row,tick:0,confirmed:0};
    if (row?.publication) editor.publish = {name:row.publication.name,request_id:row.publication.request_id,
      expected_seq:row.seq,digest:row.digest,base_revision:row.base_revision};
    if (row?.publication?.steps?.geometry_approved) editor.publish.publish_geometry = true;
    watch(editor);
    if (!row && state.draftDirty) changed();
  }
  function stop() {
    if (buffers) draftCards.reset();
    disconnect();
    editor = session = null;
    enabled = buffers = resources = notifications = mergeEnabled = historyEnabled = false;
  }
  function changed() {
    const x = editor;
    if (!active(x)) return;
    ++x.tick;
    x.fork=null;
    clearTimeout(x.timer);
    x.first ??= Date.now();
    if (newer(x) && !x.write && !x.flight && !openCodeChat.working()) x.conflict=true;
    if (!x.conflict && !x.denied && !x.publish && !unsupported()) {
      x.error = null;
      x.timer = setTimeout(() => sync(x), Math.min(1000, Math.max(0, x.first+5000-Date.now())));
    }
    paint();
  }
  function input() {
    const source = state.draftSource;
    const snapshot = state.modeling ? {blank:state.modeling.values,sources:state.modeling.sources}
      : {config:state.draft};
    if (state.caseId) Object.assign(snapshot,{case_id:state.caseId,base_revision:state.revision_id});
    if (source && (!state.caseId || source.kind === "restore")) snapshot.source = source;
    return structuredClone({name:state.name,snapshot});
  }
  async function drain(x) {
    while (active(x) && pending(x)) {
      if (x.conflict || x.denied || x.publish || unsupported()) return false;
      if (buffers && draftCards.pending()) {
        if (!await draftCards.flush()) throw Error("本步卡片尚未同步，请先重试或丢弃。");
        if (!active(x) || unsupported()) return false;
      }
      if (!x.write) {
        const tick = x.tick, body = input(), url = path(x.pid);
        if (resources && attached()) {
          await draftResources.capture(body.snapshot);
          if (!active(x) || tick!==x.tick) continue;
        }
        if (x.row) {
          body.expected_seq = x.row.seq;
          const preview = await api(url+"/"+x.row.draft_id+"/preview",body);
          if (!active(x) || tick !== x.tick) continue;
          body.candidate_digest = preview.candidate_digest;
        }
        body.request_id = crypto.randomUUID();
        x.write = {tick,body,url:x.row ? url+"/"+x.row.draft_id : url,method:x.row ? "PATCH" : "POST"};
      }
      // Keep the exact request (including its id) until delivery is certain.
      const w = x.write;
      const row = await api(w.url,w.body,w.method);
      if (!active(x)) return false;
      if (row.request_id !== w.body.request_id || !row.digest || !row.seq ||
          (x.row && row.draft_id !== x.row.draft_id)) throw Error("草稿回执不匹配");
      x.row = {...row,base_changed:x.row?.base_changed};
      watch(x);
      x.confirmed = w.tick;
      x.write = null;
      await remember(x);
    }
    return !!active(x);
  }
  function sync(x = editor) {
    if (!active(x) || x.conflict || x.denied || x.publish) return Promise.resolve(false);
    if (x.flight) return x.flight;
    clearTimeout(x.timer);
    x.first = null;
    x.error = null;
    x.flight = drain(x).catch(error => {
      x.error = error;
      if (error.httpStatus === 409) x.conflict = true;
      if (error.httpStatus && error.httpStatus < 500) x.write = null;
      return false;
    }).finally(() => {
      x.flight = null;
      if (active(x)) {
        paint();
        if (newer(x)) refresh(x);
        if (buffers && state.modeling) openCodeChat.sync();
      }
    });
    paint();
    return x.flight;
  }
  async function beforeAssistant() {
    const x = editor;
    if (!active(x) || state.result || state.monitor) return;
    if (x.publish || x.conflict || x.denied || (newer(x) && !x.write && !x.flight) || (unsupported() && (x.flight || x.write)))
      throw Error("请先核对个人草稿的同步状态。");
    if (unsupported()) return;
    if (pending(x) && (!await sync(x) || pending(x)))
      throw Error("个人草稿尚未同步，请先核对。");
  }
  function assistantRef() {
    const x = editor;
    if (!active(x) || !x.row || x.conflict || x.denied || x.publish) return;
    const {draft_id,seq,digest} = x.row;
    // Resource edits still require page-side approval. Never send the files to the model.
    if (attached()) return {draft_id,seq,digest,page_only:true};
    if (pending(x)) return;
    return {draft_id,seq,digest};
  }
  function cardTarget() {
    if (!buffers || !state.modeling || state.result || state.monitor || attached() || !active(editor)) return;
    if (pending(editor) || editor.conflict || editor.denied) return {syncing:true,draft_id:editor.row?.draft_id,session};
    const ref = assistantRef();
    if (ref) return {...ref, session, url:path(editor.pid)+"/"+ref.draft_id+"/buffers"};
  }
  async function acceptAssistant(write) {
    const x = editor, epoch = draftEpoch;
    const matches = () => active(x) && !state.result && !state.monitor && !attached() && draftEpoch === epoch &&
      assistantRef()?.draft_id === write.draft_id && x.row.seq === write.previous_seq;
    if (!matches()) throw Error("个人草稿已写入，页面已切换，请从我的草稿核对。");
    const url = path(x.pid);
    const receipt = await api(url+"/operations/"+write.request_id);
    const row = await api(url+"/"+write.draft_id);
    if (!matches() || receipt.action !== "assistant.edit" || receipt.request_id !== write.request_id ||
        row.state !== "active" || row.publication || !receipt.changed || write.seq !== write.previous_seq+1 ||
        !["seq","digest","draft_id"].every(k => receipt[k] === write[k] && row[k] === write[k]))
      throw Error("个人草稿已更新，当前页面未覆盖，请重新打开核对。");
    x.row = row;
    const {config,blank,sources} = row.content;
    state.history.push(snapshot());
    if (state.history.length > 80) state.history.shift();
    state.redo = [];
    if (state.modeling && config) state.panel = "geometry";
    // Hydrate a committed snapshot. Replaying the proposal here would schedule a second write.
    restore({draft:config || null,modeling:blank ? {values:blank,sources:sources || {}} : null},false,true);
    return "已更新个人草稿「"+row.name+"」 · 第 "+row.seq+" 次记录，未保存为工况版本，未计算。";
  }
  function moved() {
    if (!active(editor) || state.result) return;
    if (pending(editor)) {
      const x = editor, panel = state.panel;
      sync(x).then(ok => {
        if (ok && active(x) && state.panel === panel && x.lastPanel !== panel) remember(x);
      });
    }
    else if (editor.row) remember(editor);
  }
  async function leave() {
    if (!active(editor)) return !unsavedEdits();
    const x = editor;
    if (buffers && !await draftCards.flush()) return false;
    if (pending(x) && !await sync(x)) return false;
    await pointer;
    return active(x) && !pending(x);
  }
  function canPublish(project) {
    return active(editor) && project === editor.pid && (editor.publish || (!unsupported() && (editor.row || pending(editor))));
  }
  async function publish(name) {
    const x = editor;
    if (!x.publish) {
      if (!await sync(x) || !active(x) || pending(x)) throw Error(x.error?.message || "请先同步草稿");
      if (outdated()) throw Error(uiText("服务器草稿再次变化，请重新核对。"));
      const share=!!state.geometryRef?.file;
      if (share && !confirm(state.geometryRef.name+"\n"+uiText("原始缆形将加入工程几何库，工程成员可读取。确认入库并保存版本？")))
        throw Error(uiText("未共享原件，个人草稿已保留。"));
      x.publish = {request_id:crypto.randomUUID(),name,expected_seq:x.row.seq,digest:x.row.digest,
        base_revision:x.row.base_revision};
      if (share) x.publish.publish_geometry=true;
    }
    if (pendingChanges(x) || x.publish.name !== name) throw Error("请先核对上一次保存，不可更换输入或名称");
    const url = path(x.pid)+"/"+x.row.draft_id;
    try {
      const row = await api(url+"/publish", x.publish);
      if (row.action !== "publish" || row.request_id !== x.publish.request_id ||
          row.draft_id !== x.row.draft_id || !row.case_id || !row.base_revision) throw Error("保存回执不匹配");
      const rev = await api("cases/"+row.case_id+"/revisions/"+row.base_revision);
      if (!active(x) || pendingChanges(x) || rev.case_id !== row.case_id || rev.revision_id !== row.base_revision)
        throw Error("草稿或保存目标已变化，请重新核对");
      x.row = row;
      x.publish = x.error = null;
      return rev;
    } catch (error) {
      x.error = error;
      if (error.httpStatus && error.httpStatus < 500) {
        const head = await api(url).catch(()=>null);
        if (head && !head.publication) x.publish = null;
        if (head && (head.base_changed || head.seq !== x.row.seq)) x.conflict = true;
      }
      paint();
      throw error;
    }
  }
  function pendingChanges(x) { return x.tick !== x.confirmed; }
  async function open(pid,did,panel="geometry",automatic=false,remote=null,reviewedSeq=null) {
    const epoch = draftEpoch, previous = editor;
    const row = await api(path(pid)+"/"+did);
    if (reviewedSeq!==null && row.seq!==reviewedSeq) throw Error("服务器草稿再次变化，请重新核对。");
    if (remote && (!ready(remote) || row.seq<remote.remote || row.seq<=remote.row.seq)) return;
    if (row.state !== "active") throw Error("草稿已移入回收站");
    const content = row.content;
    const rev = row.case_id ? await api("cases/"+row.case_id+"/revisions/"+row.base_revision) : null;
    const restored = resources ? await draftResources.restore(content) : {};
    if (!enabled || session !== WorkbenchClient.tag || previous !== editor || epoch !== draftEpoch ||
        (automatic && (state.projectId || state.origin !== "workspace" || $("dialog").open))) return;
    if (remote) {
      if (!ready(remote) || row.seq<remote.remote || row.seq<=remote.row.seq) return;
      if (row.publication) throw Error("版本待核对");
      panel=state.panel;
    }
    const source = content.source;
    const origin = content.blank ? "blank" : rev ? "saved" : source?.kind === "blank" ? "manual" : source?.kind || "input";
    resetDraft(content.config || null,row.name,content.files || {}, {project_id:pid,case_id:row.case_id,revision_id:row.base_revision,
      origin, personalDraft:row, restored, panel, modeling:{values:content.blank, sources:content.sources || {}}}, rev,!!remote);
    if (!automatic && !remote) await remember(editor);
    if (row.publication) toast("上次保存版本待核对，未自动重试");
    else if (row.base_changed) toast("正式版本已更新，草稿仍保留原基版");
    else if (remote) toast(uiText("已同步其他页面的修改")+" · #"+row.seq,true);
    else if (automatic) toast("已恢复个人草稿",true);
  }
  async function start() {
    if (session === WorkbenchClient.tag) return;
    session = WorkbenchClient.tag;
    try {
      const info = await api("draft-workspace");
      if (session !== WorkbenchClient.tag || !info.enabled) return;
      enabled = true;
      buffers = info.buffers === 1;
      resources = info.resources === 1;
      notifications = info.notifications === 1;
      mergeEnabled = info.merge === 1;
      historyEnabled = info.history === 1;
      if (state.origin !== "workspace") reset();
      const r = info.recent;
      if (r?.draft_id) await open(r.project_id,r.draft_id,r.panel,true);
    } catch (error) {
      if (error.httpStatus !== 404) toast("未能恢复草稿："+error.message);
    }
  }
  window.addEventListener("online", () => { if (active(editor) && editor.error && pending(editor)) sync(); });
  document.addEventListener("visibilitychange", () => { if (document.hidden && pending(editor)) sync(); });

  // Library and conflict actions are explicit; opening a result never substitutes its inputs.
  const button = (id,label,primary=false) =>
    '<button type="button" class="'+(primary?"":"border")+'" data-draft-action="'+id+'">'+uiText(label)+'</button>';
  function actions(fn) {
    for (const el of $("body").querySelectorAll("[data-draft-action]")) {
      el.onclick = () => safe(async () => {
        el.disabled = true;
        try { await fn(el.dataset.draftAction); } finally { el.disabled = false; }
      });
    }
  }
  async function list(pid,trash=false,offset=0) {
    if (!visible(pid)) return;
    const url = path(pid), pageSize = 12;
    const tag=session;
    const [page,access,capacity] = await Promise.all([
      api(url+"?state="+(trash?"trashed":"active")+"&limit="+pageSize+"&offset="+offset),
      api("projects/"+pid+"/access"),
      historyEnabled ? api(url+"/capacity") : null
    ]);
    if (!enabled || tag!==session || tag!==WorkbenchClient.tag) return;
    const writable = access.permissions.includes("write");
    const labels = {valid:"输入完整", incomplete:"待补参数", invalid:"待修正"};
    const rows = page.items.map((row,i) => {
      const binding = row.case_id ? uiText("工况")+" "+short(row.case_id)+" · "+uiText("基版")+" "+short(row.base_revision)
        : uiText("未建工况");
      return '<div class="item"><span>'+esc(row.name)+'<small>'+binding+' · '+uiText(labels[row.validation])+
        " · #"+row.seq+" · "+at(row.updated_at)+'</small></span>'+
        (trash ? "" : button("open:"+i,"打开",true)) +
        (capacity ? button("history:"+i,draftHistory.t("历史","History")) : "") +
        (writable ? button("move:"+i,trash ? "还原" : "移入回收站") : "")+'</div>';
    });
    dialog(trash?"草稿回收站":"我的草稿", '<div class="draftLibrary"><div class="actions"><b>'+
      esc(projectNames.get(pid) || short(pid))+'</b>'+button("project","工程与工况")+
      button("toggle",trash?"我的草稿":"回收站")+'</div>'+
      (capacity ? draftHistory.usage(capacity) : "")+
      (rows.join("") || note(trash?"回收站为空":"暂无个人草稿"))+
      '<div class="actions">'+(offset ? button("prev","上一页") : "")+
      (page.next_offset != null ? button("next","下一页") : "")+'</div></div>');
    actions(async id => {
      if (id==="project") return library(pid);
      if (id==="toggle") return list(pid,!trash);
      if (id==="prev" || id==="next") return list(pid,trash,id==="prev"?offset-pageSize:page.next_offset);
      const [op,i] = id.split(":"), row = page.items[i];
      if (op==="open") {
        if (await discard()) await locked(()=>open(pid,row.draft_id));
        return;
      }
      const current = editor?.row?.draft_id === row.draft_id;
      const alive=()=>enabled && tag===session && tag===WorkbenchClient.tag && $("dialog").open;
      const guard=()=>{
        if (!alive() || editor?.row?.draft_id===row.draft_id && (pending(editor) || editor.flight || editor.conflict ||
            editor.denied || (buffers && draftCards.hasInput()) || openCodeChat.working() || openCodeChat.reviewing()))
          throw Error(uiText("请先核对个人草稿的同步状态。"));
      };
      if (op==="history") {
        const target=url+"/"+row.draft_id;
        return draftHistory.show({url:target,button,actions,writable,alive,back:()=>list(pid,trash,offset),
          apply:body=>locked(async ()=>{
            guard();
            let saved;
            try { saved=await api(target+"/restore",body); }
            catch (error) {
              if (error.httpStatus && error.httpStatus<500) throw error;
              saved=await api(url+"/operations/"+body.request_id).catch(()=>null);
              if (!saved) throw error;
            }
            if (saved.request_id!==body.request_id || saved.action!=="restore" ||
                saved.draft_id!==row.draft_id || saved.seq!==body.expected_seq+1)
              throw Error(draftHistory.t("恢复回执不匹配，请重新核对。","Unexpected recovery receipt."));
            if (!alive()) return;
            if (editor?.row?.draft_id===row.draft_id) {
              guard();
              await open(pid,row.draft_id,state.panel,false,null,saved.seq);
            } else await list(pid,trash,offset);
            toast(draftHistory.t("已恢复为草稿","Restored draft")+" #"+saved.seq,true);
          })});
      }
      guard();
      const impact=capacity ? draftHistory.t("仅移动个人草稿，保留检查点、正式工况和计算结果。暂存卡片仍按原期限过期。",
        "Moves this draft only. Checkpoints, saved cases and results stay intact. Card expiry is unchanged.") : "";
      if (!trash && !confirm(uiText("移入回收站")+" · "+row.name+" #"+row.seq+"？\n"+impact)) return;
      await api(url+"/"+row.draft_id+(trash?"/recover":"/trash"),{expected_seq:row.seq,request_id:crypto.randomUUID()});
      if (current && editor?.row?.draft_id === row.draft_id) openWorkspace(pid);
      return list(pid,trash,page.items.length===1 ? Math.max(0,offset-pageSize) : offset);
    });
  }
  async function resolve() {
    const x = editor;
    if (!active(x)) return;
    if (x.denied) throw Error(uiText("草稿访问已失效"));
    if (x.publish) {
      if (pendingChanges(x)) throw Error("保存版本待核对。请先导出本机修改，再从我的草稿打开。");
      if (confirm(uiText("继续核对并保存版本")+" · "+x.publish.name+"？"))
        return locked(()=>save(false,x.publish.name));
      return;
    }
    if (x.conflict || x.row?.base_changed || (newer(x) && !x.flight && !x.write)) {
      if (!x.row || x.write || x.flight || openCodeChat.working()) throw Error("请先核对个人草稿的同步状态。");
      const {draft_id,seq,digest} = x.row, tick=x.tick;
      const url=path(x.pid)+"/"+draft_id;
      const local=input();
      if (resources && attached()) await draftResources.capture(local.snapshot);
      const [base,head]=await Promise.all([api(url+"?seq="+seq),api(url)]);
      const current=()=>active(x) && !x.denied && x.tick===tick && x.row.seq===seq && !x.flight;
      if (!current() || base.snapshot_seq!==seq || head.draft_id!==draft_id) return;
      const localFiles=local.snapshot.files || {};
      for (const [file,ref] of Object.entries(base.content.attachment_refs || {}))
        if (localFiles[file] && localFiles[file]===base.content.files[file])
          (local.snapshot.attachment_refs??={})[file]=ref;
      const canMerge=mergeEnabled && head.seq>seq && !head.publication && !head.base_changed &&
        head.state==="active" && head.case_id===x.row.case_id && head.base_revision===x.row.base_revision &&
        !unsupported() && !(buffers && draftCards.hasInput()) &&
        !!base.content.blank===!!local.snapshot.blank && !!head.content.blank===!!local.snapshot.blank;
      const buttons=button("keep","保留本机编辑")+button("refresh","更新对比")+
        (head.state==="active"?button("reload","读取服务器版"):"")+
        button("fork","另存为新草稿",!canMerge)+(canMerge ? button("merge","逐项合并",true) : "");
      dialog(uiText("草稿冲突"),draftConflict.render(base.content,{...local.snapshot,name:local.name},
        head.content,seq,head,buttons));
      $("body").querySelector('[data-draft-action="refresh"]').hidden=true;
      $("body").querySelector(canMerge?'[data-draft-action="merge"]':'[data-draft-action="fork"]').classList.add("primary");
      updateReview(x);
      actions(async id => {
        if (id==="keep") return closeDialog();
        if (!current()) throw Error("草稿已变化，请重新核对。");
        if (id==="refresh") return resolve();
        if (id==="merge" && canMerge) {
          const root=$("body").querySelector(".draftCompare");
          const check=()=>{
            if (!current() || !root.isConnected || !$("dialog").open || x.remote>head.seq ||
                openCodeChat.working() || (buffers && draftCards.hasInput()))
              throw Error(uiText("当前草稿已变化，请更新对比。"));
          };
          const request={...local,expected_seq:head.seq,merge:{base_seq:seq,base_digest:digest,head_digest:head.digest}};
          check();
          return reviewDraftMerge(root,[base.content,{...local.snapshot,name:local.name},head.content],
            request,resolve,async body=>{
              check();
              const result=await api(url+"/preview",body);
              check();
              return result;
            },body=>locked(async()=>{
              check();
              let row;
              try { row=await api(url,body,"PATCH"); }
              catch (error) {
                if (error.httpStatus && error.httpStatus<500) throw error;
                // A lost reply is not a reason to write again with a new request id.
                row=await api(path(x.pid)+"/operations/"+body.request_id).catch(()=>null);
                if (!row) throw error;
              }
              if (row.request_id!==body.request_id || row.draft_id!==draft_id || row.action!=="edit" ||
                  row.seq!==head.seq+1 || !row.changed)
                throw Error(uiText("合并回执不匹配，请更新对比。"));
              if (!current() || !root.isConnected || !$("dialog").open) return;
              await open(x.pid,draft_id,state.panel,false,null,row.seq);
              if (editor?.row?.draft_id===draft_id && editor.row.seq===row.seq)
                toast(uiText("草稿已合并")+" · #"+row.seq,true);
            }));
        }
        if (id==="reload") {
          if (confirm(uiText("放弃本机未同步的修改？"))) await locked(()=>open(x.pid,draft_id,state.panel,false,null,head.seq));
          return;
        }
        if (id!=="fork") return;
        if (unsupported()) throw Error("当前草稿含资源，请先使用工况另存为");
        if (buffers && draftCards.hasInput()) throw Error(uiText("请先核对或丢弃未确认的卡片"));
        const name = (state.name.slice(0,70)+" 副本").trim();
        const source = revisionSource(true,x.pid);
        const view = local.snapshot;
        delete view.case_id;
        delete view.base_revision;
        if (source) view.source = source;
        await locked(async () => {
          x.fork ??= {request_id:crypto.randomUUID(),name,snapshot:view,
            ...(notifications ? {forked_from:{draft_id,seq,digest}} : {})};
          const row = await api(path(x.pid),x.fork);
          if (current()) await open(x.pid,row.draft_id,state.panel);
        });
      });
    } else if (pending(x)) {
      if (unsupported()) throw Error("含资源或编辑绑定，暂不支持自动同步。请手动保存版本。");
      if (!await sync(x) && x.error) throw x.error;
    } else if (x.pointerError) await remember(x);
    else await list(x.pid);
  }
  return {start,stop,reset,changed,paint,moved,leave,visible,publish,canPublish,list,resolve,
    beforeAssistant,assistantRef,acceptAssistant,cardTarget,outdated,
    warn:()=>active(editor) ? !!pending(editor) || (buffers && draftCards.pending()) : unsavedEdits()};
})();
