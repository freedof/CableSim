// Only opt-in field edits go here. The editor, solver and chat see the applied draft.
const draftCards = (() => {
  let current, busy;
  const active = x => x && x===current && x.session===WorkbenchClient.tag;
  const id = () => crypto.randomUUID().replaceAll("-","");
  const t = (zh,en) => document.documentElement.lang==="en" ? en : zh;
  const dirty = x => x && (x.tick!==x.done || !!x.write);
  const pending = () => !!dirty(current);
  const waiting = () => !!(current?.loading || current?.row?.reason || current?.readError);
  function reset() {
    clearTimeout(current?.timer);
    current=null;
    $("ocBuffer").hidden=true;
    $("ocBuffer").replaceChildren();
  }
  function paint(x) {
    if (!active(x)) return;
    const panel=$("ocBuffer"), reason=x.row?.reason;
    panel.hidden=!x.row && !x.loading && !x.readError && !Object.keys(state.blankCheck.problems).length;
    const text=x.loading ? t("读取暂存…","Loading…") :
      x.readError ? t("读取失败","Read failed") :
      reason==="stale" ? t("草稿已变，旧输入仅供核对","Draft changed. Previous inputs are read-only.") :
      reason==="expired" ? t("暂存已过期","Expired") :
      reason==="unsupported" ? t("旧格式无法恢复，请丢弃后重填","Unsupported format. Discard and re-enter.") :
      reason ? t("暂存已失效","No longer available") :
      x.error ? t("未同步，请核对","Not synced") :
      dirty(x) ? t("同步中…","Syncing…") :
      x.row ? t("已暂存 · 未应用","Stored · Not applied") :
      x.card ? t("仅本页 · 未应用","Page only · Not applied") : t("待填写","No pending changes");
    const disabled=busy || x.loading || x.flight;
    const other=x.rows.length>1 ? '<select aria-label="'+t("选择暂存","Select saved inputs")+'" '+
      (disabled || dirty(x) || (!x.row && x.card) ? "disabled":"")+'>'+
      x.rows.map(row=>'<option value="'+esc(row.buffer_id)+'" '+(row.buffer_id===x.row?.buffer_id?"selected":"")+
        '>#'+row.based_on_seq+" · "+esc(at(row.updated_at))+'</option>').join("")+'</select>' : "";
    const retry=x.error || x.readError;
    const conflict=x.error?.httpStatus===409;
    const note=reason && x.row.card ? Object.entries(x.row.card.fields).map(([k,v])=>
      blankLabel(k)+" "+v.raw+" "+v.unit).join(" · ") : retry ? (x.error || x.readError).message :
      !x.loading && !reason ? t("本步输入仅本人可恢复，7 天内有效。取消暂存后仅保留本页输入。",
        "Private step inputs, valid for 7 days. Uncheck to keep only on this page.") : "";
    panel.innerHTML=other+'<div class="cardBar">'+(waiting() ? "" :
      '<label><input type="checkbox" '+(x.enabled?"checked ":"")+(disabled?"disabled":"")+'>'+
      t("暂存本步","Keep step")+'</label>')+
      '<span role="status" class="'+(retry || reason || x.card?"warn":"")+'">'+text+'</span>'+
      (retry ? '<button type="button" class="border" data-retry>'+
        (conflict?t("重新读取","Reload"):t("重试","Retry"))+'</button>':"")+
      ((x.card || x.row) && !x.readError && !conflict ? '<button type="button" class="border" data-drop>'+
        t("丢弃","Discard")+'</button>':"")+'</div>'+(note?'<small>'+esc(note)+'</small>':"");
    for (const b of panel.querySelectorAll("button")) b.disabled=!!disabled;
    const toggle=panel.querySelector("input"), drop=panel.querySelector("[data-drop]");
    if (toggle) toggle.onchange=()=>{
      x.enabled=toggle.checked;
      schedule(x);
      flush();
    };
    if (drop) drop.onclick=async ()=>{
      x.card=null;
      x.enabled=false;
      schedule(x);
      if (await flush() && active(x)) {
        if (x.rows.length) return load(x);
        openCodePage.clearGuide();
        openCodeChat.sync();
      }
    };
    if (retry) panel.querySelector("[data-retry]").onclick=()=>{
      if (conflict && !confirm(t("放弃本页未同步的输入，重新读取暂存？","Discard local edits and reload?"))) return;
      if (x.readError || conflict) load(x);
      else flush();
    };
    if (other) panel.querySelector("select").onchange=e=>load(x,e.target.value);
  }
  async function load(x,bid) {
    x.loading=true;
    x.readError=x.error=null;
    openCodeChat.sync();
    try {
      const {items}=await api(x.url);
      if (!active(x)) return;
      const latest=items.find(r=>r.buffer_id===bid) || items.find(r=>!r.reason) || items[0];
      const row=latest && await api(x.url+"/"+latest.buffer_id);
      if (!active(x)) return;
      if (row && row.based_on_seq!==x.seq && !row.reason) row.reason="stale";
      Object.assign(x,{rows:items,row,card:row && !row.reason ? row.card:null,
        enabled:!!row && !row.reason,write:null,done:x.tick});
      openCodePage.clearGuide();
    } catch (error) { x.readError=error; }
    finally {
      x.loading=false;
      if (active(x)) openCodeChat.sync();
    }
  }
  function connect(target,locked) {
    busy=locked;
    if (target?.syncing) {
      if (active(current) && current.draft_id===target.draft_id) {
        // A manual edit has not reached the server yet. Keep the old card on its old base.
        if (dirty(current) && !current.error) flush();
        paint(current);
        return;
      }
      reset();
      const panel=$("ocBuffer");
      panel.hidden=false;
      panel.textContent=t("请先同步草稿，再填写卡片。","Sync the draft before editing the card.");
      return;
    }
    if (!target) {
      $("ocBuffer").hidden=true;
      if (current) {
        reset();
        openCodePage.clearGuide();
      }
      return;
    }
    if (active(current) && current.url===target.url && current.seq===target.seq) return paint(current);
    reset();
    current={...target,rows:[],enabled:false,tick:0,done:0};
    load(current);
  }
  function schedule(x) {
    clearTimeout(x.timer);
    ++x.tick;
    x.error=null;
    paint(x);
    x.timer=setTimeout(flush,550);
  }
  function changed(card) {
    const x=current;
    if (!active(x) || waiting()) return;
    x.card=Object.keys(card.fields).length ? structuredClone(card) : null;
    if (x.enabled) schedule(x);
    else paint(x);
  }
  async function drain(x) {
    while (active(x) && dirty(x)) {
      if (!x.write) {
        if ((!x.enabled || !x.card) && !x.row) { x.done=x.tick; break; }
        const body={request_id:id(), based_on_seq:x.row?.based_on_seq ?? x.seq,
          expected_buffer_seq:x.row?.buffer_seq || 0};
        if (!x.row) body.buffer_id=id();
        if (x.enabled && x.card) body.card=x.card;
        else body.discard=true;
        x.write={body,tick:x.tick};
      }
      // Retry an uncertain delivery with exactly the same key and contents.
      const {body,tick}=x.write;
      const row=await api(x.row?x.url+"/"+x.row.buffer_id:x.url,body,x.row?"PATCH":"POST");
      if (!active(x)) return false;
      x.rows=x.rows.filter(item=>item.buffer_id!==row.buffer_id);
      x.row=body.discard ? null : row;
      if (x.row) x.rows.unshift(row);
      x.done=tick;
      x.write=null;
    }
    return !!active(x);
  }
  function flush() {
    const x=current;
    if (!active(x) || !dirty(x)) return Promise.resolve(true);
    if (x.flight) return x.flight;
    clearTimeout(x.timer);
    x.error=null;
    x.flight=drain(x).catch(error=>{
      x.error=error;
      if (error.httpStatus && error.httpStatus<500) x.write=null;
      return false;
    }).finally(()=>{ x.flight=null; paint(x); });
    paint(x);
    return x.flight;
  }
  async function approval() {
    const x=current;
    if (!x) return;
    if (waiting() || !await flush() || !active(x) || dirty(x) || (x.enabled && !x.row))
      throw Error("暂存未核对，请重试。");
    if (x.row) {
      const {buffer_id,buffer_seq,based_on_seq}=x.row;
      return {buffer_id,buffer_seq,based_on_seq};
    }
  }
  window.addEventListener("online",()=>{ if (current?.error && !current.error.httpStatus) flush(); });
  document.addEventListener("visibilitychange",()=>{ if (document.hidden) flush(); });
  return {connect,reset,waiting,changed,pending,flush,approval,
    hasInput:()=>!!(current?.card || current?.row || dirty(current)),
    resume:step=>step && active(current) && draftWorkspace.cardTarget()?.seq===current.seq &&
      current.card?.step===step ? structuredClone(current.card.fields) : {}};
})();
