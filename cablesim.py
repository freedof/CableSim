"""Manage one local CableSim Compose installation. Requires Python 3.9+."""
import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import http.client
import io
import json
import os
from pathlib import Path
import re
import runpy
import secrets
import socket
import subprocess
import sys
import tarfile
import webbrowser

ROOT = Path(__file__).resolve().parent
HOME = ROOT / ".cablesim"
ENV = ROOT / ".env"
STATE = HOME / "installation.json"
VOLUMES = ("mysql_data", "app_data", "mysql_config", "setup_config", "app_config")
DEFAULTS = {"WORKBENCH_PORT": "8765", "CABLESIM_ADMIN": "manager", "CABLESIM_ASSISTANT": "0"}
TASKS = """
import setup_cablesim as setup
from dynamics_solver_backend.mysql_identity import transaction
wid = setup.check(setup.configure("check")[0])
with transaction() as cur:
    cur.execute("SELECT COUNT(*) AS busy FROM wb_tasks WHERE workspace_id=%s AND "
                "status NOT IN ('completed','failed','partial','cancelled')", (wid,))
    print(cur.fetchone()["busy"])
"""
WEB_READY = """
import http.client, json, os, time
for attempt in range(40):
    conn = http.client.HTTPConnection("127.0.0.1", int(os.environ["WORKBENCH_PORT"]), timeout=3)
    try:
        conn.request("GET", "/api/health")
        res = conn.getresponse()
        info = json.loads(res.read())
        if res.status == 200 and all(info.get(k) for k in ("ok", "login_required", "solver_exists")):
            break
    except (OSError, ValueError, http.client.HTTPException):
        pass
    finally:
        conn.close()
    time.sleep(1)
else:
    raise SystemExit("Workbench did not become ready")
"""


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def settings(text):
    values = {}
    for line in text.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        key, eq, value = line.strip().partition("=")
        require(eq and key in (*DEFAULTS, "COMPOSE_PROJECT_NAME") and key not in values,
                "Unexpected or repeated .env field. Use plain KEY=value settings.")
        values[key] = value
    config = {**DEFAULTS, **values}
    name = config.get("COMPOSE_PROJECT_NAME")
    require(name is None or re.fullmatch("[a-z0-9][a-z0-9_-]{0,54}", name), "Invalid Compose project name.")
    port = config["WORKBENCH_PORT"]
    require(re.fullmatch("[1-9][0-9]{3,4}", port) and 1024 <= int(port) <= 65535
            and int(port) not in (2019, 3306, 8080), "Invalid or reserved WORKBENCH_PORT.")
    require(re.fullmatch("[a-zA-Z][a-zA-Z0-9_.-]{2,31}", config["CABLESIM_ADMIN"]), "Invalid admin name.")
    require(config["CABLESIM_ASSISTANT"] in ("0", "1"), "CABLESIM_ASSISTANT must be 0 or 1.")
    return config


def check_port(port):
    with socket.socket() as probe:
        try:
            probe.bind(("127.0.0.1", port))
        except OSError as e:
            raise RuntimeError(f"Local port {port} unavailable. Check .env and running services.") from e


@contextmanager
def lock():
    # Use an OS lock so a terminated launcher cannot leave a stale lock file.
    require(not HOME.is_symlink() and not (HOME / "lock").is_symlink(), "Unexpected link.")
    HOME.mkdir(mode=0o700, exist_ok=True)
    with (HOME / "lock").open("a+b") as f:
        f.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as e:
            raise RuntimeError("Another operation is in progress.") from e
        yield


def docker(*args, show=False, output=None, data=None):
    env = {k: v for k, v in os.environ.items() if not k.startswith(("COMPOSE_", "CABLESIM_", "WORKBENCH_"))}
    result = subprocess.run(["docker", *args], cwd=ROOT, env=env, input=data,
                            stdout=output if output is not None or show else subprocess.PIPE, check=True)
    return result.stdout.decode().strip() if result.stdout else ""


def engine():
    endpoint = os.getenv("DOCKER_HOST") if not os.getenv("DOCKER_CONTEXT") else None
    endpoint = endpoint or docker("context", "inspect", "--format", "{{.Endpoints.docker.Host}}")
    require(endpoint.startswith(("unix:///", "npipe:////./pipe/")), "Use a local Docker engine.")
    info = docker("info", "--format", "{{.ID}} {{.OSType}} {{.Architecture}}").split()
    require(len(info) == 3 and info[1:] in (["linux", "x86_64"], ["linux", "amd64"]),
            "Start Docker with Linux x86-64 containers.")
    require("--wait-timeout" in docker("compose", "up", "--help"), "Update Docker Compose to support --wait.")
    return info[0]


