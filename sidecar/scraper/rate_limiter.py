"""Per-domain rate limiter with jitter and backoff for the scraping engine.

Default policy: minimum **2 seconds** between requests to the same domain,
with **0–0.5 s jitter** on top when waiting is needed. Different domains are
independent. Supports explicit ``backoff_domain`` (e.g. from ``Retry-After``)
and injectable clock/sleep for deterministic testing.
"""

from __future__ import annotations

import asyncio
import random
import time
from typing import Callable, Dict, Tuple
from urllib.parse import urlsplit

DEFAULT_MIN_INTERVAL = 2.0
DEFAULT_JITTER = 0.5


class RateLimiter:
    def __init__(
        self,
        min_interval: float = DEFAULT_MIN_INTERVAL,
        jitter: float = DEFAULT_JITTER,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], object] = asyncio.sleep,
    ) -> None:
        if min_interval < 0:
            raise ValueError("min_interval must be >= 0")
        self.min_interval = min_interval
        self.jitter = jitter
        self._clock = clock
        self._sleep = sleep
        self._last_request: Dict[str, float] = {}
        self._domain_limits: Dict[str, Tuple[float, float]] = {}
        self._blocked_until: Dict[str, float] = {}

    @staticmethod
    def domain(url: str) -> str:
        return urlsplit(url).netloc.lower()

    def set_domain_limit(self, domain: str, min_interval: float, jitter: float = DEFAULT_JITTER) -> None:
        """Override rate-limit interval/jitter for one domain."""
        if min_interval < 0:
            raise ValueError("min_interval must be >= 0")
        self._domain_limits[domain.lower()] = (min_interval, max(0.0, jitter))

    def backoff_domain(self, url: str, seconds: float) -> None:
        """Push back the next allowed request time for ``url``'s domain."""
        if seconds <= 0:
            return
        domain = self.domain(url)
        deadline = self._clock() + seconds
        existing = self._blocked_until.get(domain, 0.0)
        if deadline > existing:
            self._blocked_until[domain] = deadline

    async def acquire(self, url: str) -> float:
        """Wait until a request to ``url`` is allowed; return seconds waited."""
        domain = self.domain(url)
        min_interval, jitter = self._domain_limits.get(domain, (self.min_interval, self.jitter))
        now = self._clock()
        delay = 0.0

        last = self._last_request.get(domain)
        if last is not None and min_interval > 0:
            remaining = min_interval - (now - last)
            if remaining > 0:
                delay = remaining + (random.uniform(0, jitter) if jitter > 0 else 0.0)

        blocked_until = self._blocked_until.get(domain)
        if blocked_until is not None:
            backoff_wait = blocked_until - now
            if backoff_wait > delay:
                delay = backoff_wait
            if now + delay >= blocked_until:
                self._blocked_until.pop(domain, None)

        if delay > 0:
            await self._sleep(delay)
        self._last_request[domain] = self._clock()
        return delay


_default_limiter: RateLimiter = RateLimiter()


def get_rate_limiter() -> RateLimiter:
    """Process-wide limiter used by ``scraper.http``."""
    return _default_limiter


def set_rate_limiter(limiter: RateLimiter) -> None:
    """Replace the process-wide limiter (tests / runtime tuning)."""
    global _default_limiter
    _default_limiter = limiter
