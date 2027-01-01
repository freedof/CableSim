"""Private API upstreams. HTTPS by default, explicit localhost-only HTTP for local use."""
import argparse
import os
from pathlib import Path
import re
from urllib.parse import urlsplit

import server
from dynamics_solver_backend import accounts, storage
from dynamics_solver_backend.mysql_identity import workspace_id


def check_origin(value, transport="https"):
    if transport == "local-http":
        match = re.fullmatch(r"http://localhost:([1-9][0-9]{0,4})", value)
        if not match or int(match[1]) > 65535 or int(match[1]) == 80:
            raise ValueError("Local HTTP requires exactly http://localhost:<non-default port>")
        return value
    if transport != "https":
        raise ValueError("Unknown workbench transport")
    if not re.fullmatch(r"https://[a-z0-9.-]+(?::[1-9][0-9]{0,4})?", value):
        raise ValueError("WORKBENCH_PUBLIC_ORIGIN must be an exact HTTPS origin")
    parsed = urlsplit(value)
    if parsed.port == 443 or not parsed.hostname or any(
            not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]*[a-z0-9])?", part)
            for part in parsed.hostname.split(".")):
        raise ValueError("Use a canonical host name and omit the default HTTPS port")
    return value


def preflight(workspace):
    if not workspace.is_dir() or not accounts.enabled(workspace):
        raise ValueError("Deployment requires an existing MySQL workspace with login enabled")
    if os.environ.get("WORKBENCH_SCHEDULER") != "pool" or not server.SOLVER_EXE.is_file():
        raise ValueError("Deployment requires a configured pool and the reference solver build")
    return accounts.ready_workspace(workspace, require_pool=True)


class ApiHandler(server.WorkbenchHandler):
    timeout = 15

    def allowed(self):
        origin = self.server.public_origin
        if origin.startswith("http://") and (
                self.client_address[0] != "127.0.0.1"
                or self.headers.get_all("X-Forwarded-Proto", []) != ["http"]
                or self.headers.get_all("X-Forwarded-For", []) != ["127.0.0.1"]):
            self.send_json({"error":"仅允许本机工作台入口"},403)
            return False
        if (self.headers.get_all("Host",[]) != [urlsplit(origin).netloc]
                or self.headers.get_all("Origin", [origin]) != [origin]
                or self.headers.get("Sec-Fetch-Site") == "cross-site"):
            self.send_json({"error":"仅允许配置的同源工作台"},403)
            return False
        path = urlsplit(self.path).path
        if (not self.path.startswith("/") or self.path.startswith("//") or
                not (path.startswith("/api/v2/") or path == "/api/health") or
                self.server.agent_only != path.startswith("/api/v2/agent/")):
            self.send_json({"error":"未开放该入口"},404)
            return False
        if "Transfer-Encoding" in self.headers or len(self.headers.get_all("Content-Length",[])) > 1:
            self.send_json({"error":"请求长度无效"},400)
            return False
        try:
            marker = storage.local(server.WORKSPACE, ".workbench", "mysql.json")
            if (not accounts.enabled(server.WORKSPACE) or workspace_id(marker) != self.server.workspace_id):
                raise ValueError("Workspace changed")
        except (ValueError,OSError,server.store.IdentityUnavailable):
            self.send_json({"error":"登录工作区不可用"},503)
            return False
        return True

    def log_message(self, *args):
        # Never record cookies, request bodies or the original request target.
        pass


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--role", choices=("api","agent"), default="api")
    parser.add_argument("--port", required=True, type=int)
    args = parser.parse_args()
    if not Path(os.environ.get("WORKBENCH_WORKSPACE","")).is_absolute():
        parser.error("Specify the absolute path to an existing WORKBENCH_WORKSPACE")
    origin = check_origin(os.environ.get("WORKBENCH_PUBLIC_ORIGIN", ""),
                          os.environ.get("WORKBENCH_TRANSPORT", "https"))
    wid = preflight(server.WORKSPACE)
    if args.role == "agent" and not server.MANAGED_AGENT:
        parser.error("Enable WORKBENCH_USER_AGENT on the managed service")
    with server.WorkbenchServer(("127.0.0.1",args.port),ApiHandler, load_model=args.role == "agent") as http:
        http.public_origin = origin
        if http.workspace_id != wid:
            raise ValueError("Workspace changed before startup")
        http.agent_only = args.role == "agent"
        if http.agent_only:
            server.start_plans()
        print("Ready:",args.role,http.server_port,flush=True)
        http.serve_forever()


if __name__ == "__main__":
    main()