def snapshot(path, volumes, config, image):
    # The helper has no network, writable mounts or access to the Docker socket.
    mounts = []
    for role, name in volumes.items():
        mounts += ["--mount", f"type=volume,src={name},dst=/snapshot/{role},readonly,volume-nocopy"]
    folder = path.parent
    folder.mkdir(mode=0o700, exist_ok=True)
    tmp = path.with_suffix(".partial")
    with tmp.open("xb") as out:
        if os.name != "nt":
            os.fchmod(out.fileno(), 0o600)
        docker("run", "--rm", "--network", "none", "--read-only", "--user", "0:0",
               "--cap-drop", "ALL", "--cap-add", "DAC_OVERRIDE", *mounts, "--entrypoint", "tar",
               image, "-C", "/snapshot", "-cf", "-", *VOLUMES, output=out)
    with tarfile.open(tmp, "a") as archive:
        raw = json.dumps(config, sort_keys=True).encode()
        header = tarfile.TarInfo("installation.json")
        header.mode, header.size = 0o600, len(raw)
        archive.addfile(header, io.BytesIO(raw))
    with tarfile.open(tmp) as archive:
        found = {item.name.split("/")[0] for item in archive if item.isfile() and item.size}
        require(found == set(VOLUMES) | {"installation.json"}, "Incomplete backup. No upgrade.")
    sha = hashlib.sha256()
    with tmp.open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            sha.update(block)
    tmp.rename(path)
    path.with_suffix(".sha256").write_text(f"{sha.hexdigest()}  {path.name}\n", encoding="ascii")
    print("Verified private backup:", path.relative_to(ROOT), flush=True)


