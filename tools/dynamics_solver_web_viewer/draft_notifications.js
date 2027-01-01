// Invalidation only. A reconnect or a missed burst needs just the newest private sequence.
function watchDraft(path, row, handlers) {
  let stopped = false, timer, cursor = row.seq, disconnect;
  const endpoint = path+"/"+row.draft_id+"/events";
  function change(event) {
    if (!stopped && event?.event==="draft.changed" && event.stream_id===row.draft_id &&
        Number.isSafeInteger(event.seq) && event.seq>cursor) {
      cursor = event.seq;
      handlers.change(cursor);
    }
  }
  function stop() {
    stopped = true;
    clearTimeout(timer);
    disconnect?.();
  }
  function denied() {
    if (stopped) return;
    stop();
    handlers.denied();
  }
  async function poll() {
    if (stopped) return;
    try {
      const page = await api(endpoint+"?after="+cursor);
      if (stopped) return;
      if (page.reset_required) {
        stop();
        handlers.reset();
        return;
      }
      for (const event of page.items) change(event);
    } catch (error) {
      if ([401,403,404].includes(error.httpStatus)) return denied();
    }
    if (!stopped) timer = setTimeout(poll,5000);
  }
  disconnect = connectWorkbenchEvents(WorkbenchClient.baseUrl+"/api/v2/"+endpoint,row.draft_id,cursor,
    {latestOnly:true,change,denied,reset:poll,fallback:poll});
  return stop;
}
