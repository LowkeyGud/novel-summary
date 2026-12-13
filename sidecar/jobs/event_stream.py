"""Server-Sent Events publisher for job progress (durable engine).

The UI used to poll ``GET /api/jobs`` every two seconds and re-fetch the log
drawer on every tick. This module replaces that with a push stream:

* ``snapshot`` — first event of every connection: every job row, so a fresh
  or reconnected client paints the queue immediately;
* ``job_update`` — one changed ``JobWithProgress`` row (status, phase,
  counters, ETA inputs);
* ``job_log`` — a newly appended log line (the drawer appends it live);
* ``chapter_update`` — one changed work unit (per-chapter progress);
* ``heartbeat`` — every 15 s, so a silently dead connection is detectable
  and proxies do not idle the socket out.

Design: the tables are the source of truth, so the stream DIFFS them on a
short interval instead of relying on every writer to publish (a killed
worker cannot lose events this way). Reads run in a worker thread so the
event loop is never blocked by SQLite. ``id``-based cursors mean no event is
missed even when many rows share a second-resolution timestamp.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any, AsyncIterator, Dict, Optional, Tuple

from db.repository import Repository
from logging_config import get_logger

logger = get_logger("sidecar.jobs.events")

__all__ = ["JobEventStream", "format_sse"]

#: How often the stream diffs the database.
DEFAULT_POLL_SECONDS = 0.4

#: Heartbeat interval (keeps the connection demonstrably alive).
DEFAULT_HEARTBEAT_SECONDS = 15.0

#: Upper bound for one log batch (a burst is drained over several ticks).
_LOG_BATCH = 200


class JobEventStream:
    """One stream per SSE subscriber; stateless beyond its cursors."""

    def __init__(
        self,
        repo: Repository,
        *,
        poll_seconds: float = DEFAULT_POLL_SECONDS,
        heartbeat_seconds: float = DEFAULT_HEARTBEAT_SECONDS,
    ) -> None:
        self._repo = repo
        self.poll_seconds = max(0.05, float(poll_seconds))
        self.heartbeat_seconds = max(1.0, float(heartbeat_seconds))

    # ------------------------------------------------------------------
    # Snapshot / diff reads (run in a worker thread)
    # ------------------------------------------------------------------

    def _read_jobs(self) -> list[dict]:
        return [job.model_dump(mode="json") for job in self._repo.list_jobs()]

    def _read_units(self) -> Dict[Tuple[int, int], Dict[str, Any]]:
        units: Dict[Tuple[int, int], Dict[str, Any]] = {}
        for unit in self._repo.list_active_job_units():
            payload = unit.model_dump(mode="json")
            units[(unit.job_id, unit.chapter_index)] = payload
        return units

    def _read_logs(self, after_id: int) -> Tuple[list[dict], int]:
        rows = self._repo.list_job_logs_since(after_id, limit=_LOG_BATCH)
        if not rows:
            return [], after_id
        payloads = [row.model_dump(mode="json") for row in rows]
        return payloads, int(rows[-1].id)

    async def _poll(
        self, after_log_id: int
    ) -> Tuple[list[dict], Dict[Tuple[int, int], Dict[str, Any]], list[dict], int]:
        return await asyncio.to_thread(
            lambda: (
                self._read_jobs(),
                self._read_units(),
                *self._read_logs(after_log_id),
            )
        )

    # ------------------------------------------------------------------
    # Stream
    # ------------------------------------------------------------------

    async def events(self) -> AsyncIterator[Dict[str, Any]]:
        """Yield SSE event dicts (``{"event": name, "data": payload}``)."""
        log_id = await asyncio.to_thread(self._repo.max_job_log_id)
        jobs, units, logs, log_id = await self._poll(log_id)
        yield {"event": "snapshot", "data": {"jobs": jobs}}
        for log in logs:
            yield {"event": "job_log", "data": {"job_id": log["job_id"], "log": log}}

        previous_jobs: Dict[int, dict] = {job["id"]: job for job in jobs}
        previous_units = units
        heartbeat_due = self.heartbeat_seconds

        while True:
            await asyncio.sleep(self.poll_seconds)
            jobs, units, logs, log_id = await self._poll(log_id)

            for job in jobs:
                previous = previous_jobs.get(job["id"])
                if previous is None or previous != job:
                    previous_jobs[job["id"]] = job
                    yield {"event": "job_update", "data": {"job": job}}

            for unit in units.values():
                key = (unit["job_id"], unit["chapter_index"])
                if previous_units.get(key) != unit:
                    yield {"event": "chapter_update", "data": unit}
            # Units of finished jobs disappear from the active projection:
            # drop them so a retry-failed run re-emits its first change.
            previous_units = units

            for log in logs:
                yield {"event": "job_log", "data": {"job_id": log["job_id"], "log": log}}

            heartbeat_due -= self.poll_seconds
            if heartbeat_due <= 0:
                heartbeat_due = self.heartbeat_seconds
                yield {"event": "heartbeat", "data": {}}


def format_sse(event: Dict[str, Any]) -> str:
    """Serialize one event dict into the wire format (``data:`` per line)."""
    name = str(event.get("event") or "message")
    payload = json.dumps(event.get("data", {}), ensure_ascii=False, default=str)
    lines = [f"event: {name}"]
    for line in payload.splitlines() or [""]:
        lines.append(f"data: {line}")
    return "\n".join(lines) + "\n\n"


def build_stream(
    repo: Repository, *, poll_seconds: Optional[float] = None
) -> JobEventStream:
    """Factory used by the route (tests shrink the poll interval)."""
    if poll_seconds is None:
        return JobEventStream(repo)
    return JobEventStream(repo, poll_seconds=poll_seconds)
