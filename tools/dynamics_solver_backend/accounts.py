"""Mandatory MySQL login, workspace accounts and project membership. Never a solver input."""
import hashlib
import hmac
import os
from pathlib import Path
import re
import secrets
import threading
import time

from . import storage
from .identity import AccessDenied, IdentityUnavailable, display_name
from .mysql_identity import MySQLIdentity, transaction, workspace_id


def ready_workspace(workspace, *, require_pool=False):
    """Fail before binding an HTTP socket. Never provision or impersonate a user."""
    enabled(workspace)
    wid = workspace_id(storage.local(Path(workspace), ".workbench", "mysql.json"))
    with transaction() as cur:
        cur.execute("""SELECT 1 FROM wb_workspaces w
                       JOIN wb_users u ON u.workspace_id=w.workspace_id AND u.user_id=w.bootstrap_user
                       JOIN wb_accounts a ON a.workspace_id=u.workspace_id AND a.user_id=u.user_id
                       WHERE w.workspace_id=%s AND u.status='active'""", (wid,))
        if not cur.fetchone():
            raise IdentityUnavailable("登录账号尚未初始化或工作区不匹配")
        cur.execute("SELECT token_hash FROM wb_sessions LIMIT 0")
        cur.execute("SELECT id FROM wb_security_log LIMIT 0")
        if require_pool:
            cur.execute("SELECT 1 FROM wb_pool_policy WHERE workspace_id=%s", (wid,))
            if not cur.fetchone():
                raise IdentityUnavailable("计算池尚未初始化")
    return wid


LIFETIME = 8 * 3600
_KDF = threading.BoundedSemaphore(2)
TABLES = {
    "wb_accounts": """
        workspace_id CHAR(32) NOT NULL, user_id CHAR(32) NOT NULL, login VARCHAR(48) NOT NULL,
        salt BINARY(16) NOT NULL, verifier BINARY(64) NOT NULL, failed INT NOT NULL DEFAULT 0,
        locked_until DOUBLE NOT NULL DEFAULT 0,
        PRIMARY KEY(workspace_id,user_id), UNIQUE(workspace_id,login),
        FOREIGN KEY(workspace_id,user_id) REFERENCES wb_users(workspace_id,user_id)""",
    "wb_sessions": """
        workspace_id CHAR(32) NOT NULL, user_id CHAR(32) NOT NULL, token_hash CHAR(64) NOT NULL,
        created DOUBLE NOT NULL, expires DOUBLE NOT NULL, PRIMARY KEY(workspace_id,token_hash),
        INDEX(workspace_id,expires),
        FOREIGN KEY(workspace_id,user_id) REFERENCES wb_accounts(workspace_id,user_id)""",
    "wb_security_log": """
        id BIGINT AUTO_INCREMENT PRIMARY KEY, workspace_id CHAR(32) NOT NULL, occurred DOUBLE NOT NULL,
        actor CHAR(32), action VARCHAR(48) NOT NULL, target VARCHAR(128) NOT NULL,
        project_id VARCHAR(80), decision VARCHAR(16) NOT NULL, reason VARCHAR(240) NOT NULL,
        INDEX(workspace_id,id)""",
}


class SignInRequired(AccessDenied):
    pass


def enabled(workspace):
    marker = storage.local(Path(workspace), ".workbench", "mysql.json")
    if (os.environ.get("WORKBENCH_DB", "").strip().lower() != "mysql"
            or os.environ.get("WORKBENCH_USER_ID") or not marker.is_file()
            or (marker.parent / "workbench.sqlite3").exists()):
        raise IdentityUnavailable("需要已启用登录的独立 MySQL 工作区，不允许固定身份或混用旧工作区")
    workspace_id(marker)
    if storage.read(marker).get("auth") != "session":
        raise IdentityUnavailable("此工作区尚未启用登录，请先完成账号初始化")
    return True


