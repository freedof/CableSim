"""Offline F22 management. Only use an explicitly provisioned, dedicated database."""
import argparse
import json
import os
from pathlib import Path
import time

from . import storage
from . import accounts, mysql_drafts
from .file_catalog import HISTORY_TABLES, TABLES as FILE_TABLES
from .identity import AccessDenied, IdentityUnavailable, display_name
from .mysql_identity import MySQLIdentity, SCHEMA_VERSION, transaction
from .mysql_tasks import TABLES as TASK_TABLES
from .mysql_pool import TABLES as POOL_TABLES


# No database creation, upgrades, DROP or implicit repair on a normal application request.
_TABLES = {
    "wb_schema": """
        singleton TINYINT PRIMARY KEY CHECK (singleton=1), schema_version INT NOT NULL""",
    "wb_workspaces": """
        workspace_id CHAR(32) PRIMARY KEY, bootstrap_user CHAR(32) NOT NULL, created_at DOUBLE NOT NULL""",
    "wb_users": """
        workspace_id CHAR(32) NOT NULL, user_id CHAR(32) NOT NULL,
        display_name VARCHAR(40) NOT NULL, status ENUM('active','disabled') NOT NULL,
        created_at DOUBLE NOT NULL, PRIMARY KEY(workspace_id,user_id),
        FOREIGN KEY(workspace_id) REFERENCES wb_workspaces(workspace_id)""",
    "wb_projects": """
        workspace_id CHAR(32) NOT NULL, project_id VARCHAR(80) NOT NULL,
        name VARCHAR(80) NOT NULL, registered_at DOUBLE NOT NULL,
        PRIMARY KEY(workspace_id,project_id),
        FOREIGN KEY(workspace_id) REFERENCES wb_workspaces(workspace_id)""",
    "wb_project_members": """
        workspace_id CHAR(32) NOT NULL, project_id VARCHAR(80) NOT NULL, user_id CHAR(32) NOT NULL,
        role ENUM('owner','editor') NOT NULL, revision INT NOT NULL, granted_at DOUBLE NOT NULL,
        owner_slot TINYINT GENERATED ALWAYS AS (IF(role='owner',1,NULL)) STORED,
        PRIMARY KEY(workspace_id,project_id,user_id), UNIQUE(workspace_id,project_id,owner_slot),
        FOREIGN KEY(workspace_id,project_id) REFERENCES wb_projects(workspace_id,project_id),
        FOREIGN KEY(workspace_id,user_id) REFERENCES wb_users(workspace_id,user_id)""",
}


def _schema(*, extend=None):
    # MySQL DDL commits separately. Serialize initial provisioning even across workspaces.
    with transaction() as cur:
        cur.execute("SELECT GET_LOCK(CONCAT('wb-init-',MD5(DATABASE())), 10) AS acquired")
        if cur.fetchone()["acquired"] != 1:
            raise IdentityUnavailable("管理库初始化正忙")
        cur.execute("SHOW TABLES")
        names = {next(iter(row.values())) for row in cur}
        files = {**_TABLES, **FILE_TABLES, **HISTORY_TABLES}
        tables = {**files, **TASK_TABLES}
        names.discard("wb_agent_plans")
        names.discard("wb_agent_memories")
        names.discard("wb_agent_knowledge")
        names.discard("wb_personal_skills")
        existing_drafts = names.intersection(mysql_drafts.HISTORY)
        names -= existing_drafts
        if extend == "init-drafts":
            if names not in (set(tables) | set(accounts.TABLES),
                             set(tables) | set(POOL_TABLES) | set(accounts.TABLES)):
                raise IdentityUnavailable("草稿需要完整的工作台和登录表")
            _check_version(cur)
            mysql_drafts.install(cur, existing_drafts)
            return
        if extend == "init-skills":
            if names not in (set(tables) | set(accounts.TABLES),
                             set(tables) | set(POOL_TABLES) | set(accounts.TABLES)):
                raise IdentityUnavailable("个人技能需要完整的工作台和登录表")
            _check_version(cur)
            from .skill_store import DDL
            cur.execute(DDL)
            return
        if extend == "init-memory":
            if names not in (set(tables) | set(accounts.TABLES),
                             set(tables) | set(POOL_TABLES) | set(accounts.TABLES)):
                raise IdentityUnavailable("记忆库需要完整的工作台和登录表")
            _check_version(cur)
            from .mysql_memory import DDL
            cur.execute(DDL)
            return
        if extend == "init-plans":
            if names != set(tables) | set(POOL_TABLES) | set(accounts.TABLES):
                raise IdentityUnavailable("计划库需要完整的任务池和登录表")
            _check_version(cur)
            from .mysql_plans import DDL
            cur.execute(DDL)
            return
        if extend == "init-auth":
            if names - set(accounts.TABLES) not in (set(tables),set(tables) | set(POOL_TABLES)):
                raise IdentityUnavailable("启用登录前需要完整工作台任务库")
            _check_version(cur)
            cur.execute("SHOW COLUMNS FROM wb_project_members LIKE 'role'")
            definition = cur.fetchone()["Type"]
            if definition == "enum('owner','editor')":
                cur.execute("ALTER TABLE wb_project_members MODIFY role ENUM('owner','editor','member','viewer') NOT NULL")
            elif definition != "enum('owner','editor','member','viewer')":
                raise IdentityUnavailable("成员表版本不匹配")
            for table, ddl in accounts.TABLES.items():
                if table not in names:
                    cur.execute(f"CREATE TABLE {table} ({ddl}) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin")
            return
        if set(accounts.TABLES) <= names:
            names -= set(accounts.TABLES)
        if names == set(tables) | set(POOL_TABLES):
            return _check_version(cur)
        if extend == "init-pool":
            if names != set(tables):
                raise IdentityUnavailable("请先在完整的任务库上执行 init-events")
            _check_version(cur)
            for table, definition in POOL_TABLES.items():
                cur.execute(f"CREATE TABLE {table} ({definition}) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin")
            return
        prior_tasks = set(tables) - {"wb_task_events"}
        if extend == "init-files" and names == prior_tasks:
            return _check_version(cur)
        if extend == "init-files" and names != set(tables):
            tables = files
        allowed = {
            None: (set(), set(tables)),
            "init-files": (set(_TABLES), set(_TABLES) | set(FILE_TABLES), set(tables)),
            "init-tasks": (set(files), prior_tasks, set(tables)),
            "init-events": (prior_tasks, set(tables)),
        }
        if names not in allowed[extend]:
            raise IdentityUnavailable("请指定独立空库或完整的前置工作台库，不修改已有表")
        if names:
            _check_version(cur)
        for table, definition in tables.items():
            if table not in names:
                cur.execute(f"CREATE TABLE {table} ({definition}) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin")
        if not names:
            cur.execute("INSERT INTO wb_schema VALUES (1,%s)", (SCHEMA_VERSION,))


