"""One Chat Completions response; do not turn partial JSON into actions."""
import json
import time
from .planner import PlanError, unique_pairs

# Providers may repeat hundreds of bytes of metadata for each visible token.
MAX_WIRE_BYTES = 8 * 1024 * 1024
MAX_LINE_BYTES = 64 * 1024
MAX_EVENT_BYTES = 256 * 1024
MAX_CONTENT_BYTES = 256 * 1024


def events(reply, check):
    """Yield bounded SSE payloads, including the explicit end marker."""
    lines = []
    total = event_size = 0
    while True:
        line = reply.readline(MAX_LINE_BYTES + 1)
        total += len(line)
        check()
        if not line:
            raise PlanError("模型流提前断开，未收到完整结束标志")
        if total > MAX_WIRE_BYTES:
            raise PlanError("模型流总传输量超出限制")
        if len(line) > MAX_LINE_BYTES:
            raise PlanError("模型流单行超出限制")
        if line.startswith(b"data:"):
            event_size += len(line)
            if event_size > MAX_EVENT_BYTES:
                raise PlanError("模型流单个事件超出限制")
        line = line.decode("utf-8").rstrip("\r\n")
        if line:
            if line.startswith("data:"):
                lines.append(line[5:].lstrip(" "))
            continue
        if not lines:
            continue
        data = "\n".join(lines)
        lines.clear()
        event_size = 0
        yield data
        if data == "[DONE]":
            return


def completion(reply, live, text):
    pieces = []
    content_size = 0
    finish = False
    last, visible = time.monotonic(), ""
    for data in events(reply, live.check):
        if data == "[DONE]":
            if not finish or not pieces:
                raise PlanError("模型流未正常完成")
            if visible:
                live.delta(visible)
            return "".join(pieces)
        packet = json.loads(data, object_pairs_hook=unique_pairs)
        choices = packet["choices"]
        if not choices and packet.get("usage"):
            continue
        if finish or len(choices)!=1 or choices[0].get("index",0)!=0:
            raise PlanError("模型分片次序或候选无效")
        choice = choices[0]
        delta = choice["delta"]
        if (choice.get("finish_reason") not in (None,"stop") or delta.get("tool_calls")
                or delta.get("function_call") or delta.get("refusal")):
            raise PlanError("模型流未正常完成，已拒绝工具调用或截断内容")
        value = delta.get("content")
        if value is not None:
            if not isinstance(value,str):
                raise PlanError("模型正文格式无效")
            content_size += len(value.encode("utf-8"))
            if content_size > MAX_CONTENT_BYTES:
                raise PlanError("模型正文超出大小限制")
            if value:
                pieces.append(value)
            if text and value:
                visible += value
                if len(pieces)==1 or len(visible)>=80 or time.monotonic()-last >= .08:
                    live.delta(visible)
                    last, visible = time.monotonic(), ""
        finish = choice.get("finish_reason") == "stop"
