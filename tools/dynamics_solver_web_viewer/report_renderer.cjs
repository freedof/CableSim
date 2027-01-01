// Run the same offline HTML/curve templates without a DOM. Only fixed source
// files enter the program; request data is supplied separately as plain JSON.
const fs = require("node:fs"), path = require("node:path"), vm = require("node:vm");
const payload=JSON.parse(fs.readFileSync(0,"utf8"));
const read=p=>p ? fs.readFileSync(p,"utf8") : "";
const files=["case_schema","case_adapter","case_fields","case_checks"].map(n=>"../dynamics_solver_contracts/"+n)
  .concat(["editor","result_loader","result_fields","result_profile","result_history","result_events",
    "result_compare","compare_metrics","compare_tables","compare_view","export_curve","report_document"]);
const src=files.map(name=>read(path.join(__dirname,name+".js"))).join("\n;\n");
function build() {
  const {sources,view:options,snapshot,comparison,kind}=payload;
  const view=globalThis.view, {index,tab}=options;
  const items=sources.map(({run,geometry,edges,history,rod,final},i)=>{
    const frames=readFrames(read(geometry),read(edges),read(history),rod,final);
    return comparisonItem(run,frames,options.names[i],comparisonStyles.find(style=>style.id===options.ids[i]));
  });
  const base=items[0], frames=base.frames;
  if (!Number.isInteger(index) || !frames[index]) throw Error("invalid frame");
  const q=options.compare, window=q?.window_s ? comparisonWindow(frames,...q.window_s) : null;
  const {first,last}=window || {first:0,last:frames.length-1};
  if (index<first || index>last) throw Error("frame outside window");
  const start=window?.start ?? frames[0].time, end=window?.end ?? frames.at(-1).time;
  const events=view.events=runEvents(frames,base.run.config);
  const fields=view.fields=resultFields(frames[0].rod);
  view.eventIndex=options.event_index;
  view.eventWindow=options.event_window;
  view.profileKey=options.profile;
  if (options.cloud) {
    const field=fields.find(f=>f.key===options.cloud.key);
    if (field) view.cloud={field,bounds:options.cloud.bounds};
  }
  let m=null;
  if (q) {
    const field=q.mode==="shape" ? {label:"三维距离",unit:"m"} :
      comparisonFields(items,q.mode!=="history").find(f=>f.key===q.quantity);
    m={items,field,window,mode:q.mode,distance:q.distance_m,exact:q.exact,difference:!!options.difference,
      projection:{rows:new Map(comparison.items.map(r=>[r.run_id,r]))}};
  }
  for (const item of items) {
    item.frame=comparisonFrame(item,frames,index,window);
    if (m) {
      const row=m.projection.rows.get(item.run.run_id);
      item.series=row.series;
      item.delta=row.delta;
      item.plot=comparisonDeltaMode(m) ? row.delta : row.series;
    }
  }
  if (tab==="trace") {
    const {i,edge,key}=options.selection;
    if (!Number.isInteger(i) || i<0 || i>=frames[index].nodes.length-Number(edge)) throw Error("invalid selection");
    const hit=view.selection={i,edge,...historyWindow(frames,index)};
    hit.channel=historyChannels(frames,hit,fields).find(c=>c.key===key);
  }
  const data={base,items,tab,index,first,last,start,end,events:events.filter(e=>e.time>=start && e.time<=end),
    comparison:m,cloud:m ? null : view.cloud};
  const curve=data.curve=resultCurve(data);
  data.svg=curveSvg(curve,base);
  if (kind==="html") return reportDocument(data,snapshot);
  return JSON.stringify({csv:data.svg ? curveCsv(curve,base) : null,
    view:{tab,index,start,end,time:frames[index].time,curve:data.svg ? curve.title : null,
      mode:m?.mode,exact:m?.exact,difference:m?.difference}});
}
const context={read,payload,view:{},short:id=>id?.slice(0,8)||"未保存",json:v=>JSON.stringify(v,null,2)};
process.stdout.write(vm.runInNewContext(src+"\n;("+build.toString()+")()",context));