def _check_version(cur):
    cur.execute("SELECT schema_version FROM wb_schema WHERE singleton=1")
    row = cur.fetchone()
    if not row or row["schema_version"] != SCHEMA_VERSION:
        raise IdentityUnavailable("管理库版本不符，未自动升级")


def _insert_user(cur, wid, user_id, name, now):
    cur.execute("""INSERT INTO wb_users(workspace_id,user_id,display_name,status,created_at)
                   VALUES (%s,%s,%s,'active',%s)""", (wid, user_id, display_name(name), now))


def initialize(workspace, name="工作区管理员"):
    if os.environ.get("WORKBENCH_DB", "").strip().lower() != "mysql" or os.environ.get("WORKBENCH_USER_ID"):
        raise IdentityUnavailable("初始化需要 MySQL，不能指定固定身份")
    workspace = Path(workspace).resolve()
    folder = storage.local(workspace, ".workbench")
    marker = storage.local(folder, "mysql.json")
    with storage.writer(folder):
        if (folder / "workbench.sqlite3").exists():
            raise IdentityUnavailable("已有 SQLite 记录，请先在隔离副本核对，不能直接覆盖")
        if not marker.exists():
            _schema()
            wid, user_id, now = storage.uid(), storage.uid(), time.time()
            with transaction() as cur:
                cur.execute("INSERT INTO wb_workspaces VALUES (%s,%s,%s)", (wid, user_id, now))
                _insert_user(cur, wid, user_id, name, now)
                # An interrupted commit leaves a marker that fails closed, not a second identity.
                storage.write(marker, dict(workspace_id=wid, schema_version=SCHEMA_VERSION))
        return MySQLIdentity.maintenance(marker).me()


