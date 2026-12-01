from __future__ import annotations

import logging
import threading
import time
from functools import lru_cache

import redis

from app.core.config import get_settings
from app.core.errors import RateLimited

log = logging.getLogger(__name__)


@lru_cache
def get_redis() -> redis.Redis:
    return redis.Redis.from_url(get_settings().redis_url, socket_timeout=2, socket_connect_timeout=2)


class _MemoryWindow:
    """Fallback limiter used only when Redis is unreachable (single process)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._hits: dict[str, tuple[int, float]] = {}

    def hit(self, key: str, window: int) -> int:
        now = time.time()
        with self._lock:
            count, start = self._hits.get(key, (0, now))
            if now - start >= window:
                count, start = 0, now
            count += 1
            self._hits[key] = (count, start)
            return count


_memory = _MemoryWindow()


def rate_limit(key: str, limit: int, window_seconds: int = 60) -> None:
    """Fixed-window rate limit. Raises RateLimited when exceeded."""
    if not get_settings().rate_limit_enabled:
        return
    bucket = f"rl:{key}:{int(time.time() // window_seconds)}"
    try:
        r = get_redis()
        pipe = r.pipeline()
        pipe.incr(bucket)
        pipe.expire(bucket, window_seconds + 5)
        count = int(pipe.execute()[0])
    except redis.RedisError:
        log.warning("rate_limit_redis_unavailable_using_memory")
        count = _memory.hit(bucket, window_seconds)
    if count > limit:
        raise RateLimited(
            "Too many requests. Please slow down.", details={"limit": limit, "window_seconds": window_seconds}
        )
