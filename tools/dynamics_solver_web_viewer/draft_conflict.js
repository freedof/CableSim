// Compare applied inputs, never operator credentials, local paths or raw attachment text.
const draftConflict = (() => {
  const t = (zh,en) => document.documentElement.lang==="en" ? en : zh;
  const equal = (a,b) => !changes(a,b).length;
  function label(path) {
    if (path==="name") return t("草稿名称","Draft name");
    if (path==="kind") return t("建模阶段","Stage");
    if (path==="centerline") return t("原始缆形","Centerline");
    if (path.startsWith("files.")) return t("附件 · ","File · ")+path.slice(6);
    if (path.startsWith("sources.")) return t("来源 · ","Source · ")+label(path.slice(8));
    const binding=path.match(/^editor\.remesh\.bindings\.loads\.(\w+)\.(\d+)$/);
    if (binding && Object.hasOwn(loadNames,binding[1]))
      return uiText(loadNames[binding[1]])+" #"+(Number(binding[2])+1)+t(" · 绑定"," · Binding");
    const special = {"editor.material":t("材料定义","Material"),"editor.centerline":t("工程几何","Geometry"),
      "editor.remesh.policy":t("网格划分","Mesh policy"),"editor.plan":t("收放缆时序","Payout schedule"),
      "line.sections":t("材料分区","Sections"),"line.materials":t("分段材料","Section materials"),
      "geometry.initial.points":t("缆形坐标","Centerline points")};
    if (Object.hasOwn(special,path)) return special[path];
    const index=path.match(/\[(\d+)\]/);
    const field=path.replace(/\[\d+\]/g,"[]");
    if (Object.hasOwn(fields,field)) {
      const [name,unit]=fields[field];
      return uiText(name)+(index ? " #"+(Number(index[1])+1) : "")+(unit?" · "+unit:"");
    }
    return path;
  }
  function flatten(doc) {
    const map = new Map([["name",doc.name],["kind",doc.blank ? t("空白表单","Form") : t("模型","Model")]]);
    function visit(path,value) {
      if (Array.isArray(value) && /^loads\.[a-z_]+$/.test(path)) {
        value.forEach((item,i)=>visit(path+"["+i+"]",item));
      } else if (value && typeof value==="object" && !Array.isArray(value) && path!=="line.EA") {
        for (const [key,v] of Object.entries(value)) visit(path ? path+"."+key : key,v);
      } else map.set(path,value);
    }
    if (doc.blank) {
      for (const [key,v] of Object.entries(doc.blank)) map.set(key,v);
      for (const [key,v] of Object.entries(doc.sources||{})) map.set("sources."+key,v);
    } else visit("",doc.config);
    for (const [key,value] of Object.entries(doc.editor||{})) {
      if (key==="remesh" && value) {
        map.set("editor.remesh.policy",value.policy);
        for (const [load,binding] of Object.entries(value.bindings||{})) map.set("editor.remesh.bindings."+load,binding);
      } else if (value!=null) map.set("editor."+key,value);
    }
    if (doc.centerline) map.set("centerline",doc.centerline);
    for (const [name,data] of Object.entries(doc.files||{})) map.set("files."+name,{data,ref:doc.attachment_refs?.[name]});
    return map;
  }
  function value(path,v,index) {
    if (v===undefined || v===null) return t("未设置","Unset");
    if (path.startsWith("sources.")) {
      const names={user:t("手动填写","Manual"),default:t("默认值","Default"),
        file:t("导入文件","Import"),resource:t("工程资源","Project library")};
      if (Object.hasOwn(names,v)) return names[v];
    }
    if (typeof v==="boolean") return v ? t("开启","On") : t("关闭","Off");
    if (typeof v!=="object") return String(v);
    // Rows with different bytes but the same filename must be visually distinct.
    const variant = " · "+String.fromCharCode(65+index);
    if (path.startsWith("files.")) return (v.ref ? "v"+v.ref.version : t("原件","File"))+variant;
    if (path==="centerline") return v.name+variant;
    if (path==="editor.centerline") return v.name+" · v"+v.version+variant;
    if (path==="editor.material") return MaterialEditor.label(v)+variant;
    if (path.startsWith("editor.remesh.bindings.") && Object.hasOwn(bindingNames,v.kind))
      return uiText(bindingNames[v.kind])+" #"+v.node+" · s = "+v.s+" m";
    if (Array.isArray(v) && v.length>6) return v.length+t(" 项"," items")+variant;
    const text=JSON.stringify(v);
    if (text.length>96) return text.slice(0,92)+"…"+variant;
    return text;
  }
  function rows(docs) {
    const maps = docs.map(flatten), keys = new Set(maps.flatMap(m=>[...m.keys()]));
    const result=[];
    for (const key of keys) {
      if (key.startsWith("sources.")) {
        const field=key.slice(8);
        if (maps.some(m=>!equal(m.get(field),maps[0].get(field)))) continue;
      }
      const values = maps.map(m=>m.get(key));
      const mine=!equal(values[0],values[1]), theirs=!equal(values[0],values[2]);
      if (!mine && !theirs) continue;
      const side = !mine ? "remote" : !theirs ? "local" : equal(values[1],values[2]) ? "same" : "both";
      result.push({key,side,values:values.map(v=>value(key,v,values.findIndex(other=>equal(other,v))))});
    }
    return result.sort((a,b)=>Number(b.side==="both")-Number(a.side==="both"));
  }
  function render(base,local,server,seq,head,buttons) {
    const diff=rows([base,local,server]);
    const tags={both:t("双方不同","Conflict"),same:t("双方相同","Same change"),
      local:t("仅本机","Local only"),remote:t("仅服务器","Server only")};
    const header=[t("参数","Parameter"),t("共同版本","Base")+" #"+seq,t("本机","Local"),t("服务器","Server")+" #"+head.seq];
    const body=diff.map(({key,side,values})=>'<tr class="'+side+'" data-diff="'+esc(key)+'"><th scope="row">'+
      esc(label(key))+'<small>'+tags[side]+'</small></th>'+values.map((v,i)=>'<td data-col="'+esc(header[i+1])+'">'+esc(v)+'</td>').join("")+'</tr>').join("");
    const status=head.state==="trashed" ? t("服务器草稿已移入回收站。","The server draft is in the trash.") :
      head.base_changed ? t("正式工况基版已变化。下表仅对比个人草稿。","The saved revision changed. Only drafts are compared here.") :
      t("未覆盖任何一方的修改。","Neither side was overwritten.");
    return '<div class="draftCompare" data-seq="'+head.seq+'"><div class="draftSummary"><strong>'+esc(local.name)+'</strong><span>'+
      esc(status)+'</span></div><div class="draftStale" role="status" hidden></div><div class="draftDiffScroll">'+(diff.length ?
      '<table><thead><tr>'+header.map(h=>'<th scope="col">'+esc(h)+'</th>').join("")+'</tr></thead><tbody>'+body+
      '</tbody></table>' : note(t("当前没有参数差异。","No parameter differences.")))+
      '</div><div class="actions">'+buttons+'</div></div>';
  }
  return {rows,render,label};
})();
