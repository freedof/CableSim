// Keep the panel a client of exactly the same JSON contract as a calling script.
function openCommandPanel() {
  const panel = $("commandPanel"), choice = $("commandChoice"), input = $("commandInput");
  const status = $("commandStatus"), output = $("commandOutput"), execute = $("commandExecute");
  const commands = window.CableWorkbench;
  $("left").classList.remove("open");
  const initial = state.busy ? "get_run_status" : state.result ? "get_result" : "get_current_case";
  choice.innerHTML = options(Object.fromEntries(commands.list().map(t => [t.name,t.label+" · "+t.name])),initial);
  function reset() {
    input.value = json(commands.list().find(t => t.name === choice.value).example);
    status.textContent = "待执行";
    status.className = "";
    output.textContent = "";
  }
  $("commandClose").onclick = () => panel.close();
  choice.onchange = $("commandReset").onclick = reset;
  input.oninput = () => {
    status.textContent = "已编辑";
    status.className = "";
    output.textContent = "";
  };
  execute.onclick = async () => {
    let command;
    try {
      command = JSON.parse(input.value);
      if (command?.tool !== choice.value) throw Error("指令名与所选操作不一致");
    } catch (error) {
      status.className = "failed";
      status.textContent = "指令格式错误";
      output.textContent = error.message;
      return;
    }
    const running = command.tool === "run_solver";
    if (running) panel.close();
    const controls = [choice,input,execute,$("commandReset")];
    if (!running) controls.forEach(el => el.disabled = true);
    status.textContent = "执行中";
    const response = await commands.execute(command);
    if (running) {
      toast(response.ok ? "运行完成，已读取结果" : response.error.message,response.ok);
      return;
    }
    controls.forEach(el => el.disabled = false);
    const failed = !response.ok || response.data?.valid === false;
    status.className = failed ? "failed" : "ok";
    status.textContent = !response.ok ? response.error.message : failed ? "工况检查未通过" :
      response.data?.applied === false ? "预览完成，未修改草稿" : "执行成功";
    output.textContent = json(response);
    output.scrollTop = 0;
  };
  reset();
  panel.showModal();
}
