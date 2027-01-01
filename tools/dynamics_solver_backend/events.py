"""Versioned workbench notifications. Delivery and persistence are separate concerns."""
from datetime import datetime, timezone

from .storage import checked_id


MAX_CURSOR = 2**53 - 1  # Exact integers in browser JSON.


def stream_id(scope, identifier):
    if scope not in ("task", "turn"):
        raise ValueError("未知事件流")
    return scope + ":" + checked_id(identifier)


def envelope(scope, identifier, seq, event, source, payload, **refs):
    if type(seq) is not int or not 1 <= seq <= MAX_CURSOR:
        raise ValueError("无效事件序号")
    if not isinstance(payload, dict) or refs.keys() - {
            "step_id", "attempt_id", "case_id", "revision_id", "run_id"}:
        raise ValueError("无效事件内容")
    stamp = datetime.now(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")
    return dict(v=1, stream_id=stream_id(scope, identifier), seq=seq, event=checked_id(event),
                source=checked_id(source), occurred_at=stamp, payload=payload,
                **{scope + "_id": identifier}, **{key: checked_id(value) for key, value in refs.items()})
