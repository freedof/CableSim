// The stream invalidates a read-only view. Only an HTTP snapshot can enable actions.
function connectWorkbenchEvents(url, stream, after, handlers) {
  let cursor = after, stopped = false, controller, timer, deadline, failures = 0;
  function stop() {
    stopped = true;
    controller?.abort();
    clearTimeout(timer);
    clearTimeout(deadline);
  }
  function reset() { stop(); handlers.reset(); }
  function denied() { stop(); handlers.denied(); }
  function watchdog() {
    clearTimeout(deadline);
    deadline = setTimeout(() => controller.abort(), 14000);
  }
  async function read() {
    controller = new AbortController();
    const headers = {Accept:"text/event-stream","X-Workbench-Live":"1",
      ...(typeof WorkbenchClient === "undefined" ? {} : WorkbenchClient.sessionHeaders?.())};
    if (failures && stream) headers["Last-Event-ID"] = String(cursor);
    watchdog();
    try {
      const res = await fetch(url + (stream ? "?after="+cursor : ""), {headers, signal:controller.signal, cache:"no-store"});
      if (stopped) return;
      if ([401,403,404].includes(res.status)) return denied();
      if (!res.ok || !res.headers.get("content-type")?.startsWith("text/event-stream")) throw Error("SSE");
      const reader = res.body.getReader(), decoder = new TextDecoder();
      let buffer = "";
      while (!stopped) {
        const {done,value} = await reader.read();
        if (stopped) return;
        if (done) throw Error("EOF");
        watchdog();
        buffer = (buffer + decoder.decode(value,{stream:true})).replaceAll("\r\n","\n");
        if (buffer.length > 1024*1024) return reset();
        let end;
        while ((end = buffer.indexOf("\n\n")) !== -1) {
          const lines = buffer.slice(0,end).split("\n");
          buffer = buffer.slice(end+2);
          const field = k => lines.find(line=>line.startsWith(k+":"))?.slice(k.length+1).trim();
          const type = field("event");
          if (!type) {
            if (lines.includes(": keepalive")) failures = 0;
            continue;
          }
          if (type === "access_revoked") return denied();
          if (type === "reset_required") return reset();
          if (type === "live") { handlers.change(); continue; }
          const event = JSON.parse(field("data"));
          if (!stream && type==="snapshot") {
            handlers.change(event);
            failures=0;
            if (!inFlight(event)) return;
            continue;
          }
          if (event.v !== 1 || event.stream_id !== stream || event.event !== type ||
              !Number.isSafeInteger(event.seq) || field("id") !== String(event.seq)) return reset();
          if (event.seq <= cursor) continue;
          if (event.seq !== cursor+1 && !(handlers.latestOnly && type==="draft.changed")) return reset();
          handlers.change(event);
          cursor = event.seq;
          failures = 0;
        }
      }
    } catch {
      if (stopped) return;
      controller.abort();
      clearTimeout(deadline);
      if (++failures >= 3) {
        stop();
        handlers.fallback();
      } else {
        timer = setTimeout(read, 400 * 2**(failures-1));
      }
    }
  }
  read();
  return stop;
}

// Detail view, single-run and batch monitors share one transport per task.
const workbenchStreams=new Map();
function listenWorkbenchEvents(url,stream,after,handlers) {
  const key=stream || url;
  let channel=workbenchStreams.get(key);
  if (!channel) {
    channel={observers:new Set(),cursor:after};
    workbenchStreams.set(key,channel);
    function emit(name,payload) {
      if (name!=="change") workbenchStreams.delete(key);
      if (payload?.seq) channel.cursor=payload.seq;
      for (const subscriber of [...channel.observers]) subscriber[name](payload);
    }
    channel.stop=connectWorkbenchEvents(url,stream,after,{
      change:data=>emit("change",data),reset:()=>emit("reset"),
      denied:()=>emit("denied"),fallback:()=>emit("fallback"),
    });
  }
  channel.observers.add(handlers);
  if (stream && after<channel.cursor) queueMicrotask(()=>{
    if (channel.observers.has(handlers)) handlers.change();
  });
  return ()=>{
    channel.observers.delete(handlers);
    if (channel.observers.size===0) {
      channel.stop();
      if (workbenchStreams.get(key)===channel) workbenchStreams.delete(key);
    }
  };
}

// Events only wake readers. A lost connection never repeats a submit/cancel.
function monitorFeed(taskId,path) {
  let stop, wake, pending=false, latest, denied=false, closed=false, fallbackUntil=0;
  const signal=data=>{
    pending=true;
    latest=taskId ? undefined : data;
    wake?.();
  };
  const reset=()=>{ stop?.(); stop=null; signal(); };
  async function next(retry=false) {
    if (denied) throw Error("无权继续读取任务");
    if (retry) await new Promise(resolve=>setTimeout(resolve,1200));
    if (closed) return;
    if (!stop && Date.now()>=fallbackUntil) {
      const task=taskId ? await api("tasks/"+taskId) : null;
      if (closed) return;
      if (task && !task.stream_id) fallbackUntil=Date.now()+15000;
      else {
        stop=listenWorkbenchEvents("/api/v2/"+(task ? "tasks/"+taskId+"/events" : path),
          task?.stream_id,task?.cursor,{
            change:signal, reset, denied(){denied=true;reset();},
            fallback(){fallbackUntil=Date.now()+15000;reset();},
          });
        if (task) signal(); // close the snapshot/subscribe race, including a completed job
      }
    }
    if (!pending) await new Promise(resolve=>{
      const timer=setTimeout(resolve,stop ? 12000 : 1000);
      wake=()=>{clearTimeout(timer);resolve();};
    });
    wake=null;
    pending=false;
    if (denied) throw Error("无权继续读取任务");
    const data=latest;
    latest=null;
    return data;
  }
  return {next,get denied(){return denied;},close(){closed=true;stop?.();wake?.();}};
}
