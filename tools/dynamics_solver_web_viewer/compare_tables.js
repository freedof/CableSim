function comparisonWindowDialog(m) {
  seekResult(state.frame);
  const frames=m.items[0].frames, presets=comparisonPresets(frames,view.events || []);
  const selected=m.window || presets[0];
  const index=presets.findIndex(p=>p.start===selected.start && p.end===selected.end);
  const duration=p=>fieldNumber(p.start)+" – "+fieldNumber(p.end,"s");
  const choices=Object.fromEntries(presets.map((p,i)=>[i,p.name+" · "+duration(p)]));
  choices[-1]="自定义";
  dialog("对比区间与时间对齐",
    '<form id="compareRangeForm" class="compareRange" novalidate>'+
    '<label>基准 A · 时间区间<select id="comparePreset">'+options(choices,String(index))+'</select></label>'+
    '<div class="compareEndpoints">'+
      '<label>开始 (s)<input id="compareStart" type="number" step="any" value="'+selected.start+'"></label>'+
      '<label>结束 (s)<input id="compareEnd" type="number" step="any" value="'+selected.end+'"></label></div>'+
    '<label>差值配对<select id="compareAlign">'+options({nearest:"最近输出帧",exact:"仅同刻帧"},m.exact ? "exact" : "nearest")+'</select></label>'+
    '<div id="compareRangeError" class="fail" role="alert"></div>'+
    '<div class="actions"><button type="button" id="compareReset">'+icon("RotateCcw")+'全程</button>'+
      '<button type="submit" class="primary">'+icon("Check")+'应用</button></div></form>');
  const preset=$("comparePreset"), start=$("compareStart"), end=$("compareEnd");
  preset.onchange=()=>{
    const p=presets[preset.value];
    if (p) { start.value=p.start; end.value=p.end; }
  };
  start.oninput=end.oninput=()=>{ preset.value="-1"; };
  $("compareReset").onclick=()=>{ preset.value="0"; preset.onchange(); };
  $("compareRangeForm").onsubmit=e=>{
    e.preventDefault();
    let range;
    try {
      range=comparisonWindow(frames,start.valueAsNumber,end.valueAsNumber);
    } catch (error) {
      $("compareRangeError").textContent=error.message;
      return;
    }
    setComparisonWindow(m,range,$("compareAlign").value==="exact");
    closeDialog();
    seekResult(range.first,true);
  };
}

function setComparisonWindow(m,range,exact) {
  const frames=m.items[0].frames;
  m.window=range.start===frames[0].time && range.end===frames.at(-1).time ? null : range;
  m.exact=exact;
}

function comparisonHeader(items) {
  return '<div class="compareRoster">'+items.map(r=>'<span>'+comparisonKey(r)+esc(r.name)+
    ' · '+esc(short(r.run.run_id))+'</span>').join("")+'</div>';
}

function comparisonTable(headers,rows) {
  return '<div class="compareScroll"><table><thead><tr>'+
    headers.map(h=>'<th scope="col">'+h+'</th>').join("")+
    '</tr></thead><tbody>'+rows.join("")+'</tbody></table></div>';
}

function comparisonInputsDialog(m) {
  seekResult(state.frame);
  const {count,html}=comparisonInputsContent(m);
  dialog("输入参数差异 · "+count+" 项",html);
}

function comparisonInputsContent(m) {
  const items=m.items.filter(r=>r.visible), changes=comparisonParameters(items);
  const rows=changes.map(({path,values})=>{
    const [name,unit]=info(path.replace(/\[(\d+)\]/g,".$1"));
    const title=name===path || !unit ? "" : esc(name)+(unit==="选项" ? "" : " · "+esc(unit));
    const cells=values.map((v,i)=>{
      const changed=i && JSON.stringify(values[0])!==JSON.stringify(v);
      const content=v===undefined ? '<span class="omitted">未指定</span>' :
        esc(typeof v==="string" ? v : JSON.stringify(v));
      return '<td'+(changed ? ' class="changed"' : '')+'>'+content+'</td>';
    });
    return '<tr><th scope="row">'+title+'<code>'+esc(path)+'</code></th>'+cells.join("")+'</tr>';
  });
  return {count:rows.length,html:'<section class="compareReport" id="compareParameters">'+
    comparisonHeader(items)+(rows.length ?
      comparisonTable(["运行输入",...items.map(comparisonKey)],rows) : note("所选运行的输入快照相同"))+
    '<p>比较已保存的输入。未指定的参数不代填默认值，同名文件只比较内容是否相同。</p></section>'};
}

