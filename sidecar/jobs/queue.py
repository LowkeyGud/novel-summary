"""Phase 2 job queue — single-process asyncio task queue + control surface.

Implements the control half of ``contracts/job-state-machine.md``. The
runner (``jobs.runner.run_job``) owns every job-row transition; this module
decides WHO applies a control event:

* a job a runner task OWNS (its wrapper holds a concurrency slot) is only
  ever SIGNALLED — ``request_pause``/``request_cancel`` record a stop
  intent in ``_intents`` and the runner observes it at the next cooperative
  chapter boundary and writes PAUSED/CANCELLED itself (single-writer rule,
  invariant 1: "HTTP handlers only enqueue control intents");
* a job NO runner task owns (still QUEUED before its wrapper got a slot, a
  PAUSED row whose runner already exited, or a stale running row after a
  ``shutdown()``) is written DIRECTLY through ``Repository`` — legal
  transitions only (invariant 12), each followed by a ``job_logs`` line.

HTTP handlers call the SYNC ``request_*`` methods (FastAPI runs sync
handlers in worker threads, so intent mutations are guarded by a
``threading.Lock`` — reads are GIL-safe — and task spawning goes through
``loop.call_soon_threadsafe``). Runner tasks call
``run_job(job_id, repo, controls=self)`` and observe the intents at chapter
boundaries; ``summarizer_lock`` is the runner's module-global
``SUMMARIZER_LOCK`` so there is ONE summarizer across both access paths.

Degraded mode: a queue never ``start()``ed (tests, or API use without the
startup lifespan) has ``_loop is None`` — ``enqueue`` is then a silent
no-op (the DB write still happened; the next startup's ``recover`` +
``start`` picks the row up) while the ``request_*`` methods perform the
identical legal writes for runner-unowned rows. Same 409 semantics, no
runner to signal. POST /api/jobs degrades the same way: the row stays
QUEUED and the supervisor scan enqueues it once a loop is available.

Crash recovery (:meth:`JobQueue.recover`) is a verbatim transcription of
the contract's "Sidecar crash recovery" section: any job found RUNNING at
startup was interrupted by a restart, is marked FAILED with
``"sidecar restarted mid-run"`` plus an error log naming the interrupted
phase and chapter; QUEUED rows are returned for enqueue; PAUSED rows are
untouched (a paused job survives a restart — recovery must NOT auto-resume
it). The supervisor poll is the standing "START — runner dequeues an
eligible QUEUED job" safety net that heals any missed handoff.
"""

from __future__ import annotations

import asyncio
import os
import threading
from datetime import datetime, timezone
from typing import Optional

from contracts.entities import (
    JobLogLevel,
    JobStatus,
    OutputMode,
    ScrapeStatus,
    SummaryStatus,
)
from db.repository import Repository
from jobs.plan import auto_resume_enabled
from jobs.runner import run_job
from logging_config import get_logger

logger = get_logger("sidecar.jobs.queue")

__all__ = ["JobQueue"]

#: Env var override for the configurable job-concurrency limit.
CONCURRENCY_ENV = "NOVEL_SUMMARY_JOB_CONCURRENCY"

#: Default job concurrency — also the fallback for an invalid env value.
DEFAULT_CONCURRENCY = 2

#: ``current_phase`` values that name a running phase (resume/retry can
#: re-enter these; the phase vocabulary is frozen, invariant 8).
_RUNNING_PHASES = ("SCRAPING", "SUMMARIZING", "EXPORTING")

#: Statuses that mean "a runner was working"; recovery parks them in
#: INTERRUPTED (never FAILED — they are resumable at the exact chapter).
_INTERRUPTIBLE = (JobStatus.SCRAPING, JobStatus.SUMMARIZING, JobStatus.EXPORTING)

#: Message every interrupted row carries into the UI.
INTERRUPTED_MESSAGE = "interrupted: sidecar stopped mid-run (resume to continue)"


