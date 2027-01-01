"""Run the pinned assistant service on demand for an authenticated workbench."""
import base64
from contextlib import contextmanager
import hashlib
import http.client
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time

if __package__:
    from . import plugin_bundle
else:
    import plugin_bundle

HERE = Path(__file__).resolve().parent
LINUX = sys.platform == "linux"
if LINUX:
    ROOT = Path(os.environ.get("XDG_DATA_HOME") or Path.home()/".local/share") / "freedof/CableSim/assistant"
    EXE = Path(os.environ.get("WORKBENCH_OPENCODE_EXE") or ROOT/"runtime/node_modules/opencode-linux-x64/bin/opencode")
    SHA256 = "aab0a58cd7fc5a1f17495b76c08e79989d331653d8b63156aca2f6e9e36d1173"
else:
    ROOT = Path(os.environ["LOCALAPPDATA"]) / "freedof/CableSim/assistant"
    EXE = Path(os.environ.get("WORKBENCH_OPENCODE_EXE") or ROOT/"runtime/node_modules/opencode-windows-x64/bin/opencode.exe")
    SHA256 = "9a735720499bfaed8fc62db6f45123aebff929f33af885038068e8068da51cf5"
VERSION = plugin_bundle.VERSION
HOST, PATH = "ark.cn-beijing.volces.com", "/api/plan/v3/chat/completions"
MODEL = "glm-5.4"
LOOPBACK = "127.0.0.1"


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


class TurnResponseError(RuntimeError):
    """Only fixed categories, never provider error messages or request data."""

    def __init__(self, reason, status=None):
        allowed = ("APIError", "MessageAbortedError", "ProviderAuthError", "ContextOverflowError",
                   "output_length", "empty_reply", "session_http", "session_json", "model_mismatch")
        super().__init__(reason if reason in allowed else "runtime_response")
        self.status = status if type(status) is int and 100 <= status <= 599 else None


def encode(obj):
    return json.dumps(obj, ensure_ascii=False).encode("utf-8")


