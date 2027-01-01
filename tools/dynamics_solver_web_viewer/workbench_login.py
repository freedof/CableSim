"""Local same-origin session transport. The requester never chooses the service actor."""
from http.cookies import SimpleCookie, CookieError
import re

from dynamics_solver_backend import accounts, AccessDenied, storage


def cookie_name(handler):
    # Deployed replicas share the public origin and workspace, not a listening port.
    return "__Host-cable_" + str(getattr(handler.server,"workspace_id",handler.server.server_port))


def cookie(handler, token):
    handler.login_cookie = (f"{cookie_name(handler)}={token}; Path=/; Secure; HttpOnly; SameSite=Strict; "
                            f"Max-Age={accounts.LIFETIME if token else 0}")


def resolve(handler, workspace):
    cookies = SimpleCookie()
    try:
        cookies.load(handler.headers.get("Cookie",""))
    except CookieError:
        raise accounts.SignInRequired("请重新登录") from None
    item = cookies.get(cookie_name(handler))
    return accounts.authenticate(workspace, item.value if item else None)


def attach(handler, workspace, path, read_json):
    # A non-secret per-session tag prevents stale tabs using a replacement cookie.
    write = handler.command != "GET"
    origin = getattr(handler.server,"public_origin","http://" + handler.headers.get("Host",""))
    if write and handler.headers.get("Origin") != origin:
        raise AccessDenied("请从当前工作台页面操作")
    if path == "/api/v2/auth/login" and handler.command == "POST":
        if not 0 < int(handler.headers.get("Content-Length",0)) <= 2048:
            raise ValueError("登录请求长度错误")
        data = read_json(handler)
        if not isinstance(data,dict) or set(data) != {"login","password"}:
            raise ValueError("需要账号和密码")
        token = accounts.login(workspace, data["login"], data["password"])
        cookie(handler, token)
        handler.send_json({"ok":True})
        return None
    identity = resolve(handler,workspace)
    if path == "/api/v2/auth/session" and handler.command == "GET":
        session = dict(user=identity.me(), tag=identity.session_key[:24])
        handler.send_json(session)
        return None
    tag = handler.headers.get("X-Workbench-Session")
    if (write or tag is not None) and tag != identity.session_key[:24]:
        raise accounts.SignInRequired("当前登录已变化，请刷新页面")
    if path == "/api/v2/auth/logout" and handler.command == "POST":
        accounts.logout(identity)
        host = getattr(handler.server, "opencode", None)
        if host:
            host.logout(identity)
        cookie(handler,"")
        handler.send_json({"ok":True})
        return None
    return identity


def account_route(service, method, parts, body):
    identity = service.identity
    if parts == ["accounts"]:
        if method == "GET":
            return 200, accounts.directory(identity)
        if method == "POST" and set(body) == {"name","login","password"}:
            return 201, accounts.provision(identity,**body)
    if parts == ["audit"] and method == "GET":
        return 200, accounts.log_entries(identity)
    if len(parts)==2 and parts[0]=="accounts" and method=="PATCH":
        if set(body)=={"status"}:
            return 200, accounts.set_status(identity,parts[1],body["status"])
        if set(body)=={"login","password"}:
            if parts[1] == identity.actor_id:
                raise AccessDenied("管理员请通过本机维护命令重置密码")
            return 200, accounts.provision(identity,user_id=parts[1],**body)
    if len(parts)==3 and parts[0]=="projects" and parts[2]=="members":
        if method in ("GET","POST"):
            return 200, accounts.members(identity,storage.checked_id(parts[1]),body if method=="POST" else None)
    if len(parts)==3 and parts[0]=="tasks" and parts[2]=="emergency-stop" and method=="POST":
        if set(body)=={"reason","confirmed"} and body["confirmed"] is True:
            return 200, service.emergency_stop(parts[1],body["reason"])
    raise ValueError("账户或成员操作参数不正确")


def denied(identity, parts):
    # Do not log parameters, arbitrary resource names or secrets.
    if not getattr(identity,"session_key",None):
        return
    target = next((p for p in parts if re.fullmatch("[a-f0-9]{32}",p)), "workspace")
    action = parts[0] if parts[0] in {"accounts","audit","tasks","batches","projects","cases","tools","files"} else "access"
    with identity.session(write=True) as (cur,user):
        accounts.audit(cur,user,action,target,decision="denied")
