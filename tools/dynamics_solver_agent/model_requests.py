"""Bounded retries for a single, non-streaming tool choice. Never wrap a tool or approval."""
import errno
import http.client
import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path
import random
import socket
import ssl
import time
import uuid
from email.utils import parsedate_to_datetime

from .planner import PlanError


LOG = logging.getLogger(__name__)
TRANSIENT_HTTP = {408, 429, 500, 502, 503, 504}
TOTAL_SECONDS = 75
FIRST_SECONDS = 40
MIN_REMAINING = 3


def enable_file_log(path):
    """Dedicated, bounded log for the local launcher, including when stderr is closed."""
    path = Path(path).resolve()
    if any(getattr(handler, "baseFilename", None) == str(path) for handler in LOG.handlers):
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(path, maxBytes=2*1024*1024, backupCount=4, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    LOG.addHandler(handler)
    LOG.setLevel(logging.INFO)
    LOG.propagate = False
    LOG.info("model_choice ready attempt_limit_s=%d total_limit_s=%d", FIRST_SECONDS, TOTAL_SECONDS)


class ChoiceBudget:
    """A directory lookup and its optional drill-down share one retry and one deadline."""
    def __init__(self):
        self.ref = uuid.uuid4().hex[:12]
        self.deadline = time.monotonic() + TOTAL_SECONDS
        self.retried = False
        self.round = 0


def _classify(exc, status):
    if status is not None and status != 200:
        reason = {401: "模型认证失败", 403: "模型访问被拒绝", 429: "模型服务限流"}.get(status, "模型服务异常")
        return "http", f"{reason}（HTTP {status}）", status in TRANSIENT_HTTP
    # socket.timeout was a separate OSError subclass before Python 3.10.
    if isinstance(exc, (TimeoutError, socket.timeout)):
        return "timeout", "模型请求超时", True
    if isinstance(exc, ssl.SSLError):
        return "tls", "模型安全连接失败，请检查证书和地址", False
    if isinstance(exc, socket.gaierror):
        return "dns", "模型服务地址解析失败", exc.errno == socket.EAI_AGAIN
    if isinstance(exc, (ConnectionError, http.client.IncompleteRead)):
        return "disconnect", "模型连接中断或回复不完整", True
    if isinstance(exc, OSError):
        return "network", "无法连接模型服务", exc.errno in (errno.ENETUNREACH, errno.EHOSTUNREACH)
    if isinstance(exc, http.client.HTTPException):
        return "protocol", "模型服务 HTTP 响应异常", False
    return "invalid_response", "模型回复格式无效", False


def _delay(value):
    if value is None:
        return random.uniform(0.25, 0.5)
    value = value.strip()
    if value.isascii() and value.isdigit():
        return int(value) if len(value) <= 6 else TOTAL_SECONDS
    try:
        date = parsedate_to_datetime(value)
        if date.tzinfo is not None:
            return max(0, date.timestamp() - time.time())
    except (ValueError, TypeError, OverflowError, OSError):
        pass
    return TOTAL_SECONDS  # Unknown server cooldown: do not guess a shorter one.


def select(model, prompt, outbound, revalidate, *, budget=None):
    """The preview has already been consumed. Return at most one untrusted answer."""
    budget = budget or ChoiceBudget()
    budget.round += 1
    ref, deadline = budget.ref, budget.deadline
    count = len(outbound.get("tools") or {})
    for attempt in (1, 2):
        if attempt == 2:
            revalidate()
        start = time.monotonic()
        remaining = deadline - start
        if remaining < MIN_REMAINING:
            LOG.warning("model_choice ref=%s round=%d reason=deadline tools=%d",ref,budget.round,count)
            raise PlanError(f"模型请求剩余时间不足，未执行操作（诊断号 {ref}）", issue="model_timeout")
        diag = dict(phase="connect_or_headers")
        timeout = min(FIRST_SECONDS, remaining)
        def record(level, reason, retry):
            LOG.log(level, "model_choice ref=%s attempt=%d phase=%s http=%s reason=%s ms=%d retry=%s "
                    "round=%d tools=%d bytes=%d connect_ms=%d headers_ms=%d timeout_ms=%d",
                    ref, attempt, diag["phase"], diag.get("http"), reason,
                    round((time.monotonic()-start)*1000), retry, budget.round, count,
                    diag.get("request_bytes",0),diag.get("connect_ms",-1),
                    diag.get("headers_ms",-1),round(timeout*1000))
        try:
            reply = model._chat(prompt, outbound, live=None, timeout=timeout, diagnostic=diag)
            if time.monotonic() >= start + timeout:
                diag["phase"] = "late_reply"
                raise TimeoutError()
        except (OSError, http.client.HTTPException, PlanError, ValueError, TypeError, LookupError,
                RecursionError, AttributeError) as exc:
            reason, message, transient = _classify(exc, diag.get("http"))
            delay = _delay(diag.get("retry_after")) if transient and not budget.retried else None
            retry = delay is not None and time.monotonic() + delay + MIN_REMAINING < deadline
            # Do not log raw exceptions, response bodies, headers, prompts or identities.
            record(logging.WARNING,reason,retry)
            if not retry:
                state = "已重试一次，仍未成功" if budget.retried else "未重试"
                issue = {401:"model_auth", 403:"model_auth", 429:"model_limit"}.get(diag.get("http"))
                if not issue:
                    issue = {"timeout":"model_timeout", "invalid_response":"model_format"}.get(reason,"model_service")
                raise PlanError(f"{message}，{state}，未执行操作（诊断号 {ref}）", issue=issue) from None
        else:
            diag["phase"] = "received"
            record(logging.INFO,"ok",False)
            return reply
        budget.retried = True
        time.sleep(delay)