class Install:
    def __init__(self, action):
        require((ROOT / "compose.yaml").is_file(), "Extract the complete public source archive.")
        require(not any(p.is_symlink() for p in (ENV, STATE, HOME, HOME / "backups")), "Unexpected link.")
        original = ENV.read_text(encoding="utf-8-sig") if ENV.exists() else ""
        self.config = settings(original)
        self.port = int(self.config["WORKBENCH_PORT"])
        self.url = f"http://127.0.0.1:{self.port}/"
        self.state = json.loads(STATE.read_text(encoding="utf-8")) if STATE.exists() else None
        self.engine = engine()
        if self.state:
            require(self.state["engine"] == self.engine and all(
                self.state["config"][k] == self.config.get(k) for k in ("COMPOSE_PROJECT_NAME", "CABLESIM_ADMIN",
                                                                        "WORKBENCH_PORT")),
                "Wrong engine or installation settings. Restore the original .env and Docker context.")
        else:
            require(action == "start", "No managed installation here. Run start first.")
            check_port(self.port)
            if "COMPOSE_PROJECT_NAME" not in self.config:
                require(not docker("volume", "ls", "-q", "--filter",
                                   "label=com.docker.compose.project=freedof-cablesim-public"),
                        "Manual installation detected. Use its original Compose commands or specify a new project.")
                name = "freedof-" + secrets.token_hex(6)
                self.config["COMPOSE_PROJECT_NAME"] = name
                with ENV.open("a", encoding="utf-8") as f:
                    if original:
                        f.write("\n")
                    f.write("COMPOSE_PROJECT_NAME=" + name + "\n")
                    if not original:
                        for key, value in DEFAULTS.items():
                            f.write(key + "=" + value + "\n")
        self.name = self.config["COMPOSE_PROJECT_NAME"]
        self.volumes = {v: self.name + "_" + v for v in VOLUMES}
        self.image = self.name + "-workbench:local"
        self.compose("config", "-q")
        print("freedof CableSim |", self.name, "|", self.url, flush=True)
        volumes = self.volume_ids()
        if self.state is None:
            label = "label=com.docker.compose.project=" + self.name
            require(not volumes and not docker("ps", "-aq", "--filter", label)
                    and not docker("network", "ls", "-q", "--filter", label)
                    and not docker("image", "ls", "-q", self.image),
                    "Existing installation detected. Refusing to adopt or overwrite it.")
            self.save({})
        elif self.state["volumes"]:
            require(volumes == self.state["volumes"], "Volume missing or replaced. Restore the full set first.")

    def compose(self, *args, **kwargs):
        return docker("compose", "--env-file", ".env", "-p", self.name, "-f", "compose.yaml", *args, **kwargs)

    def volume_ids(self):
        names = set(docker("volume", "ls", "-q").splitlines()).intersection(self.volumes.values())
        if not names:
            return {}
        rows = json.loads(docker("volume", "inspect", *sorted(names)))
        ids = {}
        for item in rows:
            labels = item.get("Labels") or {}
            require(labels.get("com.docker.compose.project") == self.name and
                    self.volumes.get(labels.get("com.docker.compose.volume")) == item["Name"],
                    "Unrecognized volume owner.")
            ids[item["Name"]] = item["CreatedAt"]
        return ids

    def save(self, volumes):
        self.state = dict(config=self.config, engine=self.engine, volumes=volumes)
        tmp = STATE.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.state, sort_keys=True), encoding="utf-8")
        tmp.replace(STATE)

    def running(self):
        return set(self.compose("ps", "--services", "--status", "running").splitlines())

    def ready(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=8)
        try:
            conn.request("GET", "/api/health")
            res = conn.getresponse()
            info = json.loads(res.read())
            require(res.status == 200 and all(info.get(k) for k in ("ok", "login_required", "solver_exists")),
                    "Workbench not ready.")
        finally:
            conn.close()
        busy = int(self.compose("exec", "-T", "web", "python", "-", data=TASKS.encode()))
        print(f"Ready | solver OK | login required | unfinished tasks: {busy}", flush=True)
        return busy

    def start(self):
        active = self.running()
        if active != {"db", "web", "edge"}:
            if not active:
                check_port(self.port)
            else:
                require(not self.state["volumes"] and not active.intersection({"keys", "setup", "web"}),
                        "Partial startup. Inspect status before recovery.")
            mode = "--no-build" if self.state["volumes"] else "--build"
            print("Building and starting services..." if mode == "--build" else "Starting existing installation...",
                  flush=True)
            self.compose("up", "-d", mode, "--wait", "--wait-timeout", "300", show=True)
        self.ready()
        volumes = self.volume_ids()
        require(set(volumes) == set(self.volumes.values()), "Missing installation volumes.")
        self.save(volumes)

    @contextmanager
    def idle(self):
        require(self.running() == {"db", "web", "edge"}, "Partial service state. Check status first.")
        require(not self.ready(), "Unfinished tasks. Wait for them to finish.")
        # Block new requests while rechecking the queue, before stopping writers.
        self.compose("pause", "edge")
        try:
            require(int(self.compose("exec", "-T", "web", "python", "-", data=TASKS.encode())) == 0,
                    "Task submitted during maintenance. Try again later.")
            yield
        finally:
            self.compose("unpause", "edge")

    def stop(self):
        if not self.running():
            print("Already stopped.")
            return
        with self.idle():
            self.compose("stop", "web", "db")
        self.compose("stop", "edge")
        require(not self.running(), "Services did not stop.")
        print("Stopped. Data volumes retained.", flush=True)

    def prepare_assistant(self):
        """Build only optional layers while the manual workbench stays online."""
        require(not self.ready(), "Unfinished tasks. Wait for them to finish.")
        active = docker("inspect", "-f", "{{.Image}}", self.compose("ps", "-q", "web"))

        def inspect(image):
            meta = json.loads(docker("image", "inspect", image))[0]
            return meta["Id"], (meta["Config"].get("Labels") or {}).get("freedof.cablesim.assistant")

        previous, mode = inspect(self.image)
        require(previous == active and mode in ("0", "1"), "Check the installed image. Use update first.")
        if mode == "1":
            return None
        print("Preparing optional assistant dependencies. The workbench remains online.", flush=True)
        candidate = self.name + "-workbench:assistant-" + secrets.token_hex(6)
        try:
            docker("build", "--target", "workbench-1", "--build-arg", "CORE_IMAGE=" + self.image,
                   "-t", candidate, ".", show=True)
        except subprocess.CalledProcessError as exc:
            raise RuntimeError("Assistant build failed. Manual mode unchanged. Check the build log and retry.") from exc
        image, mode = inspect(candidate)
        require(mode == "1" and image != previous, "Assistant image was not built.")
        return previous, image

    def switch_assistant(self, enabled):
        original = ENV.read_bytes()
        value = "1" if enabled else "0"
        require(self.config == self.state["config"] == settings(original.decode("utf-8-sig")),
                "Installation settings changed. Check .env first.")
        new = dict(self.config, CABLESIM_ASSISTANT=value)
        key = b"CABLESIM_ASSISTANT="
        body = original.decode("utf-8-sig").encode()
        line = key + value.encode()
        body, replaced = re.subn(rb"(?m)^[ \t]*CABLESIM_ASSISTANT=[^\r\n]*", line, body)
        if not replaced:
            body += (b"" if body.endswith(b"\n") else b"\n") + line + b"\n"
        require(settings(body.decode()) == new, "Cannot change assistant setting.")
        if original.startswith(b"\xef\xbb\xbf"):
            body = b"\xef\xbb\xbf" + body

        def replace(data):
            tmp = HOME / ("settings-" + secrets.token_hex(8))
            with tmp.open("xb") as f:
                if os.name != "nt":
                    os.fchmod(f.fileno(), 0o600)
                f.write(data)
            tmp.replace(ENV)

        def restart():
            self.compose("up", "-d", "--no-deps", "--no-build", "web")
            # Public health uses the paused proxy. Probe the new web process directly.
            self.compose("exec", "-T", "web", "python", "-", data=WEB_READY.encode())

        prepared = self.prepare_assistant() if enabled else None
        with self.idle():
            require(ENV.read_bytes() == original, "Concurrent .env edit. No changes made.")
            if prepared:
                previous, image = prepared
                require(docker("image", "inspect", "-f", "{{.Id}}", self.image) == previous,
                        "Image changed during assistant setup.")
                docker("image", "tag", previous, self.name + "-workbench:before-assistant-" + secrets.token_hex(6))
            replace(body)
            try:
                if prepared:
                    docker("image", "tag", image, self.image)
                restart()
                require(ENV.read_bytes() == body, "Concurrent .env edit. Check status.")
                self.config = new
                self.save(self.state["volumes"])
            except BaseException:
                require(ENV.read_bytes() == body, "Concurrent .env edit. Check status.")
                replace(original)
                self.config = settings(original.decode("utf-8-sig"))
                if prepared:
                    docker("image", "tag", previous, self.image)
                restart()
                print("Assistant service setting restored.", flush=True)
                raise
        self.ready()

    def maintain(self, upgrade):
        require(self.state["volumes"], "Finish installation first.")
        active = bool(self.running())
        require(active or not upgrade, "Start and verify this installation before upgrading.")
        version = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + secrets.token_hex(3)
        image = docker("inspect", "-f", "{{.Image}}", self.compose("ps", "-aq", "web"))
        self.stop()
        try:
            for volume in self.volumes.values():
                require(not docker("ps", "-q", "--filter", "volume=" + volume), "Volume still in use.")
            snapshot(HOME / "backups" / (version + ".tar"), self.volumes, self.state, image)
            if upgrade:
                saved = self.name + "-workbench:before-" + version.lower()
                docker("image", "tag", image, saved)
                print("Previous image:", saved, flush=True)
                self.compose("build", "keys", show=True)
        except BaseException:
            if active:
                if upgrade:
                    docker("image", "tag", image, self.image)
                self.config = self.state["config"]
                self.compose("start", "edge", "db", "web", show=True)
            raise
        if active:
            self.start()

    def run(self, args):
        if args.action == "status":
            self.compose("ps", "-a", "--format", "table {{.Service}}\t{{.Status}}", show=True)
            if self.running():
                self.ready()
            else:
                print("Stopped.")
            return
        if args.action == "stop":
            return self.stop()
        if args.action in ("backup", "update"):
            require(args.action == "update" or self.config == self.state["config"], "Apply settings via update.")
            return self.maintain(args.action == "update")
        if args.action == "admin":
            require(sys.stdin.isatty() and sys.stdout.isatty(), "Use a private terminal.")
            self.ready()
            return self.compose("run", "--rm", "--no-deps", "setup", "admin", show=True)
        require(self.config == self.state["config"], "Settings changed. Use update after checking your .env.")
        if args.action == "assistant":
            require(self.state["volumes"] and self.running() == {"db", "web", "edge"},
                    "Run start before configuring the assistant.")
            self.ready()
            return runpy.run_path(str(ROOT / "assistant_setup.py"))["manage"](self)
        self.start()
        print("First login only: run the admin launcher in a private terminal. Do not record it.")
        print("Optional AI setup: assistant.bat (Windows) / bash assistant.sh (Linux).")
        if not args.no_open:
            if os.name == "nt":
                os.startfile(self.url)
            elif os.getenv("WSL_DISTRO_NAME"):
                try:
                    subprocess.run(["explorer.exe", self.url], check=False)
                except OSError:
                    print("Open", self.url, "in your browser.")
            elif os.getenv("DISPLAY") or os.getenv("WAYLAND_DISPLAY"):
                webbrowser.open(self.url)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("start", "stop", "status", "backup", "update", "admin", "assistant"))
    parser.add_argument("--no-open", action="store_true", help="Do not launch a browser")
    args = parser.parse_args()
    if sys.version_info < (3, 9):
        print("CableSim: Python 3.9 or newer required.", file=sys.stderr)
        return 1
    try:
        with lock():
            Install(args.action).run(args)
    except (KeyboardInterrupt, EOFError):
        print("Cancelled. Run status to check services.", file=sys.stderr)
        return 1
    except (OSError, ValueError, KeyError, RuntimeError, http.client.HTTPException, subprocess.CalledProcessError) as e:
        print("CableSim:", e, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
