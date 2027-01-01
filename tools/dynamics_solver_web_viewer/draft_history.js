// Personal snapshot history. Read and compare snapshots; never replay their commands.
const draftHistory = (() => {
  const t=(zh,en)=>document.documentElement.lang==="en" ? en : zh;
  function size(n) {
    if (n<1024) return n+" B";
    return n<1048576 ? (n/1024).toFixed(1)+" KiB" : +(n/1048576).toFixed(2)+" MiB";
  }
  function usage({usage:u,policy:p}) {
    const pct=p.user_bytes ? Math.min(100,100*u.total/p.user_bytes) : 100;
    return '<details class="draftCapacity"><summary>'+t("个人草稿用量","Personal storage")+
      ' <strong>'+size(u.total)+' / '+size(p.user_bytes)+'</strong><meter min="0" max="100" high="85" optimum="0" value="'+pct+
      '"></meter></summary><p>'+t("快照","Snapshots")+" "+size(u.snapshots)+" · "+t("附件","Resources")+" "+size(u.objects)+
      " · "+t("暂存卡片","Cards")+" "+size(u.buffers)+" · "+t("发布预留","Reserved")+" "+size(u.reserved)+'</p><p>'+
      t("工程共享上限 ","Project quota ")+size(p.project_bytes)+" · "+
      t("普通编辑至少保留 "+p.history_days+" 天及最近 "+p.keep+" 版。回收站满 "+p.trash_days+" 天后可精简历史，仍保留最后一版和检查点。",
        "Edits: at least "+p.history_days+" days and the last "+p.keep+" versions. Trash history can be compacted after "+
        p.trash_days+" days. Latest version and checkpoints are retained.")+'</p></details>';
  }
  function reason(r) {
    const labels={
      create:t("创建草稿","Created"),edit:t("自动保存","Autosave"),"assistant.edit":t("助手修改","Assistant edit"),
      publish:t("保存正式版本","Published"),trash:t("移入回收站","Trashed"),recover:t("从回收站还原","Recovered"),
      restore:t("恢复自","Restored from")+" #"+r.restored_from,merge:t("合并","Merge"),
      import:t("导入资源","Import"),mesh:t("网格调整","Mesh change")
    };
    const tags=[labels[r.action] || t("早期版本","Legacy")];
    if (r.protected) {
      const name=r.protected==="restore" ? t("历史恢复","Restore") : labels[r.protected];
      tags.push(t(name+"前","Before "+name));
    }
    return tags.join(" · ");
  }
  function diff(preview,seq,actions,count) {
    const missing=preview.missing?.length || 0;
    const states={
      incomplete:t("待补 "+missing+" 项",missing+" incomplete fields"),
      invalid:t("校验未通过，不能恢复","Invalid input, cannot restore"),valid:t("校验通过","Validated")
    };
    const canApply=preview.candidate_digest && preview.validation!=="invalid";
    const headers=[t("参数","Parameter"),t("当前","Current")+" #"+preview.seq,
      canApply ? t("恢复后","Proposed")+" (#"+seq+")" : t("历史","History")+" #"+seq];
    const rows=draftConflict.rows([preview.current,preview.content,preview.current]);
    const table=rows.map(r=>'<tr class="local"><th scope="row">'+esc(draftConflict.label(r.key))+'</th>'+
      r.values.slice(0,2).map((v,i)=>'<td data-col="'+headers[i+1]+'">'+esc(v)+'</td>').join("")+'</tr>').join("");
    return '<div class="draftCompare historyReview"><div class="draftSummary"><strong>'+esc(preview.content.name)+
      '</strong><span>'+(states[preview.validation] || t("只读对比","Read only"))+'</span></div><div class="draftDiffScroll">'+
      (table ? '<table><thead><tr>'+headers.map(h=>'<th scope="col">'+h+'</th>').join("")+'</tr></thead><tbody>'+
        table+'</tbody></table>' : note(t("参数相同。","No parameter changes.")))+'</div><div class="mergeStatus">'+
      (canApply ? t("将新增草稿 #"+(preview.seq+1)+"，保留当前版。不修改正式工况、结果或审批记录。",
        "Creates draft #"+(preview.seq+1)+". No saved cases, results or approvals will change.") : "")+
      (canApply && count ? t(" 未确认的卡片不会随版本恢复。"," Unconfirmed cards will not be restored.") : "")+
      '</div><div class="actions">'+actions+'</div></div>';
  }

  async function show({url,button,actions,writable,back,apply,alive}) {
    const title=t("草稿历史","Draft history"), backBtn=button("back",t("返回","Back"));
    let compact=false, before=[];
    async function list() {
      const data=await api(url+"/history?limit=12&checkpoints="+Number(compact)+(before.length?"&before="+before.at(-1):""));
      if (!alive()) return;
      const {head,items}=data, active=head.state==="active";
      const versions=items.map((r,i)=>{
        const current=r.seq===head.seq;
        return '<div class="item" data-version="'+r.seq+'"><span><b>#'+r.seq+'</b> '+
          (current?'<strong>'+t("当前","Current")+'</strong> ':"")+esc(r.label || r.name || head.name)+
          '<small>'+at(r.created_at)+' · '+reason(r)+' · '+size(r.byte_count)+'</small></span>'+
          (writable && active ? button("pin:"+i,r.label?t("编辑标记","Edit label"):t("设为检查点","Bookmark")):"")+
          (!current ? button("compare:"+i,active && writable ? t("对比与恢复","Compare & restore"):t("对比","Compare")):"")+'</div>';
      }).join("");
      dialog(title,'<div class="draftLibrary draftHistory"><div class="actions">'+backBtn+'<b>'+esc(head.name)+'</b>'+
        button("toggle",compact?t("全部版本","All versions"):t("仅检查点","Checkpoints"))+'</div>'+versions+
        '<div class="actions">'+(before.length?button("prev",t("上一页","Previous")):"")+
        (data.next_before?button("next",t("下一页","Next")):"")+'</div></div>');
      actions(async id=>{
        if (!alive()) return;
        if (id==="back") return back();
        if (id==="toggle") { compact=!compact; before=[]; return list(); }
        if (id==="prev") { before.pop(); return list(); }
        if (id==="next") { before.push(data.next_before); return list(); }
        const [op,index]=id.split(":"), row=items[index];
        const source={seq:row.seq,expected_seq:head.seq,digest:row.digest};
        if (op==="pin") {
          dialog(t("检查点","Checkpoint")+" #"+row.seq,'<div class="draftLibrary"><label>'+
            t("名称","Name")+'<input id="checkpointLabel" required maxlength="80" value="'+esc(row.label || row.name || head.name)+
            '"></label><div class="actions">'+backBtn+(row.label?button("unpin",t("移除标记","Remove label")):"")+
            button("save",t("保存标记","Save label"),true)+'</div></div>');
          $("checkpointLabel").select();
          const request_id=crypto.randomUUID();
          actions(async cmd=>{
            if (!alive()) return;
            if (cmd==="back") return list();
            if (cmd==="save" && !$("checkpointLabel").reportValidity()) return;
            await api(url+"/checkpoint",{...source,previous:row.label,label:cmd==="save"?$("checkpointLabel").value:null,request_id});
            if (alive()) await list();
          });
          return;
        }
        if (!writable || !active) {
          const [current,older]=await Promise.all([api(url),api(url+"?seq="+row.seq)]);
          if (!alive()) return;
          if (current.seq!==head.seq || older.seq!==head.seq) return list();
          dialog(t("历史对比","Compare versions"),diff({seq:head.seq,current:current.content,content:older.content},row.seq,backBtn));
          actions(list);
          return;
        }
        const preview=await api(url+"/restore-preview",source);
        if (!alive()) return;
        const body={...source,request_id:crypto.randomUUID(),candidate_digest:preview.candidate_digest};
        const controls=backBtn+(preview.validation==="invalid"?"":button("restore",t("确认恢复","Confirm restore"),true));
        dialog(t("恢复预览","Restore preview"),diff(preview,row.seq,controls,data.active_buffers));
        $("body").querySelector('[data-draft-action="restore"]')?.classList.add("primary");
        actions(async cmd=>{
          if (!alive()) return;
          if (cmd==="back") return list();
          if (cmd==="restore") await apply(body);
        });
      });
    }
    await list();
  }
  return {show,usage,t};
})();
