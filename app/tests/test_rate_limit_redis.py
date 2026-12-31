import asyncio
import uuid

import pytest
from redis.asyncio import Redis

from app.core.rate_limit import RateLimitRule, RedisRateLimiter

_LOCAL_REDIS_URL = "redis://127.0.0.1:6379/0"


@pytest.mark.integration
@pytest.mark.asyncio
async def test_two_redis_limiters_share_atomic_sliding_window() -> None:
    prefix = f"mic:integration:{uuid.uuid4().hex}"
    identifier = f"company-{uuid.uuid4()}"
    rule = RateLimitRule("query-company", identifier, 5, 60)
    first = RedisRateLimiter(
        key_prefix=prefix,
        redis=Redis.from_url(_LOCAL_REDIS_URL, decode_responses=True),
    )
    second = RedisRateLimiter(
        key_prefix=prefix,
        redis=Redis.from_url(_LOCAL_REDIS_URL, decode_responses=True),
    )
    key = first._key(rule.scope, identifier)

    try:
        results = await asyncio.gather(
            *(limiter.consume([rule]) for limiter in (first, second) for _ in range(10))
        )
        assert sum(result.allowed for result in results) == rule.limit
        assert all(result.scope == rule.scope for result in results)
        assert identifier not in key
        ttl = await first.redis.ttl(key)
        assert 0 < ttl <= rule.window_seconds
    finally:
        await first.redis.delete(key)
        await first.close()
        await second.close()


@pytest.mark.integration
@pytest.mark.asyncio
async def test_redis_login_lockout_escalates_expires_and_clears() -> None:
    prefix = f"mic:integration:{uuid.uuid4().hex}"
    account = f"account-{uuid.uuid4()}"
    limiter = RedisRateLimiter(
        key_prefix=prefix,
        redis=Redis.from_url(_LOCAL_REDIS_URL, decode_responses=True),
    )
    failure_key = limiter._key("login-failure", account)
    lock_key = limiter._key("login-lock", account)

    try:
        durations = [await limiter.record_login_failure(account) for _ in range(20)]
        assert durations[4] == 60
        assert durations[9] == 300
        assert durations[19] == 900
        assert all(duration == 0 for duration in durations[:4])
        assert 0 < await limiter.redis.ttl(failure_key) <= 3600
        assert 0 < await limiter.redis.ttl(lock_key) <= 900

        await limiter.clear_login_failures(account)
        assert await limiter.login_lockout_seconds(account) == 0
        assert await limiter.redis.ttl(failure_key) == -2
        assert await limiter.redis.ttl(lock_key) == -2

        expiring_account = f"expiring-{uuid.uuid4()}"
        expiring_lock = limiter._key("login-lock", expiring_account)
        for _ in range(5):
            await limiter.record_login_failure(expiring_account)
        assert await limiter.login_lockout_seconds(expiring_account) > 0
        await limiter.redis.expire(expiring_lock, 1)
        await asyncio.sleep(1.1)
        assert await limiter.login_lockout_seconds(expiring_account) == 0
        await limiter.redis.delete(limiter._key("login-failure", expiring_account))
    finally:
        await limiter.redis.delete(failure_key, lock_key)
        await limiter.close()
