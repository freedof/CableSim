"""Explicit MySQL principals for sessions, assigned work and offline maintenance."""
import atexit
from contextlib import contextmanager, suppress
import os
import re
import threading
import time

from . import storage
from .identity import AccessDenied, IdentityUnavailable, display_name


SCHEMA_VERSION = 1


def _settings():
    host = os.environ.get("WORKBENCH_MYSQL_HOST", "127.0.0.1")
    port = os.environ.get("WORKBENCH_MYSQL_PORT", "3306")
    database = os.environ.get("WORKBENCH_MYSQL_DATABASE", "")
    user = os.environ.get("WORKBENCH_MYSQL_USER")
    password = os.environ.get("WORKBENCH_MYSQL_PASSWORD")
    if (not re.fullmatch(r"[a-zA-Z0-9_]{1,64}", database) or not user or not password
            or not re.fullmatch(r"[0-9]{1,5}", port) or not 1 <= int(port) <= 65535):
        raise IdentityUnavailable("请配置独立的 MySQL 库名、账号、密码和有效端口")
    options = dict(host=host, port=int(port), database=database, user=user, password=password,
                   charset="utf8mb4", autocommit=False, connect_timeout=5, read_timeout=10,
                   write_timeout=10, local_infile=False)
    ca = os.environ.get("WORKBENCH_MYSQL_CA")
    if ca:
        options.update(ssl_ca=ca, ssl_verify_cert=True, ssl_verify_identity=True)
    elif host not in ("127.0.0.1", "::1", "localhost"):
        raise IdentityUnavailable("远程 MySQL 必须配置 WORKBENCH_MYSQL_CA")
    return options


def _close(connection):
    # A close failure must not mask a completed commit or the original exception.
    with suppress(Exception):
        connection.close()


class _ReadPool:
    """Process-local idle connections for fixed authorization queries only."""
    lifetime = 60

    def __init__(self):
        self.lock = threading.Lock()
        self.idle = []

    def take(self, key, driver):
        now = time.monotonic()
        with self.lock:
            old, self.idle = self.idle, []
            stale = []
            for saved, born, con in old:
                if saved == key and now - born < self.lifetime:
                    self.idle.append((saved, born, con))
                else:
                    stale.append(con)
        for con in stale:
            _close(con)
        while True:
            with self.lock:
                if not self.idle:
                    return None
                saved, born, con = self.idle.pop()
            if saved == key and time.monotonic()-born < self.lifetime:
                try:
                    con.ping(reconnect=False)
                    return born, con
                except (driver.MySQLError, OSError):
                    pass
            _close(con)

    def put(self, key, born, con, limit):
        with self.lock:
            if len(self.idle) < limit and time.monotonic()-born < self.lifetime:
                self.idle.append((key, born, con))
                return
        _close(con)

    def clear(self):
        with self.lock:
            idle, self.idle = self.idle, []
        for _, _, con in idle:
            _close(con)


_reads = _ReadPool()
atexit.register(lambda: _reads.clear())


def _after_fork():
    # Never ping or send COM_QUIT on a socket inherited from the parent.
    global _reads
    _reads = _ReadPool()


if hasattr(os, "register_at_fork"):
    os.register_at_fork(after_in_child=_after_fork)


def _read_limit():
    value = os.environ.get("WORKBENCH_MYSQL_AUTH_POOL_SIZE", "4")
    if not re.fullmatch(r"[0-9]{1,2}", value) or int(value)>32:
        raise IdentityUnavailable("WORKBENCH_MYSQL_AUTH_POOL_SIZE 必须为 0 至 32")
    return int(value)


def _pool_key(settings, driver):
    ca = settings.get("ssl_ca")
    if ca:
        try:
            info = os.stat(ca)
        except OSError:
            raise IdentityUnavailable("无法核实 MySQL CA 文件") from None
        ca = (os.path.realpath(ca), info.st_ino, info.st_mtime_ns, info.st_size)
    return (driver.connect, storage.digest(repr(sorted(settings.items())).encode("utf-8")), ca)


