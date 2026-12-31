import hashlib
import hmac
import uuid
from collections.abc import Awaitable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, cast

from redis.asyncio import Redis

from app.core.config import settings
from app.core.llm import LLMCallError

_RESERVE_SCRIPT = """
local time = redis.call('TIME')
local now = tonumber(time[1]) * 1000 + math.floor(tonumber(time[2]) / 1000)
local member = ARGV[1]
local tokens = tonumber(ARGV[2])
local cost = tonumber(ARGV[3])
local rpm_limit = tonumber(ARGV[4])
local tpm_limit = tonumber(ARGV[5])
local daily_limit = tonumber(ARGV[6])
local monthly_limit = tonumber(ARGV[7])
local concurrency_limit = tonumber(ARGV[8])
local lease_ms = tonumber(ARGV[9])
local day_ttl = tonumber(ARGV[10])
local month_ttl = tonumber(ARGV[11])

redis.call('ZREMRANGEBYSCORE', KEYS[1], '-inf', now - 60000)
local expired = redis.call('ZRANGEBYSCORE', KEYS[2], '-inf', now - 60000)
for _, old in ipairs(expired) do
    redis.call('HDEL', KEYS[3], old)
end
redis.call('ZREMRANGEBYSCORE', KEYS[2], '-inf', now - 60000)
redis.call('ZREMRANGEBYSCORE', KEYS[4], '-inf', now)

local tpm = 0
for _, value in ipairs(redis.call('HVALS', KEYS[3])) do
    tpm = tpm + tonumber(value)
end
if redis.call('ZCARD', KEYS[1]) >= rpm_limit then return {0, 'rpm'} end
if tpm + tokens > tpm_limit then return {0, 'tpm'} end
if tonumber(redis.call('GET', KEYS[5]) or '0') + tokens > daily_limit then
    return {0, 'daily_budget'}
end
if tonumber(redis.call('GET', KEYS[6]) or '0') + cost > monthly_limit then
    return {0, 'monthly_budget'}
end
if redis.call('ZCARD', KEYS[4]) >= concurrency_limit then return {0, 'concurrency'} end

redis.call('ZADD', KEYS[1], now, member)
redis.call('ZADD', KEYS[2], now, member)
redis.call('HSET', KEYS[3], member, tokens)
redis.call('ZADD', KEYS[4], now + lease_ms, member)
redis.call('INCRBY', KEYS[5], tokens)
redis.call('INCRBY', KEYS[6], cost)
redis.call('PEXPIRE', KEYS[1], 120000)
redis.call('PEXPIRE', KEYS[2], 120000)
redis.call('PEXPIRE', KEYS[3], 120000)
redis.call('PEXPIRE', KEYS[4], lease_ms + 60000)
redis.call('EXPIRE', KEYS[5], day_ttl)
redis.call('EXPIRE', KEYS[6], month_ttl)
return {1, 'reserved'}
"""

_FINISH_SCRIPT = """
local member = ARGV[1]
local reserved_tokens = tonumber(ARGV[2])
local actual_tokens = tonumber(ARGV[3])
local reserved_cost = tonumber(ARGV[4])
local actual_cost = tonumber(ARGV[5])
redis.call('ZREM', KEYS[1], member)
redis.call('HSET', KEYS[2], member, actual_tokens)
redis.call('INCRBY', KEYS[3], actual_tokens - reserved_tokens)
redis.call('INCRBY', KEYS[4], actual_cost - reserved_cost)
return 1
"""

_RELEASE_SCRIPT = """
local member = ARGV[1]
local reserved_tokens = tonumber(ARGV[2])
local reserved_cost = tonumber(ARGV[3])
redis.call('ZREM', KEYS[1], member)
redis.call('ZREM', KEYS[2], member)
redis.call('HDEL', KEYS[3], member)
redis.call('INCRBY', KEYS[4], -reserved_tokens)
redis.call('INCRBY', KEYS[5], -reserved_cost)
return 1
"""


@dataclass(frozen=True)
class QuotaReservation:
    member: str
    reserved_tokens: int
    reserved_cost_micros: int
    keys: tuple[str, str, str, str, str, str]


