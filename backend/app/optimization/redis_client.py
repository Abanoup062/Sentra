"""Shared async Redis client. Returns None when Redis is unreachable so callers fall back to memory."""
import logging
from ..core.config import settings

logger = logging.getLogger("sentra.redis")
_state = {"client": None, "url": None, "checked": False}


async def get_redis():
    url = settings.REDIS_URL
    if _state["checked"] and _state["url"] == url:
        return _state["client"]
    _state.update(checked=True, url=url, client=None)
    if not getattr(settings, "RATE_LIMIT_USE_REDIS", True):
        return None
    try:
        import redis.asyncio as aioredis
        client = aioredis.from_url(url, socket_connect_timeout=0.3, socket_timeout=0.5)
        await client.ping()
        _state["client"] = client
    except Exception as e:
        logger.warning(f"Redis unavailable, using in-memory fallback: {e}")
    return _state["client"]


def reset():
    _state.update(client=None, url=None, checked=False)
