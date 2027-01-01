"""Local CableSim installation. Never migrate or repair an existing workspace."""
import argparse
import getpass
import http.client
import json
import os
from pathlib import Path
import secrets
import shutil
import sys

ROOT = Path(__file__).resolve().parent
KEYS = Path("/keys")
sys.path[:0] = [str(ROOT / "tools"), str(ROOT / "tools/dynamics_solver_web_viewer")]


def create(path, text, mode=0o600):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)
    with os.fdopen(fd, "w", encoding="utf-8") as out:
        out.write(text)
    path.chmod(mode)


def seed(folder):
    """Only the network-less provisioning job has all three credential volumes."""
    db, setup, runtime = (folder / n for n in ("mysql", "install", "runtime"))
    expected = {db: {"id", "root", "users.sql"}, setup: {"id", "password"}, runtime: {"id", "password"}}
    if any(any(p.iterdir()) for p in expected):
        if not all(all((p / name).is_file() and (p / name).stat().st_size for name in names)
                   for p, names in expected.items()) or len({(p / "id").read_bytes() for p in expected}) != 1:
            raise ValueError("Credential volumes missing or mismatched; restore the matching set.")
        return
    installation = secrets.token_hex(16)
    for path in expected:
        create(path / "id", installation)
    create(db / "root", secrets.token_hex(32), 0o444)
    statements = []
    for path, user, extra in ((setup, "installer", ", CREATE, ALTER, REFERENCES"), (runtime, "workbench", "")):
        password = secrets.token_hex(32)
        create(path / "password", password)
        principal = f"'{user}'@'127.0.0.1'"
        statements += [f"CREATE USER {principal} IDENTIFIED BY '{password}';",
                       f"GRANT SELECT, INSERT, UPDATE, DELETE{extra} ON cablesim.* TO {principal};"]
    create(db / "users.sql", "\n".join(statements) + "\n", 0o444)


def configure(command):
    env = os.environ
    container = env.get("CABLESIM_CONTAINER") == "1"
    home = Path(env.get("CABLESIM_HOME") or Path.home() / "CableSim").resolve()
    if env.get("WORKBENCH_USER_ID") or env.get("WORKBENCH_DB", "mysql") != "mysql":
        raise ValueError("A MySQL login workspace is required.")
    env["WORKBENCH_DB"] = "mysql"
    env.setdefault("WORKBENCH_MYSQL_DATABASE", "cablesim")
    env.setdefault("WORKBENCH_SCHEDULER", "local")
    env.setdefault("WORKBENCH_WORKSPACE", str(home / "workspace"))
    env.setdefault("WORKBENCH_SCRATCH", str(home / "scratch"))
    env.setdefault("WORKBENCH_MODEL_KEY_DIR", str(home / "model-keys"))
    port = int(env.setdefault("WORKBENCH_PORT", "8765"))
    if not 1024 <= port <= 65535 or (container and port in (2019, 3306, 8080)):
        raise ValueError("Invalid or reserved WORKBENCH_PORT")
    if env["WORKBENCH_SCHEDULER"] != "local":
        raise ValueError("This installer supports only the local scheduler.")
    paths = []
    for key in ("WORKBENCH_WORKSPACE", "WORKBENCH_SCRATCH", "WORKBENCH_MODEL_KEY_DIR"):
        path = Path(env[key])
        if not path.is_absolute() or path.resolve() != path or path.parent == path:
            raise ValueError("Use a dedicated absolute directory without links for " + key)
        if any(path == p or p in path.parents or path in p.parents for p in paths):
            raise ValueError("Workspace, scratch and model keys must be separate.")
        paths.append(path)
    enabled = env.get("CABLESIM_ASSISTANT", "0")
    if enabled not in ("0", "1"):
        raise ValueError("CABLESIM_ASSISTANT must be 0 or 1.")
    env.update(WORKBENCH_OPENCODE=enabled, WORKBENCH_USER_AGENT=enabled,
               WORKBENCH_DISABLE_AGENT="0" if enabled == "1" else "1")
    if container:
        install = command in ("init", "admin")
        credentials = KEYS / ("install" if install else "runtime")
        env["WORKBENCH_MYSQL_USER"] = "installer" if install else "workbench"
        env["WORKBENCH_MYSQL_PASSWORD"] = (credentials / "password").read_text(encoding="ascii")
    else:
        suffix = "Release/dynamics_solver_run_case.exe" if os.name == "nt" else "dynamics_solver_run_case"
        env.setdefault("WORKBENCH_SOLVER_EXE", str(ROOT / "build/quickstart" / suffix))
        if not env.get("WORKBENCH_MYSQL_USER"):
            raise ValueError("Set WORKBENCH_MYSQL_USER to a dedicated database user.")
        if not env.get("WORKBENCH_MYSQL_PASSWORD"):
            env["WORKBENCH_MYSQL_PASSWORD"] = getpass.getpass("MySQL password: ")
    return paths[0], port, container