def audit(cur, user, action, target, *, project=None, decision="allowed", reason=""):
    cur.execute("""INSERT INTO wb_security_log(workspace_id,occurred,actor,action,target,project_id,decision,reason)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s)""",
                (user["workspace_id"], time.time(), user["user_id"], action, target, project, decision, reason))


def _login(value):
    if not isinstance(value, str) or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{2,47}", value):
        raise ValueError("账号需为 3 至 48 位字母、数字、点、连字符或下划线")
    return value.lower()


def validate_new_password(password):
    if not isinstance(password, str) or not 6 <= len(password) <= 12 or not password.strip():
        raise ValueError("新密码应为 6 至 12 个字符，不能全为空白")


def _derive(password, salt):
    # Existing accounts may still have longer passwords. Never truncate on login.
    if not isinstance(password, str) or not 6 <= len(password) <= 256:
        raise SignInRequired("账号或密码无效，或暂时无法登录")
    with _KDF:
        return hashlib.scrypt(password.encode(), salt=salt, n=2**17, r=8, p=1, maxmem=192*1024**2)


def _manager(user):
    if not user["is_manager"]:
        raise AccessDenied("仅工作区管理员可管理账号")


def provision(identity, login, password, *, name=None, user_id=None):
    """Add a new user or explicitly bind/reset an existing one. Never infer by display name."""
    _manager(identity.me())
    login, salt = _login(login), secrets.token_bytes(16)
    validate_new_password(password)
    verifier = _derive(password, salt)
    wid = identity.workspace_id
    with identity.session(write=True) as (cur, user):
        _manager(user)
        cur.execute("SELECT user_id FROM wb_accounts WHERE workspace_id=%s AND login=%s FOR UPDATE", (wid, login))
        prior = cur.fetchone()
        if prior and prior["user_id"] != user_id:
            raise storage.Conflict("该账号已使用")
        new = user_id is None
        if new:
            user_id = storage.uid()
            cur.execute("INSERT INTO wb_users VALUES (%s,%s,%s,'active',%s)",
                        (wid, user_id, display_name(name), time.time()))
        else:
            cur.execute("SELECT 1 FROM wb_users WHERE workspace_id=%s AND user_id=%s FOR UPDATE",
                        (wid, storage.checked_id(user_id)))
            if not cur.fetchone():
                raise ValueError("账户不存在")
        cur.execute("""INSERT INTO wb_accounts(workspace_id,user_id,login,salt,verifier)
                       VALUES (%s,%s,%s,UNHEX(%s),UNHEX(%s)) ON DUPLICATE KEY UPDATE
                       login=%s,salt=UNHEX(%s),verifier=UNHEX(%s),failed=0,locked_until=0""",
                    (wid, user_id, login, salt.hex(), verifier.hex(), login, salt.hex(), verifier.hex()))
        cur.execute("DELETE FROM wb_sessions WHERE workspace_id=%s AND user_id=%s", (wid, user_id))
        audit(cur, user, "account.create" if new else "account.reset", user_id)
        return dict(user_id=user_id, login=login)


def activate(workspace, login, password):
    """Offline only, after schema installation. Explicitly switch one registered workspace."""
    marker = storage.local(Path(workspace).resolve(), ".workbench", "mysql.json")
    with storage.writer(marker.parent):
        identity = MySQLIdentity.maintenance(marker)
        if storage.read(marker).get("auth"):
            raise storage.Conflict("已经启用登录，请使用账户管理重置密码")
        result = provision(identity, login, password, user_id=identity.me()["user_id"])
        storage.write(marker, dict(storage.read(marker), auth="session"))
        return result


