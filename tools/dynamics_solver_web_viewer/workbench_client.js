const WorkbenchClient = {
  baseUrl: window.location.origin,

  sessionHeaders() {
    return this.tag ? {"X-Workbench-Session":this.tag} : {};
  },

  async loadArchiveText(fileId) {
    const response = await fetch(this.baseUrl + "/api/v2/files/" + encodeURIComponent(fileId),
      {headers: this.sessionHeaders()});
    if (response.status === 401) this.onUnauthorized?.();
    if (!response.ok) throw Error("无法读取或校验归档文件 (HTTP " + response.status + ")");
    return response.text();
  },

  async request(path, options = {}) {
    const response = await fetch(`${this.baseUrl}${path}`, {
      ...options,
      headers: {
        "Content-Type": "application/json",
        ...(this.modelVersion && path.startsWith("/api/v2/agent/opencode/") ?
          {"X-Assistant-Version":this.modelVersion} : {}),
        ...(options.headers || {}),
        ...this.sessionHeaders(),
      },
    });
    if (response.status === 401 && this.tag) this.onUnauthorized?.();
    const payload = await response.json().catch(() => ({}));
    if (!response.ok || payload.ok === false) {
      const error = new Error(payload.error?.message || payload.error || payload.stderr || payload.stdout || `request failed: ${response.status}`);
      error.httpStatus = response.status;
      if (path.includes("/drafts/") && typeof payload.code === "string") error.code=payload.code;
      if (path.startsWith("/api/v2/agent/opencode/") && typeof payload.code==="string") {
        error.code=payload.code;
        if (typeof payload.chat==="string" && Number.isInteger(payload.serial))
          error.continuation={chat:payload.chat,serial:payload.serial};
      }
      if (path.startsWith("/api/v2/agent/") && typeof payload.issue === "string") error.issue = payload.issue;
      if (typeof payload.error?.code === "string") error.code = payload.error.code;
      error.run = payload.run_id ? payload : null;
      throw error;
    }
    return payload;
  },

  async health() {
    return this.request("/api/health");
  },

  async query(tool, args = {}) {
    const result = await this.request("/api/v2/tools/execute", {
      method:"POST", body:JSON.stringify({tool, arguments:args}),
    });
    if (result.ok !== true || result.tool !== tool) throw Error("后台操作回执不匹配");
    return result.data;
  },

  async loadOutput(caseId, runId, filename, signal) {
    const response = await fetch(`${this.baseUrl}/api/v2/cases/${encodeURIComponent(caseId)}/runs/${encodeURIComponent(runId)}/download/${encodeURIComponent(filename)}`,
      {signal, headers: this.sessionHeaders()});
    if (response.status === 401) this.onUnauthorized?.();
    if (!response.ok) {
      throw new Error("无法读取结果文件：" + filename + " (HTTP " + response.status + ")");
    }
    return response;
  },

  async loadOutputText(caseId, runId, filename) {
    return (await this.loadOutput(caseId,runId,filename)).text();
  },
};
