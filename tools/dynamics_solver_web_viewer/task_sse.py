"""Bounded read-only subscription. Every page rechecks current project memberships."""
from collections import Counter
from contextlib import contextmanager
import json
import select
import threading
import time


_lock = threading.Lock()
_counts = Counter()


def _check_session(handler, service, store):
    if getattr(service.identity, "session_key", None):
        from workbench_login import resolve
        if resolve(handler, service.workspace).session_key != service.identity.session_key:
            raise store.AccessDenied("会话已结束")


@contextmanager
def subscription_slot(owner):
    with _lock:
        granted = _counts[owner] < 6 and sum(_counts.values()) < 48
        if granted:
            _counts[owner] += 1
    try:
        yield granted
    finally:
        if granted:
            with _lock:
                _counts[owner] -= 1
                if not _counts[owner]:
                    del _counts[owner]


def encode(item):
    payload = json.dumps(item, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    return f"id: {item['seq']}\nevent: {item['event']}\ndata: {payload}\n\n".encode()


def subscribe(handler, store, service, task_id, filters, *, draft_project=None):
    if "Last-Event-ID" in handler.headers:
        filters["after"] = handler.headers["Last-Event-ID"]
    try:
        actor = service.get_me()
        drafts = service.personal_drafts(draft_project) if draft_project is not None else None
        read = drafts.events if drafts else service.task_events
        owner = (actor["workspace_id"], actor["user_id"])
        page = read(task_id, filters)
    except FileNotFoundError:
        return handler.send_json({"error":"未找到订阅对象"}, 404)
    except store.AccessDenied:
        return handler.send_json({"error": "无权订阅"}, 403)
    except store.Conflict:
        return handler.send_json({"error": "当前工作区不支持订阅"}, 409)
    except store.IdentityUnavailable:
        return handler.send_json({"error": "事件记录暂不可用"}, 503)
    with subscription_slot(owner) as granted:
        if not granted:
            return handler.send_json({"error": "订阅名额已满，请稍后重试"}, 429)
        handler.close_connection = True
        handler.connection.settimeout(5)
        handler.send_response(200)
        handler.send_header("Content-Type", "text/event-stream; charset=utf-8")
        handler.send_header("X-Accel-Buffering", "no")
        handler.send_header("Connection", "close")
        handler.end_headers()
        out = handler.wfile
        try:
            out.write(b": connected\n\n")
            heartbeat = time.monotonic()
            previous = None
            while True:
                if page["reset_required"]:
                    out.write(b"event: reset_required\ndata: {}\n\n")
                    return
                for item in page["items"]:
                    out.write(encode(item))
                # Local processes have live progress but no durable progress events.
                # Invalidate a snapshot without inventing a replayable sequence.
                if not drafts and not service.pool and handler.headers.get("X-Workbench-Live") == "1":
                    active = service.get_task(task_id)["active"]
                    if active != previous:
                        out.write(b"event: live\ndata: {}\n\n")
                        previous = active
                if time.monotonic() - heartbeat >= 5:
                    out.write(b": keepalive\n\n")
                    heartbeat = time.monotonic()
                out.flush()
                if not page["has_more"]:
                    # This one-way response closes the HTTP connection. EOF (or a
                    # pipelined request) means we can release its slot immediately.
                    if select.select([handler.connection], [], [], 1 if drafts else .65)[0]:
                        return
                filters["after"] = page["cursor"]
                _check_session(handler, service, store)
                page = read(task_id, filters)
        except (store.AccessDenied, FileNotFoundError):
            try:
                out.write(b"event: access_revoked\ndata: {}\n\n")
            except OSError:
                pass
        except (OSError, ValueError, store.IdentityUnavailable):
            return  # The caller reconnects from the last applied event, never from the last write.


def snapshots(handler, store, service, read):
    """Compatibility for jobs without a MySQL task id. Reconnect with a fresh snapshot."""
    actor = service.get_me()
    with subscription_slot((actor["workspace_id"], actor["user_id"])) as granted:
        if not granted:
            return handler.send_json({"error": "订阅名额已满"}, 429)
        status, data = read()
        if status != 200:
            return handler.send_json(data, status)
        handler.close_connection = True
        handler.connection.settimeout(5)
        handler.send_response(200)
        handler.send_header("Content-Type", "text/event-stream; charset=utf-8")
        handler.send_header("X-Accel-Buffering", "no")
        handler.send_header("Connection", "close")
        handler.end_headers()
        try:
            while True:
                if status != 200:
                    if status in (401, 403, 404):
                        handler.wfile.write(b"event: access_revoked\ndata: {}\n\n")
                    return
                payload = json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
                handler.wfile.write(("event: snapshot\ndata: "+payload+"\n\n").encode())
                handler.wfile.flush()
                if data["status"] not in ("queued", "running", "cancelling"):
                    return
                time.sleep(.5)
                _check_session(handler, service, store)
                status, data = read()
        except store.AccessDenied:
            handler.wfile.write(b"event: access_revoked\ndata: {}\n\n")
        except (OSError, KeyError, ValueError, store.IdentityUnavailable):
            return
