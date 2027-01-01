#!/usr/bin/env python3
"""Authenticated service for the static cable dynamics web workbench."""

from __future__ import annotations

import json
import re
import subprocess
import sys
import os
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qsl, unquote, urlparse


VIEWER_ROOT = Path(__file__).resolve().parent
REPO_ROOT = VIEWER_ROOT.parents[1]
WORKSPACE = Path(os.environ.get("WORKBENCH_WORKSPACE") or VIEWER_ROOT / "workspace").resolve()
sys.path.insert(0, str(VIEWER_ROOT))
sys.path.insert(0, str(VIEWER_ROOT.parent))
import workbench_store as store
import task_sse
import workbench_login
from dynamics_solver_backend import accounts
from dynamics_solver_backend.solver import solver_path

SOLVER_EXE = solver_path()
HOST = "127.0.0.1"
PORT = int(os.environ.get("WORKBENCH_PORT", 8765))
MANAGED_AGENT = None
if (os.environ.get("WORKBENCH_USER_AGENT") == "1"
        and os.environ.get("WORKBENCH_DISABLE_AGENT") != "1"
        and os.environ.get("WORKBENCH_DISABLE_SKILLS") != "1"):
    from dynamics_solver_agent.planner import Planner
    MANAGED_AGENT = Planner.from_env()


def response_bytes(payload: object) -> bytes:
    return json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")


def read_json_body(handler: SimpleHTTPRequestHandler) -> object:
    if handler.headers.get_content_type() != "application/json":
        raise ValueError("仅接受 application/json")
    length = int(handler.headers.get("Content-Length", "0"))
    # A full personal snapshot may contain two 16 MiB attachments plus a 4 MiB centerline (Base64).
    parts = urlparse(handler.path).path.strip("/").split("/")
    snapshot = (parts[:3] == ["api","v2","projects"] and parts[4:5] == ["drafts"]
                and (len(parts) in (5,6) or len(parts)==7 and parts[6]=="preview"))
    limit = 56 if snapshot else 24
    if length > limit * 1024 * 1024:
        raise ValueError("request too large")
    if length <= 0:
        return {}
    return json.loads(handler.rfile.read(length).decode("utf-8"))


class WorkbenchServer(ThreadingHTTPServer):
    # The page loads several dozen scripts and styles in a burst on first visit.
    request_queue_size = 32
    opencode = None
    assistant_default = "workbench"

    def __init__(self, *args, load_model=True, **kwargs):
        self.workspace_id = accounts.ready_workspace(
            WORKSPACE, require_pool=os.environ.get("WORKBENCH_SCHEDULER") == "pool")
        self.solver_exe = SOLVER_EXE
        self.model_settings = None
        if load_model:
            from dynamics_solver_agent.model_settings import Settings
            self.model_settings = Settings(WORKSPACE, self.workspace_id, MANAGED_AGENT)
        super().__init__(*args, **kwargs)
        if not load_model or self.model_settings.default.source == "unavailable":
            return
        saved = self.model_settings.default.source == "saved"
        planner = self.model_settings.default.planner
        if saved or os.environ.get("WORKBENCH_OPENCODE") == "1":
            try:
                if self.server_address[0] != HOST or not planner:
                    raise ValueError("OpenCode 仅限本机受管工作台")
                if not planner.endpoint and not planner.key and not planner.model:
                    return  # First setup through the manager dialog.
                from dynamics_solver_assistant.web_host import Conversations
                self.opencode = Conversations(WORKSPACE, SOLVER_EXE, planner, managed_settings=saved)
                # Prefer OpenCode only after explicit enablement and successful initialization.
                if os.environ.get("WORKBENCH_DEFAULT_ASSISTANT", "opencode") == "opencode":
                    self.assistant_default = "opencode"
            except Exception:
                self.server_close()
                raise

    def server_close(self):
        if self.opencode:
            self.opencode.close()
        super().server_close()


