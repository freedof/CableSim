function openModelSettings(personal) {
  return safe(async () => {
    const path = personal ? "agent/my-model" : "agent/admin-model";
    const settings = await api(path);
    editModel(settings, async () => {
      try {
        await refreshAssistantRuntime();
        toast("配置已更新，其他已打开的页面请刷新", true);
      } catch {
        toast("设置已保存，请刷新页面查看当前模型");
      }
    }, path);
  });
}

// Never populate the password field. Only the server can reuse a key for its exact endpoint.
function editModel(settings, onSave, path = "") {
  const dialog = $("modelDialog"), form = $("modelForm"), key = $("modelKey");
  const url = $("modelUrl"), name = $("modelName"), reuse = $("reuseKey"), feedback = $("modelFeedback");
  const test = $("modelTest"), save = $("modelSave"), reset = $("modelReset");
  const managed = !!path, personal = settings.personal;
  let busy = false, verified = false, expiry;
  $("modelTitle").textContent = !managed ? "模型配置" : personal ? "我的模型" : "工作区默认模型";
  $("modelSaveText").textContent = managed ? "保存并启用" : "应用配置";
  $("modelTemporary").hidden = managed;
  for (const id of ["modelScope","modelNotice"]) $(id).hidden = !managed;
  reset.hidden = !personal || settings.source === "empty";
  if (managed) {
    const sources = {
      empty: personal ? "未设置个人模型，沿用工作区设置" : "工作区尚未配置模型",
      saved: personal ? "已保存 · 仅当前账号使用" : "已保存 · 供未配置个人模型的账号使用",
      environment: "来自服务启动参数，保存后以此处为准",
      unavailable: "配置无法读取，已暂停使用，请重新配置"
    };
    $("modelScope").textContent = settings.disabled ? "服务器已停用助手" : sources[settings.source];
  }
  url.value = settings.url || "";
  name.value = settings.model || "";
  key.value = "";
  reuse.checked = settings.has_key;
  function lock(value) {
    busy = value;
    for (const el of [key,name,url,reuse,reset,test,save]) el.disabled = value || !!settings.disabled;
    $("modelClose").disabled = value;
    save.disabled ||= managed && !verified;
  }
  function changed() {
    clearTimeout(expiry);
    verified = false;
    const same = settings.has_key && url.value.trim() === settings.url;
    $("reuseLabel").hidden = !same || !!key.value;
    key.required = managed && !(same && reuse.checked);
    key.placeholder = same && reuse.checked ? "已设置，输入新密钥可替换" :
      managed ? "输入 API Key" : "无鉴权的本地模型可留空";
    feedback.textContent = "";
    lock(false);
  }
  async function submit(action) {
    if (busy || settings.disabled || (action === "save" && save.disabled)) return;
    const probe = action === "test", remove = action === "reset";
    if (remove) {
      if (!confirm("删除此账号的模型配置和密钥，改用工作区设置？")) return;
    } else if (!form.reportValidity()) return;
    const data = remove ? {version:settings.version} : {
      url:url.value.trim(), model:name.value.trim(), key:key.value,
      reuse_key:!$("reuseLabel").hidden && reuse.checked, version:settings.version};
    feedback.className = "";
    feedback.textContent = probe ? "正在测试连接…" : "正在应用配置…";
    clearTimeout(expiry);
    verified = false;
    lock(true);
    try {
      const result = await api(managed ? path + "/" + action : probe ? "agent/test" : "agent/config", data);
      if (probe) {
        verified = true;
        feedback.textContent = managed ? "连接及工具调用测试通过，请在 5 分钟内保存" : "连接成功，已收到有效的操作计划";
        feedback.className = "ok";
        if (managed) expiry = setTimeout(() => {
          changed();
          feedback.textContent = "测试已过期，请重新测试连接";
        },300000);
      } else {
        key.value = "";
        dialog.close();
        await onSave(result);
      }
    } catch (e) {
      feedback.textContent = e.message;
      feedback.className = "failed";
    } finally {
      lock(false);
    }
  }
  changed();
  form.oninput = e => {
    if (e.target === url) key.value = "";
    changed();
  };
  form.onsubmit = e => { e.preventDefault(); submit("save"); };
  test.onclick = () => submit("test");
  reset.onclick = () => submit("reset");
  $("modelClose").onclick = () => dialog.close();
  dialog.oncancel = e => { if (busy) e.preventDefault(); };
  dialog.onclose = () => { key.value = ""; clearTimeout(expiry); };
  dialog.showModal();
}
