// Translate the presentation layer, not the shared schema, solver input or approval payloads.
const workbenchLanguage = (() => {
  const key="cable.workbench.language";
  const supported=["zh-CN","en"];
  const attrs=["title","aria-label","placeholder","data-short","alt"];
  const skip="script,style,pre,code,[translate=no],.ocUser,.cardUser,[contenteditable=true]";
  const buttons=document.querySelectorAll("[data-language-toggle]");
  const originals=new WeakMap();
  const en=()=>document.documentElement.lang==="en";

  function knownNames(){
    const isDefault=state.origin==="template" && !state.caseId && Object.values(templateNames).includes(state.name);
    return new Set([state.origin!=="workspace" && !isDefault && state.name, currentAccount?.display_name,
      ...projectNames.values(), ...(state.projectCases||[]).map(c=>c.name)]
      .filter(v=>typeof v==="string" && /[\u3400-\u9fff]/.test(v)));
  }
  function localize(s,names) {
    if(!s || !/[\u3400-\u9fff]/.test(s)) return s;
    if(names.has(s.trim())) return s;
    // Preserve untrusted identifiers exactly, including any punctuation in a name.
    const keep=[...names].filter(v=>s.includes(v)).sort((a,b)=>b.length-a.length);
    if(!keep.length) return english(s);
    const parts=keep.map(v=>v.replace(/[.*+?^$()|[\]\\]/g,"\\$&"));
    return s.split(new RegExp("("+parts.join("|")+")","g"))
      .map((p,i)=>i%2?p:english(p)).join("");
  }
  function update(node,attr,names,enabled) {
    const value=attr ? node.getAttribute(attr) : node.data;
    if(value==null) return;
    let source=originals.get(node);
    if(!enabled) {
      const prior=source?.get(attr);
      if(prior && prior.output===value) {
        if(attr) node.setAttribute(attr,prior.input);
        else node.data=prior.input;
      }
      return;
    }
    const element=attr ? node : node.parentElement;
    const fixedControl=element.closest("header button:not(#project),#loginForm,.tail");
    const output=fixedControl ? english(value) : localize(value,names);
    if(output===value) return;
    if(!source) originals.set(node,source=new Map());
    source.set(attr,{input:value,output});
    if(attr) node.setAttribute(attr,output);
    else node.data=output;
  }
  function visit(root,names,enabled=true) {
    if(root.nodeType===Node.TEXT_NODE) {
      if(root.parentElement && !root.parentElement.closest(skip+",textarea")) update(root,"",names,enabled);
    } else if(root.nodeType===Node.ELEMENT_NODE && !root.closest(skip)) {
      for (const attr of attrs) if(root.hasAttribute(attr)) update(root,attr,names,enabled);
      for(const child of root.childNodes) visit(child,names,enabled);
    }
  }
  // Renderer updates replace individual controls and chart labels between animation frames.
  const observer=new MutationObserver(records=>{
    const names=knownNames();
    for(const r of records) {
      if(!r.target.isConnected) continue;
      if(r.type==="attributes") {
        if(!r.target.closest(skip)) update(r.target,r.attributeName,names,true);
      } else if(r.type==="characterData") visit(r.target,names);
      else for(const node of r.addedNodes) if(node.isConnected) visit(node,names);
    }
    observer.takeRecords();
  });
  function set(language) {
    observer.disconnect();
    document.documentElement.lang=language;
    const enabled=en();
    visit(document.documentElement,enabled && !document.body.inert ? knownNames() : new Set(),enabled);
    if(document.getElementById("signIn").open)
      document.getElementById("loginBrand").replaceChildren(...Array.from(
        document.querySelector("header .brand").childNodes,n=>n.cloneNode(true)));
    for(const button of buttons) {
      button.textContent=enabled ? "中文" : "English";
      button.title=enabled ? "切换到中文" : "Switch to English";
      button.setAttribute("aria-label",button.title);
    }
    if(enabled) observer.observe(document.documentElement,{childList:true,characterData:true,
      attributes:true,attributeFilter:attrs,subtree:true});
    try { localStorage.setItem(key,language); } catch { /* Private browsing may disable storage. */ }
  }
  let language=new URLSearchParams(location.search).get("lang");
  if(!supported.includes(language)) {
    try { language=localStorage.getItem(key); } catch { /* Use the default language. */ }
  }
  set(supported.includes(language) ? language : "zh-CN");
  for (const button of buttons) button.addEventListener("click",()=>{
    set(en() ? "zh-CN" : "en");
    const url=new URL(location.href);
    if(url.searchParams.has("lang")) {
      url.searchParams.set("lang",document.documentElement.lang);
      history.replaceState(history.state,"",url);
    }
    if(!document.body.inert) draw();
  });
  function report(markup,items) {
    if(!en()) return markup;
    const doc=new DOMParser().parseFromString(markup,"text/html");
    doc.documentElement.lang="en";
    visit(doc.documentElement,new Set(items.map(item=>item.name).filter(Boolean)));
    return "<!doctype html>"+doc.documentElement.outerHTML;
  }
  return {report};
})();