def login(workspace, account, password):
    marker = storage.local(Path(workspace), ".workbench", "mysql.json")
    enabled(workspace)
    wid = workspace_id(marker)
    account = _login(account)
    with transaction() as cur:
        cur.execute("SELECT salt,verifier FROM wb_accounts WHERE workspace_id=%s AND login=%s", (wid, account))
        prior = cur.fetchone()
    candidate = _derive(password, prior["salt"] if prior else bytes(16))
    with transaction() as cur:
        cur.execute("""SELECT a.*, u.status FROM wb_accounts a JOIN wb_users u USING(workspace_id,user_id)
                       WHERE a.workspace_id=%s AND a.login=%s FOR UPDATE""", (wid,account))
        row, now = cur.fetchone(), time.time()
        actor = dict(user_id=row["user_id"] if row else None, workspace_id=wid)
        if (row and row["status"] == "active" and now >= row["locked_until"]
                and hmac.compare_digest(candidate, row["verifier"])):
            token = secrets.token_urlsafe(32)
            cur.execute("UPDATE wb_accounts SET failed=0,locked_until=0 WHERE workspace_id=%s AND login=%s",
                        (wid, account))
            cur.execute("DELETE FROM wb_sessions WHERE workspace_id=%s AND expires<=%s", (wid, now))
            cur.execute("INSERT INTO wb_sessions VALUES (%s,%s,%s,%s,%s)",
                        (wid, row["user_id"], storage.digest(token.encode()), now, now+LIFETIME))
            audit(cur, actor, "login", row["user_id"])
            return token
        if row and now >= row["locked_until"]:
            failed = row["failed"]+1
            cur.execute("UPDATE wb_accounts SET failed=%s,locked_until=%s WHERE workspace_id=%s AND login=%s",
                        (failed % 5, now+60 if failed >= 5 else 0, wid, account))
        audit(cur, actor, "login", "account", decision="denied")
    raise SignInRequired("账号或密码无效，或暂时无法登录")


def authenticate(workspace, token):
    if not token or not re.fullmatch(r"[A-Za-z0-9_-]{43}", token):
        raise SignInRequired("请登录工作台")
    return _session_identity(workspace, storage.digest(token.encode()))


def _session_identity(workspace, key):
    enabled(workspace)
    marker = storage.local(Path(workspace), ".workbench", "mysql.json")
    wid = workspace_id(marker)
    with transaction(authorization_read=True) as cur:
        cur.execute("""SELECT s.user_id FROM wb_sessions s JOIN wb_users u USING(workspace_id,user_id)
                       WHERE s.workspace_id=%s AND s.token_hash=%s AND s.expires>%s AND u.status='active'""",
                    (wid, key, time.time()))
        row = cur.fetchone()
    if not row:
        raise SignInRequired("会话已过期，请重新登录")
    identity = MySQLIdentity(marker, row["user_id"])
    if identity.workspace_id != wid or not identity.session_enabled:
        raise IdentityUnavailable("登录工作区已改变")
    identity.session_key = key
    return identity


def verify_binding(workspace, identity):
    if not getattr(identity,"session_key",None):
        raise AccessDenied("不能直接指定工作区身份")
    bound = _session_identity(workspace, identity.session_key)
    if bound.actor_id != identity.actor_id or bound.workspace_id != identity.workspace_id:
        raise AccessDenied("会话与工作区不匹配")
    return bound


def logout(identity):
    with identity.session(write=True) as (cur, user):
        cur.execute("DELETE FROM wb_sessions WHERE workspace_id=%s AND token_hash=%s",
                    (identity.workspace_id,identity.session_key))
        audit(cur,user,"logout",user["user_id"])


def directory(identity):
    with identity.session() as (cur, user):
        _manager(user)
        cur.execute("""SELECT u.user_id,u.display_name,u.status,a.login FROM wb_users u
                       LEFT JOIN wb_accounts a USING(workspace_id,user_id)
                       WHERE u.workspace_id=%s ORDER BY u.created_at""", (identity.workspace_id,))
        return dict(items=list(cur))


