// Three versions of one private draft. Group linked inputs before proposing any picks.
// Shared by the workbench and the server's validation process.
function draftMergePlan(base, local, server) {
  const docs=[base,local,server], form=!!base.blank;
  if (docs.some(d=>form ? !d.blank : !d.config)) throw Error("建模阶段已变化，请另存本机草稿。");
  const equal=(a,b)=>!changes(a,b).length;
  const record=x=>!!x && typeof x==="object" && !Array.isArray(x);
  const unchanged=values=>values.every(v=>equal(v,values[0]));
  const coupledMaterial=docs.some(d=>d.editor?.material || d.config?.line?.sections);
  const sectional=docs.some(d=>d.config?.line?.sections);
  const linkedGeometry=docs.some(d=>d.centerline || d.editor?.centerline ||
    ["xyz","endpoints"].includes(d.blank?.["geometry.initial.kind"]));
  const hasFiles=docs.some(d=>Object.keys(d.files || {}).length);
  const meshChanged=!form && !unchanged(docs.map(d=>[d.config.geometry,d.config.topology,d.config.model?.element]));
  const points=docs.map(d=>d.editor?.remesh?.bindings || {});
  const independent=new Set();
  const groups=new Map();

  function groupFor(key) {
    key=key.replace(/^sources\./,"");
    if (independent.has(key)) return key;
    if (/^(?:loads(?:\.|$)|editor\.remesh|editor\.centerline|centerline$|geometry(?:\.|$)|boundary\.tow_point\.position)/.test(key)) {
      if (form && !linkedGeometry && ["geometry.line_length","geometry.ds"].includes(key)) return key;
      return "@mesh";
    }
    if (/^(?:editor\.material|line\.sections|line\.materials)/.test(key) ||
        (coupledMaterial && /^(?:line\.|environment\.water\.rho$|model\.imex_axial_nonlinear_enabled)/.test(key)))
      return sectional ? "@mesh" : "@material";
    if (hasFiles && /^(?:files(?:\.|$)|attachment_refs|environment\.seabed(?:\.|$)|boundary\.tow_point\.motion)/.test(key))
      return "@files";
    if (key.startsWith("environment.water.current.")) return "@current";
    if (/^line\.(?:added_mass_enabled|Ca_n|Ca_t)$/.test(key)) return "@added";
    if (/^(?:topology(?:\.|$)|editor\.plan|model(?:\.|$))/.test(key))
      return meshChanged || docs.some(d=>d.editor?.plan) ? "@mesh" : "@model";
    return key;
  }

  // Never transplant by array index alone. The load must be unique at the same
  // station on all three inputs, or explicitly attached to the same endpoint.
  function location(d,type,item,i) {
    if (type==="distributed_forces") return [item.reference,item.s0,item.s1];
    const b=points[d]["loads."+type+"."+i];
    if (b && b.node===item.node && Number.isFinite(b.s)) {
      if (b.kind==="head" || b.kind==="tip") return [b.kind];
      return [b.kind,b.s];
    }
    return !meshChanged && Number.isSafeInteger(item.node) ? ["index",item.node] : null;
  }
  const forces=[];
  // A local point marked as s=2 on a grid where it actually lies at s=1 is
  // not evidence for transferring its force onto the server grid.
  for (const doc of docs) if (doc.editor?.remesh) verifyMeshInfo(doc.config,doc.editor.remesh);
  const placement=docs.map(d=>structuredClone(d.config?.loads));
  for (const type of ["nodal_forces","distributed_forces"]) {
    const lists=placement.map(loads=>loads?.[type] || []);
    if (!lists.every(xs=>Array.isArray(xs) && xs.length===lists[0].length)) continue;
    const field=type==="nodal_forces" ? "force" : "force_per_length";
    const locations=lists.map((xs,d)=>xs.map((x,i)=>JSON.stringify(location(d,type,x,i))));
    const unique=locations.map(ids=>new Set(ids).size===ids.length);
    if (!unique.every(Boolean)) continue;
    for (let i=0;i<lists[0].length;i++) {
      if (locations[0][i]==="null" || !unchanged(locations.map(ids=>ids[i]))) continue;
      const key="loads."+type+"["+i+"]."+field;
      independent.add(key);
      forces.push({type,i,field,key,values:lists.map(xs=>xs[i][field])});
      for (const xs of lists) delete xs[i][field];
    }
  }

  function select(choices,key,values) {
    if (equal(values[1],values[2])) return values[2];
    const id=groupFor(key);
    if (!choices) {
      if (!groups.has(id)) groups.set(id,{id,local:false,server:false});
      const g=groups.get(id);
      g.local ||= !equal(values[0],values[1]);
      g.server ||= !equal(values[0],values[2]);
    }
    return choices?.[id]==="local" ? values[1] : values[2];
  }
  function build(choices) {
    const assign=(obj,key,value)=>{ if (value!==undefined) obj[key]=value; };
    function visit(path,values) {
      if (path==="loads") {
        const loads=structuredClone(select(choices,"loads",placement));
        for (const {type,i,field,key,values} of forces)
          assign(loads[type][i],field,select(choices,key,values));
        return loads;
      }
      if (path!=="line.EA" && values.every(record)) {
        const out={};
        for (const key of new Set(values.flatMap(Object.keys))) {
          if (["__proto__","constructor","prototype"].includes(key)) throw Error("草稿字段无效");
          assign(out,key,visit(path ? path+"."+key : key,values.map(v=>v[key])));
        }
        return out;
      }
      return select(choices,path,values);
    }
    const out={...server,name:select(choices,"name",docs.map(d=>d.name))};
    if (form) {
      out.blank={}; out.sources={};
      for (const key of new Set(docs.flatMap(d=>Object.keys(d.blank)))) {
        const [value,source]=select(choices,key,docs.map(d=>[d.blank[key],d.sources?.[key]]));
        assign(out.blank,key,value);
        assign(out.sources,key,source);
      }
    } else out.config=visit("",docs.map(d=>d.config));
    for (const key of ["editor","centerline","files","attachment_refs"]) delete out[key];
    const editor={};
    for (const key of ["remesh","centerline","material","plan"])
      assign(editor,key,select(choices,"editor."+key,docs.map(d=>d.editor?.[key])));
    if (Object.keys(editor).length) out.editor=editor;
    for (const key of ["centerline","files","attachment_refs"])
      assign(out,key,select(choices,key,docs.map(d=>d[key])));
    return out;
  }
  build(null);
  function apply(choices) {
    if (!record(choices) || Object.keys(choices).length!==groups.size ||
        [...groups.keys()].some(id=>!Object.hasOwn(choices,id) || !["local","server"].includes(choices[id])))
      throw Error("请逐项选择本机或服务器版本。");
    const result=build(choices);
    if (!form) {
      const cfg=result.config;
      if (result.editor?.remesh) verifyMeshInfo(cfg,result.editor.remesh);
      if (!equal(cfg.geometry,server.config.geometry) && canRemesh(cfg) &&
          meshPointLoads(cfg).some(x=>!result.editor?.remesh?.bindings?.[x.key]))
        throw Error("网格改变后缺少节点载荷绑定，请先核对绑定或另存草稿。");
    }
    return result;
  }
  return {groups:[...groups.values()],groupFor,apply};
}