class Relay(BaseHTTPRequestHandler):
    """Only the parent process authenticates upstream. Never log request or response bodies."""
    def log_message(self, *args):
        pass

    def finish_locally(self, message):
        # Return a normal final assistant message so OpenCode keeps the tool call and
        # its result in the same session. This is not a model request or an approval.
        meta = dict(id="local-"+secrets.token_hex(12), object="chat.completion.chunk",
                    created=int(time.time()), model=MODEL)
        self.send_response(200)
        self.send_header("Content-Type","text/event-stream; charset=utf-8")
        self.end_headers()
        for delta,finish in ((dict(role="assistant",content=message),None),({},"stop")):
            choice = dict(index=0,delta=delta,finish_reason=finish)
            self.wfile.write(b"data: "+encode(dict(meta,choices=[choice]))+b"\n\n")
        self.wfile.write(b"data: [DONE]\n\n")

    def do_POST(self):
        received = time.monotonic()
        size = int(self.headers.get("Content-Length", 0))
        if (self.path != "/v1/chat/completions" or not 0 < size <= 1000000 or
                not secrets.compare_digest(self.headers.get("Authorization", ""), "Bearer "+self.server.nonce)):
            return self.send_error(403)
        body = json.loads(self.rfile.read(size))
        tools = {tool["function"]["name"] for tool in body.get("tools", [])}
        if body.get("model") != MODEL or not tools <= self.server.tools or not self.server.key:
            print("拒绝转发：模型、工具或运行模式不符。工具：", sorted(tools), flush=True)
            return self.send_error(403)
        if len(self.server.calls) >= self.server.budget or not self.server.allowed():
            return self.send_error(403)
        # One failed upstream attempt per turn. The workbench, not the SDK retry loop,
        # starts the next turn after an explicit user action.
        last = self.server.calls[-1] if self.server.calls else {}
        if last.get("failure") and not last.get("acknowledged"):
            return self.send_error(403)
        finish = getattr(self.server,"pending_reply",None)
        if finish and body.get("stream") is True and last.get("status")==200 and not last.get("failure"):
            reply = finish(body.get("messages"),len(self.server.calls))
            if reply:
                return self.finish_locally(reply)
        unavailable = getattr(self.server,"unavailable_tools",None)
        if unavailable and tools:
            hidden = unavailable()
            body["tools"] = [t for t in body["tools"] if t["function"]["name"] not in hidden]
            tools -= hidden
        # The sandbox can only ask for the pinned local alias. Only the relay
        # knows the approved destination, model ID and key.
        host, route = HOST, PATH
        target = getattr(self.server, "target", None)
        if target:
            endpoint, body["model"] = target
            host, route = endpoint.netloc, endpoint.path
        if (host, route) == (HOST, PATH):
            body["thinking"]={"type":"disabled"}
        # OpenCode may include its working directory in the default system prompt.
        payload = json.dumps(body, ensure_ascii=False)
        for path in (str(self.server.home), str(ROOT), str(Path.home())):
            for variant in (path.replace(chr(92), "/"), path.replace(chr(92), chr(92)*2)):
                payload = payload.replace(variant, "/workspace")
        item = dict(tools=sorted(tools), status=0, thinking="disabled" if (host,route)==(HOST,PATH) else None)
        self.server.calls.append(item)
        start = time.monotonic()
        item["started"] = start
        item["relay_ms"] = round((start-received)*1000)
        raw = payload.encode("utf-8")
        item["bytes"] = len(raw)
        if target:
            from dynamics_solver_agent.model_endpoint import connection
            upstream = connection(endpoint, timeout=85)
        else:
            upstream = http.client.HTTPSConnection(host, timeout=85)
        try:
            upstream.request("POST", route, body=raw, headers={
                "Content-Type":"application/json", "Authorization":"Bearer "+self.server.key})
            item["sent_ms"] = round((time.monotonic()-start)*1000)
            response = upstream.getresponse()
            item["headers_ms"] = round((time.monotonic()-start)*1000)
            item["status"] = response.status
            if response.status == 429:
                try:
                    code = json.loads(response.read(8192))["error"]["code"]
                except (KeyError,TypeError,ValueError):
                    code = None
                if code=="AccountQuotaExceeded":
                    item["quota_exceeded"] = True
                    item["failure"] = "model_quota_exceeded"
                else:
                    item["failure"] = "model_rate_limited"
            if response.status != 200:
                item.setdefault("failure", "model_timeout" if response.status in (408,504)
                                else "model_auth" if response.status in (401,403)
                                else "model_unavailable" if response.status>=500 else "model_invalid_request")
                # A non-retryable local status stops OpenCode even on upstream 429/503.
                return self.send_error(403)
            self.send_response(200)
            content_type = response.getheader("Content-Type") or ""
            self.send_header("Content-Type",content_type)
            self.end_headers()
            tail = b""
            while chunk := response.read1(16384):
                if not tail:
                    item["first_ms"] = round((time.monotonic()-start)*1000)
                tail = (tail + chunk)[-8192:]
                self.wfile.write(chunk)
            # read1() can return EOF without raising on a truncated response.
            if response.length or not tail or ("text/event-stream" in content_type.lower()
                                               and not _finished_stream(tail)):
                item["failure"] = "model_network"
        except (OSError, http.client.HTTPException) as exc:
            item["failure"] = "model_timeout" if isinstance(exc,TimeoutError) else "model_network"
            if not item["status"]:
                self.send_error(403)
        finally:
            upstream.close()
            item["seconds"] = round(time.monotonic()-start, 2)


def _finished_stream(tail):
    for line in reversed(tail.splitlines()):
        if not line.startswith(b"data:"):
            continue
        data = line[5:].strip()
        if data == b"[DONE]":
            return True
        try:
            if json.loads(data)["choices"][0]["finish_reason"]:
                return True
        except (ValueError, IndexError, TypeError, KeyError):
            continue
    return False