def set_status(identity, target, status):
    if status not in ("disabled","active"):
        raise ValueError("无效账号状态")
    wid = identity.workspace_id
    with identity.session(write=True) as (cur, user):
        _manager(user)
        if target == user["user_id"]:
            raise AccessDenied("不能停用管理员")
        cur.execute("SELECT 1 FROM wb_users WHERE workspace_id=%s AND user_id=%s FOR UPDATE",
                    (wid,storage.checked_id(target)))
        if not cur.fetchone():
            raise ValueError("账号不存在")
        if status == "disabled":
            cur.execute("SELECT 1 FROM wb_project_members WHERE workspace_id=%s AND user_id=%s AND role='owner'",
                        (wid,target))
            if cur.fetchone():
                raise storage.Conflict("请先移交该用户负责的全部工程")
            cur.execute("DELETE FROM wb_sessions WHERE workspace_id=%s AND user_id=%s", (wid,target))
        cur.execute("UPDATE wb_users SET status=%s WHERE workspace_id=%s AND user_id=%s", (status,wid,target))
        audit(cur,user,"account."+status,target)
        return dict(user_id=target,status=status)


def log_entries(identity):
    with identity.session() as (cur,user):
        _manager(user)
        cur.execute("""SELECT id,occurred,actor,action,target,project_id,decision,reason
                       FROM wb_security_log WHERE workspace_id=%s ORDER BY id DESC LIMIT 100""",
                    (identity.workspace_id,))
        return dict(items=list(cur))


def members(identity, project, changes=None):
    wid = identity.workspace_id
    with identity.session(write=changes is not None) as (cur,user):
        if identity._access(cur,user,project)["role"] != "owner":
            raise AccessDenied("仅工程负责人可管理成员")
        if changes is None:
            cur.execute("""SELECT m.user_id,m.role,u.display_name,u.status,a.login
                           FROM wb_project_members m JOIN wb_users u USING(workspace_id,user_id)
                           LEFT JOIN wb_accounts a USING(workspace_id,user_id)
                           WHERE m.workspace_id=%s AND m.project_id=%s ORDER BY m.role,a.login""",(wid,project))
            return dict(items=list(cur))
        if set(changes) != {"login","role"} or changes["role"] not in ("member","viewer","remove","owner"):
            raise ValueError("请指定成员账号和角色")
        role = changes["role"]
        cur.execute("""SELECT a.user_id,u.status,m.role FROM wb_accounts a JOIN wb_users u USING(workspace_id,user_id)
                       LEFT JOIN wb_project_members m ON m.workspace_id=a.workspace_id AND m.user_id=a.user_id
                         AND m.project_id=%s WHERE a.workspace_id=%s AND a.login=%s FOR UPDATE""",
                    (project,wid,_login(changes["login"])))
        row = cur.fetchone()
        if not row or (role != "remove" and row["status"] != "active"):
            raise ValueError("未找到可用账号")
        target = row["user_id"]
        if row["role"] == "owner":
            raise storage.Conflict("请先移交工程，不能直接移除或降级负责人")
        if role == "remove":
            if not row["role"]:
                raise ValueError("不是本工程成员")
            cur.execute("DELETE FROM wb_project_members WHERE workspace_id=%s AND project_id=%s AND user_id=%s",
                        (wid,project,target))
        else:
            if role == "owner":
                if not row["role"]:
                    raise storage.Conflict("移交前请先添加该成员")
                cur.execute("""UPDATE wb_project_members SET role='member',revision=revision+1,granted_at=%s
                               WHERE workspace_id=%s AND project_id=%s AND user_id=%s AND role='owner'""",
                            (time.time(),wid,project,user["user_id"]))
                if cur.rowcount != 1:
                    raise storage.Conflict("工程负责人已变化")
            cur.execute("""INSERT INTO wb_project_members(workspace_id,project_id,user_id,role,revision,granted_at)
                           VALUES (%s,%s,%s,%s,1,%s)
                           ON DUPLICATE KEY UPDATE role=%s, revision=revision+1, granted_at=%s""",
                        (wid,project,target,role,time.time(),role,time.time()))
        audit(cur,user,"member."+role,target,project=project,reason=row["role"] or "new")
        return dict(user_id=target,role=role)
