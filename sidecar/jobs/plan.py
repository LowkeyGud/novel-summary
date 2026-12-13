"""Throughput planner — chapters/day and an estimated finish time.

The daily-quota pausing feature was removed, so this is a pure throughput
estimate derived from the active provider profile (``summarizer.provider``)
plus persisted observations:

* ``timing.min_interval_seconds`` — the hard floor between two sends;
* the configured jitter average (``summarizer.guard.JITTER_MAX_SECONDS``);
* the provider's measured average response time (``provider_health``) or a
  conservative default when nothing has been measured yet;
* the long cooldown, amortised per chat (``cooldown_seconds`` every
  ``cooldown_calls`` chats);
* ``new_chat_every_n`` chapters per chat (the context-length constraint).

No network, no browser: the planner only reads settings/DB rows, which is
what makes ``GET /api/jobs/{id}/plan`` cheap enough for the Queue view.

This module also owns the ``jobs.auto_resume`` gate and the time-bound
pause scheduling that replaced the retired ``quota_planner`` module.
"""

from __future__ import annotations

import json
import math
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from summarizer.config import ProviderConfig, load_provider_config
from summarizer.guard import JITTER_MAX_SECONDS

__all__ = [
    "DEFAULT_RESPONSE_SECONDS",
    "AUTO_RESUME_SETTING",
    "auto_resume_enabled",
    "next_utc_midnight",
    "resume_at_for",
    "plan_for_job",
]

#: Conservative per-chapter response estimate when the provider has no
#: measured average yet (a long novel chapter on a free chat site).
DEFAULT_RESPONSE_SECONDS = 45.0

#: Settings key gating the scheduler's automatic resume of time-bound pauses.
AUTO_RESUME_SETTING = "jobs.auto_resume"

#: Terminal unit states (a chapter that needs no more work).
_TERMINAL_UNITS = ("done", "failed", "skipped")


def _setting_scalar(raw: Optional[str], default: Any) -> Any:
    if raw is None:
        return default
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        return default


def auto_resume_enabled(repo: Any) -> bool:
    """``jobs.auto_resume`` (JSON bool, default true)."""
    try:
        setting = repo.get_setting(AUTO_RESUME_SETTING)
    except Exception:  # a broken settings read must never block a run
        return True
    value = _setting_scalar(getattr(setting, "value", None), True)
    return bool(value) if isinstance(value, bool) else True


def next_utc_midnight(now: Optional[datetime] = None) -> datetime:
    """The next UTC calendar-day boundary (quota windows reset here)."""
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    tomorrow = current.astimezone(timezone.utc) + timedelta(days=1)
    return datetime(tomorrow.year, tomorrow.month, tomorrow.day, tzinfo=timezone.utc)


def resume_at_for(
    code: Optional[str],
    *,
    now: Optional[datetime] = None,
    cooldown_seconds: float = 0.0,
) -> Optional[str]:
    """Auto-resume timestamp for a time-bound pause code (None otherwise)."""
    current = now or datetime.now(timezone.utc)
    if code == "quota_exceeded":
        return next_utc_midnight(current).isoformat(timespec="seconds")
    if code == "rate_limited":
        wait = max(60.0, float(cooldown_seconds))
        return (current + timedelta(seconds=wait)).astimezone(timezone.utc).isoformat(
            timespec="seconds"
        )
    return None


def _average_response_seconds(repo: Any, config: ProviderConfig) -> tuple[float, bool]:
    """Measured average response time for the active provider, or the default."""
    provider_id = getattr(config, "id", None) or "custom"
    try:
        record = repo.get_provider_health(provider_id)
    except Exception:
        record = None
    average_ms = getattr(record, "avg_response_ms", None) if record is not None else None
    if isinstance(average_ms, int) and average_ms > 0:
        return average_ms / 1000.0, True
    return DEFAULT_RESPONSE_SECONDS, False


def _units_remaining(repo: Any, job) -> tuple[int, int]:
    """(chapters needing work, total chapters) for a job."""
    try:
        units = repo.list_job_units(job.id)
        if units:
            remaining = sum(1 for unit in units if unit.state.value not in _TERMINAL_UNITS)
            return remaining, len(units)
    except Exception:
        pass
    total = max(0, job.end_chapter_index - job.start_chapter_index + 1)
    return total, total


def plan_for_job(
    repo: Any,
    job,
    *,
    now: Optional[datetime] = None,
    config: Optional[ProviderConfig] = None,
) -> dict:
    """Estimate chapters/day, remaining time and the finish timestamp.

    Returns a plain dict matching ``JobPlanResponse``; the API wraps it.
    """
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    cfg = config or load_provider_config(repo)
    timing = cfg.timing
    notes: list[str] = []

    remaining, total = _units_remaining(repo, job)
    response_seconds, measured = _average_response_seconds(repo, cfg)
    if not measured:
        notes.append(
            f"response time is an estimate ({int(DEFAULT_RESPONSE_SECONDS)} s) — "
            "no measured average for this provider yet"
        )

    group_size = max(1, min(10, int(getattr(cfg, "new_chat_every_n", 10) or 10)))
    cooldown_per_chapter = (
        float(timing.cooldown_seconds) / float(max(1, timing.cooldown_calls) * group_size)
    )
    seconds_per_chapter = max(
        1.0,
        float(timing.min_interval_seconds)
        + (JITTER_MAX_SECONDS / 2.0)
        + response_seconds
        + cooldown_per_chapter,
    )
    chapters_per_min = round(60.0 / seconds_per_chapter, 2)
    chapters_per_day = max(1, int(86400 // seconds_per_chapter))

    if remaining <= 0:
        estimated_seconds: Optional[int] = 0
        finish_at: Optional[str] = None
        notes.append("nothing left to run")
    else:
        estimated_seconds = int(math.ceil(remaining * seconds_per_chapter))
        finish_at = (current + timedelta(seconds=estimated_seconds)).isoformat(
            timespec="seconds"
        )
        notes.append(f"throughput-based ETA ({chapters_per_min:.2f} chapters/min)")

    return {
        "job_id": job.id,
        "chapters_total": total,
        "chapters_remaining": remaining,
        "chapters_per_day": chapters_per_day,
        "chapters_per_min": chapters_per_min,
        "seconds_per_chapter": int(round(seconds_per_chapter)),
        "estimated_seconds_remaining": estimated_seconds,
        "estimated_finish_at": finish_at,
        "daily_quota": 0,
        "quota_remaining_today": 0,
        "auto_resume": auto_resume_enabled(repo),
        "notes": notes,
    }