def check(workspace):
    from dynamics_solver_backend import accounts, mysql_drafts
    from dynamics_solver_backend.mysql_identity import transaction
    wid = accounts.ready_workspace(workspace)
    with transaction() as cur:
        if not mysql_drafts.available(cur, wid):
            raise ValueError("Draft storage is unavailable. Check the schema and workspace.")
    return wid


def initialize(workspace, login, install=None):
    from dynamics_solver_backend import accounts, mysql_admin
    from dynamics_solver_backend.mysql_identity import transaction
    marker = workspace / ".workbench/mysql.json"
    if marker.exists():
        check(workspace)
        print("Existing workspace verified. Accounts and data unchanged.")
        return
    if workspace.exists() and any(workspace.iterdir()):
        raise ValueError("Refusing to initialize a nonempty workspace.")
    login = accounts._login(login)
    # Serialize the empty-database check across simultaneous installers. mysql_admin
    # has its own independent DDL lock and identity/schema checks.
    with transaction() as guard:
        guard.execute("SELECT GET_LOCK(CONCAT('cablesim-',MD5(DATABASE())), 10) AS locked")
        if guard.fetchone()["locked"] != 1:
            raise ValueError("Another installation is in progress.")
        guard.execute("SHOW TABLES")
        if guard.fetchone() or (workspace.exists() and any(workspace.iterdir())):
            raise ValueError("Installation needs an empty database and a new workspace.")
        if install is not None:
            password = secrets.token_urlsafe(9)
            create(install / "initial", password)
        else:
            password = getpass.getpass("New administrator password (6-12 characters): ")
            if password != getpass.getpass("Confirm password: "):
                raise ValueError("Administrator passwords do not match.")
        accounts.validate_new_password(password)
        mysql_admin.initialize(workspace)
        mysql_admin.manage(workspace, "init-auth", name=login, initial_password=password)
        for command in ("init-drafts", "init-memory", "init-skills"):
            mysql_admin.manage(workspace, command)
        check(workspace)
        if install is not None:
            create(install / "login", login)
        print("Workspace created. Administrator:", login)


def first_login(workspace):
    check(workspace)
    path = KEYS / "install/initial"
    if not sys.stdin.isatty() or not sys.stdout.isatty() or not path.is_file():
        raise ValueError("Initial credentials unavailable or not an interactive terminal.")
    print("Login:", (path.parent / "login").read_text(encoding="utf-8"))
    print("Initial password:", path.read_text(encoding="ascii"))
    if input("Type OK when stored to remove this initial copy: ") == "OK":
        path.unlink()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("init", "start", "check", "health", "seed", "admin"))
    cmd = parser.parse_args().command
    if cmd in ("seed", "admin") and os.environ.get("CABLESIM_CONTAINER") != "1":
        parser.error("Only available inside the installer")
    if cmd == "seed":
        return seed(KEYS)
    workspace, port, container = configure(cmd)
    if cmd == "admin":
        return first_login(workspace)
    from dynamics_solver_backend import solver
    solver.require_executable(solver.solver_path())
    if not shutil.which("node") or not (ROOT / "tools/dynamics_solver_web_viewer/vendor.bundle.js").is_file():
        raise ValueError("Install Node.js and build the frontend first.")
    if container and cmd == "start" and os.environ["WORKBENCH_OPENCODE"] == "1":
        if not Path(os.environ["WORKBENCH_OPENCODE_EXE"]).is_file():
            raise ValueError("Assistant image required. Build with CABLESIM_ASSISTANT=1 or use the assistant launcher.")
    if cmd == "init":
        return initialize(workspace, os.environ.get("CABLESIM_ADMIN", "manager"),
                          KEYS / "install" if container else None)
    check(workspace)
    if cmd == "health":
        conn = http.client.HTTPConnection("127.0.0.1", 8080 if container else port, timeout=4)
        conn.request("GET", "/api/health", headers={"Host": f"127.0.0.1:{port}"})
        response = conn.getresponse()
        status = json.loads(response.read())
        if response.status != 200 or not all(status[k] for k in ("ok", "solver_exists", "login_required")):
            raise ValueError("Workbench not ready.")
    elif cmd == "start":
        import server
        return server.main()
    else:
        print("Login, workspace, draft storage, frontend and solver: ready.")


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, RuntimeError) as exc:
        sys.exit(f"Setup stopped: {exc}")
