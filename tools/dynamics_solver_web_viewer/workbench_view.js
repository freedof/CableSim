// Page-only commands use the same camera, layer controls and stored frames as the workbench.
const viewportCommands = (() => {
  const layers = ["nodes","labels","flow","loads","ship","surface","floor","wireframe"];
  const flags = [...layers,"grid","dark","follow","playing","open"];
  const choices = {angle:["iso","xz","xy"], zoom:["in","out","fit"], vessel:["survey","submarine"],
    frame:["first","last"], side:["before","after"]};
  const inspection=["cloud","scale","pick","extreme"];
  const curves=["trace","profile","station_m"];
  const events=["event","event_frame","window_s","overlay"];
  const plots=[...curves,...events];
  const plotting=a=>plots.some(k=>Object.hasOwn(a,k));
  const fields = [...flags,...Object.keys(choices),"time_s","rate","run_id","revision_id",...inspection,...plots,"scale_unit","extreme_kind","comparison"];
  const inspecting=a=>inspection.some(k=>Object.hasOwn(a,k));
  const hasPlayback = a => ["playing","frame","time_s","rate","side"].some(k=>Object.hasOwn(a,k));

  function scene() {
    const m=state.result && view.comparison;
    return {angle:$("angle").value,az:view.az,elev:view.elev,zoom:view.zoom,grid:view.grid,
      comparison:m ? {items:m.items.map(r=>[r.id,r.run.case_id,r.run.run_id,r.run.revision_id,r.visible]),
        mode:m.mode,history:m.historyKey,profile:m.profileKey,distance:m.distance,difference:m.difference,
        exact:m.exact,window:m.window} : null,
      inspection:state.result ? [$("cloudField").value,$("cloudScope").value,view.fixedScale,
        view.selection?.edge,view.selection?.i,view.selection?.epoch,view.selection?.channel?.key,
        view.profileKey,view.eventIndex,view.eventWindow,view.eventOverlay] : null,
      dark:$("viewport").classList.contains("dark"),follow:view.follow,vessel:view.vesselType,
      ...Object.fromEntries(layers.map(k=>[k,view[k]]))};
  }

  function check(a) {
    if ("comparison" in a && (!a.comparison || !a.run_id || !state.result || state.playing || state.record.archive ||
        Object.keys(a).some(k=>!["run_id","revision_id","comparison"].includes(k))))
      throw Error("请暂停播放并打开已登记的基准结果，再单独操作算例对比");
    for (const key of flags)
      if (key in a && typeof a[key]!=="boolean") throw Error("显示和播放开关必须为布尔值");
    for (const [key,options] of Object.entries(choices))
      if (key in a && !options.includes(a[key])) throw Error("不支持的视图选项："+key);
    if ("rate" in a && ![...$("rate").options].some(o=>+o.value===a.rate))
      throw Error("不支持此播放倍速");
    if (a.time_s!==undefined && (!Number.isFinite(a.time_s) || a.frame) || a.side && a.time_s===undefined)
      throw Error("请指定一个有效时刻");
    if (a.follow && a.zoom==="fit") throw Error("适配视窗与跟随不能同时启用");
    if (a.open && (!state.caseId || state.monitor || typeof a.run_id!=="string" || !/^[a-f0-9]{32}$/.test(a.run_id)))
      throw Error("请在当前工况指定一个已完成的运行，不能替换正在监控的任务");
    if (!a.open && (hasPlayback(a) || inspecting(a) || plotting(a) || a.run_id) &&
        (!state.result || !state.record || state.record.run_id!==a.run_id || state.record.status!=="completed"))
      throw Error("请先打开对应的已完成运行");
    if ("extreme_kind" in a && (!a.extreme || !["edge","node","sample"].includes(a.extreme_kind)) ||
        "scale_unit" in a && (!Array.isArray(a.scale) || typeof a.scale_unit!=="string" || !a.scale_unit))
      throw Error("请核对检查对象及色标单位");
    if (!inspecting(a) && !plotting(a)) return;
    if (!a.open && state.tab==="compare") throw Error("请先退出多算例对比，再检查单个运行");
    if ("scale" in a && !validScale(a.scale)) throw Error("无效的色标范围，下限必须小于上限");
    if ("pick" in a && (typeof a.pick!=="string" || !/^(clear|(node|edge|sample):(0|[1-9]\d{0,8}))$/.test(a.pick)))
      throw Error("请指定从 0 起的对象编号");
    if (plotting(a)) {
      const isEvent=events.some(k=>Object.hasOwn(a,k));
      const allowed=isEvent ? events : [...curves,"pick","time_s","frame","side"];
      if (Object.keys(a).some(k=>!["run_id","revision_id","open",...allowed].includes(k)))
        throw Error("请一次只指定一个曲线或事件操作");
      if (!a.open && state.playing) throw Error("请先暂停播放再检查曲线或事件");
      if (isEvent) {
        if (typeof a.event!=="string" || !/^(current|(release|retrieval|payout_start|retrieval_start|stop)(:[1-9]\d{0,8})?)$/.test(a.event) ||
            "event_frame" in a && !["before","after"].includes(a.event_frame) ||
            "window_s" in a && ![.025,.1,.5,1,5].includes(a.window_s) ||
            "overlay" in a && typeof a.overlay!=="boolean") throw Error("收放事件或时间窗口无效");
      } else if (("profile" in a)===("trace" in a) || typeof (a.profile ?? a.trace)!=="string" ||
          !(a.profile || a.trace) || a.pick==="clear" || a.trace==="fairlead" && a.pick ||
          "station_m" in a && (!a.profile || a.pick || !Number.isFinite(a.station_m) || a.station_m<0))
        throw Error("请核对曲线物理量、对象及参考距离");
      return;
    }
    if ("extreme" in a && !["min","max","run_min","run_max"].includes(a.extreme))
      throw Error("极值选项无效");
    if (a.extreme && a.pick || a.playing && (a.extreme || a.pick))
      throw Error("请分开定位和播放操作");
    if (!a.open && state.playing && (a.pick || a.extreme) && !a.frame && a.time_s===undefined)
      throw Error("请先暂停回放或指定检查时刻");
  }

  function inspectionTarget(a,frames,target) {
    const options=a.open ? resultFields(frames[0].rod).map(f=>({...f,range:fieldRange(frames,f)})) : view.fields;
    const key=a.cloud ?? (a.open ? options.find(f=>f.range)?.key : $("cloudField").value);
    const field=options.find(f=>f.key===key && f.range);
    if ("cloud" in a && a.cloud!=="off" && (!field || field.key!==a.cloud)) throw Error("该运行未输出此云图物理量");
    if ((a.extreme || a.scale) && (!field || key==="off")) throw Error("请先选择有数据的云图");
    if (a.scale_unit && a.scale_unit!==field?.unit?.normalize("NFKC"))
      throw Error("色标单位不符，当前物理量单位为 "+field?.unit);
    const limit=a.extreme?.endsWith("max") ? "high" : "low";
    const global=a.extreme?.startsWith("run_");
    if (global) {
      if (target!==null) throw Error("全程极值不能同时限定时刻");
      target=runLimitFrame(frames,field,limit);
      if (!frames[target]) throw Error("该运行未提供全程极值索引");
    }
    return {field,limit,global,target};
  }

  function resolveHit(a,frame,{field,limit,global}) {
    if (a.extreme) {
      if (a.extreme_kind && a.extreme_kind!==(field.edge ? "edge" : frame.rod ? "sample" : "node"))
        throw Error(field.label+"按"+hitName(frame,field)+"输出，无法按指定对象定位");
      const range=global ? field.range : fieldRange([frame],field);
      if (!range) throw Error("当前帧未输出该物理量，无法定位极值");
      return limitHit(frame,field,limit,range[limit]);
    }
    if (!a.pick || a.pick==="clear") return null;
    const {edge,i}=numberedHit(a.pick,frame);
    if (a.cloud && field && field.edge!==edge && state.tab==="profile" && !a.open)
      throw Error("空间分布图的对象类型必须与云图一致");
    return {edge,i};
  }

  function numberedHit(pick,frame) {
    const [kind,number]=pick.split(":"), edge=kind==="edge", i=Number(number);
    if (!!frame.rod!==(kind==="sample")) throw Error(frame.rod ?
      "二次曲线杆只能选择采样点，不能把采样点当成控制节点或单元" : "该结果请选节点或单元");
    if (i>=frame.nodes.length-Number(edge)) throw Error("编号超出当前帧范围，编号从 0 开始");
    return {edge,i};
  }

  function eventTarget(a,frames,run) {
    const list=a.open ? runEvents(frames,run.config) : view.events;
    const [kind,ordinal]=a.event.split(":");
    let event;
    if (kind==="current") {
      if (a.open || state.tab!=="events") throw Error("请先指定要查看的收放事件");
      event=list[view.eventIndex];
    } else {
      const types={release:"out",retrieval:"in"};
      const names={payout_start:["放缆启动","开始放缆"],retrieval_start:["收缆启动","开始收缆"],stop:["停缆"]};
      const matches=list.filter(e=>types[kind] ? e.type===types[kind] : names[kind].includes(e.name));
      if (!ordinal && matches.length>1) throw Error("有多次符合的事件，请指定第几次");
      // The counter may skip numbers: a group of events is not a single release.
      event=ordinal && types[kind] ? matches.find(e=>e.ordinal===+ordinal) : matches[ordinal ? +ordinal-1 : 0];
    }
    if (!event) throw Error("未找到可单独定位的事件，请核对运行和事件次数");
    if (event.first==null && (a.event_frame==="before" || a.overlay)) throw Error("该事件没有前一保存帧");
    const index=a.event_frame==="before" ? event.first :
      kind==="current" && !a.event_frame ? state.frame : event.last;
    return {event,which:list.indexOf(event),index};
  }

  async function prepareCurve(a,frames,index,current) {
    const frame=frames[index];
    const options=a.open ? resultFields(frame.rod).map(f=>({...f,range:fieldRange(frames,f)})) : view.fields;
    let hit=a.pick ? numberedHit(a.pick,frame) : null;
    if (a.profile) {
      const field=options.find(f=>f.key===a.profile && f.range);
      const s=profileStations(frame);
      if (!field || !s || !fieldRange([frame],field)) throw Error("该帧缺少有效的沿缆坐标或所选物理量");
      if (a.station_m!==undefined) {
        if (a.station_m>s.at(-1)) throw Error("参考距离超出当前帧缆长");
        hit={edge:field.edge,i:profileIndex(s,a.station_m,field.edge)};
      }
      if (hit && hit.edge!==field.edge) throw Error("所选对象与沿缆物理量类型不符");
      return {field,hit};
    }
    if (a.trace==="fairlead") {
      if (frames.length<2 || !frames.some(f=>Number.isFinite(f.fairlead))) throw Error("缺少缆口张力时程");
      return {};
    }
    if (!hit && !a.open && view.selection?.epoch===frame.epoch) hit=view.selection;
    if (!hit) throw Error("请指定当前网格的节点、单元或采样点编号");
    const selected=makeSelection(hit,frames,index,options);
    selected.channel=selected.channels.find(c=>c.key===a.trace);
    if (!selected.channel) throw Error("此对象未输出所选时程量，不能用相邻对象代替");
    if (frames[selected.first].time===frames[selected.last].time) throw Error("该网格只有一个输出时刻，无法绘制时程");
    const rows=frames.remote ? await readTraceRows(frames,selected,current) : historyRows(frames,selected);
    if (!rows.some(r=>Number.isFinite(r[1]))) throw Error("该段时程没有有效数据");
    if (frames.remote) selected.trace={key:a.trace,rows};
    return {selected};
  }

  async function applyPlot(a,plot) {
    const frames=state.resultFrames;
    if (plot.event) {
      if ("overlay" in a) view.eventOverlay=a.overlay;
      if ("window_s" in a) view.eventWindow=a.window_s;
      await chooseEvent(plot.which,plot.index);
      if (frames!==state.resultFrames || state.frame!==plot.index) throw Error("事件定位未完成");
      const e=plot.event;
      return {name:eventName(e),source:e.source,time:eventTime(e),pair:e.pair,
        window:view.eventWindow,overlay:view.eventOverlay && e.first!=null,reading:$("eventReading").textContent};
    }
    if (a.profile) {
      await act("tab:profile");
      setCloudField(a.profile);
      if (plot.hit) selectResult(plot.hit);
      return {name:plot.field.label+"沿缆分布",reading:$("profileReading").textContent};
    }
    if (plot.selected) {
      const hit=plot.selected;
      state.tab="trace";
      selectPreparedResult(hit);
      setHistoryChannel(hit,a.trace);
      return {name:hitName(frames[state.frame],hit)+" #"+hit.i+" · "+hit.channel.label+"时程",
        first:frames[hit.first].time,last:frames[hit.last].time,reading:$("historyReading").textContent};
    }
    await act("tab:chart");
    return {name:"缆口张力时程",reading:fieldNumber(frames[state.frame].fairlead,"N")};
  }

  function applyInspection(a,hit) {
    if ("cloud" in a) setCloudField(a.cloud==="off" ? "" : a.cloud);
    if (a.scale) { setCloudScale(a.scale); showFrame(); }
    if (a.pick || a.extreme) selectResult(hit);
    const {field,bounds}=view.cloud || {};
    const frame=state.resultFrames[state.frame];
    const info={key:field?.key,label:field?.label,unit:field?.unit,scope:$("cloudScope").value,
      low:bounds?.low,high:bounds?.high};
    if (hit) {
      info.object=hitName(frame,hit);
      info.index=hit.i;
      if (field && hit.edge===field.edge) info.reading=view.cloud.value(hit.i);
    }
    return info;
  }

  function locate(a, frames, first, last) {
    if (a.frame) return a.frame==="first" ? first : last;
    if (a.time_s===undefined) return null;
    if (!frames[first] || a.time_s<frames[first].time || a.time_s>frames[last].time)
      throw Error("请求时刻超出当前回放范围");
    const index=Math.max(first,Math.min(last,nearestTime(frames.map(f=>[f.time]),a.time_s)));
    let left=index,right=index;
    while (left>first && frames[left-1].time===frames[index].time) left--;
    while (right<last && frames[right+1].time===frames[index].time) right++;
    if (a.side) {
      if (a.time_s!==frames[index].time || left===right)
        throw Error("指定时刻没有同刻前后帧，不能用附近的帧代替");
      return a.side==="before"?left:right;
    }
    if (left!==right) throw Error("最近的保存时刻有多帧，请指定准确时刻及事件前或事件后");
    return index;
  }

  function available(a, config, frame) {
    if (!config) throw Error("请先打开完整的建模工况或结果");
    if (a.surface && route(config)==="dry") throw Error("当前工况没有水面");
    if (a.floor && sea(config)==="none") throw Error("当前工况没有启用海床");
    if (a.flow && !(vec(val(config,water+".velocity")).length()>0)) throw Error("当前工况没有非零来流");
    if (a.loads && (frame || !view.sources.length)) throw Error("仅在有外载荷的建模视图显示载荷");
    if ((a.ship || a.wireframe || a.vessel) && !(frame ? frame.platform : motion(config)==="platform-pose"))
      throw Error("当前画面没有平台位姿，不能显示船体");
    if ((a.vessel || a.wireframe) && !(a.ship ?? view.ship)) throw Error("请先显示船体");
  }

  async function update(a) {
    const cid=state.caseId, original=state.resultFrames, before=JSON.stringify(scene());
    const tab=state.tab, start=state.frame;
    const run=a.open ? await WorkbenchClient.query("get_run",{case_id:cid,run_id:a.run_id}) :
      state.result ? state.record : null;
    if (run && (run.status!=="completed" || a.open && (run.case_id!==cid || run.run_id!==a.run_id)
        || a.revision_id && a.revision_id!==run.revision_id))
      throw Error("指定运行已变化或未完成");
    // Resolve all requested data before replacing the current view. No draft or run writes.
    const frames=a.open ? await loadRunFrames(run) : original;
    if (a.comparison) {
      const current=()=>state.result && !state.playing && run===state.record && state.caseId===cid &&
        state.resultFrames===original && state.tab===tab && state.frame===start && JSON.stringify(scene())===before;
      const comparison=await applyComparison(a.comparison,current,locate);
      return {scene:scene(),run_id:run.run_id,revision_id:run.revision_id,comparison};
    }
    const range=!a.open && state.tab==="compare" ? view.comparison?.window : null;
    const first=range?.first ?? 0, last=range?.last ?? frames.length-1;
    let target=locate(a,frames,first,last);
    const isPlot=plotting(a);
    const inspect=!isPlot && inspecting(a) && inspectionTarget(a,frames,target);
    if (inspect) target=inspect.target;
    if (a.playing && first>=last) throw Error("播放至少需要两帧");
    const event=a.event && eventTarget(a,frames,run);
    const index=event?.index ?? target ?? (a.open ? last : state.frame);
    available(a,run ? run.config : state.draft,run && frames[index]);
    if (event) await Promise.all([event.index,event.event.first,event.event.last]
      .filter(i=>i!=null).map(i=>frameWindow(frames,i)));
    else if (target!==null) await (a.open ? frameWindow(frames,index) : requiredWindows(index));
    const current=()=>state.caseId===cid && state.resultFrames===original && JSON.stringify(scene())===before &&
      (!(inspect || isPlot) || tab===state.tab && start===state.frame && (!isPlot || !state.playing));
    const plot=event || isPlot && await prepareCurve(a,frames,index,current);
    if (!current()) throw Error("读取期间工况或视图已变化，请重试");
    const hit=inspect && resolveHit(a,frames[index],inspect);
    if (a.open) await loadRecord(run,frames);
    if (target!==null) {
      await seekResult(index);
      if (frames!==state.resultFrames || state.frame!==index) throw Error("回放定位未完成");
    }
    if (a.angle) setAngle(a.angle);
    if (a.follow!==undefined && a.follow!==view.follow) followFairlead(a.follow);
    if (a.zoom) await act(a.zoom);
    if (a.dark!==undefined && a.dark!==$("viewport").classList.contains("dark")) await act("theme");
    if (a.grid!==undefined && a.grid!==view.grid) await act("grid");
    for (const key of layers) if (key in a) setSceneLayer(key,a[key]);
    if (a.vessel) setSceneLayer("vesselType",a.vessel);
    if (a.rate!==undefined) $("rate").value=String(a.rate);
    if (a.playing!==undefined && a.playing!==!!state.playing) play();
    const inspection=inspect && applyInspection(a,hit);
    const curve=plot && await applyPlot(a,plot);
    draw();
    const result={scene:scene()};
    if (inspection) result.inspection=inspection;
    if (curve) result.plot=curve;
    if (run) Object.assign(result,{run_id:run.run_id,revision_id:run.revision_id,
      index:state.frame,frames:frames.length,time_s:frames[state.frame].time,
      playing:!!state.playing,rate:+$("rate").value,stale:state.loadedResultMeta.stale});
    return result;
  }

  function apply(a) {
    check(a);
    return a.open ? locked(()=>update(a)) : update(a);
  }
  return {fields,scene,apply,check,locate,prepareCurve};
})();
