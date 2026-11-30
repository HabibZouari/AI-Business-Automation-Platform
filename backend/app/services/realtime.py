"""Realtime fan-out: any process publishes to Redis; API processes forward to WebSockets."""
import json
import logging
from typing import Any

from app.core.redis import get_redis

log = logging.getLogger(__name__)
CHANNEL = "nexus:realtime"


def publish(kind: str, data: dict[str, Any] | None = None) -> None:
    try:
        get_redis().publish(CHANNEL, json.dumps({"kind": kind, "data": data or {}}, default=str))
    except Exception as exc:  # realtime is best-effort
        log.warning("realtime publish failed: %s", exc)
