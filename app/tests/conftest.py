import math
import time
from collections import defaultdict
from collections.abc import Generator
from unittest.mock import AsyncMock

import pytest

from app.core.config import settings
from app.core.rate_limit import RateLimitResult, RateLimitRule
from app.main import app


class InMemoryRateLimiter:
    def __init__(self) -> None:
        self._events: dict[tuple[str, str], list[float]] = defaultdict(list)
        self._failures: dict[str, tuple[int, float]] = {}
        self._locks: dict[str, float] = {}
        self.redis = AsyncMock()

    async def consume(self, rules: list[RateLimitRule]) -> RateLimitResult:
        now = time.monotonic()
        selected = None
        for rule in rules:
            events = self._events[(rule.scope, rule.identifier)]
            events[:] = [event for event in events if event > now - rule.window_seconds]
            if len(events) >= rule.limit:
                return RateLimitResult(
                    False,
                    rule.limit,
                    0,
                    max(1, math.ceil(events[0] + rule.window_seconds - now)),
                    rule.scope,
                )
            remaining = rule.limit - len(events) - 1
            reset = (
                max(1, math.ceil(events[0] + rule.window_seconds - now))
                if events
                else rule.window_seconds
            )
            candidate = RateLimitResult(
                True,
                rule.limit,
                remaining,
                reset,
                rule.scope,
            )
            if selected is None or remaining / rule.limit < selected.remaining / selected.limit:
                selected = candidate
        for rule in rules:
            self._events[(rule.scope, rule.identifier)].append(now)
        return selected or RateLimitResult(True, 0, 0, 0, "none")

    async def login_lockout_seconds(self, account: str) -> int:
        return max(0, math.ceil(self._locks.get(account, 0) - time.monotonic()))

    async def record_login_failure(self, account: str) -> int:
        now = time.monotonic()
        failures, expiry = self._failures.get(account, (0, now + 3600))
        if expiry <= now:
            failures, expiry = 0, now + 3600
        failures += 1
        self._failures[account] = (failures, expiry)
        duration = 900 if failures >= 20 else 300 if failures >= 10 else 60 if failures >= 5 else 0
        if duration:
            self._locks[account] = now + duration
        return duration

    async def clear_login_failures(self, account: str) -> None:
        self._failures.pop(account, None)
        self._locks.pop(account, None)

    async def ping(self) -> bool:
        return True

    async def close(self) -> None:
        return None


@pytest.fixture(autouse=True)
def isolate_rate_limiter(monkeypatch) -> Generator[None, None, None]:
    previous = app.state.rate_limiter
    app.state.rate_limiter = InMemoryRateLimiter()
    monkeypatch.setattr(settings, "RATE_LIMIT_ENABLED", True)
    yield
    app.state.rate_limiter = previous
