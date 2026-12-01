"""Runs only when a real Redis answers on REDIS_URL (CI starts one as a service). Skipped otherwise."""
import os, sys, asyncio, uuid
import pytest
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))
from backend.app.core.config import settings
from backend.app.optimization import redis_client
from backend.app.optimization.ratelimit import RateLimiter
from backend.app.optimization.cache import SemanticCache


def _redis_up():
    async def ping():
        redis_client.reset()
        return await redis_client.get_redis() is not None
    return asyncio.run(ping())

pytestmark = pytest.mark.skipif(not _redis_up(), reason="no Redis on REDIS_URL")


def test_two_gateway_instances_share_one_redis_limit():
    async def go():
        redis_client.reset()
        a, b = RateLimiter(), RateLimiter()  # two "instances", separate memory
        key = "live-" + uuid.uuid4().hex
        res = [(await a.check(key, limit=4, window_s=30))[0], (await b.check(key, limit=4, window_s=30))[0],
               (await a.check(key, limit=4, window_s=30))[0], (await b.check(key, limit=4, window_s=30))[0]]
        blocked = await a.check(key, limit=4, window_s=30)
        return res, blocked, a.backend
    res, blocked, backend = asyncio.run(go())
    assert backend == "redis" and res == [True] * 4 and blocked[0] is False and blocked[2] >= 1


def test_cache_shared_between_instances_and_tenant_scoped():
    async def go():
        redis_client.reset()
        tenant = "t-" + uuid.uuid4().hex
        c1, c2 = SemanticCache(), SemanticCache()
        await c1.store("What is the capital of France?", "Paris", "m", {"total_tokens": 1}, tenant)
        hit = await c2.lookup("  what IS the capital of france ", tenant)
        other = await c2.lookup("What is the capital of France?", "other-" + tenant)
        return hit, other
    hit, other = asyncio.run(go())
    assert hit and hit["response"] == "Paris" and other is None