@contextmanager
def transaction(*, authorization_read=False):
    """All writes, named locks and general-purpose cursors keep a dedicated socket."""
    try:
        import pymysql
    except ImportError:
        raise IdentityUnavailable("MySQL 模式需要安装 requirements-mysql.txt") from None
    con = None
    try:
        settings = _settings()
        limit = _read_limit() if authorization_read else 0
        if authorization_read and not limit:
            _reads.clear()
        key = _pool_key(settings, pymysql) if limit else None
        pool = _reads
        lease = pool.take(key, pymysql) if limit else None
        if lease is None:
            born = time.monotonic()
            con = pymysql.connect(cursorclass=pymysql.cursors.DictCursor, **settings)
        else:
            born, con = lease
        with con.cursor() as cur:
            if authorization_read:
                cur.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            yield cur
        con.commit()
        if limit and pool is _reads:
            pool.put(key, born, con, limit)
            con = None
    except pymysql.MySQLError:
        raise IdentityUnavailable("MySQL 操作未确认，请检查连接、授权和库版本；未切换数据库") from None
    finally:
        # Closing a failed transaction rolls it back. Never retry a query or a commit.
        if con is not None:
            _close(con)


def workspace_id(marker):
    try:
        value = storage.read(marker)
        if value["schema_version"] == SCHEMA_VERSION and re.fullmatch("[0-9a-f]{32}", value["workspace_id"]):
            return value["workspace_id"]
    except (OSError, ValueError, KeyError, TypeError):
        pass
    raise IdentityUnavailable("MySQL 工作区未登记或登记文件损坏，请检查 mysql.json")