def environment(home, relay, password, bridge):
    # Replace, rather than augment, the parent environment. No inherited user plugins,
    # database settings, account profiles, solver paths or cloud credentials.
    if LINUX:
        env = dict(PATH="/usr/bin:/bin", LANG="C.UTF-8", TMPDIR=str(home/"tmp"))
    else:
        env = {k:os.environ[k] for k in ("SYSTEMROOT","WINDIR","COMSPEC","PATHEXT","PROCESSOR_ARCHITECTURE")
               if k in os.environ}
        env["PATH"] = str(Path(env["SYSTEMROOT"])/"System32")+os.pathsep+env["SYSTEMROOT"]
        if rg:=shutil.which("rg.exe"):
            env["PATH"]+=os.pathsep+str(Path(rg).parent)
    for var, folder in dict(USERPROFILE="", HOME="", APPDATA="roaming", LOCALAPPDATA="local",
                            XDG_CONFIG_HOME="config", XDG_CACHE_HOME="cache", XDG_DATA_HOME="data",
                            XDG_STATE_HOME="state", TMP="tmp", TEMP="tmp").items():
        (home/folder).mkdir(parents=True, exist_ok=True)
        env[var] = str(home/folder)
    for flag in ("AUTOUPDATE","MODELS_FETCH","PROJECT_CONFIG","EXTERNAL_SKILLS",
                 "CLAUDE_CODE","DEFAULT_PLUGINS","LSP_DOWNLOAD","AUTO_SHARE"):
        env["OPENCODE_DISABLE_"+flag]="1"
    env["OPENCODE_SERVER_PASSWORD"]=password
    env["npm_config_offline"]="true"
    config = {
        "share":"disabled", "snapshot":False, "autoupdate":False, "enabled_providers":["workbench"],
        "model":"workbench/"+MODEL, "small_model":"workbench/"+MODEL, "default_agent":"cable",
        "provider":{"workbench":{"npm":"@ai-sdk/openai-compatible","name":"Workbench",
            "options":{"baseURL":f"http://{LOOPBACK}:{relay.server_port}/v1", "apiKey":relay.nonce},
            "models":{MODEL:{"name":MODEL, "tool_call":True, "limit":{"context":128000,"output":4096}}}}},
        "permission":{"*":"deny", **dict.fromkeys(sorted(relay.tools),"allow")},
        "agent":{"cable":{"mode":"primary","steps":6, "prompt":bridge.prompt},
                 "title":{"disable":True},"summary":{"disable":True}},
        "mcp":{"wb":bridge.connection}
    }
    env["OPENCODE_CONFIG_CONTENT"]=json.dumps(config, ensure_ascii=False)
    return env


class Client:
    def __init__(self, port, password):
        self.port=port
        self.last_reply = None
        self.auth="Basic "+base64.b64encode(("opencode:"+password).encode()).decode()

    def api(self, path, data=None, *, anonymous=False, timeout=160):
        connection = http.client.HTTPConnection(LOOPBACK,self.port,timeout=timeout)
        headers = {"Content-Type":"application/json"}
        if not anonymous:
            headers["Authorization"]=self.auth
        try:
            connection.request("GET" if data is None else "POST",path,
                               None if data is None else encode(data),headers)
            response=connection.getresponse()
            if anonymous:
                return response.status
            if response.status != 200:
                raise TurnResponseError("session_http",response.status)
            try:
                return json.loads(response.read())
            except (ValueError, UnicodeError):
                raise TurnResponseError("session_json",response.status) from None
        finally:
            connection.close()

    def create(self, title="CableSim"):
        return self.api("/session",{"title":title})["id"]

    def turn(self, session, question):
        body=dict(agent="cable",model={"providerID":"workbench","modelID":MODEL},
                  parts=[dict(type="text",text=question)])
        response=self.api("/session/"+session+"/message", body)
        info=response["info"]
        if info.get("error"):
            reason = info["error"].get("name") if isinstance(info["error"], dict) else None
            raise TurnResponseError(reason if reason in ("APIError", "MessageAbortedError",
                                    "ProviderAuthError", "ContextOverflowError") else "runtime_response")
        if info.get("modelID")!=MODEL or info.get("providerID")!="workbench":
            raise TurnResponseError("model_mismatch")
        answer="\n".join(p["text"] for p in response["parts"] if p["type"]=="text")
        if not answer.strip():
            raise TurnResponseError("output_length" if info.get("finish")=="length" else "empty_reply")
        self.last_reply = (session,info.get("id"))
        return answer

    def unchanged_history(self, session):
        """Only a fresh empty session or the exact last acknowledged reply permits a retry."""
        try:
            rows = self.api("/session/"+session+"/message?limit=1",timeout=3)
        except (RuntimeError, OSError, http.client.HTTPException):
            return False
        if not self.last_reply or self.last_reply[0]!=session:
            return rows == []
        if not isinstance(rows,list) or len(rows)!=1 or not isinstance(rows[0],dict):
            return False
        info = rows[0].get("info")
        return (isinstance(info,dict) and info.get("role")=="assistant" and not info.get("error")
                and bool(self.last_reply[1]) and info.get("id")==self.last_reply[1])


