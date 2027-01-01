// Snapshot exactly the applied resources. File objects are recreated from private bytes, never OS paths.
const draftResources = (() => {
  async function capture(snapshot) {
    requireEditable(state.savedEditor || {});
    const blank=state.modeling, source=blank ? blank.centerline : state.geometryRef;
    const editor={};
    const material=MaterialEditor.snapshot(blank ? MaterialEditor.blankConfig() : state.draft,
      state.materialRecipe,state.materialSource,state.materialCsv);
    if (material) editor.material=material;
    if (!blank) {
      if (state.plan) editor.plan=state.plan;
      if (state.remesh) editor.remesh=state.remesh;
      if (source && !source.file) editor.centerline=source;
      const files={};
      for (const k of fileKeys(state.draft)) {
        const path=fileName(state.draft,k);
        if (!Object.hasOwn(state.files,path)) throw Error("请补齐附件："+path);
        files[path]=state.files[path];
      }
      if (Object.keys(files).length) snapshot.files=files;
    }
    if (Object.keys(editor).length) snapshot.editor=editor;
    if (source?.file) {
      const pending={name:source.name};
      if (blank && source.resource) pending.resource=geometryBinding(source.resource);
      if (!blank) {
        pending.transform=source.transform;
        if (source.base) pending.base=geometryBinding(source.base);
      }
      pending.data=encode(new Uint8Array(await source.file.arrayBuffer()));
      snapshot.centerline=pending;
    }
  }
  async function restore(content) {
    const {centerline:line,editor={}}=content;
    const material=editor.material;
    const data={
      materialRecipe:material?.recipe || null,materialSource:material?.source || null,
      materialCsv:MaterialEditor.csvOf(material),remesh:editor.remesh || null,
      plan:editor.plan || null,geometryRef:editor.centerline || null,
    };
    if (content.blank) data.modeling={values:content.blank,sources:content.sources || {}};
    if (line) {
      const file=new File([decode(line.data)],line.name,{type:"text/plain"});
      if (content.blank) {
        data.modeling.centerline=await Centerline.read(file);
        if (line.resource) data.modeling.centerline.resource=line.resource;
      } else {
        data.geometryRef={name:line.name,file,transform:line.transform};
        if (line.base) data.geometryRef.base=line.base;
      }
    }
    return data;
  }
  return {capture,restore};
})();
