"""Standalone pull worker. No workspace mounts or database credentials."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import http.client
import json
import os
from pathlib import Path
import shutil
import ssl
import threading
import time
from urllib.parse import urlsplit

from . import solver, storage
from .file_service import describe
from .pool_gateway import tls_args


class RemoteError(OSError):
    def __init__(self, status):
        super().__init__("调度服务响应 " + str(status))
        self.status = status


class Client:
    def __init__(self, endpoint, worker, *, tls=None, token=None):
        self.url = urlsplit(endpoint)
        self.worker = storage.checked_id(worker)
        self.tls, self.token = tls, token
        if self.url.path not in ("", "/") or self.url.query or self.url.username or not self.url.hostname:
            raise ValueError("需要独立的调度服务地址")
        if tls is not None:
            if self.url.scheme != "https":
                raise ValueError("远程调度必须使用 HTTPS")
        elif self.url.scheme != "http" or self.url.hostname != "127.0.0.1" or not token:
            raise ValueError("仅回环调试可不使用双向 TLS")

    def post(self, name, *, upload=None, download=None, **data):
        headers = {"X-Worker": self.worker}
        if self.tls:
            conn = http.client.HTTPSConnection(self.url.hostname, self.url.port, context=self.tls, timeout=30)
        else:
            conn = http.client.HTTPConnection(self.url.hostname, self.url.port, timeout=30)
            headers["Authorization"] = "Bearer " + self.token
        try:
            if upload:
                meta = describe(upload)
                headers["Content-Length"] = str(meta["size_bytes"])
                headers["X-Transfer"] = json.dumps(dict(data, sha256=meta["sha256"]))
                with upload.open("rb") as src:
                    conn.request("POST", "/"+name, src, headers)
            else:
                conn.request("POST", "/"+name, json.dumps(data, allow_nan=False).encode(), headers)
            with conn.getresponse() as reply:
                if reply.status != 200:
                    raise RemoteError(reply.status)
                if download:
                    download.parent.mkdir(parents=True, exist_ok=True)
                    with download.open("xb") as dest:
                        shutil.copyfileobj(reply, dest, 1024**2)
                    return
                return json.load(reply)
        finally:
            conn.close()


class Worker:
    def __init__(self, client, solver_exe, scratch, slots=1):
        self.client = client
        self.exe = Path(solver_exe).resolve(strict=True)
        solver.require_executable(self.exe)
        self.build = describe(self.exe)["sha256"]
        self.root = storage.local(Path(scratch).resolve(), client.worker)
        self.root.mkdir(parents=True, exist_ok=True)
        self.instance = storage.uid()
        self.slots = slots

    def deliver(self, folder):
        saved = storage.read(folder/"delivery.json")
        ticket, result = saved["ticket"], saved["result"]
        state = self.client.post("delivery", ticket=ticket)["state"]
        if state != result["status"]:
            if state != "publish_pending":
                for name in ["run.log", *("output/"+n for n in result["files"])]:
                    self.client.post("upload", ticket=ticket, upload=storage.local(folder, name), filename=name)
            self.client.post("finish", ticket=ticket, result=result)
        # Remove only the exact private lease directory after a confirmed delivery.
        if folder.parent == self.root and folder.name == ticket["run_id"]+"-"+str(ticket["generation"]):
            shutil.rmtree(folder)

    def once(self):
        reply = self.client.post("claim", instance_id=self.instance, build=self.build, slots=self.slots,
                                 free_bytes=shutil.disk_usage(self.root).free)
        ticket, spec = reply["ticket"], reply["spec"]
        if not ticket:
            return False
        folder = storage.local(self.root, ticket["run_id"]+"-"+str(ticket["generation"]))
        folder.mkdir()
        (folder/"output").mkdir()
        for name, sha in {"case.json": spec["input_hash"], **spec["assets"]}.items():
            dest = storage.local(folder/"input", name)
            self.client.post("input", ticket=ticket, filename="input/"+name, download=dest)
            if describe(dest)["sha256"] != sha:
                raise ValueError("输入文件摘要不符")
        if describe(self.exe)["sha256"] != spec["solver_build"]:
            raise ValueError("执行文件发生变化")
        if not self.client.post("start", ticket=ticket)["start"]:
            return False
        task = solver.ActiveRun(folder, True)
        done = threading.Event()

        def monitor():
            seq = 0
            while not done.wait(.6):
                seq += 1
                try:
                    report = solver.progress(folder, time.monotonic()-task.started)
                    if self.client.post("heartbeat", ticket=ticket, seq=seq, sample=report)["cancel"]:
                        task.stop.set()
                except (OSError, http.client.HTTPException):
                    # Only an explicit cancellation may kill the solver; never start another process.
                    continue

        heartbeat = threading.Thread(target=monitor, daemon=True)
        heartbeat.start()
        try:
            result = solver.execute(self.exe, folder, spec, task, spec["timeout"])
            receipt = {k: result[k] for k in ("status", "files", "return_code", "progress", "error")}
            storage.write(folder/"delivery.json", dict(ticket=ticket, result=receipt))
            for i in range(3):
                try:
                    self.deliver(folder)
                    return True
                except (OSError, http.client.HTTPException):
                    if i == 2:
                        raise
                    done.wait(1)
        finally:
            done.set()
            heartbeat.join(timeout=2)

    def serve(self):
        while True:
            try:
                if not self.once():
                    time.sleep(1)
            except (OSError, ValueError, http.client.HTTPException) as exc:
                print("Worker request not confirmed:", type(exc).__name__, flush=True)
                time.sleep(2)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", required=True)
    parser.add_argument("--worker", required=True)
    parser.add_argument("--solver", type=Path, required=True)
    parser.add_argument("--scratch", type=Path, required=True)
    parser.add_argument("--slots", type=int, default=1, choices=range(1, 129))
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--resume", help="redeliver a sealed run directory, never launch a solver")
    tls_args(parser)
    args = parser.parse_args()
    context = None
    if args.ca or args.cert or args.key:
        context = ssl.create_default_context(cafile=args.ca)
        context.load_cert_chain(args.cert, args.key)
    agent = Worker(Client(args.url, args.worker, tls=context, token=os.getenv("WORKBENCH_WORKER_TOKEN")),
                   args.solver, args.scratch, args.slots)
    if args.resume:
        agent.deliver(storage.local(agent.root, storage.checked_id(args.resume)))
    elif args.once:
        print("executed" if agent.once() else "idle", flush=True)
    else:
        with ThreadPoolExecutor(max_workers=args.slots) as pool:
            list(pool.map(lambda _: agent.serve(), range(args.slots)))
