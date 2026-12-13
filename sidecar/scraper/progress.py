"""Live scrape-progress registry for the "Add novel" UI feedback.

``add_novel`` is a single long POST (a 37-page TOC takes 1-3 minutes), so the
dialog polls ``GET /api/scrape/progress?url=...`` while it waits instead of
staring at a dead "Adding…" button. Adapters call :func:`set_progress` at
natural checkpoints (per TOC page, per probed chapter); the router publishes
phase changes. In-memory + best-effort by design: a progress miss only costs
a line of UI, never data.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Dict, Optional

__all__ = ["ScrapeProgress", "set_progress", "clear_progress", "get_progress"]


@dataclass
class ScrapeProgress:
    """One novel-registration's live status (all fields optional-safe)."""

    url: str
    phase: str = "starting"          # starting | metadata | toc | increment | done
    message: str = ""
    page: Optional[int] = None       # current TOC page / probed chapter
    total: Optional[int] = None      # total pages / chapters, when known
    updated_at: float = field(default_factory=time.time)

    def to_dict(self) -> dict:
        return {
            "url": self.url,
            "phase": self.phase,
            "message": self.message,
            "page": self.page,
            "total": self.total,
            "age_seconds": round(time.time() - self.updated_at, 1),
        }


_PROGRESS: Dict[str, ScrapeProgress] = {}

#: A registration with no updates for this long is considered abandoned
#: (the request died); pollers read None and the UI falls back to a timer.
_STALE_SECONDS = 600


def _key(url: str) -> str:
    return url.strip().rstrip("/").lower()


def set_progress(url: str, *, phase: str, message: str = "", page: Optional[int] = None, total: Optional[int] = None) -> None:
    """Upsert the progress row for ``url`` (never raises — best effort)."""
    try:
        _PROGRESS[_key(url)] = ScrapeProgress(url=url, phase=phase, message=message, page=page, total=total)
    except Exception:
        pass


def clear_progress(url: str) -> None:
    """Drop the row after registration finished (or failed)."""
    try:
        _PROGRESS.pop(_key(url), None)
    except Exception:
        pass


def get_progress(url: str) -> Optional[dict]:
    """The current row as a dict, or None when unknown/stale."""
    try:
        row = _PROGRESS.get(_key(url))
        if row is None:
            return None
        if time.time() - row.updated_at > _STALE_SECONDS:
            _PROGRESS.pop(_key(url), None)
            return None
        return row.to_dict()
    except Exception:
        return None