def manage(workspace, command, *, name=None, user_id=None, initial_password=None, **limits):
    if initial_password is not None and command != "init-auth":
        raise ValueError("初始口令仅可用于首次启用登录")
    # Administrative commands are host-only. They are not registered as tools or HTTP routes.
    if command == "init":
        return initialize(workspace, "工作区管理员" if name is None else name)
    identity = MySQLIdentity.maintenance(storage.local(Path(workspace).resolve(), ".workbench", "mysql.json"))
    if command == "draft-cleanup":
        from .draft_cleanup import maintain
        return maintain(identity, Path(workspace).resolve(), **limits)
    if command == "init-knowledge":
        if (os.environ.get("WORKBENCH_DB", "").strip().lower() != "mysql"
                or os.environ.get("WORKBENCH_USER_ID") or not identity.me()["is_manager"]):
            raise IdentityUnavailable("请选择 MySQL 管理工作区并取消开发身份")
        from .knowledge_store import provision
        provision(identity.workspace_id)
        return dict(workspace_id=identity.workspace_id, knowledge="ready")
    if command in ("init-plans", "init-memory", "init-skills", "init-drafts"):
        if (not accounts.enabled(workspace) or os.environ.get("WORKBENCH_USER_ID")
                or not identity.me()["is_manager"]):
            raise IdentityUnavailable("请先启用 MySQL 登录并取消开发身份")
        if command == "init-drafts":
            _schema(extend=command)
            mysql_drafts.enable(identity)
            return dict(workspace_id=identity.workspace_id, drafts="ready")
        if command == "init-skills":
            _schema(extend=command)
            return dict(workspace_id=identity.workspace_id, skills="ready")
        if command == "init-memory":
            _schema(extend=command)
            return dict(workspace_id=identity.workspace_id, memory="ready")
        with identity.session() as (cur, _):
            cur.execute("SELECT 1 FROM wb_pool_policy WHERE workspace_id=%s", (identity.workspace_id,))
            if not cur.fetchone():
                raise IdentityUnavailable("请先配置任务池")
        _schema(extend=command)
        return dict(workspace_id=identity.workspace_id, plans="ready")
    if command in ("init-auth", "bind-login"):
        if os.environ.get("WORKBENCH_DB","").strip().lower() != "mysql" or os.environ.get("WORKBENCH_USER_ID"):
            raise IdentityUnavailable("请选择 MySQL 并取消开发身份")
        identity.me()  # Check that this database owns the workspace before changing the schema.
        if command == "init-auth" and identity.session_enabled:
            raise storage.Conflict("已经启用登录，请使用 bind-login 重置密码")
        if command == "bind-login" and not accounts.enabled(workspace):
            raise IdentityUnavailable("请先执行 init-auth")
        if initial_password is None:
            import getpass
            initial_password = getpass.getpass("新密码（6 至 12 位）：")
            if getpass.getpass("再次输入：") != initial_password:
                raise ValueError("两次密码不同")
        if command == "init-auth":
            _schema(extend=command)
            return accounts.activate(workspace, name, initial_password)
        return accounts.provision(identity, name, initial_password, user_id=user_id)
    if command in ("disable","enable") and identity.session_enabled:
        return accounts.set_status(identity,user_id,"disabled" if command == "disable" else "active")
    if command in ("init-files", "init-tasks", "init-events", "init-pool"):
        if not identity.me()["is_manager"]:
            raise AccessDenied("仅工作区管理员可初始化表")
        if command == "init-pool":
            caps = dict(max_total=3, max_user=2, max_project=2, max_batch=1, max_worker=2)
            if limits.keys() - caps.keys() or any(type(n) is not int or not 1 <= n <= 128 for n in limits.values()):
                raise ValueError("计算名额必须在 1 至 128 之间")
            caps.update(limits)
            _schema(extend=command)
            with identity.session(write=True) as (cur, _):
                cur.execute("""INSERT INTO wb_pool_policy VALUES (%s,%s,%s,%s,%s,%s)
                               ON DUPLICATE KEY UPDATE workspace_id=VALUES(workspace_id)""",
                            (identity.workspace_id, *caps.values()))
                cur.execute("SELECT * FROM wb_pool_policy WHERE workspace_id=%s", (identity.workspace_id,))
                return cur.fetchone()
        _schema(extend=command)
        return {"workspace_id": identity.workspace_id, command[5:]: "ready"}
    wid = identity.workspace_id
    with identity.session(write=command != "list-users") as (cur, manager):
        if command == "add-user":
            user_id = storage.uid()
            _insert_user(cur, wid, user_id, name, time.time())
        elif command in ("enable", "disable"):
            if command == "disable":
                cur.execute("SELECT 1 FROM wb_project_members WHERE workspace_id=%s AND user_id=%s LIMIT 1",
                            (wid, user_id))
                if cur.fetchone() or user_id == manager["user_id"]:
                    raise AccessDenied("不能停用工作区管理员或仍负责工程的用户")
            status = "active" if command == "enable" else "disabled"
            cur.execute("UPDATE wb_users SET status=%s WHERE workspace_id=%s AND user_id=%s",
                        (status, wid, user_id))
        elif command != "list-users":
            raise ValueError("未知管理操作")
        query = "SELECT user_id,display_name,status,created_at FROM wb_users WHERE workspace_id=%s"
        if command == "list-users":
            cur.execute(query + " ORDER BY created_at,user_id", (wid,))
            return list(cur.fetchall())
        cur.execute(query + " AND user_id=%s", (wid, user_id))
        row = cur.fetchone()
        if not row:
            raise ValueError("当前工作区不存在该用户")
        return row


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workspace", type=Path)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("init").add_argument("--name")
    commands.add_parser("list-users")
    commands.add_parser("init-files")
    commands.add_parser("init-tasks")
    commands.add_parser("init-events")
    commands.add_parser("init-auth").add_argument("name", metavar="ADMIN_LOGIN")
    commands.add_parser("init-plans")
    commands.add_parser("init-memory")
    commands.add_parser("init-skills")
    commands.add_parser("init-drafts")
    commands.add_parser("draft-cleanup").add_argument("--confirm", metavar="PLAN_SHA256")
    commands.add_parser("init-knowledge")
    bind = commands.add_parser("bind-login")
    bind.add_argument("user_id")
    bind.add_argument("name", metavar="LOGIN")
    pool = commands.add_parser("init-pool")
    for field in ("total", "user", "project", "batch", "worker"):
        pool.add_argument("--max-"+field, type=int, default=argparse.SUPPRESS)
    commands.add_parser("add-user").add_argument("name")
    for action in ("enable", "disable"):
        commands.add_parser(action).add_argument("user_id")
    try:
        args = parser.parse_args()
        result = manage(**vars(args))
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
