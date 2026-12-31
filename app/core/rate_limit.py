import hashlib
import hmac
import math
import uuid
from collections.abc import Awaitable
from dataclasses import dataclass
from typing import Protocol, cast

from fastapi import HTTPException, Request
from redis.asyncio import Redis
from redis.exceptions import RedisError

from app.core.config import settings
from app.core.logging import get_logger

logger = get_logger(__name__)

_CONSUME_SCRIPT = """
local time = redis.call('TIME')
local now = tonumber(time[1]) * 1000 + math.floor(tonumber(time[2]) / 1000)
local member = ARGV[1]
local selected = 1
local selected_limit = 0
local selected_remaining = 0
local selected_reset = 0
local selected_ratio = 2

for i = 1, #KEYS do
    local limit = tonumber(ARGV[(i * 2)])
    local window = tonumber(ARGV[(i * 2) + 1])
    redis.call('ZREMRANGEBYSCORE', KEYS[i], '-inf', now - window)
    local count = redis.call('ZCARD', KEYS[i])
    if count >= limit then
        local oldest = redis.call('ZRANGE', KEYS[i], 0, 0, 'WITHSCORES')
        local reset = math.max(1, tonumber(oldest[2]) + window - now)
        return {0, limit, 0, reset, i}
    end
    local remaining = limit - count - 1
    local ratio = remaining / limit
    if ratio < selected_ratio then
        local oldest = redis.call('ZRANGE', KEYS[i], 0, 0, 'WITHSCORES')
        local reset = window
        if #oldest > 0 then
            reset = math.max(1, tonumber(oldest[2]) + window - now)
        end
        selected = i
        selected_limit = limit
        selected_remaining = remaining
        selected_reset = reset
        selected_ratio = ratio
    end
end

for i = 1, #KEYS do
    local window = tonumber(ARGV[(i * 2) + 1])
    redis.call('ZADD', KEYS[i], now, member .. ':' .. i)
    redis.call('PEXPIRE', KEYS[i], window)
end

return {1, selected_limit, selected_remaining, selected_reset, selected}
"""

_LOGIN_FAILURE_SCRIPT = """
local failures = redis.call('INCR', KEYS[1])
if failures == 1 then
    redis.call('EXPIRE', KEYS[1], 3600)
end
local duration = 0
if failures >= 20 then
    duration = 900
elseif failures >= 10 then
    duration = 300
elseif failures >= 5 then
    duration = 60
end
if duration > 0 then
    redis.call('SET', KEYS[2], '1', 'EX', duration)
end
return {failures, duration}
"""


@dataclass(frozen=True)
class RateLimitRule:
    scope: str
    identifier: str
    limit: int
    window_seconds: int


@dataclass(frozen=True)
class RateLimitResult:
    allowed: bool
    limit: int
    remaining: int
    reset_seconds: int
    scope: str


class RateLimitBackend(Protocol):
    async def consume(self, rules: list[RateLimitRule]) -> RateLimitResult: ...

    async def login_lockout_seconds(self, account: str) -> int: ...

    async def record_login_failure(self, account: str) -> int: ...

    async def clear_login_failures(self, account: str) -> None: ...

    async def ping(self) -> bool: ...

    async def close(self) -> None: ...