class CompanyLLMQuota:
    def __init__(self, redis: Redis) -> None:
        self.redis = redis

    def _keys(self, company_id: str) -> tuple[str, str, str, str, str, str]:
        digest = hmac.new(
            settings.AUTH_JWT_SECRET.encode(),
            company_id.encode(),
            hashlib.sha256,
        ).hexdigest()
        day = datetime.now(UTC).strftime("%Y%m%d")
        month = datetime.now(UTC).strftime("%Y%m")
        prefix = f"mic:llm-quota:{settings.APP_ENV}:{digest}"
        return (
            f"{prefix}:rpm",
            f"{prefix}:tpm",
            f"{prefix}:tpm-values",
            f"{prefix}:concurrency",
            f"{prefix}:daily:{day}",
            f"{prefix}:monthly:{month}",
        )

    async def reserve(
        self,
        *,
        company_id: str,
        provider: str,
        estimated_input_tokens: int,
        max_output_tokens: int,
    ) -> QuotaReservation:
        keys = self._keys(company_id)
        member = uuid.uuid4().hex
        input_price, output_price = _provider_prices(provider)
        reserved_tokens = estimated_input_tokens + max_output_tokens
        reserved_cost = round(
            estimated_input_tokens * input_price + max_output_tokens * output_price
        )
        now = datetime.now(UTC)
        next_day = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
        next_month = (now.replace(day=28) + timedelta(days=4)).replace(
            day=1, hour=0, minute=0, second=0, microsecond=0
        )
        day_ttl = max(60, int((next_day - now).total_seconds()) + 60)
        month_ttl = max(60, int((next_month - now).total_seconds()) + 60)
        result = await cast(
            Awaitable[list[int | bytes | str]],
            self.redis.eval(
                _RESERVE_SCRIPT,
                len(keys),
                *keys,
                member,
                str(reserved_tokens),
                str(reserved_cost),
                str(settings.LLM_COMPANY_RPM_LIMIT),
                str(settings.LLM_COMPANY_TPM_LIMIT),
                str(settings.LLM_COMPANY_DAILY_TOKEN_LIMIT),
                str(int(settings.LLM_COMPANY_MONTHLY_COST_LIMIT_USD * 1_000_000)),
                str(settings.LLM_COMPANY_CONCURRENCY_LIMIT),
                "120000",
                str(day_ttl),
                str(month_ttl),
            ),
        )
        if int(result[0]) != 1:
            reason = result[1].decode() if isinstance(result[1], bytes) else str(result[1])
            category = (
                "budget_exceeded"
                if reason in {"daily_budget", "monthly_budget"}
                else "quota_exceeded"
            )
            raise LLMCallError(category, retry_after=60, status_code=429)
        return QuotaReservation(member, reserved_tokens, reserved_cost, keys)

    async def reconcile(
        self,
        reservation: QuotaReservation,
        *,
        actual_tokens: int,
        actual_cost_usd: float | None,
    ) -> None:
        actual_cost = (
            reservation.reserved_cost_micros
            if actual_cost_usd is None
            else max(0, round(actual_cost_usd * 1_000_000))
        )
        await cast(
            Awaitable[Any],
            self.redis.eval(
                _FINISH_SCRIPT,
                4,
                reservation.keys[3],
                reservation.keys[2],
                reservation.keys[4],
                reservation.keys[5],
                reservation.member,
                str(reservation.reserved_tokens),
                str(max(0, actual_tokens)),
                str(reservation.reserved_cost_micros),
                str(actual_cost),
            ),
        )

    async def release(self, reservation: QuotaReservation) -> None:
        await cast(
            Awaitable[Any],
            self.redis.eval(
                _RELEASE_SCRIPT,
                5,
                reservation.keys[3],
                reservation.keys[1],
                reservation.keys[2],
                reservation.keys[4],
                reservation.keys[5],
                reservation.member,
                str(reservation.reserved_tokens),
                str(reservation.reserved_cost_micros),
            ),
        )


def _provider_prices(provider: str) -> tuple[float, float]:
    if provider == "groq":
        return (
            settings.LLM_GROQ_INPUT_USD_PER_MILLION,
            settings.LLM_GROQ_OUTPUT_USD_PER_MILLION,
        )
    return (
        settings.LLM_BEDROCK_INPUT_USD_PER_MILLION,
        settings.LLM_BEDROCK_OUTPUT_USD_PER_MILLION,
    )