class WorkbenchHandler(SimpleHTTPRequestHandler):
    extensions_map = {**SimpleHTTPRequestHandler.extensions_map,
                      ".js": "text/javascript", ".css": "text/css"}

    server_version = "CableDynamicsWorkbench/0.1"

    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(VIEWER_ROOT), **kwargs)

    def end_headers(self) -> None:
        if getattr(self, "login_cookie", None):
            self.send_header("Set-Cookie", self.login_cookie)
            self.login_cookie = None
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def log_message(self, *args):
        # Do not log request targets containing workspace information.
        pass

    def allowed(self):
        hosts = {f"127.0.0.1:{self.server.server_port}", f"localhost:{self.server.server_port}"}
        host = self.headers.get("Host")
        if (host not in hosts or len(self.headers.get_all("Host", [])) != 1
                or self.headers.get_all("Origin", ["http://" + host]) != ["http://" + host]
                or self.headers.get("Sec-Fetch-Site") == "cross-site"):
            self.send_json({"error": "仅允许同源访问"}, 403)
            return False
        if "Transfer-Encoding" in self.headers or len(self.headers.get_all("Content-Length", [])) > 1:
            self.send_json({"error": "请求长度无效"}, 400)
            return False
        path = urlparse(self.path).path
        if not path.startswith("/api/v2/") and (self.command != "GET" or
                (path.startswith("/api/") and path != "/api/health")):
            self.send_json({"error": "未开放该入口"}, 404)
            return False
        return True

    def v2(self, path):
        try:
            accounts.enabled(WORKSPACE)
            if accounts.workspace_id(WORKSPACE / ".workbench" / "mysql.json") != self.server.workspace_id:
                raise store.IdentityUnavailable("工作区已改变")
            identity = workbench_login.attach(self, WORKSPACE, path, read_json_body)
            if not identity:
                return
        except accounts.SignInRequired as exc:
            return self.send_json({"error": str(exc)}, 401)
        except store.AccessDenied as exc:
            return self.send_json({"error": str(exc)}, 403)
        except (ValueError, TypeError, RecursionError):
            return self.send_json({"error": "登录请求无效"}, 400)
        except OSError:
            return self.send_json({"error": "登录服务暂不可用"}, 503)
        return self.authenticated(path, identity)

    def authenticated(self, path, identity):
        if path.startswith("/api/v2/agent/"):
            from dynamics_solver_agent.planner import PlanError
            from dynamics_solver_agent.tool_registry import InvalidBuiltinSkill
            action = path[len("/api/v2/agent/"):]
            try:
                if int(self.headers.get("Content-Length", "0")) > 32768:
                    raise PlanError("请求过长")
                settings = self.server.model_settings
                if not settings:
                    return self.send_json({"error":"未开放该入口"}, 404)
                scope, _, operation = action.partition("/")
                if scope in ("my-model","admin-model"):
                    if self.server.server_address[0] != HOST:
                        return self.send_json({"error":"请使用本机或受管代理服务"},403)
                    if self.command == "GET" and not operation:
                        operation, body = "read", None
                    elif self.command == "POST" and operation in ("test","save","reset"):
                        body = read_json_body(self)
                    else:
                        return self.send_json({"error":"未开放该入口"},404)
                    return self.send_json(settings.handle(self.server,identity,scope == "my-model",operation,body))
                if action == "runtime" and self.command == "GET":
                    with settings.lock:
                        profile = settings.effective(identity)
                        host = settings.host(self.server, profile)
                        return self.send_json(dict(self.assistant_features(host), version=profile.version,
                            personal=bool(profile.owner), model=profile.planner.model if host else None))
                if action.startswith("opencode/"):
                    with settings.using(self.server,identity,self.headers.get("X-Assistant-Version")) as (host,profile):
                        if not host or self.command != "POST":
                            return self.send_json({"error":"未开放该入口"}, 404)
                        request = read_json_body(self)
                        status, data = host.handle(identity, action.split("/", 1)[1], request, profile=profile)
                    return self.send_json(data, status)
                with settings.lock:
                    profile = settings.effective(identity)
                if ((MANAGED_AGENT is None and profile.source != "saved") or profile.source == "unavailable"):
                    return self.send_json({"error":"工作区未启用助手"}, 403)
                import workbench_agent_api
                return workbench_agent_api.handle(self,action,identity,WORKSPACE,
                    lambda: profile.planner if profile.source == "saved" else MANAGED_AGENT,read_json_body,
                    lambda: store.WorkbenchService(WORKSPACE, SOLVER_EXE, origin="api", identity=identity))
            except store.AccessDenied:
                return self.send_json({"error":"助手或所选工程的访问权限已失效"},403)
            except store.Conflict as exc:
                return self.send_json({"error":str(exc)},409)
            except FileNotFoundError:
                return self.send_json({"error":"资料或回复不可用，可能已过期或服务已重启"},404)
            except OSError:
                return self.send_json({"error":"助手服务暂不可用"},503)
            except PlanError as exc:
                body = {"error": str(exc)}
                if exc.issue:
                    body["issue"] = exc.issue
                return self.send_json(body, 422)
            except InvalidBuiltinSkill:
                return self.send_json({"error": "助手工具目录不可用，请管理员检查内置技能文件和版本"}, 503)
            except (ValueError, TypeError, KeyError, RecursionError):
                return self.send_json({"error": "需要有效的 JSON 请求"}, 400)
        try:
            body = read_json_body(self) if self.command != "GET" else {}
            if not isinstance(body, dict):
                raise ValueError("需要 JSON 对象")
            parts = unquote(path[len("/api/v2/"):]).split("/")
            if (self.command == "GET" and "text/event-stream" in self.headers.get("Accept", "") and
                    ((len(parts) == 2 and parts[0] == "batches") or
                     (len(parts) == 5 and parts[0] == "cases" and parts[2] == "runs" and parts[4] == "status"))):
                service = store.WorkbenchService(WORKSPACE, SOLVER_EXE, origin="api",identity=identity)
                return task_sse.snapshots(self, store, service,
                    lambda: store.dispatch(WORKSPACE, SOLVER_EXE, "GET", parts, {}, identity=identity))
            draft_query = len(parts) >= 3 and parts[0] == "projects" and parts[2] == "drafts"
            if self.command == "GET" and (draft_query or parts in (["tasks"], ["queue"]) or
                    (len(parts) == 3 and parts[0] == "tasks" and parts[2] == "events")):
                query = urlparse(self.path).query
                params = parse_qsl(query, keep_blank_values=True,
                                   strict_parsing=True, max_num_fields=8) if query else []
                body = dict(params)
                if len(params) != len(body):
                    raise ValueError("查询参数不能重复")
                if (draft_query and len(parts)==5 and parts[4]=="events"
                        and "text/event-stream" in self.headers.get("Accept", "")):
                    service = store.WorkbenchService(WORKSPACE, SOLVER_EXE, origin="api",identity=identity)
                    return task_sse.subscribe(self,store,service,parts[3],body,draft_project=parts[1])
                if not draft_query and len(parts) == 3 and "text/event-stream" in self.headers.get("Accept", ""):
                    service = store.WorkbenchService(WORKSPACE, SOLVER_EXE, origin="api",identity=identity)
                    return task_sse.subscribe(self, store, service, parts[1], body)
            status, data = store.dispatch(WORKSPACE, SOLVER_EXE, self.command, parts, body,identity=identity)
            if isinstance(data, bytes):
                self.send_response(status)
                if parts == ["reports"]:
                    html=body["kind"] == "html"
                    self.send_header("Content-Type", "text/html; charset=utf-8" if html else "application/zip")
                    self.send_header("Content-Disposition", "attachment")
                    self.send_header("X-Content-Type-Options", "nosniff")
                elif parts[0] == "files" or "download" in parts:
                    self.send_header("Content-Type", "application/octet-stream")
                    self.send_header("Content-Disposition", "attachment")
                else:
                    self.send_header("Content-Type", "application/zip")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return
            self.send_json(data, status)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            return
        except (FileNotFoundError, KeyError) as exc:
            self.send_json({"error": "找不到记录或文件"}, 404)
        except (ValueError, AttributeError, TypeError, OSError, subprocess.TimeoutExpired) as exc:
            if isinstance(exc, (OSError,subprocess.TimeoutExpired)):
                return self.send_json({"error":"工作区服务暂不可用"},503)
            self.send_json({"error": str(exc)}, 422)

    def do_PATCH(self):
        if self.allowed():
            self.v2(urlparse(self.path).path)

    def do_HEAD(self):
        self.send_error(405)

    def do_OPTIONS(self) -> None:
        self.send_response(204)
        self.end_headers()

    def do_GET(self) -> None:
        if not self.allowed():
            return
        path = urlparse(self.path).path
        if path.startswith("/api/v2/"):
            return self.v2(path)
        # Only the shared browser scripts, never the Node entry point or arbitrary siblings.
        if re.fullmatch(r"/(?:dynamics_solver_contracts/)?(?:case_(?:schema|adapter|validator|fields|checks|preview|merge)|batch_plan)\.js", path):
            data = (VIEWER_ROOT.parent / "dynamics_solver_contracts" / Path(path).name).read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/javascript; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        if path == "/favicon.ico":
            self.send_response(204)
            self.end_headers()
            return

        if path == "/api/health":
            return self.send_json(dict(ok=True, login_required=True, solver_exists=SOLVER_EXE.is_file(),
                run_monitor=True, batch_runs=True, result_playback=True, task_history=True,
                geometry_library=True, mesh_rebinding=True, **self.assistant_features(
                    self.server.opencode if getattr(self.server.opencode,"planner",None) else None)))

        if path != "/" and not re.fullmatch(r"/[a-z_]+(?:\.bundle)?\.(?:html|css|js)", path):
            self.send_error(404)
            return
        super().do_GET()

    def do_POST(self) -> None:
        if not self.allowed():
            return
        path = urlparse(self.path).path
        if path.startswith("/api/v2/"):
            return self.v2(path)
        self.send_error(404)

    def send_json(self, payload: object, status: int = 200) -> None:
        data = response_bytes(payload)
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        try:
            self.end_headers()
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            # A tab abandoned its response. Do not try to send a second status line.
            self.close_connection = True


    def assistant_features(self, host):
        return dict(agent_enabled=bool(host or MANAGED_AGENT), opencode_enabled=bool(host),
            assistant_default=getattr(self.server, "assistant_default", "workbench") if host else "workbench",
            opencode_task_tools=bool(host), opencode_recovery=bool(host),
            opencode_page_tools=bool(getattr(host, "page_tools_enabled", False)),
            opencode_blank_fields=getattr(host, "blank_fields", None),
            opencode_result_tools=bool(getattr(host, "result_tools_enabled", False)),
            opencode_comparison=bool(getattr(host, "comparison_enabled", False)),
            opencode_batch=bool(getattr(host, "batch_enabled", False)),
            opencode_fields=getattr(host, "fields", None))


