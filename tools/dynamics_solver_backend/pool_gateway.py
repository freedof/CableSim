"""Internal worker endpoint. The public workbench never exposes these routes."""
import argparse
import hashlib
import hmac
import json
import logging
import os
from pathlib import Path
import re
import ssl
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import storage
from .file_service import FileService, _copy, _inputs, describe
from .mysql_identity import MySQLIdentity
from .mysql_tasks import TaskCatalog
from .identity import AccessDenied
from .storage import Conflict, local, read, write


def tls_args(parser):
    parser.add_argument("--ca")
    parser.add_argument("--cert")
    parser.add_argument("--key")


def _output(name):
    if name != "run.log" and not re.fullmatch(r"output/[a-zA-Z0-9_-]+\.(csv|json|txt|dat)", name):
        raise ValueError("无效结果文件名")
    return name


class Gateway:
    def __init__(self, workspace):
        self.root = Path(workspace).resolve()
        self.marker = self.root / ".workbench/mysql.json"
        from . import accounts
        accounts.enabled(self.root)
        self.manager = MySQLIdentity.maintenance(self.marker)
        self.pool = TaskCatalog(self.manager, "service", pool=True).pool
        with self.manager.session(write=True) as (cur, _):
            self.pool.policy(cur)

    def files(self, spec):
        identity = MySQLIdentity(self.marker, spec["created_by"])
        return FileService(self.root, identity)

    def folder(self, spec):
        return local(self.root, spec["case_id"], "runs", spec["run_id"])

    def input(self, ticket, name):
        _, spec = self.pool.ticket(ticket, ("claimed",))
        if name not in _inputs(spec):
            raise ValueError("未登记的输入")
        return local(self.root, spec["case_id"], "revisions", spec["revision_id"], name)

    def start(self, ticket):
        _, spec = self.pool.ticket(ticket, ("claimed",))
        files = self.files(spec)
        root = local(self.root, spec["case_id"])
        key = spec["revision_id"]
        folder = self.folder(spec)
        worker = local(files.scratch, spec["run_id"])
        with storage.file_lock(worker):
            files.check_revision(root, key)
            for name in _inputs(spec):
                source = local(root, "revisions", key, name)
                meta = describe(source)
                expected = spec["input_hash"] if name == "input/case.json" else spec["assets"][name[6:]]
                if meta["sha256"] != expected:
                    raise Conflict("输入与排队时不一致")
                _copy(source, local(folder, name), meta)
                _copy(source, local(worker, name), meta)
            (worker/"output").mkdir(exist_ok=True)
            if not self.pool.start(ticket):
                return {"start": False}
            write(folder/"run.json", dict(spec, status="running"))
            return {"start": True}

    def upload(self, ticket, name, size, checksum, stream):
        _, spec = self.pool.ticket(ticket, ("running", "unconfirmed"))
        worker = local(self.files(spec).scratch, spec["run_id"])
        target = local(worker, _output(name))
        partial = local(worker, storage.uid()+".part")
        digest = hashlib.sha256()
        try:
            with partial.open("xb") as dest:
                while size:
                    data = stream.read(min(1024*1024, size))
                    if not data:
                        raise ValueError("文件不完整")
                    dest.write(data)
                    digest.update(data)
                    size -= len(data)
            if digest.hexdigest() != checksum:
                raise Conflict("文件校验失败")
            with storage.file_lock(worker):
                self.pool.ticket(ticket, ("running", "unconfirmed"))
                if target.exists():
                    if describe(target)["sha256"] != checksum:
                        raise Conflict("不可覆盖已接收文件")
                else:
                    partial.replace(target)
        finally:
            partial.unlink(missing_ok=True)
        return {"received": True}

    def finish(self, ticket, result):
        status = result["status"]
        if status not in ("completed", "cancelled", "failed", "timed_out"):
            raise ValueError("无效终态")
        state, spec = self.pool.ticket(ticket, ("running", "unconfirmed", "publish_pending", status))
        if state == status:
            return {"status": status}
        files = self.files(spec)
        folder = self.folder(spec)
        worker = local(files.scratch, spec["run_id"])
        catalog = TaskCatalog(files.identity, "service", pool=True)
        names = result["files"] if status == "completed" else []
        for name in names:
            _output("output/"+name)
        if status == "completed" and result["return_code"] != 0:
            raise Conflict("求解器未正常退出")
        record = dict(spec, status=status, progress=result["progress"], finished=time.time(),
                      return_code=result["return_code"], files=names, error=str(result["error"])[:2000])
        # Persist the sealed receipt first; resumption uses the same immutable run, never a new launch.
        with storage.file_lock(folder):
            if not (folder/".transfer.json").exists() and not (worker/".transfer.json").exists():
                files.seal(folder, worker, record)
        try:
            files.publish_run(folder, tasks=catalog)
        except (OSError, ValueError):
            pending = dict(record, status="publish_pending", files=[], error="文件发布待核对")
            catalog.finish(pending)
            with storage.file_lock(folder):
                if read(folder/"run.json")["status"] == "running":
                    write(folder/"run.json", pending)
            raise
        return {"status": status}