class RedisRateLimiter:
    def __init__(self, *, key_prefix: str | None = None, redis: Redis | None = None) -> None:
        environment = settings.APP_ENV.strip().lower()
        if environment in {"local", "test"}:
            environment = settings.ENVIRONMENT.strip().lower()
        self.key_prefix = key_prefix or f"mic:rate:{environment}"
        self.redis = redis or Redis.from_url(
            settings.RATE_LIMIT_REDIS_URL.get_secret_value(),
            decode_responses=True,
            socket_connect_timeout=1,
            socket_timeout=1,
            health_check_interval=30,
        )

    def _key(self, scope: str, identifier: str) -> str:
        digest = hmac.new(
            settings.AUTH_JWT_SECRET.encode(),
            f"{scope}\0{identifier}".encode(),
            hashlib.sha256,
        ).hexdigest()
        return f"{self.key_prefix}:{scope}:{digest}"

    async def consume(self, rules: list[RateLimitRule]) -> RateLimitResult:
        if not rules:
            return RateLimitResult(True, 0, 0, 0, "none")
        keys = [self._key(rule.scope, rule.identifier) for rule in rules]
        args: list[str] = [uuid.uuid4().hex]
        for rule in rules:
            args.extend((str(rule.limit), str(rule.window_seconds * 1000)))
        result = await cast(
            Awaitable[list[int]],
            self.redis.eval(_CONSUME_SCRIPT, len(keys), *keys, *args),
        )
        allowed, limit, remaining, reset_ms, selected = (int(value) for value in result)
        return RateLimitResult(
            allowed=bool(allowed),
            limit=limit,
            remaining=remaining,
            reset_seconds=max(1, math.ceil(reset_ms / 1000)),
            scope=rules[selected - 1].scope,
        )

    async def login_lockout_seconds(self, account: str) -> int:
        ttl = await self.redis.ttl(self._key("login-lock", account))
        return max(0, int(ttl))

    async def record_login_failure(self, account: str) -> int:
        fail_key = self._key("login-failure", account)
        lock_key = self._key("login-lock", account)
        result = await cast(
            Awaitable[list[int]],
            self.redis.eval(_LOGIN_FAILURE_SCRIPT, 2, fail_key, lock_key),
        )
        return max(0, int(result[1]))

    async def clear_login_failures(self, account: str) -> None:
        await self.redis.delete(
            self._key("login-failure", account),
            self._key("login-lock", account),
        )

    async def ping(self) -> bool:
        return bool(await self.redis.ping())

    async def close(self) -> None:
        await self.redis.aclose()


def rate_limit_headers(request: Request, result: RateLimitResult) -> None:
    state = request.scope.setdefault("state", {})
    observations = state.setdefault("rate_limit_observations", [])
    observations.append(
        {
            "limit": result.limit,
            "remaining": result.remaining,
            "reset": result.reset_seconds,
            "scope": result.scope,
        }
    )


async def enforce_rate_limits(request: Request, rules: list[RateLimitRule]) -> None:
    if not settings.RATE_LIMIT_ENABLED:
        return
    limiter: RateLimitBackend = request.app.state.rate_limiter
    try:
        result = await limiter.consume(rules)
    except (RedisError, OSError, TimeoutError):
        if settings.RATE_LIMIT_FAIL_CLOSED:
            raise HTTPException(
                status_code=503,
                detail={"code": "rate_limit_unavailable"},
            ) from None
        logger.warning("rate_limit_backend_unavailable_fail_open")
        return
    rate_limit_headers(request, result)
    if not result.allowed:
        raise HTTPException(
            status_code=429,
            detail={"code": "rate_limited"},
            headers={"Retry-After": str(result.reset_seconds)},
        )


async def check_login_lockout(request: Request, account: str) -> None:
    if not settings.RATE_LIMIT_ENABLED:
        return
    limiter: RateLimitBackend = request.app.state.rate_limiter
    try:
        retry_after = await limiter.login_lockout_seconds(account)
    except (RedisError, OSError, TimeoutError):
        if settings.RATE_LIMIT_FAIL_CLOSED:
            raise HTTPException(
                status_code=503,
                detail={"code": "rate_limit_unavailable"},
            ) from None
        logger.warning("rate_limit_backend_unavailable_fail_open")
        return
    if retry_after > 0:
        rate_limit_headers(
            request,
            RateLimitResult(False, 5, 0, retry_after, "auth-login-lockout"),
        )
        raise HTTPException(
            status_code=429,
            detail={"code": "rate_limited"},
            headers={"Retry-After": str(retry_after)},
        )


async def record_login_failure(request: Request, account: str) -> int:
    if not settings.RATE_LIMIT_ENABLED:
        return 0
    limiter: RateLimitBackend = request.app.state.rate_limiter
    try:
        return await limiter.record_login_failure(account)
    except (RedisError, OSError, TimeoutError):
        if settings.RATE_LIMIT_FAIL_CLOSED:
            raise HTTPException(
                status_code=503,
                detail={"code": "rate_limit_unavailable"},
            ) from None
        logger.warning("rate_limit_backend_unavailable_fail_open")
        return 0


async def clear_login_failures(request: Request, account: str) -> None:
    if not settings.RATE_LIMIT_ENABLED:
        return
    limiter: RateLimitBackend = request.app.state.rate_limiter
    try:
        await limiter.clear_login_failures(account)
    except (RedisError, OSError, TimeoutError):
        logger.warning("login_failure_counter_clear_unavailable")


def scope_rule(scope: str, identifier: str, limit: int, window_seconds: int) -> RateLimitRule:
    return RateLimitRule(scope, identifier, limit, window_seconds)
