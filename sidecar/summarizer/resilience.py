"""Resilience primitives for the Job Engine (EDGE-CASES.md).

Provides bounded, monotonic-clock, recoverable helpers for:
- Browser relaunch capping (EC-BR-01)
- Popup / consent banner dismissal (EC-BR-05)
- Adaptive thinking grace vs stalled stream timeouts (EC-RS-01)
- Per-profile remembered input strategy (EC-SP-01)
- Human-step sentinel verification (EC-HS-02)
- Single DB writer queue with retry/backoff (EC-DS-01)
- Monotonic sleep/clock-gap & no-progress watchdog (EC-DS-03, EC-WD-01)
- Chapter pre-quality skip check for empty/locked/teaser text (EC-DS-07)
"""

from __future__ import annotations

import asyncio
import sqlite3
import time
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Dict, Optional, Sequence, Tuple

from logging_config import get_logger
from summarizer.errors import BrowserClosedError

logger = get_logger("sidecar.summarizer.resilience")

# Per-profile remembered input strategy (in-memory cache, keyed by profile id)
_REMEMBERED_INPUT_STRATEGY: Dict[str, str] = {}

_TEASER_MARKERS: Tuple[str, ...] = (
    "unlock full chapter",
    "subscribe to read",
    "purchase this chapter",
    "vip chapter",
    "locked chapter",
    "teaser only",
)


def remember_input_strategy(profile_id: str, strategy: str) -> None:
    """Remember the input strategy that succeeded for a given profile."""
    if profile_id and strategy:
        _REMEMBERED_INPUT_STRATEGY[profile_id] = strategy
        logger.info("remembered input strategy %s for profile %s", strategy, profile_id)


def get_remembered_input_strategy(profile_id: str) -> Optional[str]:
    """Return the last working input strategy for a profile, if any."""
    return _REMEMBERED_INPUT_STRATEGY.get(profile_id)


class BrowserRelaunchTracker:
    """Bounds browser relaunches on unexpected window close (EC-BR-01)."""

    def __init__(self, max_relaunches: int = 3) -> None:
        self.max_relaunches = max(1, int(max_relaunches))
        self.attempts = 0

    def record_relaunch(self) -> int:
        self.attempts += 1
        if self.attempts > self.max_relaunches:
            raise BrowserClosedError(
                f"Browser window closed repeatedly ({self.attempts} > max {self.max_relaunches}); "
                "moving job to NEEDS_ATTENTION.",
                details={"attempts": self.attempts, "max_relaunches": self.max_relaunches},
            )
        return self.attempts


async def dismiss_popups(
    page: Any,
    dismiss_selectors: Sequence[str],
    *,
    timeout_ms: int = 1500,
) -> int:
    """Click any visible popup/cookie/guest dismiss selectors (EC-BR-05)."""
    dismissed = 0
    for sel in dismiss_selectors:
        if not sel:
            continue
        try:
            loc = page.locator(sel).first
            if await loc.is_visible(timeout=timeout_ms):
                await loc.click(timeout=timeout_ms)
                dismissed += 1
        except Exception:
            continue
    return dismissed


def adaptive_stall_timeouts(
    chapter_chars: int,
    thinking_grace_s: float = 30.0,
    stalled_timeout_s: float = 45.0,
) -> Tuple[float, float]:
    """Scale thinking grace and stalled timeout by chapter length (EC-RS-01).

    Longer chapters get proportionally more thinking grace (capped at 2x)
    while keeping stalled-stream detection bounded.
    """
    scale = 1.0 + min(1.0, max(0, chapter_chars - 2000) / 10000.0)
    return (
        round(max(5.0, thinking_grace_s * scale), 2),
        round(max(5.0, stalled_timeout_s * scale), 2),
    )


def check_chapter_pre_quality(chapter_text: Optional[str]) -> Optional[str]:
    """Return a typed skip reason if chapter text is empty/locked/teaser (EC-DS-07)."""
    cleaned = (chapter_text or "").strip()
    if not cleaned:
        return "SKIPPED_EMPTY"
    lowered = cleaned.lower()
    if len(cleaned) < 120 and any(m in lowered for m in _TEASER_MARKERS):
        if "locked" in lowered or "vip" in lowered:
            return "SKIPPED_LOCKED"
        return "SKIPPED_TEASER"
    return None


@dataclass
class MonotonicWatchdog:
    """Tracks monotonic progress, sleep/clock gaps, and no-progress timeouts."""

    no_progress_timeout_s: float = 300.0
    sleep_gap_threshold_s: float = 30.0
    clock: Callable[[], float] = time.monotonic
    last_progress_at: float = field(default_factory=time.monotonic)
    last_tick_at: float = field(default_factory=time.monotonic)

    def __post_init__(self) -> None:
        now = self.clock()
        self.last_progress_at = now
        self.last_tick_at = now

    def mark_progress(self) -> None:
        now = self.clock()
        self.last_progress_at = now
        self.last_tick_at = now

    def check(self) -> Optional[str]:
        """Return 'SLEEP_GAP' or 'NO_PROGRESS' if triggered, else None."""
        now = self.clock()
        tick_delta = now - self.last_tick_at
        self.last_tick_at = now
        if tick_delta > self.sleep_gap_threshold_s:
            return "SLEEP_GAP"
        if (now - self.last_progress_at) > self.no_progress_timeout_s:
            return "NO_PROGRESS"
        return None

    def diagnostic_bundle(self, job_id: str, extra: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        now = self.clock()
        return {
            "job_id": job_id,
            "stalled_seconds": round(now - self.last_progress_at, 2),
            "timeout_seconds": self.no_progress_timeout_s,
            **(extra or {}),
        }


class SingleDbWriter:
    """Single writer queue with retry & backoff for SQLite contention/disk-full (EC-DS-01)."""

    def __init__(
        self,
        *,
        max_retries: int = 4,
        base_delay_s: float = 0.05,
        sleeper: Optional[Callable[[float], Awaitable[None]]] = None,
    ) -> None:
        self.max_retries = max(1, max_retries)
        self.base_delay_s = max(0.001, base_delay_s)
        self._sleep = sleeper or asyncio.sleep
        self._lock = asyncio.Lock()
        self.pending_in_memory: Dict[str, Any] = {}

    async def write(self, key: str, payload: Any, fn: Callable[[], Any]) -> Any:
        """Hold payload in memory until ``fn()`` commits; retry on transient DB errors."""
        self.pending_in_memory[key] = payload
        async with self._lock:
            last_exc: Optional[BaseException] = None
            for attempt in range(self.max_retries):
                try:
                    result = fn()
                    self.pending_in_memory.pop(key, None)
                    return result
                except (sqlite3.OperationalError, OSError) as exc:
                    last_exc = exc
                    if attempt + 1 < self.max_retries:
                        await self._sleep(self.base_delay_s * (2**attempt))
            assert last_exc is not None
            raise last_exc


async def verify_human_step_resolved(
    provider: Any,
    page: Any,
    *,
    sentinel_prompt: str = "Reply with OK only.",
    timeout_ms: int = 10_000,
) -> Tuple[bool, str]:
    """Verify wall is gone via composer usability + sentinel round-trip (EC-HS-02)."""
    try:
        logged_in = await provider.is_logged_in(page)
        if not logged_in:
            return False, "login or wall still active"
        await provider.send_message(page, sentinel_prompt)
        reply = await provider.wait_for_response(page, timeout_ms)
        if not (reply or "").strip():
            return False, "sentinel returned empty response"
        return True, "verified"
    except Exception as exc:
        return False, str(exc)