class WorkerHTTP(ThreadingHTTPServer):
    def __init__(self, address, gateway, *, token=None, tls=None):
        if tls is None and (address[0] != "127.0.0.1" or not token or len(token) < 32):
            raise ValueError("本机调试限回环地址并需独立凭据，远程执行需双向 TLS")
        self.gateway, self.token = gateway, token
        self.next_check = time.monotonic()+3
        super().__init__(address, WorkerHandler)
        if tls:
            self.socket = tls.wrap_socket(self.socket, server_side=True)

    def service_actions(self):
        if time.monotonic() >= self.next_check:
            self.next_check = time.monotonic()+3
            try:
                self.gateway.pool.expire()
            except (OSError, ValueError):
                # A missing management connection is never a reason to reassign a running job.
                print("Lease check unavailable; will retry", flush=True)


class WorkerHandler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def response(self, code, obj):
        raw = json.dumps(obj, allow_nan=False).encode()
        try:
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
        except (ConnectionError, ssl.SSLEOFError):
            # The peer has gone away. Do not try to send a second response after a commit.
            self.close_connection = True

    def do_POST(self):
        self.connection.settimeout(30)
        try:
            worker = storage.checked_id(self.headers["X-Worker"])
            if isinstance(self.connection, ssl.SSLSocket):
                subject = self.connection.getpeercert()["subject"]
                if [v for group in subject for k, v in group if k == "commonName"] != [worker]:
                    raise AccessDenied("执行端身份不匹配")
            elif not hmac.compare_digest(self.headers.get("Authorization", ""), "Bearer "+self.server.token):
                raise AccessDenied("无效执行端")
            size = int(self.headers["Content-Length"])
            if size < 0 or size > (16 * 1024**3 if self.path == "/upload" else 65536):
                raise ValueError("请求过大")
            gateway = self.server.gateway
            if self.path == "/upload":
                req = json.loads(self.headers["X-Transfer"])
            else:
                req = json.loads(self.rfile.read(size))
            if self.path == "/claim":
                slots = int(req["slots"])
                if not 1 <= slots <= 128 or not re.fullmatch("[0-9a-f]{32}", req["instance_id"]):
                    raise ValueError("执行端参数错误")
                ticket = gateway.pool.claim(worker, req["instance_id"], req["build"], slots, int(req["free_bytes"]))
                spec = gateway.pool.ticket(ticket, ("claimed",))[1] if ticket else None
                return self.response(200, dict(ticket=ticket, spec=spec))
            ticket = req["ticket"]
            if ticket["worker_id"] != worker:
                raise AccessDenied("执行端身份不匹配")
            if self.path == "/input":
                path = gateway.input(ticket, req["filename"])
                with path.open("rb") as f:
                    self.send_response(200)
                    self.send_header("Content-Length", str(path.stat().st_size))
                    self.end_headers()
                    while True:
                        chunk = f.read(1024**2)
                        if not chunk:
                            return
                        self.wfile.write(chunk)
            elif self.path == "/start":
                data = gateway.start(ticket)
            elif self.path == "/delivery":
                status, _ = gateway.pool.ticket(ticket, ("running", "unconfirmed", "publish_pending",
                                                         "completed", "cancelled", "failed", "timed_out"))
                data = {"state": status}
            elif self.path == "/heartbeat":
                data = dict(cancel=gateway.pool.heartbeat(ticket, req["seq"], req["sample"]))
            elif self.path == "/upload":
                data = gateway.upload(ticket, req["filename"], size, req["sha256"], self.rfile)
            elif self.path == "/finish":
                data = gateway.finish(ticket, req["result"])
            else:
                return self.response(404, {})
            self.response(200, data)
        except AccessDenied:
            self.response(403, {})
        except Conflict:
            self.response(409, {})
        except (ValueError, TypeError, KeyError) as exc:
            if self.path == "/start":
                # Keep the rejection diagnosable without logging tickets, inputs or paths.
                tb = exc.__traceback__
                while tb.tb_next:
                    tb = tb.tb_next
                logging.getLogger(__name__).warning(
                    "Worker start rejected (422): %s in %s:%d",
                    type(exc).__name__, tb.tb_frame.f_code.co_name, tb.tb_lineno)
            self.response(422, {})
        except OSError:
            self.response(503, {})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workspace", type=Path)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", default=8876, type=int)
    tls_args(parser)
    args = parser.parse_args()
    context = None
    if args.ca or args.cert or args.key:
        context = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH, cafile=args.ca)
        context.verify_mode = ssl.CERT_REQUIRED
        context.load_cert_chain(args.cert, args.key)
    with WorkerHTTP((args.host, args.port), Gateway(args.workspace),
                    token=os.getenv("WORKBENCH_WORKER_TOKEN"), tls=context) as server:
        server.serve_forever()