def start_plans():
    if os.environ.get("WORKBENCH_AGENT_PLANS") == "1":
        if not MANAGED_AGENT or os.environ.get("WORKBENCH_DISABLE_SKILLS") == "1":
            raise ValueError("后台计划需要开启受管助手及技能")
        from dynamics_solver_agent import execution
        execution.start(WORKSPACE, SOLVER_EXE)


def configure_development_agent():
    # Only the loopback development launcher changes the default. Importing
    # server.py from the separate deployment (serve_api.py) must not do so.
    if MANAGED_AGENT and MANAGED_AGENT.endpoint:
        from dynamics_solver_agent import model_requests, pilot
        root = os.environ.get("LOCALAPPDATA") or os.environ.get("XDG_STATE_HOME")
        if not root and os.environ.get("HOME"):
            root = Path(os.environ["HOME"])/".local"/"state"
        fallback = REPO_ROOT/"build"/"local-dev"
        for folder in (Path(root) if root else fallback, fallback):
            try:
                model_requests.enable_file_log(folder/"CableDynamics"/"logs"/f"agent-{PORT}.log")
                break
            except OSError:
                continue
        else:
            model_requests.LOG.warning("model_choice local log directory unavailable")
        if not any(key in os.environ for key in pilot.PILOT_KEYS):
            os.environ.setdefault("CABLE_AGENT_ROUTING", "default-new")


def main() -> int:
    server = WorkbenchServer((HOST, PORT), WorkbenchHandler)
    configure_development_agent()
    start_plans()
    print(f"freedof CableSim Workbench service: http://{HOST}:{PORT}/")
    print(f"Workspace: {WORKSPACE}")
    print("Identity: MySQL (login required)")
    print(f"Solver: {SOLVER_EXE} ({'found' if SOLVER_EXE.exists() else 'missing'})")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping service.")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
