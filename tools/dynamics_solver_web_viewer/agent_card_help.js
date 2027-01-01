// A card question never enters a planning turn, a guide resolver or a decision handler.
const cardHelp = (() => {
  const panel=$("cardHelp"), input=$("cardQuestion"), replies=$("cardReplies"), toggle=$("cardHelpToggle");
  const main=panel.parentElement, reference=$("cardReference"), explain=$("cardExplain");
  let current, online=false;

  function close(card) {
    if (!current || current.card!==card) return;
    current=null;
    panel.hidden=$("cardModes").hidden=true;
    reference.hidden=true;
    reference.textContent="";
    input.value="";
    replies.replaceChildren();
    replies.hidden=$("cardCollapse").hidden=true;
  }
  function open(card,topic,fields=[],reply=false) {
    if (current?.card===card) {
      current.fields=fields;
      showReference();
      return;
    }
    if (current) close(current.card);
    current={card,topic,fields,history:[],busy:false,reply};
    const host=card===$("ocReview") ? card.parentElement : main;
    if (panel.parentElement!==host) host.append(panel);
    $("cardModes").hidden=!reply || !online;
    selectMode(!reply);
    input.placeholder="输入问题，不会修改这张卡片…";
    refresh();
  }
  function selectMode(ask) {
    panel.hidden=!ask;
    toggle.setAttribute("aria-pressed",String(ask));
    $("cardFill").setAttribute("aria-pressed",String(!ask));
    $("cardComposer").hidden=!online;
    $("cardHelpTitle").textContent=online?(current.reply?"卡片答疑":"向助手提问"):"本地参数说明";
    showReference();
  }
  toggle.onclick=()=>{ selectMode(true); input.focus(); };
  $("cardFill").onclick=()=>{ selectMode(false); $("agentInput").focus(); };

  // Whitelist field identifiers only. Never scrape card text, option values or user inputs.
  const selector="[data-guide],[data-solid]";
  const path=node=>node.dataset.guide || "solid."+node.dataset.solid;
  const visible=c=>[...c.card.querySelectorAll(selector)].filter(node=>node.getClientRects().length);
  function describe(key) {
    if (!key || typeof key!=="string") return "";
    const [label,unit,,rule]=info(key);
    const meaning=MaterialEditor.fieldHelp(key);
    if (key.startsWith("solid.")) return meaning || "";
    if (!meaning && !rule) return "";
    return [label+(unit?" · "+unit:""),meaning || rule].join("\n");
  }
  // Only scroll the form, never the conversation or the page hosting it.
  function keepFieldVisible() {
    const node=current?.control;
    if (!node?.getClientRects().length || (!panel.contains(document.activeElement) && node!==document.activeElement)) return;
    const log=$("agentLog"), frame=log.getBoundingClientRect(), field=node.getBoundingClientRect();
    if (field.bottom>frame.bottom-10) log.scrollTop+=field.bottom-frame.bottom+10;
    else if (field.top<frame.top+10) log.scrollTop+=field.top-frame.top-10;
  }
  new ResizeObserver(keepFieldVisible).observe($("agentLog"));
  function showReference(expanded=!reference.hidden) {
    const c=current;
    const field=visible(c).find(node=>path(node)===c.field);
    const keys=field?[c.field]:[...new Set(c.fields)];
    const text=keys.map(describe).filter(Boolean).join("\n\n");
    $("cardTopic").textContent=field?.getAttribute("aria-label") || c.topic;
    explain.hidden=!online || !text;
    reference.textContent=text;
    reference.hidden=!text || (online && !expanded);
    explain.setAttribute("aria-expanded",String(!reference.hidden));
    if (!online) panel.hidden=!text;
  }
  explain.onclick=()=>{ showReference(reference.hidden); keepFieldVisible(); };
  $("agentDecision").addEventListener("focusin",e=>{
    if (current?.card!==$("agentDecision") || !e.target.matches(selector)) return;
    current.field=path(e.target);
    current.control=e.target;
    showReference();
    keepFieldVisible();
    input.placeholder="这个参数是什么意思？";
  });
  function expand(expanded) {
    replies.hidden=!expanded;
    const button=$("cardCollapse");
    button.hidden=false;
    button.setAttribute("aria-expanded",String(expanded));
    button.title=expanded?"收起回答":"展开回答";
    button.setAttribute("aria-label",button.title);
    if (expanded) replies.scrollTop=replies.scrollHeight;
  }
  $("cardCollapse").onclick=()=>expand(replies.hidden);
  function message(text,cls) {
    const node=document.createElement("p");
    node.textContent=text;
    node.className=cls;
    replies.append(node);
    return node;
  }
  function refresh() {
    $("cardAsk").disabled=!online || !current || current.busy || !input.value.trim();
  }
  async function ask() {
    const c=current,question=input.value.trim();
    if (!online || !c || c.busy || panel.hidden || c.card.hidden || !question) return;
    const controls=visible(c);
    if (c.field && !controls.some(node=>path(node)===c.field)) {
      c.field=c.control=null;
      showReference(false);
    }
    const focus=controls.some(node=>path(node)===c.field)?c.field:"";
    const fields=[...new Set([...c.fields,...controls.map(path)])].filter(k=>
      typeof k==="string" && /^[a-zA-Z][\w.\[\]-]{0,99}$/.test(k)).slice(0,24);
    const body={topic:c.topic,focus,fields,question,history:c.history};
    if (document.documentElement.lang==="en") body.language="en";
    const local=focus ? describe(focus) : fields.length===1 ? describe(fields[0]) : "";
    input.value="";
    c.busy=true;
    refresh();
    const questionLine=message((focus?$("cardTopic").textContent+" · ":"")+question,"cardUser");
    const answer=message("正在查阅参数说明…","cardWaiting");
    expand(true);
    keepFieldVisible();
    try {
      const result=await api("agent/card-help",body);
      if (current!==c) return;
      answer.textContent=result.answer;
      answer.className="";
      c.history=[...c.history,{question,answer:result.answer}].slice(-3);
      input.placeholder="继续追问…";
    } catch (error) {
      if (current!==c) return;
      answer.textContent=error.message || "答疑暂时不可用，卡片仍可继续填写。";
      answer.className="failed";
      if (local && reference.hidden) message("本地参数说明 · "+local,"cardNote");
      if (!input.value) input.value=question;
    } finally {
      if (current===c) {
        c.busy=false;
        refresh();
        if (!replies.hidden && !panel.hidden)
          replies.scrollTop+=questionLine.getBoundingClientRect().top-replies.getBoundingClientRect().top-5;
      }
    }
  }
  input.oninput=refresh;
  input.onkeydown=e=>{
    if (e.key==="Enter" && !e.shiftKey && !e.isComposing && e.keyCode!==229) {
      e.preventDefault();
      e.stopPropagation();
      ask();
    }
  };
  $("cardAsk").onclick=ask;
  return {open,close,configure(value) {
    online=!!value;
    if (!current) return;
    $("cardModes").hidden=!current.reply || !online;
    selectMode(!current.reply || (online && !panel.hidden));
    refresh();
  }};
})();
