"""Redis fixed-window rate limiting.

Applied globally by middleware (per client IP) and with stricter limits on sensitive
endpoints through the `rate_limit` dependency factory. If Redis is unavailable the limiter
fails open so an infrastructure hiccup does not take the API down, and logs a warning.
"""
import logging
import time

from fastapi import HTTPException, Request, status

from app.core.redis import get_redis

log = logging.getLogger(__name__)


def client_ip(request: Request) -> str:
    fwd = request.headers.get("x-forwarded-for")
    if fwd:
        return fwd.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


def hit(key: str, limit: int, window_seconds: int = 60) -> tuple[bool, int]:
    """Returns (allowed, remaining)."""
    bucket = int(time.time() // window_seconds)
    redis_key = f"rl:{key}:{bucket}"
    try:
        r = get_redis()
        pipe = r.pipeline()
        pipe.incr(redis_key)
        pipe.expire(redis_key, window_seconds + 1)
        count, _ = pipe.execute()
    except Exception as exc:  # pragma: no cover - fail open
        log.warning("rate limiter unavailable: %s", exc)
        return True, limit
    return count <= limit, max(0, limit - count)


def rate_limit(scope: str, limit: int, window_seconds: int = 60):
    def dependency(request: Request) -> None:
        allowed, _ = hit(f"{scope}:{client_ip(request)}", limit, window_seconds)
        if not allowed:
            raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Too many requests, slow down.")

    return dependency
