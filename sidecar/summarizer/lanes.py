"""Parallel summarization lanes up to 50 with SQLite writer queue & RSS guard (Task 4)."""

from __future__ import annotations

import asyncio
import os
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional

MAX_PARALLEL_LANES = 50
DEFAULT_PARALLEL_LANES = 3


def split_lanes(total: int, provider_ids: Any) -> Dict[str, int]:
    """Split ``total`` concurrent tabs across providers as evenly as possible.

    ``base = total // k`` tabs each; the first ``total % k`` providers (in
    the given order, duplicates removed) get one extra — 10 tabs over
    2 providers is 5+5, over 3 is 4+3+3. Providers can receive 0 when
    there are fewer tabs than providers; callers drop those entries.
    """
    seen: List[str] = []
    for pid in provider_ids or []:
        if pid and pid not in seen:
            seen.append(str(pid))
    if not seen:
        return {}
    total = max(0, int(total))
    base, remainder = divmod(total, len(seen))
    return {
        pid: base + (1 if index < remainder else 0)
        for index, pid in enumerate(seen)
    }


def validate_parallel_lanes(value: Any) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError("summarizer.parallel_lanes must be an integer between 1 and 50") from exc
    if n < 1 or n > MAX_PARALLEL_LANES:
        raise ValueError(f"summarizer.parallel_lanes must be between 1 and {MAX_PARALLEL_LANES}")
    return n


def get_process_rss_mb() -> float:
    """Read current process RSS in MB (best-effort, cross-platform)."""
    try:
        import psutil
        return psutil.Process(os.getpid()).memory_info().rss / (1024 * 1024)
    except Exception:
        return 0.0


@dataclass
class LaneStatus:
    lane_id: int
    provider_id: Optional[str] = None
    chapter: Optional[int] = None
    phase: str = "idle"  # idle | claiming | sending | waiting | writing | error
    started_at: float = field(default_factory=time.monotonic)
    chats_in_lane: int = 0
    last_error: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "lane_id": self.lane_id,
            "provider_id": self.provider_id,
            "chapter": self.chapter,
            "phase": self.phase,
            "age_seconds": round(max(0.0, time.monotonic() - self.started_at), 1),
            "chats_in_lane": self.chats_in_lane,
            "last_error": self.last_error,
        }


class LaneRegistry:
    """In-memory live status of active summarization lanes for /api/summarizer/lanes."""

    def __init__(self) -> None:
        # Keyed by (provider_id, lane_id): multi-provider runs and
        # concurrent jobs must not collide on bare lane numbers.
        self._lanes: Dict[Any, LaneStatus] = {}
        self.target_lanes: int = DEFAULT_PARALLEL_LANES
        self.effective_lanes: int = DEFAULT_PARALLEL_LANES
        self.memory_guard_reason: Optional[str] = None

    def set_lane(self, lane_id: int, *, chapter: Optional[int], phase: str, last_error: Optional[str] = None, provider_id: Optional[str] = None) -> None:
        key = (provider_id or "", lane_id)
        st = self._lanes.get(key)
        if st is None or st.phase != phase or st.chapter != chapter:
            self._lanes[key] = LaneStatus(
                lane_id=lane_id,
                provider_id=provider_id,
                chapter=chapter,
                phase=phase,
                last_error=last_error,
            )

    def clear(self) -> None:
        self._lanes.clear()

    def snapshot(self) -> Dict[str, Any]:
        return {
            "target_lanes": self.target_lanes,
            "effective_lanes": self.effective_lanes,
            "rss_mb": round(get_process_rss_mb(), 1),
            "memory_guard_reason": self.memory_guard_reason,
            "lanes": [self._lanes[k].to_dict() for k in sorted(self._lanes)],
        }


LANE_REGISTRY = LaneRegistry()
