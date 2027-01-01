// These previews can change only the current tab. Model output is checked again on the server.
const agentView = (() => {
  const apiPath="agent/view-commands/";
  const ticket=({project,preview_id,plan_digest})=>({project,preview_id,plan_digest});
  const names={grid:"视窗网格",nodes:"节点",labels:"端点与边界",flow:"来流方向",loads:"外载荷",
    ship:"示意船体",surface:"水面",floor:"海床",wireframe:"船体线框"};
  const titles={iso:"等轴视图",xz:"正视图",xy:"俯视图",custom:"自由视图",in:"放大一档",out:"缩小一档",
    fit:"适配视窗",submarine:"潜艇",survey:"调查船",first:"首帧",last:"末帧",before:"事件前",after:"事件后"};

  function comparing(text) {
    if (/导出|报告|为什么|解释|如何|新建|新增|提交|求解|重算|扫描|重划|收敛|修改参数|建模|计算一下|再跑/.test(text)) return false;
    return /算例对比|对比面板|对比区间|对比视图|对比图|对照\s*[A-D]|[A-D]\s*对照|(?:加入|添加|加到|移出).{0,12}(?:对比|对照)|(?:对比|比较).{0,16}(?:时程|分布|缆形偏差|输入差异|参数差异|偏差统计|曲线|不同网格|不同时间步|不同单元)|(?:工况|运行).{0,90}(?:作为|设为)对照/i.test(text) ||
      state.tab==="compare" && /同刻|对齐|最近帧|原值|差值|缆形偏差|输入差异|参数差异|偏差|峰值|时程|沿缆|对比|对照|统计指标/.test(text);
  }

  function matches(text) {
    if (comparing(text)) return true;
    if (!/分析|比较|对比|报告|导出|查询|解释|为什么|计算一下|新增|新建|提交|求解|参数|建模|施加|添加|修改工况/.test(text) &&
        /显示|查看|看看|看一下|看下|想看|请看|调出|切换|打开|绘制|画出|画一下|选择|定位|跳到|跳转|叠加|窗口|切到/.test(text) &&
        /时程|随时间|沿缆|空间分布|(?:节点|单元|采样点|缆口|张力|速度).{0,12}曲线|释放|回收|拆边|合边|当前事件|事件窗口|收放事件|停缆|(?:启动|开始)(?:收缆|放缆)|(?:收缆|放缆)(?:启动|开始)|叠加前帧/.test(text))
      return true;
    if (!/时程|曲线|分析|比较|对比|报告|导出|查询|网格尺寸|网格重划|网格收敛|时间步|新增|新建|提交|求解|参数|建模|施加|添加/.test(text) &&
        (/云图|色标|恢复原色|切回原色|着色|(?:取消|清空|清除|解除)(?:当前)?(?:选择|高亮|选中)/.test(text) ||
        /(?:选中|选取|选择|点选|高亮|拾取|定位|找到|找出|标出|跳到|查看|显示).{0,26}(?:极值|最大|最小|最高|最低|(?:节点|单元|采样点)\s*(?:编号|号|#|第)?\s*\d|(?:第\s*\d+\s*个?|\d+\s*号)\s*(?:节点|单元|采样点))/.test(text) ||
        /(?:节点|单元|采样点)\s*#?\s*\d+.{0,6}(?:选中|高亮|定位)/.test(text))) return true;
    if (/张力|云图|时程|曲线|读取|峰值|分析|比较|对比|报告|查询|数值|网格(?:尺寸|间距|大小|重划|收敛)|单元长度|时间步/.test(text)) return false;
    return /正视|主视图|俯视|等轴|从上往下|放大|缩小|适配视|全景|跟随导缆口|跟随缆口|退出跟随|世界视角|深色背景|浅色背景|线框|船型|示意船/.test(text) ||
      /(?:隐藏|显示|打开|关掉|关闭|切换|换成|切到|去掉|看一下|看下).{0,18}(?:节点|边界|标注|来流|载荷|船体|调查船|潜艇|海床|水面|网格|视角|背景|图层)/.test(text) ||
      /(?:船体|海床|水面|网格|节点|潜艇|背景)[^，,；;。]{0,10}(?:隐藏|显示|关掉|打开|改成|换成|切换)/.test(text) ||
      /来流[^，,；;。]{0,10}(?:隐藏|显示|关掉|打开|切换)/.test(text) ||
      /(?:播放|回放|倍速|首帧|第一帧|末帧|最后一帧|暂停$|(?:定位|跳转|跳到|拖到|停在|切到|移到|定格).{0,12}(?:秒|\d\s*m?s\b|帧))/.test(text) ||
      /(?:打开|加载|查看|调出|切换到).{0,28}(?:结果|运行编号|运行号)/.test(text);
  }

  function describe(a) {
    const items=[];
    if (a.compare) {
      const actions={open:"打开算例对比",exit:"退出对比",add:"添加对照",hide:"隐藏对照",
        show:"显示对照",remove:"移除对照",plot:"切换对比曲线",settings:"调整对比设置",
        inputs:"查看输入参数差异",stats:"查看峰值和偏差统计",locate:"定位最大偏差"};
      items.push(actions[a.compare]+(a.series?" "+a.series:""));
      if (a.mode) items.push(({history:"时程",profile:"沿缆分布",station:"定点时程",shape:"缆形三维距离"})[a.mode]);
      if (a.quantity) {
        const options=a.mode==="history"?comparisonHistories:resultFields(false).concat(resultFields(true));
        items.push(options.find(f=>f.key===a.quantity)?.label || (a.quantity==="z"?"高程 Z":a.quantity));
      }
      if (a.at_s!==undefined) items.push(a.at_s+" s");
      if (a.distance_m!==undefined) items.push("距口 "+a.distance_m+" m");
      if (a.period_s) items.push(a.period_s==="full"?"全程":a.period_s.join(" 至 ")+" s");
      if (a.alignment) items.push(a.alignment==="exact"?"仅同刻帧":"最近帧");
      if (a.display) items.push(a.display==="delta"?"对照减 A":"原值");
    }
    if (a.open) items.push("打开已完成的结果");
    if (a.angle) items.push(titles[a.angle]);
    if (a.follow!==undefined) items.push(a.follow?"跟随导缆口":"退出跟随");
    if (a.zoom) items.push(titles[a.zoom]);
    if (a.dark!==undefined) items.push(a.dark?"深色背景":"浅色背景");
    for (const [key,name] of Object.entries(names)) if (key in a) items.push((a[key]?"显示":"隐藏")+name);
    if (a.vessel) items.push("船型："+titles[a.vessel]);
    if (a.frame) items.push(titles[a.frame]);
    if (a.time_s!==undefined) items.push("定位到 "+a.time_s+" s"+(a.side?" · "+titles[a.side]:""));
    if (a.rate!==undefined) items.push(a.rate+" 倍速");
    if (a.playing!==undefined) items.push(a.playing?"开始播放":"暂停播放");
    if (a.cloud) {
      const field=resultFields(false).concat(resultFields(true)).find(f=>f.key===a.cloud);
      items.push(a.cloud==="off" ? "恢复原色" : field.label+"云图");
    }
    if (a.scale) items.push(Array.isArray(a.scale) ? "固定色标 "+a.scale.join(" 至 ") :
      a.scale==="run"?"全程色标":"本帧色标");
    if (a.pick) {
      const [kind,i]=a.pick.split(":");
      items.push(kind==="clear" ? "取消选择" : "选择"+({edge:"单元",node:"节点",sample:"采样点"})[kind]+" #"+i);
    }
    if (a.extreme) items.push("定位"+(a.extreme.startsWith("run_")?"全程保存帧":"本帧")+
      (a.extreme.endsWith("max")?"最大值":"最小值")+"（并列取首个）");
    if (a.trace || a.profile) {
      const key=a.trace || a.profile;
      const label=resultFields(false).concat(resultFields(true)).find(f=>f.key===key)?.label ||
        ({fairlead:"缆口张力",s:"参考坐标",material:"材料坐标",s_mid:"中点参考坐标",
          contact_sticking:"粘着标志",contact_slipping:"滑移标志"})[key] || key;
      items.push((a.profile ? "沿缆分布" : "时程曲线")+" · "+label);
      if (a.trace && !a.pick && key!=="fairlead") items.push("当前选中对象");
      if (a.station_m!==undefined) items.push("距导缆口 "+a.station_m+" m（参考长度）");
    }
    if (a.event) {
      const [kind,n]=a.event.split(":");
      const label={release:"释放节点",retrieval:"回收节点",stop:"停缆",payout_start:"放缆启动",
        retrieval_start:"收缆启动",current:"当前事件"}[kind];
      items.push((n?"第 "+n+" 次":"")+label);
      if (a.event_frame) items.push(a.event_frame==="before"?"前一保存帧":"事件定位帧");
      if (a.overlay!==undefined) items.push(a.overlay?"叠加前帧缆形":"关闭前帧叠加");
      if (a.window_s) items.push("窗口 ±"+a.window_s+" s");
    }
    return items.join(" · ");
  }

  async function prepare(request,confirm,guard,choice) {
    const project=state.projectId ?? null, case_id=state.caseId ?? null;
    const record=state.result ? state.record : null, frames=state.resultFrames;
    const start=state.frame, playing=!!state.playing, tab=state.tab, draft=state.draft;
    const frameTool=["get_result","select_result"].includes(choice?.tool) ? choice.tool : null;
    const hit=view.selection;
    if (frameTool && (!record || playing)) throw Error("请先打开结果并暂停在要检查的帧。");
    const camera=JSON.stringify(viewportCommands.scene()), rate=$("rate").value, playback=frames.request;
    if (record && (record.archive || record.case_id!==case_id))
      throw Error("请先打开当前工况的已登记结果，不能替换归档或跨工况的视图。");
    const check=()=>{
      guard();
      if ((state.projectId??null)!==project || (state.caseId??null)!==case_id || state.draft!==draft ||
          (state.result?state.record:null)!==record || frames!==state.resultFrames || state.tab!==tab ||
          (frameTool && (view.selection?.edge!==hit?.edge || view.selection?.i!==hit?.i)) ||
          (!playing && (state.playing || start!==state.frame)) ||
          (playing && frames.request!==playback && (state.playing || state.frame!==frames.length-1)) ||
          camera!==JSON.stringify(viewportCommands.scene()) ||
          rate!==$("rate").value) throw Error("工况、结果或视图已切换，请重新发起请求。");
    };
    const comparison=choice ? choice.tool==="view.comparison" : comparing(request);
    if (comparison && (!record || playing)) throw Error("请先打开基准结果并暂停回放。");
    const roster=comparison ? (view.comparison?.items.slice(1) || []).map(r=>({
      id:r.id,case_id:r.run.case_id,run_id:r.run.run_id,visible:r.visible})) : [];
    const preview=await api(apiPath+"preview",{project,case_id,run_id:record?.run_id??null,request,selection:choice?.selection,
      ...(comparison?{comparison:roster}:{})});
    check();
    let plan=preview;
    if (!plan.values) {
      if (!await confirm({viewCommand:true,outbound:preview.outbound})) return null;
      check();
      plan=await api(apiPath+"interpret",ticket(preview));
    }
    check();
    const ref=plan.run;
    if (frameTool) {
      if (!ref || ref.revision_id!==record.revision_id || ref.run_id!==record.run_id)
        throw Error("当前运行与所读结果不匹配，请重新打开结果。");
      if (frameTool==="select_result") {
        const [kind,index]=plan.values.pick.split(":");
        const frame=frames[start];
        if (tab==="compare" || !(frame.rod?["sample"]:["node","edge"]).includes(kind) ||
            Number(index)>=frame.nodes.length-Number(kind==="edge"))
          throw Error("当前帧没有对应的对象，请核对类型和编号。");
      }
    }
    const source=ref ? "运行 "+ref.run_id+" · 版本 "+short(ref.revision_id) : "当前建模视图";
    const relative=!plan.values.cloud && (plan.values.scale || plan.values.extreme);
    const field=relative && !plan.values.open && view.cloud?.field;
    const bindings=comparison ? ["基准 A · "+source,...roster.map(r=>r.id+" · "+short(r.run_id)+(r.visible?"":"（隐藏）")),
      ...plan.additions.map(r=>r.name+(r.latest?" · 最新成功":"")+" · 运行 "+r.ref.run_id)].join("\n") : source;
    const location=frameTool ? " · 当前帧 "+frames[start].time+" s" : "";
    return {plan,check,frameTool,text:bindings+location+"\n"+(field ? field.label+"（"+field.unit+"） · " : "")+describe(plan.values)};
  }

  function describeFrame(result) {
    const {run,index,frames,time_s,fairlead_N,tip,selection}=result;
    const lines=["运行 "+short(run.run_id)+" · 版本 "+short(run.revision_id)+(result.stale?" · 与当前草稿不同":""),
      "第 "+(index+1)+" / "+frames+" 帧 · "+time_s+" s",
      "缆口张力："+fieldNumber(fairlead_N,"N"),
      "末端坐标 XYZ："+["x","y","z"].map(k=>fieldNumber(tip?.[k],"m")).join("，")];
    if (selection) {
      const label=({node:"节点",edge:"单元",sample:"采样点"})[selection.kind];
      lines.push(label+" #"+selection.index);
      const rows=inspectRows(state.resultFrames[index],{i:selection.index,edge:selection.kind==="edge"});
      for (const [key,value] of Object.entries(rows)) lines.push(key+"："+value);
    }
    return lines.join("\n");
  }

  async function execute({plan,check,frameTool},read) {
    check();
    const {values,run,scale_unit,extreme_kind,additions}=await api(apiPath+"check",ticket(plan));
    check();
    if (frameTool) {
      const args={run_id:run.run_id};
      if (frameTool==="select_result") {
        const [kind,index]=values.pick.split(":");
        Object.assign(args,{kind,index:Number(index)});
      } else if (!values.read_frame) throw Error("当前帧读取凭据不匹配。");
      return describeFrame(await read(frameTool,args));
    }
    if (values.compare) {
      const result=await read("set_viewport",{run_id:run.run_id,revision_id:run.revision_id,
        comparison:{...values,sources:additions}});
      return describe(values)+"\n"+result.comparison;
    }
    const result=await read("set_viewport",{...values,...(scale_unit?{scale_unit}:{}),
      ...(extreme_kind?{extreme_kind}:{}),
      ...(run?{run_id:run.run_id,revision_id:run.revision_id}:{})});
    return describeResult(values,result);
  }

  function describeResult(values,result) {
    const run=result.run_id;
    const scene=result.scene;
    const lines=[describe(values),titles[scene.angle]+" · 缩放 "+fmt(scene.zoom,3)+" 倍"];
    if (run) {
      lines.push("运行 "+short(result.run_id)+" · 版本 "+short(result.revision_id)+(result.stale?" · 与当前草稿不同":""));
      lines.push("第 "+(result.index+1)+" / "+result.frames+" 帧 · 实际 "+result.time_s+" s · "+
        result.rate+" 倍速 · "+(result.playing?"播放中":"已暂停"));
      const info=result.inspection;
      if (info?.label) lines.push(info.label+" · "+({fixed:"固定",run:"全程",frame:"本帧"})[info.scope]+
        "色标 "+fieldNumber(info.low)+" 至 "+fieldNumber(info.high,info.unit));
      if (info?.object) lines.push(info.object+" #"+info.index+
        (Number.isFinite(info.reading)?" · "+info.label+" "+fieldNumber(info.reading,info.unit):""));
      const plot=result.plot;
      if (plot) {
        if (plot.source) {
          lines.push(plot.name+" · "+plot.source+" · "+plot.time);
          if (plot.pair?.every(Number.isFinite))
            lines.push("瞬时缆口张力 "+plot.pair.map(v=>fieldNumber(v,"N")).join(" → "));
          else if (plot.source==="相邻帧") lines.push("仅有相邻保存帧，无法确定瞬时跳变");
          lines.push("保存帧 · "+plot.reading);
        } else {
          lines.push(plot.name+" · "+plot.reading);
          if (plot.first!==undefined) lines.push("当前网格时段："+plot.first+" 至 "+plot.last+" s");
        }
      }
    }
    return lines.join("\n");
  }
  return {matches,prepare,execute,describe,describeResult};
})();
