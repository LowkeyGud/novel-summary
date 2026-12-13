"""Anti-abuse guard for the free web AI chat site (B3).

Rules implemented (consumes the ``timing.*`` keys of the provider config):

* **Minimum interval** — every send waits until at least
  ``min_interval_seconds`` (+ 0–8 s jitter) have passed since the previous
  send, globally across chats. The gate is per job run (new run ⇒ fresh
  gate), per ``contracts/batching-state-machine.md``.
* **Chat cooldown** — after every ``cooldown_calls`` newly created chats,
  the next chat creation waits ``cooldown_seconds`` (only ever applied
  between chats, never mid-group).
* **Daily quota** — REMOVED (the app is an unlimited-use case now):
  :meth:`AntiAbuseGuard.check_daily_quota` is a deliberate no-op kept for
  API compatibility. The per-day chat counter is still tracked (and
  persisted, restart-safe) for the usage snapshot, but nothing is ever
  paused because of it and no ``QuotaExhaustedError`` is ever raised.
* **Circuit breaker** — three consecutive extraction failures, or a single
  ``captcha_required`` / ``access_blocked`` error, trips the breaker. While
  open, every gate raises :class:`CircuitOpenError`; the batcher pauses the
  job and surfaces a notification. The guard NEVER solves CAPTCHAs, forges
  logins, or otherwise bypasses a block — a human must intervene.
* **Answer cache** — the SHA-256 of a sent prompt maps to its successful
  response for one hour. Identical prompts never reach the site twice
  within that window. In-memory, shared across runs in one process.

Clock/sleeper/jitter are injectable so tests run deterministically without
any real waiting.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import random
import time
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

from summarizer.config import ProviderConfig
from summarizer.errors import (
    AccessBlockedError,
    CaptchaRequiredError,
    CircuitOpenError,
    LoginRequiredError,
    QuotaExhaustedError,
    SummarizerError,
)

#: Extra seconds (uniformly sampled in [0, MAX]) added to the minimum
#: interval, so sends do not land on a robotic metronome.
JITTER_MAX_SECONDS = 8.0

#: Answer-cache lifetime. Identical prompts inside this window are served
#: from memory instead of the site.
CACHE_TTL_SECONDS = 3600.0

#: Default consecutive extraction failures that trip the circuit breaker.
#: The live value is CONFIGURATION (settings key below), not code.
CIRCUIT_FAILURE_THRESHOLD = 3

#: Settings keys for the configurable circuit-breaker thresholds.
CIRCUIT_THRESHOLD_KEY = "summarizer.circuit_failure_threshold"
CIRCUIT_TRIP_ON_ABUSE_KEY = "summarizer.circuit_trip_on_abuse"

#: Settings keys persisting the daily quota across sidecar restarts.
QUOTA_DATE_KEY = "summarizer.quota_date"
QUOTA_COUNT_KEY = "summarizer.chats_today"

AsyncSleeper = Callable[[float], Awaitable[None]]


async def _default_sleep(seconds: float) -> None:
    await asyncio.sleep(seconds)


def _utc_day(ts: float) -> str:
    """UTC calendar day (``YYYY-MM-DD``) of a POSIX timestamp."""
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d")


class CacheEntry:
    """One answer-cache value: the validated text plus its rich HTML."""

    __slots__ = ("text", "html")

    def __init__(self, text: str, html: str = "") -> None:
        self.text = text
        self.html = html


class AntiAbuseGuard:
    """Rate-limit / circuit / cache policy for one job run.

    Run-scoped counters (send interval, cooldown count, circuit) start fresh
    per instance — the batcher creates one guard per ``summarize_range``
    call. The daily-chat quota survives via the settings table when a
    repository is provided.
    """

    def __init__(
        self,
        config: ProviderConfig,
        repo: Any = None,
        *,
        clock: Optional[Callable[[], float]] = None,
        wall_clock: Optional[Callable[[], float]] = None,
        sleeper: Optional[AsyncSleeper] = None,
        jitter_sampler: Optional[Callable[[], float]] = None,
    ) -> None:
        self.config = config
        self.repo = repo
        self._clock = clock or time.monotonic
        self._wall_clock = wall_clock or time.time
        self._sleep = sleeper or _default_sleep
        self._jitter_sampler = jitter_sampler or (lambda: random.uniform(0.0, JITTER_MAX_SECONDS))

        # --- send interval (per run) ---
        self._last_send_at: Optional[float] = None
        # Per-scope last-send timestamps for PARALLEL runs: each tab keeps
        # its own spacing clock (scope=None stays the global sequential gate).
        self._scoped_last_send: Dict[str, Optional[float]] = {}
        self.sends_made = 0

        # --- chat cooldown / quota ---
        self.chats_since_cooldown = 0
        self.cooldowns_applied = 0
        self._chats_today, self._quota_date = self._load_quota_state()

        # --- circuit breaker ---
        self.consecutive_failures = 0
        self.circuit_open = False
        self.circuit_reason: Optional[str] = None
        self.total_failures = 0
        # Thresholds are configuration (durable engine, Phase 3): read once
        # per run from the settings table, defaulting to the frozen values.
        self.failure_threshold, self.trip_on_abuse = self._load_circuit_config()

        # --- answer cache (process-wide semantics, per-instance storage) ---
        self.cache_hits = 0

    # ------------------------------------------------------------------
    # Quota persistence
    # ------------------------------------------------------------------

    def _load_quota_state(self) -> Tuple[int, str]:
        """Read the persisted daily-chat counters; reset on a new UTC day."""
        today = _utc_day(self._wall_clock())
        chats_today = 0
        if self.repo is not None:
            try:
                date_setting = self.repo.get_setting(QUOTA_DATE_KEY)
                count_setting = self.repo.get_setting(QUOTA_COUNT_KEY)
                if date_setting is not None:
                    stored_day = _decode_scalar(date_setting.value)
                    if stored_day == today and count_setting is not None:
                        chats_today = max(0, int(_decode_scalar(count_setting.value) or 0))
            except Exception:
                chats_today = 0  # unreadable DB must not block a run
        return chats_today, today

    def _persist_quota(self) -> None:
        if self.repo is None:
            return
        try:
            self.repo.set_setting(QUOTA_DATE_KEY, json.dumps(self._quota_date))
            self.repo.set_setting(QUOTA_COUNT_KEY, json.dumps(int(self._chats_today)))
        except Exception:
            pass  # quota persistence is best-effort; counting stays in memory

    def _load_circuit_config(self) -> Tuple[int, bool]:
        """(consecutive-failure threshold, trip immediately on abuse)."""
        threshold = CIRCUIT_FAILURE_THRESHOLD
        trip_on_abuse = True
        if self.repo is not None:
            try:
                raw = self.repo.get_setting(CIRCUIT_THRESHOLD_KEY)
                if raw is not None:
                    value = int(_decode_scalar(raw.value))
                    if 1 <= value <= 20:
                        threshold = value
                raw_abuse = self.repo.get_setting(CIRCUIT_TRIP_ON_ABUSE_KEY)
                if raw_abuse is not None:
                    value_abuse = _decode_scalar(raw_abuse.value)
                    if isinstance(value_abuse, bool):
                        trip_on_abuse = value_abuse
            except Exception:
                # Unreadable settings must never block a run; defaults apply.
                pass
        return threshold, trip_on_abuse

    def _maybe_roll_day(self) -> None:
        today = _utc_day(self._wall_clock())
        if today != self._quota_date:
            self._quota_date = today
            self._chats_today = 0

    # ------------------------------------------------------------------
    # Gates
    # ------------------------------------------------------------------

    def check_circuit(self) -> None:
        """Raise :class:`CircuitOpenError` while the breaker is open."""
        if self.circuit_open:
            raise CircuitOpenError(
                self.circuit_reason or "circuit breaker open",
                details={"consecutive_failures": self.consecutive_failures},
            )

    def check_daily_quota(self) -> None:
        """No-op — the daily quota was removed (unlimited use).

        Kept (and still called by the batcher before each chat) so no caller
        needs to change; it can never raise. The per-day counter below is
        still tracked for the usage snapshot only.
        """
        self._maybe_roll_day()

    async def before_send(self, scope: Optional[str] = None) -> None:
        """Minimum-interval gate — call immediately before every send.

        ``scope=None`` (the sequential batching contract): waits
        ``min_interval_seconds`` + jitter since the previous send GLOBALLY
        across chats (no wait before the very first send of a run).

        ``scope="w3"`` (parallel tabs): waits that interval since the PREVIOUS
        SEND OF THE SAME TAB — the anti-abuse equivalent of a human working
        several chats side by side; tab A's send never delays tab B.
        """
        self.check_circuit()
        timing = self.config.timing
        if scope is None:
            last = self._last_send_at
        else:
            last = self._scoped_last_send.get(scope)
        if last is not None:
            jitter = self._jitter_sampler()
            required = max(0.0, float(timing.min_interval_seconds)) + max(0.0, jitter)
            elapsed = self._clock() - last
            remaining = required - elapsed
            if remaining > 0:
                await self._sleep(remaining)
        now = self._clock()
        if scope is None:
            self._last_send_at = now
        else:
            self._scoped_last_send[scope] = now
        self.sends_made += 1

    async def before_chat_create(self) -> None:
        """Cooldown gate — call before creating a NEW chat.

        Applies the long cooldown once ``cooldown_calls`` chats have been
        created since the last cooldown, then resets the counter. Only ever
        called between groups, never mid-group (the batcher's contract).
        """
        self.check_circuit()
        timing = self.config.timing
        if self.chats_since_cooldown >= timing.cooldown_calls:
            await self._sleep(max(0.0, float(timing.cooldown_seconds)))
            self.chats_since_cooldown = 0
            self.cooldowns_applied += 1

    def on_chat_created(self) -> None:
        """Account for one newly created chat (cooldown + daily quota)."""
        self._maybe_roll_day()
        self.chats_since_cooldown += 1
        self._chats_today += 1
        self._persist_quota()

    # ------------------------------------------------------------------
    # Circuit breaker inputs
    # ------------------------------------------------------------------

    def record_success(self) -> None:
        """A chapter extracted + validated cleanly — reset the failure run."""
        self.consecutive_failures = 0

    def record_failure(self, error: Optional[SummarizerError] = None) -> bool:
        """Record one extraction/validation failure; trip the breaker when due.

        Returns ``True`` when this call tripped the breaker. A
        captcha/block error trips immediately — retrying into a blocked
        page would only deepen the abuse.
        """
        self.total_failures += 1
        if self.trip_on_abuse and isinstance(error, (CaptchaRequiredError, AccessBlockedError)):
            self._trip(f"{error.code.value}: {error.message} (human step required)")
            return True
        self.consecutive_failures += 1
        if self.consecutive_failures >= self.failure_threshold:
            last = error.message if error is not None else "extraction failure"
            self._trip(f"{self.consecutive_failures} consecutive extraction failures (last: {last})")
            return True
        return False

    def _trip(self, reason: str) -> None:
        self.circuit_open = True
        self.circuit_reason = reason

    def reset_circuit(self) -> None:
        """Manually close the breaker (e.g. after the user fixed selectors)."""
        self.circuit_open = False
        self.circuit_reason = None
        self.consecutive_failures = 0

    def human_action_message(self, error: Optional[SummarizerError] = None) -> str:
        """The notification text appended to job_logs when the run pauses.

        The guard never automates the human step (CAPTCHA solving, login,
        unblocking) — it names it and stops.
        """
        if isinstance(error, LoginRequiredError):
            return "human step required: sign in to the AI site inside the browser window, then resume the job"
        if isinstance(error, CaptchaRequiredError):
            return "human step required: solve the CAPTCHA in the browser window, then resume the job"
        if isinstance(error, AccessBlockedError):
            return "human step required: the AI site blocked automation — open the browser window, clear the block, then resume the job"
        if isinstance(error, QuotaExhaustedError):
            return "human step required: daily quota exhausted — resume after the quota window resets"
        if self.circuit_open:
            return f"job paused by circuit breaker ({self.circuit_reason}); fix the cause, then resume the job"
        return "job paused by the anti-abuse guard"

    # ------------------------------------------------------------------
    # Answer cache
    # ------------------------------------------------------------------

    @staticmethod
    def _cache_key(prompt_text: str, chapter_text: str) -> str:
        """SHA-256 over the prompt + chapter text (per the B3 spec)."""
        digest = hashlib.sha256()
        digest.update(prompt_text.encode("utf-8"))
        digest.update(b"\x00---\x00")
        digest.update(chapter_text.encode("utf-8"))
        return digest.hexdigest()

    def cache_get(self, prompt_text: str, chapter_text: str) -> Optional[str]:
        """Return the cached response TEXT for an identical prompt (≤ 1 h old)."""
        entry = self.cache_get_entry(prompt_text, chapter_text)
        return entry.text if entry is not None else None

    def cache_get_entry(self, prompt_text: str, chapter_text: str) -> Optional[CacheEntry]:
        """Return the cached response (text + rich HTML) for an identical prompt."""
        key = self._cache_key(prompt_text, chapter_text)
        entry = _ANSWER_CACHE.get(key)
        if entry is None:
            return None
        cached, stored_at = entry
        if self._wall_clock() - stored_at > CACHE_TTL_SECONDS:
            _ANSWER_CACHE.pop(key, None)
            return None
        self.cache_hits += 1
        return cached

    def cache_put(
        self,
        prompt_text: str,
        chapter_text: str,
        response_text: str,
        response_html: str = "",
    ) -> None:
        """Cache a successful response. Only validated successes are cached."""
        _ANSWER_CACHE[self._cache_key(prompt_text, chapter_text)] = (
            CacheEntry(response_text, response_html),
            self._wall_clock(),
        )

    @staticmethod
    def clear_answer_cache() -> int:
        """Drop every cached answer (returns the number of entries removed)."""
        count = len(_ANSWER_CACHE)
        _ANSWER_CACHE.clear()
        return count

    # ------------------------------------------------------------------
    # Introspection — GET /api/summarizer/limits
    # ------------------------------------------------------------------

    def usage_snapshot(self) -> Dict[str, Any]:
        """Current usage vs. caps, for ``GET /api/summarizer/limits``."""
        self._maybe_roll_day()
        timing = self.config.timing
        return {
            "provider_name": self.config.name,
            "url": self.config.url,
            # A snapshot only exists on a live guard instance; the /limits
            # endpoint lazily instantiates one, so it reports True there.
            "guard_active": True,
            "quota_date": self._quota_date,
            "min_interval_seconds": timing.min_interval_seconds,
            "cooldown_calls": timing.cooldown_calls,
            "cooldown_seconds": timing.cooldown_seconds,
            "daily_quota": timing.daily_quota,
            "chats_created_today": self._chats_today,
            "quota_remaining": max(0, timing.daily_quota - self._chats_today),
            "sends_made": self.sends_made,
            "chats_since_cooldown": self.chats_since_cooldown,
            "cooldowns_applied": self.cooldowns_applied,
            "circuit_open": self.circuit_open,
            "circuit_reason": self.circuit_reason,
            "consecutive_failures": self.consecutive_failures,
            "total_failures": self.total_failures,
            "cache_entries": len(_ANSWER_CACHE),
            "cache_hits": self.cache_hits,
        }


#: Process-wide answer cache: sha256(prompt + chapter) → (CacheEntry, stored_at).
#: In-memory only — a sidecar restart clears it (an acceptable, documented
#: trade-off; prompts themselves stay on disk via the chapters table).
_ANSWER_CACHE: Dict[str, Tuple[CacheEntry, float]] = {}


def _decode_scalar(json_value: str) -> Any:
    """Decode a JSON-encoded settings scalar (``"2026-11-22"`` → the string)."""
    try:
        decoded = json.loads(json_value)
    except (ValueError, TypeError):
        return json_value
    return decoded


def build_guard(config: ProviderConfig, repo: Any = None, **injections: Any) -> AntiAbuseGuard:
    """Factory used by the batcher and the /limits endpoint."""
    return AntiAbuseGuard(config, repo, **injections)


def clear_persisted_quota(repo: Any) -> None:
    """Reset the persisted daily-chat counters (administrative helper)."""
    try:
        repo.set_setting(QUOTA_COUNT_KEY, json.dumps(0))
    except Exception:
        pass