def child_job(process):
    # A forced workstation shutdown must not leave its chat servers listening.
    import win32api
    import win32con
    import win32job
    job = win32job.CreateJobObject(None, "CableOpenCode-" + secrets.token_hex(16))
    kind = win32job.JobObjectExtendedLimitInformation
    info = win32job.QueryInformationJobObject(job, kind)
    info["BasicLimitInformation"]["LimitFlags"] |= win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    win32job.SetInformationJobObject(job, kind, info)
    handle = win32api.OpenProcess(win32con.PROCESS_SET_QUOTA | win32con.PROCESS_TERMINATE,
                                  False, process.pid)
    try:
        win32job.AssignProcessToJobObject(job, handle)
    finally:
        handle.Close()
    return job


@contextmanager
def serve(*, budget, port, bridge, managed_key, target=None):
    require(bridge is not None and managed_key and budget > 0, "需要已授权的工作台连接和模型配置")
    require(EXE.is_absolute() and EXE.is_file() and os.access(EXE,os.X_OK), "请安装指定版本的 OpenCode")
    require(hashlib.sha256(EXE.read_bytes()).hexdigest()==SHA256, "OpenCode 版本或文件不匹配")
    home=bridge.home
    plugin_bundle.seed(home)
    cwd=home/"empty"
    cwd.mkdir(parents=True,exist_ok=True)
    require(not any(cwd.iterdir()),"助手工作目录应为空")
    with socket.socket() as sock:
        sock.bind((LOOPBACK,port))
        port = sock.getsockname()[1]
    with HTTPServer((LOOPBACK,0),Relay) as relay:
        relay.home=home
        relay.target=target
        relay.allowed=bridge.active
        relay.pending_reply=getattr(bridge,"pending_reply",None)
        relay.unavailable_tools=getattr(bridge,"unavailable_tools",None)
        relay.tools=bridge.tools
        relay.key=managed_key
        relay.nonce=secrets.token_hex(24)
        relay.calls,relay.budget=[],budget
        password=secrets.token_urlsafe(32)
        client=Client(port,password)
        env=environment(home, relay, password, bridge)
        job = None
        command = [str(EXE),"serve","--hostname",LOOPBACK,"--port",str(port)]
        if LINUX:
            command = [sys.executable,"-I","-B",str(HERE/"linux_guard.py"),*command]
        process=subprocess.Popen(command, cwd=cwd,env=env,
                stdin=subprocess.PIPE if LINUX else subprocess.DEVNULL,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                start_new_session=LINUX, creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
        threading.Thread(target=relay.serve_forever, daemon=True).start()
        try:
            if not LINUX:
                job = child_job(process)
            deadline=time.monotonic()+15
            while time.monotonic()<deadline:
                require(process.poll() is None, "OpenCode 启动失败，退出码 "+str(process.returncode))
                try:
                    health=client.api("/global/health",timeout=2)
                    break
                except OSError:
                    time.sleep(.1)
            else:
                raise RuntimeError("OpenCode 启动超时")
            require(health["healthy"] and health["version"]==VERSION,"服务版本不符")
            require(client.api("/global/health",anonymous=True)==401,"未拒绝匿名请求")
            name="wb"
            require(client.api("/mcp").get(name,{}).get("status")=="connected",name+" MCP 未连接")
            print("OpenCode",VERSION,"loopback + auth + MCP OK",flush=True)
            yield client,relay.calls
        finally:
            if job is not None:
                job.Close()
            if LINUX:
                process.stdin.close()
            elif process.poll() is None:
                process.terminate()
            try:
                process.wait(timeout=10)
            finally:
                relay.shutdown()