function comparisonStatsContent(m,interactive=false) {
  const items=m.items.filter(r=>r.visible), [base,...others]=items, spatial=comparisonIsSpatial(m);
  const unit=m.field.unit==="1" ? "" : " · "+m.field.unit;
  const field=m.field.label+unit;
  const time=base.frame.time;
  const start=m.window?.start ?? base.frames[0].time, end=m.window?.end ?? base.frames.at(-1).time;
  const when=spatial ? "基准 "+fieldNumber(time,"s") : fieldNumber(start)+" – "+fieldNumber(end,"s");
  const where=m.mode==="station" ? " · 距口 "+fieldNumber(m.distance,"m") : "";
  const align=m.exact ? "仅同刻帧" : "最近输出帧";
  const pair=item=>'<th scope="row">'+comparisonKey(item)+(m.mode==="shape" ? " ↔ A" : " − A")+'</th>';
  const value=v=>Number.isFinite(v) ? fieldNumber(v) : "—";
  const deltas=others.map(r=>m.projection ? r.delta : r.delta || (spatial ? spatialDelta(base,r,m) : historyDelta(base,r,m)));
  const stats=m.projection ? others.map(r=>m.projection.rows.get(r.run.run_id).stats) : deltas.map(comparisonStats);
  const rows=others.map((item,i)=>{
    const d=stats[i];
    if (!d) return '<tr>'+pair(item)+'<td colspan="6">无可配对的有效数据</td></tr>';
    const at=fieldNumber(d.at,spatial ? "m" : "s");
    const locate=interactive ? '<button data-locate="'+i+'" title="定位最大偏差">'+icon("CircleDot")+at+'</button>' : at;
    const lag=spatial ? Math.abs(time-item.frame.time) : deltas[i].maxLag;
    return '<tr>'+pair(item)+'<td>'+d.count+'</td><td>'+value(lag*1000)+'</td><td>'+value(d.max)+
      '</td><td>'+locate+'</td><td>'+value(d.mae)+'</td><td>'+value(d.rmse)+'</td></tr>';
  });
  let html=comparisonHeader(items)+'<p class="compareScope">'+esc(when+where+" · "+align)+'</p>'+
    '<h4>相对基准 A 的偏差'+esc(unit)+'</h4>'+
    comparisonTable(["对照",m.mode==="profile" ? "子区间" : "有效点","最大时差 (ms)","最大绝对偏差",
      spatial ? "所在距口" : "发生时刻","平均绝对偏差","均方根偏差"],rows);
  if (spatial) {
    html+='<p>'+(m.mode==="shape" ?
      "按重叠范围内两组采样位置的并集，比较输出折线上同一距口位置的三维距离，各点等权。" :
      "单元取所在区间，节点或采样点取最近位置。平均值按有效区间长度加权，最大偏差定位到对应区间中点。")+'</p>';
  } else {
    html+='<p>每个有效的 A 帧计一次，同一对照帧可能重复匹配。缺失值不参与统计。</p>'+
      '<h4>各自输出的峰值'+esc(unit)+'</h4>'+
      comparisonTable(["对照","共同输出区间 (s)","A 峰值","A 峰时 (s)","对照峰值","对照峰时 (s)","峰值差","峰时差 (ms)"],
        others.map(item=>{
          const p=m.projection ? m.projection.rows.get(item.run.run_id).peaks : comparisonPeaks(base.series,item.series);
          if (!p) return '<tr>'+pair(item)+'<td colspan="7">无共同有效区间</td></tr>';
          return '<tr>'+pair(item)+'<td>'+value(p.start)+' – '+value(p.end)+'</td>'+
            [p.ref.value,p.ref.time,p.other.value,p.other.time,p.delta,1000*p.lag].map(n=>'<td>'+value(n)+'</td>').join("")+'</tr>';
        }))+'<p>峰值取共同区间内各自原始输出的最大值，同值取首次。峰值差和峰时差均为对照减 A。</p>';
  }
  return {field,stats,html:'<section class="compareReport" id="compareStats">'+html+'</section>'};
}

function comparisonStatsDialog(m) {
  seekResult(state.frame);
  const {field,stats,html}=comparisonStatsContent(m,true), spatial=comparisonIsSpatial(m);
  dialog("对比指标 · "+field,html);
  for (const table of $("compareStats").querySelectorAll("table")) {
    const headings=table.tHead.rows[0].cells;
    for (const td of table.querySelectorAll("td:not([colspan])")) td.dataset.label=headings[td.cellIndex].textContent;
  }
  $("compareStats").onclick=e=>{
    const button=e.target.closest("[data-locate]");
    if (!button) return;
    const row=stats[button.dataset.locate];
    closeDialog();
    seekResult(comparisonMaximum(m,row,state.frame),true);
  };
}

function comparisonMaximum(m,row,index) {
  if (comparisonIsSpatial(m)) m.distance=row.at;
  if (m.mode!=="shape") m.difference=true;
  return comparisonIsSpatial(m) ? index : (m.window?.first ?? 0)+row.index;
}