def _concurrency_from_env() -> int:
    """``NOVEL_SUMMARY_JOB_CONCURRENCY`` (default 2; invalid or < 1 → 2)."""
    raw = os.environ.get(CONCURRENCY_ENV)
    if not raw:
        return DEFAULT_CONCURRENCY
    try:
        value = int(raw)
    except ValueError:
        return DEFAULT_CONCURRENCY
    return value if value >= 1 else DEFAULT_CONCURRENCY


class JobQueue:
    """Single-process asyncio job queue implementing
    contracts/job-state-machine.md's control surface.

    HTTP handlers call the sync ``request_*`` methods (they only signal or
    perform writes for jobs NO runner task owns — single-writer rule).
    Runner tasks call ``run_job(controls=self)`` and observe intents at
    chapter boundaries.
    """

    def __init__(
        self,
        repo: Repository,
        *,
        concurrency: Optional[int] = None,
        poll_seconds: float = 5.0,
    ) -> None:
        """Bind the queue to ``repo``.

        * ``concurrency`` — how many jobs may run at once; ``None`` reads
          ``NOVEL_SUMMARY_JOB_CONCURRENCY`` (default 2, invalid → 2).
        * ``poll_seconds`` — supervisor scan interval (``_supervise``);
          tests shrink it so the poll is observable without waiting 5 s.
        """
        if concurrency is None:
            concurrency = _concurrency_from_env()
        elif concurrency < 1:
            raise ValueError("concurrency must be >= 1")
        self._repo = repo
        #: Public on purpose: the API endpoints verify that the queue on
        #: ``app.state`` is still bound to the CURRENT request's repository
        #: before delegating to it (stale-queue detection in degraded tests).
        self.bound_repo = repo
        self.concurrency = concurrency
        self._slots = asyncio.Semaphore(concurrency)
        #: Event loop captured by ``start()``; ``None`` until then — a
        #: loop-less queue is the degraded (no-runner) mode.
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._supervisor: Optional[asyncio.Task] = None
        self._running: dict[int, asyncio.Task] = {}
        #: job_ids whose wrapper has ACQUIRED a slot (i.e. entered run_job).
        #: Only these are runner-owned; a QUEUED row whose wrapper is still
        #: waiting for a slot is written directly by the control endpoints.
        self._started: set[int] = set()
        self._intents: dict[int, set[str]] = {}
        self._intents_lock = threading.Lock()
        self.poll_seconds = poll_seconds

    # ------------------------------------------------------------------
    # Intake
    # ------------------------------------------------------------------

    def enqueue(self, job_id: int) -> None:
        """Hand a (QUEUED) job to the runner: spawn its wrapper task on the
        captured loop.

        Idempotent — a job already in ``_running`` is never re-enqueued.
        When ``_loop`` is missing or closed (degraded/test mode) this is a
        silent no-op: the DB write already happened, the row stays QUEUED
        and the next startup picks it up.
        """
        if job_id in self._running:
            return
        loop = self._loop
        if loop is None or loop.is_closed():
            return
        loop.call_soon_threadsafe(self._create_task, job_id)

    def _create_task(self, job_id: int) -> None:
        """Loop-side half of :meth:`enqueue` (runs on the loop thread).

        Re-checks ``_running`` because two ``enqueue`` calls may both have
        scheduled this callback before either ran (dedupe).
        """
        if job_id in self._running:
            return
        loop = self._loop
        if loop is None or loop.is_closed():
            return
        self._running[job_id] = loop.create_task(
            self._run_wrapper(job_id), name=f"job-{job_id}"
        )

    def task_for(self, job_id: int) -> Optional[asyncio.Task]:
        """The wrapper task for ``job_id``, or None (not spawned / done)."""
        return self._running.get(job_id)

    async def _run_wrapper(self, job_id: int) -> None:
        """One concurrency slot + one ``run_job`` per job.

        ``run_job`` never raises; a ``CancelledError`` (from
        :meth:`shutdown`) propagates AFTER the cleanup — the interrupted
        row is recovered on the next startup (the contract's model).
        """
        try:
            async with self._slots:
                self._started.add(job_id)
                await run_job(job_id, self._repo, controls=self)
        except asyncio.CancelledError:
            if "cancel" in self._intents.get(job_id, ()):
                self._repo.update_job_status(job_id, JobStatus.CANCELLED)
                self._repo.append_job_log(job_id, JobLogLevel.INFO, "job cancelled")
            raise
        finally:
            self._started.discard(job_id)
            self._running.pop(job_id, None)
            self._intents.pop(job_id, None)

    # ------------------------------------------------------------------
    # RunnerControls implementation (duck-typed by jobs.runner)
    # ------------------------------------------------------------------

    def should_stop(self, job_id: int) -> bool:
        """True when a pause/cancel intent is set (GIL-safe read)."""
        return bool(self._intents.get(job_id))

    def stop_action(self, job_id: int) -> str:
        """Which stop the intents represent: "cancel" | "pause"."""
        intents = self._intents.get(job_id)
        return "cancel" if intents and "cancel" in intents else "pause"

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    async def start(self) -> None:
        """Capture the running loop and pick up every QUEUED job.

        Does NOT run recovery — ``main.py``'s lifespan calls
        :meth:`recover` explicitly BEFORE starting the queue (uvicorn
        accepts connections only after startup completes, so no API call
        can observe a pre-recovery running row).
        """
        self._loop = asyncio.get_running_loop()
        self._schedule_queued()
        self._supervisor = self._loop.create_task(
            self._supervise(), name="job-queue-supervisor"
        )

    def _schedule_queued(self) -> None:
        """Hand QUEUED jobs to the runner in SCHEDULER order.

        Order is ``priority DESC, id ASC`` (``Repository.list_queued_jobs``),
        so the concurrency slots are claimed by the highest-priority jobs
        first — that is what makes "reorder the queue" meaningful.
        ``enqueue`` dedupes against ``_running``, so repeated scans are free.
        """
        for job in self._repo.list_queued_jobs():
            self.enqueue(job.id)

    async def _supervise(self) -> None:
        """Safety-net scan: enqueue every QUEUED row every ``poll_seconds``.

        Heals any missed handoff (e.g. a job created while no queue loop
        was available yet — degraded POST /api/jobs). ``enqueue`` already
        dedupes against ``_running``; PAUSED/CANCELLED/terminal rows are
        never re-enqueued — only QUEUED ("START — runner dequeues an
        eligible QUEUED job").
        """
        while True:
            await asyncio.sleep(self.poll_seconds)
            try:
                self._schedule_queued()
                self._auto_resume_due()
            except Exception as exc:  # the safety net must never die
                logger.warning("supervisor scan failed: %s", exc)

    def _auto_resume_due(self) -> list[int]:
        """Resume PAUSED jobs whose ``resume_after`` has passed.

        Only runs while the app is open (this supervisor is the app's
        lifetime) and only when ``jobs.auto_resume`` allows it. Time-bound
        pauses (quota / site rate limit) set ``resume_after`` when they
        happen; human-step pauses never do, so they always wait for the user.
        """
        if not auto_resume_enabled(self._repo):
            return []
        now = datetime.now(timezone.utc)
        resumed: list[int] = []
        for job in self._repo.list_jobs():
            if job.status != JobStatus.PAUSED or not job.resume_after:
                continue
            try:
                due = datetime.fromisoformat(str(job.resume_after))
            except ValueError:
                continue
            if due.tzinfo is None:
                due = due.replace(tzinfo=timezone.utc)
            if due > now:
                continue
            ok, _ = self.request_resume(job.id)
            if ok:
                resumed.append(job.id)
                self._repo.append_job_log(
                    job.id,
                    JobLogLevel.INFO,
                    f"auto-resume: resume time {job.resume_after} reached",
                )
        return resumed

    @staticmethod
    def _checkpoint_job(repo: Repository, job, reason: str) -> None:
        """Park a mid-run job in INTERRUPTED at its exact step.

        Durable engine semantics (contracts/durable-jobs-amendment.md): the
        row keeps ``current_phase``/``current_chapter_index`` and every
        completed chapter stays saved; only work units that were IN FLIGHT
        return to ``pending`` so the retry re-runs exactly that chapter.
        """
        phase = job.current_phase or "unknown"
        idx = job.current_chapter_index
        idx_text = idx if idx is not None else "-"
        repo.update_job_status(job.id, JobStatus.INTERRUPTED, error_message=reason)
        repo.append_job_log(
            job.id,
            JobLogLevel.WARN,
            f"interrupted: {reason} — phase {phase} at chapter {idx_text}",
        )
        reset = repo.reset_inflight_job_units(job.id)
        if reset:
            repo.append_job_log(
                job.id,
                JobLogLevel.INFO,
                "work units returned to pending: chapters "
                + ", ".join(str(index) for index in reset),
            )

    @classmethod
    def recover(cls, repo: Repository) -> list[int]:
        """Startup recovery for interrupted jobs (durable engine).

        For every job with ``status ∈ {SCRAPING, SUMMARIZING, EXPORTING}``:

        1. set ``status = INTERRUPTED`` with a reason naming the phase and
           the interrupted chapter;
        2. append a ``job_logs`` entry;
        3. return the in-flight work units of that chapter to ``pending``
           (chapters already saved keep ``done``/``scraped`` — that is what
           makes resume exact).

        QUEUED rows are left untouched (they never started and will be
        picked up by the runner) — their ids are RETURNED for enqueue.
        PAUSED rows are left untouched (a paused job survives a restart —
        recovery must NOT resume it, and neither does it resume the
        INTERRUPTED rows it just created: the user is offered them).
        """
        queued: list[int] = []
        for job in repo.list_jobs():
            if job.status == JobStatus.QUEUED:
                queued.append(job.id)
                continue
            if job.status in _INTERRUPTIBLE:
                cls._checkpoint_job(repo, job, INTERRUPTED_MESSAGE)
        return queued

    async def shutdown(self) -> None:
        """Cancel every running wrapper + the supervisor and clean up.

        Jobs interrupted this way are handled by :meth:`recover` on the
        next startup — the contract's model (a ``CancelledError`` during
        shutdown propagates after the wrapper's cleanup; the row stays in
        whatever running state it was in).
        """
        job_ids = list(self._running)
        tasks = [task for task in self._running.values() if task is not None]
        if self._supervisor is not None:
            tasks.append(self._supervisor)
            self._supervisor = None
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        # Graceful checkpoint: a job that was still mid-run keeps every
        # completed chapter and becomes INTERRUPTED (resumable), never FAILED.
        for job_id in job_ids:
            job = self._repo.get_job(job_id)
            if job is not None and job.status in _INTERRUPTIBLE:
                self._checkpoint_job(
                    self._repo, job, "interrupted by app shutdown (resume to continue)"
                )
        self._running.clear()
        with self._intents_lock:
            self._intents.clear()
        self._started.clear()

    # ------------------------------------------------------------------
    # Control surface (sync — called from FastAPI worker threads)
    # ------------------------------------------------------------------

    def _add_intent(self, job_id: int, action: str) -> None:
        with self._intents_lock:
            self._intents.setdefault(job_id, set()).add(action)

    def _clear_intents(self, job_id: int) -> None:
        with self._intents_lock:
            self._intents.pop(job_id, None)

    def _get_job(self, job_id: int):
        job = self._repo.get_job(job_id)
        if job is None:  # unreachable: the endpoint 404'd missing rows first
            return None
        return job

    def request_pause(self, job_id: int) -> tuple[bool, str]:
        """PAUSE event (invariant 12): legal from any non-terminal state.

        * terminal → ``(False, "cannot pause job in status X")``;
        * PAUSED → no-op acknowledgement;
        * no runner task owns the row (not in ``_started``: still QUEUED
          before its slot, paused-out runner, stale row) → write PAUSED
          directly (``error_message="paused by user"`` — the Queue view's
          pause notification needs a non-null reason) + INFO log "job
          paused", AND set the "pause" intent as a safety net (if the
          wrapper starts between the read and the write, run_job's
          pre-START checkpoint still stops it);
        * runner-owned → "pause" intent only; the runner writes PAUSED at
          the next chapter boundary (cooperative boundary, invariant 11).
        """
        job = self._get_job(job_id)
        if job is None:
            return False, f"job {job_id} not found"
        if job.status in (JobStatus.DONE, JobStatus.FAILED, JobStatus.CANCELLED):
            return False, f"cannot pause job in status {job.status.value}"
        if job.status == JobStatus.PAUSED:
            return True, f"job {job_id} already paused"
        if job_id not in self._started:
            self._repo.update_job_status(job_id, JobStatus.PAUSED, error_message="paused by user")
            self._repo.append_job_log(job_id, JobLogLevel.INFO, "job paused")
            self._add_intent(job_id, "pause")
            return True, f"job {job_id} paused"
        self._add_intent(job_id, "pause")
        return True, (
            f"job {job_id} pause requested — in-flight chapters are interrupted "
            "within a few seconds (their progress is kept)"
        )

    def request_cancel(self, job_id: int) -> tuple[bool, str]:
        """CANCEL event (invariant 12): legal from any non-terminal state.

        Same shape as :meth:`request_pause`; DONE/FAILED have no cancel
        transition (409), CANCELLED twice is a no-op ack. A PAUSED row is
        definitionally runner-unowned (the runner exits right after the
        pause write), so cancel writes CANCELLED directly.
        """
        job = self._get_job(job_id)
        if job is None:
            return False, f"job {job_id} not found"
        if job.status in (JobStatus.DONE, JobStatus.FAILED):
            return False, f"cannot cancel job in status {job.status.value}"
        if job.status == JobStatus.CANCELLED:
            return True, f"job {job_id} already cancelled"
        if job.status == JobStatus.PAUSED or job_id not in self._started:
            self._repo.update_job_status(job_id, JobStatus.CANCELLED)
            self._repo.append_job_log(job_id, JobLogLevel.INFO, "job cancelled")
            self._add_intent(job_id, "cancel")
            return True, f"job {job_id} cancelled"
        self._add_intent(job_id, "cancel")
        task = self._running.get(job_id)
        loop = self._loop
        if task is not None and not task.done() and loop is not None and not loop.is_closed():
            loop.call_soon_threadsafe(task.cancel)
        return True, (
            f"job {job_id} cancel requested — in-flight chapters are interrupted "
            "within a few seconds"
        )

    def request_resume(self, job_id: int) -> tuple[bool, str]:
        """RESUME event (invariant 12): legal ONLY from PAUSED.

        Re-enters the stored pre-pause phase (``current_phase``) when it
        names a running phase; otherwise (paused straight out of QUEUED,
        no phase yet) the job returns to QUEUED and is enqueued — resume
        writes ONLY the status column (COALESCE keeps
        ``current_phase``/``current_chapter_index`` untouched — resume-point
        preservation, invariant 5; the NULL-phase case is completed by
        run_job's START write, which supplies SCRAPING + current_phase).
        """
        job = self._get_job(job_id)
        if job is None:
            return False, f"job {job_id} not found"
        if job.status not in (JobStatus.PAUSED, JobStatus.INTERRUPTED):
            return False, f"cannot resume job in status {job.status.value}"
        if job.current_phase in _RUNNING_PHASES:
            target = JobStatus(job.current_phase)
        else:
            target = JobStatus.QUEUED
        self._repo.update_job_status(job_id, target)
        self._repo.set_job_resume_after(job_id, None)
        detail = f"job {job_id} resumed -> {target.value}"
        self._repo.append_job_log(job_id, JobLogLevel.INFO, detail)
        # A resume re-runs in-flight work from ``pending``; completed chapters
        # keep their terminal units, so nothing is summarized twice.
        reset = self._repo.reset_inflight_job_units(job_id)
        if reset:
            self._repo.append_job_log(
                job_id,
                JobLogLevel.INFO,
                "resume: retrying in-flight chapters "
                + ", ".join(str(index) for index in reset),
            )
        self._clear_intents(job_id)
        self.enqueue(job_id)
        return True, detail

    def request_resume_interrupted(self) -> tuple[list[int], list[int]]:
        """Resume EVERY INTERRUPTED job (the startup offer, one call).

        Returns ``(resumed, skipped)``. A job that fails to resume (e.g. it
        was cancelled between the scan and the write) is reported instead of
        aborting the batch — the UI shows the count either way.
        """
        resumed: list[int] = []
        skipped: list[int] = []
        for job in self._repo.list_interrupted_jobs():
            ok, _ = self.request_resume(job.id)
            (resumed if ok else skipped).append(job.id)
        return resumed, skipped

    # ------------------------------------------------------------------
    # Scheduling surface (durable engine)
    # ------------------------------------------------------------------

    def set_priority(self, job_id: int, priority: int) -> tuple[bool, str]:
        """Reprioritize one job (any non-terminal job may be re-prioritized)."""
        job = self._get_job(job_id)
        if job is None:
            return False, f"job {job_id} not found"
        self._repo.set_job_priority(job_id, priority)
        self._repo.append_job_log(
            job_id, JobLogLevel.INFO, f"priority set to {int(priority)}"
        )
        return True, f"job {job_id} priority {int(priority)}"

    def reorder(self, job_ids: list[int]) -> tuple[bool, str]:
        """Apply queue order: first id gets the highest priority.

        Only QUEUED rows take part — a running/terminal job's stored priority
        is left alone (it can no longer be scheduled). Priorities are
        re-based so repeated reorders cannot drift into huge numbers.
        """
        queued = self._repo.list_queued_jobs()  # current scheduler order
        queued_ids = [job.id for job in queued]
        listed = [job_id for job_id in job_ids if job_id in queued_ids]
        rest = [job_id for job_id in queued_ids if job_id not in listed]
        final = listed + rest
        for index, job_id in enumerate(final):
            self._repo.set_job_priority(job_id, len(final) - index)
        self._schedule_queued()
        return True, f"reordered {len(listed)} queued job(s)"

    def set_run_when_away(self, job_id: int, enabled: bool) -> tuple[bool, str]:
        """Toggle the job's run-when-I'm-away mode."""
        job = self._get_job(job_id)
        if job is None:
            return False, f"job {job_id} not found"
        self._repo.set_job_run_when_away(job_id, enabled)
        self._repo.append_job_log(
            job_id,
            JobLogLevel.INFO,
            "run when away: " + ("on" if enabled else "off"),
        )
        return True, f"job {job_id} run-when-away {'on' if enabled else 'off'}"

    def request_retry_failed(self, job_id: int) -> tuple[bool, str]:
        """RETRY event (invariant 12): legal ONLY from FAILED.

        ``FAILED → SCRAPING`` when any in-range chapter still needs
        scraping (``scrape_status ∈ {PENDING, FAILED}``); else
        ``FAILED → SUMMARIZING`` when the output mode requires summaries
        and any in-range chapter still needs one; else
        ``(False, "nothing to retry")`` — the job stays FAILED (409).

        Entering a running phase writes ``current_phase`` in the SAME
        ``update_job_status`` call ("Who writes what"). ``error_message``
        is NOT cleared (COALESCE keeps the previous failure visible) and
        chapter rows are NOT reset: the phase loops re-collect PENDING +
        FAILED chapters naturally.
        """
        job = self._get_job(job_id)
        if job is None:
            return False, f"job {job_id} not found"
        if job.status != JobStatus.FAILED:
            return False, f"cannot retry-failed job in status {job.status.value}"
        chapters = self._repo.get_chapters(
            job.novel_id, job.start_chapter_index, job.end_chapter_index
        )
        if any(c.scrape_status in (ScrapeStatus.PENDING, ScrapeStatus.FAILED) for c in chapters):
            target = JobStatus.SCRAPING
        elif job.output_mode != OutputMode.ORIGINAL and any(
            c.summary_status in (SummaryStatus.PENDING, SummaryStatus.FAILED) for c in chapters
        ):
            target = JobStatus.SUMMARIZING
        else:
            return False, "nothing to retry"
        self._repo.update_job_status(job_id, target, current_phase=target.value)
        self._repo.append_job_log(
            job_id, JobLogLevel.INFO, f"retry-failed: re-entering {target.value}"
        )
        self._clear_intents(job_id)
        self.enqueue(job_id)
        return True, f"job {job_id} retry-failed -> {target.value}"
