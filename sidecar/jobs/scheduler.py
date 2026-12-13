"""Per-(provider_id, browser_profile) Scheduler & RAM-aware LanePool.

Replaces the global ``SUMMARIZER_LOCK`` so jobs on different providers or
browser profiles run concurrently, while jobs sharing a browser profile
share one ``LanePool`` with weighted fair scheduling and no starvation.
"""

from __future__ import annotations

import asyncio
import math
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Deque, Dict, Optional, Tuple

HARD_CAP_LANES = 50
MIN_RESERVE_BYTES = int(1.5 * 1024 * 1024 * 1024)  # 1.5 GB
DEFAULT_PER_TAB_BYTES = 250 * 1024 * 1024  # 250 MB initial EMA estimate


def compute_effective_lanes(
    requested: int,
    *,
    free_ram_bytes: int,
    total_ram_bytes: int,
    per_tab_bytes: int = DEFAULT_PER_TAB_BYTES,
    hard_cap: int = HARD_CAP_LANES,
) -> tuple[int, Optional[str]]:
    """Compute RAM-guarded effective lanes and an optional reason string."""
    req = max(1, min(hard_cap, int(requested)))
    reserve = max(MIN_RESERVE_BYTES, int(0.15 * total_ram_bytes))
    available = max(0, free_ram_bytes - reserve)
    tab_cost = max(64 * 1024 * 1024, int(per_tab_bytes))
    ram_cap = max(1, math.floor(available / tab_cost)) if available > 0 else 1
    effective = max(1, min(req, ram_cap, hard_cap))
    if effective < req:
        reason = (
            f"RAM guard: requested={req}, effective={effective} "
            f"(free={free_ram_bytes // (1024 * 1024)}MB, reserve={reserve // (1024 * 1024)}MB)"
        )
        return effective, reason
    return effective, None


@dataclass
class _Waiter:
    job_id: int
    priority: int
    enqueued_at: float
    event: asyncio.Event = field(default_factory=asyncio.Event)


class LanePool:
    """Fair-scheduled pool for one ``(provider_id, browser_profile)``."""

    def __init__(self, key: Tuple[str, str]) -> None:
        self.key = key
        self._active_job_id: Optional[int] = None
        self._waiters: Deque[_Waiter] = deque()
        self._lock = asyncio.Lock()

    async def acquire(self, job_id: int, priority: int = 0, *, front: bool = False) -> None:
        waiter: Optional[_Waiter] = None
        async with self._lock:
            if self._active_job_id is None and not self._waiters:
                self._active_job_id = job_id
                return
            waiter = _Waiter(job_id=job_id, priority=priority, enqueued_at=time.monotonic())
            if front:
                self._waiters.appendleft(waiter)
            else:
                self._waiters.append(waiter)
        await waiter.event.wait()

    async def release(self, job_id: int) -> None:
        async with self._lock:
            if self._active_job_id == job_id:
                self._active_job_id = None
            if self._active_job_id is None and self._waiters:
                # Pick highest effective priority (priority + aging bonus to prevent starvation)
                now = time.monotonic()
                best_idx = 0
                best_score = -1e18
                for idx, w in enumerate(self._waiters):
                    age_bonus = (now - w.enqueued_at) / 30.0
                    score = w.priority + age_bonus
                    if score > best_score:
                        best_score = score
                        best_idx = idx
                nxt = self._waiters[best_idx]
                del self._waiters[best_idx]
                self._active_job_id = nxt.job_id
                nxt.event.set()


class Scheduler:
    """Owns one ``LanePool`` per ``(provider_id, browser_profile)``."""

    def __init__(self) -> None:
        self._pools: Dict[Tuple[str, str], LanePool] = {}
        self._per_tab_ema_bytes: float = float(DEFAULT_PER_TAB_BYTES)

    def pool_for(self, provider_id: str, browser_profile: str) -> LanePool:
        key = (provider_id or "default", browser_profile or "default")
        pool = self._pools.get(key)
        if pool is None:
            pool = LanePool(key)
            self._pools[key] = pool
        return pool

    def record_tab_rss_sample(self, rss_bytes: int) -> None:
        if rss_bytes > 0:
            self._per_tab_ema_bytes = 0.7 * self._per_tab_ema_bytes + 0.3 * float(rss_bytes)

    def effective_lanes_for(self, requested: int) -> tuple[int, Optional[str]]:
        try:
            import psutil

            vm = psutil.virtual_memory()
            return compute_effective_lanes(
                requested,
                free_ram_bytes=int(vm.available),
                total_ram_bytes=int(vm.total),
                per_tab_bytes=int(self._per_tab_ema_bytes),
            )
        except Exception:
            return max(1, min(HARD_CAP_LANES, int(requested))), None


SCHEDULER = Scheduler()