class MySQLIdentity:
    backend = "mysql"

    @classmethod
    def maintenance(cls, marker):
        """Host-only provisioning and infrastructure. Never accepted as a login session."""
        if os.environ.get("WORKBENCH_USER_ID") or os.environ.get("WORKBENCH_DB", "").strip().lower() != "mysql":
            raise IdentityUnavailable("维护命令需要 MySQL，不能指定固定身份")
        wid = workspace_id(marker)
        with transaction() as cur:
            cur.execute("SELECT bootstrap_user FROM wb_workspaces WHERE workspace_id=%s", (wid,))
            row = cur.fetchone()
        if not row:
            raise IdentityUnavailable("未登记此工作区")
        actor = cls(marker, row["bootstrap_user"])
        if actor.workspace_id != wid:
            raise IdentityUnavailable("工作区已改变")
        return actor

    def __init__(self, marker, actor_id):
        self.workspace_id = workspace_id(marker)
        self.history_batch = storage.read(marker).get("history_batch")
        self.session_enabled = storage.read(marker).get("auth") == "session"
        self.actor_id = actor_id
        if not isinstance(actor_id, str) or not re.fullmatch("[0-9a-f]{32}", actor_id):
            raise IdentityUnavailable("无效的服务端用户编号")

    def session(self, *, write=False):
        return self._session(write=write)

    @contextmanager
    def _session(self, *, write=False, authorization_read=False):
        with transaction(authorization_read=authorization_read and not write) as cur:
            if not write and not authorization_read:
                # Permissions, task state and resume cursor must see one committed snapshot.
                cur.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
            # The workspace registration and actor come from the host, never a tool argument.
            cur.execute("SELECT schema_version FROM wb_schema WHERE singleton=1")
            schema = cur.fetchone()
            if not schema or schema["schema_version"] != SCHEMA_VERSION:
                raise IdentityUnavailable("MySQL 库版本不符，未重新初始化")
            if write:
                cur.execute("""SELECT @@global.read_only OR @@global.super_read_only
                               OR @@session.transaction_read_only AS blocked""")
                if cur.fetchone()["blocked"]:
                    raise IdentityUnavailable("MySQL 当前只读，已暂停工作区写入")
                # DDL is not atomic. Preserve the old file-only schema, but block a half-installed task catalog.
                cur.execute("""SELECT COUNT(*) AS n, SUM(table_name='wb_task_events') AS events_installed
                               FROM information_schema.tables
                               WHERE table_schema=DATABASE() AND table_name IN
                               ('wb_tasks','wb_task_steps','wb_task_attempts','wb_task_events')""")
                tables = cur.fetchone()
                # A complete pre-event catalog can still manage projects. Task writes require events.
                if tables["n"] not in (0, 4) and not (tables["n"] == 3 and not tables["events_installed"]):
                    raise IdentityUnavailable("任务表安装不完整，已暂停写入，请恢复完整备份")
            cur.execute("""
                SELECT w.workspace_id, u.user_id, u.display_name, u.status,
                       u.created_at, u.user_id = w.bootstrap_user AS is_manager
                FROM wb_workspaces w
                LEFT JOIN wb_users u ON u.workspace_id=w.workspace_id
                    AND u.user_id=%s
                WHERE w.workspace_id=%s""" + (" FOR UPDATE" if write else ""),
                        (self.actor_id, self.workspace_id))
            user = cur.fetchone()
            if not user:
                raise IdentityUnavailable("MySQL 工作区不符，未重新初始化")
            if user["status"] != "active":
                raise AccessDenied("当前用户不属于此工作区或已停用")
            if hasattr(self, "session_key"):
                cur.execute("""SELECT 1 FROM wb_sessions WHERE workspace_id=%s AND user_id=%s
                               AND token_hash=%s AND expires>%s""", (self.workspace_id, self.actor_id,
                                                                        self.session_key, time.time()))
                if not cur.fetchone():
                    from .accounts import SignInRequired
                    raise SignInRequired("登录已失效，请重新登录")
            yield cur, dict(user, **schema)

    def me(self):
        with self._session(authorization_read=True) as (_, user):
            return user

    def rename(self, name):
        name = display_name(name)
        with self.session(write=True) as (cur, user):
            cur.execute("UPDATE wb_users SET display_name=%s WHERE workspace_id=%s AND user_id=%s",
                        (name, self.workspace_id, user["user_id"]))
            return dict(user, display_name=name)

    def visible_projects(self):
        with self._session(authorization_read=True) as (cur, user):
            cur.execute("""SELECT p.project_id, m.role FROM wb_projects p
                           LEFT JOIN wb_project_members m ON m.workspace_id=p.workspace_id
                             AND m.project_id=p.project_id AND m.user_id=%s
                           WHERE p.workspace_id=%s""", (user["user_id"], self.workspace_id))
            return {row["project_id"] for row in cur if row["role"]}

    def _access(self, cur, user, project_id, *, lock=False):
        cur.execute("""SELECT m.role, m.revision, m.granted_at FROM wb_projects p
                       LEFT JOIN wb_project_members m ON m.workspace_id=p.workspace_id
                         AND m.project_id=p.project_id AND m.user_id=%s
                       WHERE p.workspace_id=%s AND p.project_id=%s""" + (" FOR UPDATE" if lock else ""),
                    (user["user_id"], self.workspace_id, project_id))
        row = cur.fetchone()
        if not row or not row["role"]:
            raise AccessDenied("当前用户无权访问该工程")
        status = "owned" if row["role"] == "owner" else "member"
        permissions = ["read"]
        if row["role"] in ("owner","member"):
            permissions.extend(["write", "run", "cancel"])
        elif row["role"] == "editor":
            permissions.extend(["write"])
        return dict(project_id=project_id, workspace_id=self.workspace_id, user_id=user["user_id"],
                    status=status, role=row["role"],
                    revision=row["revision"], granted_at=row["granted_at"],
                    permissions=permissions)

    def require(self, project_id, action="read"):
        check = self.session(write=True) if action=="write" else self._session(authorization_read=True)
        with check as (cur, user):
            access = self._access(cur, user, project_id)
            if action not in access["permissions"]:
                raise AccessDenied("该工程只读，请先核对归属")
            return access

    @contextmanager
    def owner(self, project_id, project_name):
        if project_id == "legacy":
            raise AccessDenied("不能认领非版本化工况")
        with self.session(write=True) as (cur, user):
            now = time.time()
            cur.execute("INSERT INTO wb_projects(workspace_id,project_id,name,registered_at) VALUES (%s,%s,%s,%s)",
                        (self.workspace_id, project_id, project_name, now))
            cur.execute("""INSERT INTO wb_project_members
                           (workspace_id,project_id,user_id,role,revision,granted_at)
                           VALUES (%s,%s,%s,'owner',1,%s)""",
                        (self.workspace_id, project_id, user["user_id"], now))
            yield self._access(cur, user, project_id)
