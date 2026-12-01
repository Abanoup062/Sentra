"""
Sliding-window rate limiter. Uses Redis (shared across gateway instances) when reachable,
otherwise falls back to a per-process in-memory window.
"""
import time
import uuid
import logging
from collections import defaultdict, deque
from typing import Deque, Dict, Tuple

from ..core.config import settings

logger = logging.getLogger("sentra.ratelimit")


class RateLimiter:
    def __init__(self):
        self._mem: Dict[str, Deque[float]] = defaultdict(deque)
        self._redis = None
        self._redis_checked = False
        self.backend = "memory"

    async def _get_redis(self):
        if self._redis_checked:
            return self._redis
        self._redis_checked = True
        if not getattr(settings, "RATE_LIMIT_USE_REDIS", True):
            return None
        try:
            import redis.asyncio as aioredis
            client = aioredis.from_url(settings.REDIS_URL, socket_connect_timeout=0.3, socket_timeout=0.3)
            await client.ping()
            self._redis = client
            self.backend = "redis"
        except Exception as e:
            logger.warning(f"Redis unavailable for rate limiting, using in-memory window: {e}")
            self._redis = None
        return self._redis

    async def check(self, key: str, limit: int = None, window_s: int = None) -> Tuple[bool, int, int]:
        """Returns (allowed, remaining, retry_after_seconds)."""
        limit = limit or settings.RATE_LIMIT_PER_MINUTE
        window_s = window_s or settings.RATE_LIMIT_WINDOW_SECONDS
        now = time.time()
        r = await self._get_redis()
        if r is not None:
            try:
                rkey = f"sentra:rl:{key}"
                pipe = r.pipeline()
                pipe.zremrangebyscore(rkey, 0, now - window_s)
                pipe.zcard(rkey)
                _, count = await pipe.execute()
                if count >= limit:
                    oldest = await r.zrange(rkey, 0, 0, withscores=True)
                    retry = max(1, int(window_s - (now - oldest[0][1])) + 1) if oldest else window_s
                    return False, 0, retry
                await r.zadd(rkey, {f"{now}:{uuid.uuid4().hex[:6]}": now})
                await r.expire(rkey, window_s + 1)
                return True, limit - count - 1, 0
            except Exception as e:
                logger.warning(f"Redis rate limit error, falling back to memory: {e}")
        dq = self._mem[key]
        while dq and dq[0] <= now - window_s:
            dq.popleft()
        if len(dq) >= limit:
            return False, 0, max(1, int(window_s - (now - dq[0])) + 1)
        dq.append(now)
        if len(self._mem) > 10000:
            self._mem.clear()
        return True, limit - len(dq), 0


rate_limiter = RateLimiter()
