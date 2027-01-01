// Never store a session token in JS.
const accountPanel = (() => {
  const changeKey = "workbench.accountChanged";
  let leaving = false;
  function clearPending() {
    try {
      sessionStorage.removeItem("workbench.followTask");
      sessionStorage.removeItem("workbench.publicTurn");
      for (const key of Object.keys(sessionStorage))
        if (key.startsWith("workbench.submit.") || key === "workbench.activeRun") sessionStorage.removeItem(key);
    } catch { /* optional tab recovery */ }
  }
  function leave(notify = false) {
    if (leaving) return;
    leaving = true;
    draftWorkspace.stop();
    clearPending();
    if (notify) {
      try { localStorage.setItem(changeKey, String(Date.now())); } catch { /* tag check still applies */ }
    }
    document.body.hidden = true;
    window.onbeforeunload = null;
    location.reload();
  }
  window.addEventListener("storage", e => {
    if (e.key === changeKey) leave();
  });
  function signIn() {
    $("authUnavailable").close();
    clearPending();
    const box = $("signIn"), form = $("loginForm");
    if (box.open) return;
    $("loginBrand").innerHTML = document.querySelector("header .brand").innerHTML;
    box.oncancel = e => e.preventDefault();
    form.onsubmit = async e => {
      e.preventDefault();
      const submit = form.querySelector('button[type="submit"]');
      submit.disabled = true;
      $("loginError").textContent = "";
      try {
        await api("auth/login", Object.fromEntries(new FormData(form)));
        leave(true);
      } catch (error) {
        $("loginError").textContent = error.message;
        form.elements.password.value = "";
        form.elements.password.focus();
        submit.disabled = false;
      }
    };
    box.showModal();
  }
  async function session() {
    try {
      const {tag, user} = await api("auth/session");
      if (!tag || (WorkbenchClient.tag && WorkbenchClient.tag !== tag) || $("signIn").open) {
        leave();
        return false;
      }
      WorkbenchClient.tag = tag;
      WorkbenchClient.onUnauthorized = () => leave();
      return true;
    } catch (error) {
      if (error.httpStatus !== 401) throw error;
      if (!WorkbenchClient.tag) signIn();
      return false;
    }
  }
  const button = (id, label) => '<button class="border" id="'+id+'">'+label+'</button>';
  function controls(role) {
    return '<div class="accountActions">' +
      (role === "owner" ? button("editMembers", "工程成员") : "") +
      button("editPersonalModel", "我的模型") +
      (currentAccount.is_manager ? button("editDefaultModel", "工作区默认模型") +
        button("editAccounts", "账号管理") + button("auditLog", "审计记录") : "") +
      button("logout", "退出登录") + '</div>';
  }
  function bind(project) {
    $("logout").onclick = () => safe(async () => {
      if (!await discard()) return;
      await api("auth/logout", {});
      leave(true);
    });
    if ($("editMembers")) $("editMembers").onclick = () => safe(() => members(project));
    $("editPersonalModel").onclick = () => openModelSettings(true);
    if ($("editDefaultModel")) $("editDefaultModel").onclick = () => openModelSettings(false);
    if ($("editAccounts")) $("editAccounts").onclick = () => safe(() => directory(project));
    if ($("auditLog")) $("auditLog").onclick = () => safe(() => audit(project));
  }
  function page(title, project, content) {
    dialog(title, '<div class="accountPage">'+button("backToLibrary", "返回工程")+content+'</div>');
    $("backToLibrary").onclick = () => safe(() => library(project));
  }
  function submit(id, action) {
    const form = $(id);
    form.onsubmit = e => {
      e.preventDefault();
      const button = form.querySelector('button[type="submit"]');
      button.disabled = true;
      safe(() => action(Object.fromEntries(new FormData(form)))).finally(() => button.disabled = false);
    };
  }
  const loginInput = '<input name="login" placeholder="登录账号" aria-label="登录账号" maxlength="48" required autocomplete="off">';
  const label = u => '<span>'+esc(u.display_name)+'<small>'+esc(u.login || "未绑定 · "+short(u.user_id))+
    (u.status === "disabled" ? " · 已停用" : "")+'</small></span>';
  async function members(project) {
    const path = "projects/"+project+"/members";
    const {items} = await api(path);
    const roles = {viewer:"只读",member:"编辑与计算",owner:"移交负责人",remove:"移除成员"};
    page("工程成员", project, '<h4>'+esc(projectNames.get(project))+'</h4>' +
      '<form id="grantMember" class="accountActions">'+loginInput+
      '<select name="role" aria-label="授予权限"><option value="viewer">只读</option><option value="member">编辑与计算</option></select>'+
      '<button type="submit" class="primary">授权</button></form>'+
      items.map((u,i) => '<div class="item">'+label(u)+
        (u.role === "owner" ? "工程负责人" : !u.login ? "待绑定账号" :
        '<select id="permission'+i+'" aria-label="修改权限 '+esc(u.login)+'">'+
        (u.role === "editor" ? '<option selected disabled>编辑</option>' : "") +
        options(roles,u.role)+'</select>')+'</div>').join(""));
    submit("grantMember", async input => { await api(path,input); await members(project); });
    items.forEach((u,i) => {
      const select = $("permission"+i);
      if (!select) return;
      select.onchange = () => safe(async () => {
        const role = select.value;
        select.value = u.role;
        if (["remove","owner"].includes(role) && !confirm(roles[role]+"："+u.login+"？")) return;
        await api(path,{login:u.login,role});
        if (role === "owner") await library(project);
        else await members(project);
      });
    });
  }
  async function directory(project) {
    const {items} = await api("accounts");
    page("账号管理",project,
      '<form id="accountForm" class="accountActions">'+loginInput+
      '<input name="name" aria-label="显示名" placeholder="显示名" required maxlength="64">'+
      '<input name="password" type="password" placeholder="新密码（6 至 12 位）" aria-label="新密码" minlength="6" pattern="(?=.*\\S).{6,12}" title="6 至 12 个字符，不能全为空白" required autocomplete="new-password">'+
      '<button type="submit" class="primary">创建账号</button></form>'+
      items.map((u,i) => '<div class="item">'+label(u)+(u.user_id === currentAccount.user_id ? "管理员" :
        button("reset"+i,u.login ? "重置密码" : "绑定账号")+
        button("status"+i,u.status === "active" ? "停用" : "启用"))+'</div>').join("")+
      '<h4>紧急中止计算</h4><form class="accountActions" id="emergency">'+
      '<input name="task" required pattern="[a-f0-9]{32}" placeholder="任务 ID" aria-label="任务 ID">'+
      '<input name="reason" required placeholder="中止原因" aria-label="中止原因">'+
      '<button class="border" type="submit">紧急中止</button></form>');
    const form = $("accountForm");
    let target;
    items.forEach((u,i) => {
      const path = "accounts/"+u.user_id;
      if (!$("reset"+i)) return;
      $("reset"+i).onclick = () => {
        target = u;
        form.reset();
        form.elements.name.disabled = true;
        form.elements.name.value = u.display_name;
        form.elements.login.value = u.login || "";
        form.elements.login.readOnly = !!u.login;
        form.querySelector("button").textContent = u.login ? "确认重置" : "确认绑定";
        form.elements[u.login ? "password" : "login"].focus();
      };
      $("status"+i).onclick = () => safe(async () => {
        if (!confirm($("status"+i).textContent+"："+(u.login || u.display_name)+"？")) return;
        await api(path,{status:u.status === "active" ? "disabled" : "active"},"PATCH");
        await directory(project);
      });
    });
    submit("accountForm",async input => {
      form.elements.password.value = "";
      if (target) await api("accounts/"+target.user_id,input,"PATCH");
      else await api("accounts",input);
      await directory(project);
    });
    submit("emergency",async ({task,reason}) => {
      if (!confirm("确认中止任务 "+task+"？")) return;
      await api("tasks/"+task+"/emergency-stop",{reason,confirmed:true});
      await audit(project);
    });
  }
  async function audit(project) {
    const {items} = await api("audit");
    page("审计记录",project,items.map(r => '<div class="item"><span>'+esc(r.action)+' · '+esc(r.target)+
      '<small>'+at(r.occurred)+' · '+esc(r.actor || "未知账号")+'</small>'+
      (r.reason ? '<small>'+esc(r.reason)+'</small>' : "")+'</span>'+
      (r.decision === "allowed" ? "允许" : "拒绝")+'</div>').join("") || note("暂无审计记录"));
  }
  function unavailable() {
    document.body.inert = true;
    const box = $("authUnavailable");
    if (box.open) return;
    box.oncancel = e => e.preventDefault();
    $("authRetry").onclick = () => health();
    box.showModal();
  }
  function ready() {
    $("authUnavailable").close();
    document.body.inert = false;
  }
  return {session, controls, bind, ready, unavailable};
})();
