import time
from collections import defaultdict, deque
from dataclasses import dataclass


@dataclass
class AttemptWindow:
    timestamps: deque[float]


class LocalRateLimiter:
    """Local/test rate-limit hook. Not sufficient for multi-instance production."""

    def __init__(self, max_attempts: int = 20, window_seconds: int = 60) -> None:
        self.max_attempts = max_attempts
        self.window_seconds = window_seconds
        self._attempts: dict[str, AttemptWindow] = defaultdict(lambda: AttemptWindow(deque()))

    def allow(self, key: str) -> bool:
        now = time.monotonic()
        window = self._attempts[key]
        cutoff = now - self.window_seconds
        while window.timestamps and window.timestamps[0] < cutoff:
            window.timestamps.popleft()
        if len(window.timestamps) >= self.max_attempts:
            return False
        window.timestamps.append(now)
        return True
