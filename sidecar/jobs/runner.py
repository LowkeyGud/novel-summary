"""Phase 2 job runner — the per-job state machine sequencer.

A LITERAL TRANSCRIPTION of ``contracts/job-state-machine.md``. Governing
sections transcribed here: "Legal transitions" (the exhaustive event table;
happy path QUEUED → SCRAPING → SUMMARIZING → EXPORTING → DONE),
"Phase completion conditions", "Chapter-level failure vs job-level failure"
(single failed chapter never fails the job; every-chapter-failed rules;
empty range is fatal), "Pause / resume semantics" (cooperative boundaries;
PAUSED writes ONLY the status column — resume-point preservation,
invariant 5), "Cancel semantics", "retry-failed semantics" (resume/retry
continuation entry), "Who writes what" (single-writer rule: ALL job writes
go through ``Repository.update_job_status`` with COALESCE semantics; every
transition appends a ``job_logs`` row via ``repo.append_job_log``) and
"Invariants" 1-12.

``run_job`` is the public entry point: the queue (``jobs.queue``) calls it
per dequeued job, tests call it directly. It NEVER re-raises — the queue
task always completes cleanly with the job in a terminal-or-paused state
("Top-level exception safety": any unexpected exception, including the
summarizer's fatal ``BrowserUnavailableError``, marks the job FAILED with
a mandatory ``job_logs`` error line; ``JobInterrupted`` is the exception
that means pause/cancel, handled as the cooperative boundary write).

Delegation (this module owns transitions, not the work itself):

* SCRAPING  → ``scraper.runner.scrape_range`` — the real incremental
  scraper with ``job_id`` wiring; the ``POST /api/scrape`` endpoint is
  NEVER called from here.
* SUMMARIZING → ``summarizer.batcher.summarize_range`` — scheduled per
  ``(provider_id, browser_profile)`` via ``jobs.scheduler.SCHEDULER``.
* EXPORTING → ``exporter.generate_export`` inside ``asyncio.to_thread``
  (WeasyPrint is CPU-bound; blocking calls use ``asyncio.to_thread``).
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Callable, Optional, Protocol

from contracts.entities import (
    ContentMode,
    ExportFormat,
    JobLogLevel,
    JobStatus,
    JobWorkUnitState,
    OutputMode,
    ProviderLaneAllocation,
    ScrapeStatus,
    SummaryStatus,
)
from typing import TYPE_CHECKING

from db.repository import Repository
from jobs import error_taxonomy
from jobs.plan import resume_at_for
from jobs.scheduler import SCHEDULER
from jobs.snapshot import get_or_backfill_snapshot
from logging_config import get_logger, log_context
from summarizer.config import load_provider_config
from summarizer.lanes import LANE_REGISTRY
from summarizer.prompts import DEFAULT_TEMPLATE, template_names

if TYPE_CHECKING:
    from exporter import ExportChapter

logger = get_logger("sidecar.jobs.runner")

#: Round 1 boot-time: the phase-engine imports (exporter, scraper.runner,
#: summarizer.batcher) sit behind function-local imports — the queue is
#: constructed at boot, but a job's phases run much later. PyInstaller
#: keeps them bundled via the build script's hidden imports.

__all__ = ["JobInterrupted", "RunnerControls", "run_job"]


class JobInterrupted(Exception):
    """Raised by the scrape ``on_chapter_start`` hook to abort
    ``scrape_range`` at a chapter boundary when a pause/cancel intent is
    observed. ``.action`` is "pause" or "cancel"."""

    def __init__(self, action: str) -> None:
        super().__init__(action)
        self.action = action


class RunnerControls(Protocol):
    """Duck-typed control surface the queue implements (``jobs.queue``).

    The runner only ever calls ``should_stop``/``stop_action`` and awaits
    on ``summarizer_lock`` — any object with these members works, which
    keeps ``run_job`` directly testable with plain fakes.
    """

    def should_stop(self, job_id: int) -> bool:
        """True when a pause/cancel intent is set for this job."""
        ...

    def stop_action(self, job_id: int) -> str:
        """Which stop the intent represents: "pause" | "cancel"."""
        ...

#: Export steps derived from the job's output_mode (the frozen
#: ``CreateJobRequest`` carries no formats; BOTH mode = two exports).
_MODES_BY_OUTPUT: dict[OutputMode, list[ContentMode]] = {
    OutputMode.SUMMARY: [ContentMode.SUMMARY],
    OutputMode.ORIGINAL: [ContentMode.ORIGINAL],
    OutputMode.BOTH: [ContentMode.SUMMARY, ContentMode.ORIGINAL],
}


# ---------------------------------------------------------------------------
# Job-row writes (single-writer rule: everything through Repository)
# ---------------------------------------------------------------------------


def _checkpoint(repo: Repository, job_id: int, controls: Optional[RunnerControls]) -> bool:
    """Cooperative boundary check — BEFORE every phase transition and
    before the final DONE write ("Pause / resume semantics" +
    "Cooperative boundaries" in contracts/job-state-machine.md).

    Returns True when the run must stop; the stop write has been performed
    by :func:`_write_stop`.
    """
    if controls is None:
        return False
    if not controls.should_stop(job_id):
        return False
    _write_stop(repo, job_id, controls.stop_action(job_id))
    return True


def _write_stop(repo: Repository, job_id: int, action: str) -> None:
    """Write the user stop.

    PAUSED writes the status plus ``error_message="paused by user"`` —
    Agent B's Queue-view notification logic notifies on a transition INTO
    PAUSED only when ``error_message`` is non-null (Phase 3 hand-off item
    2). ``current_phase``/``current_chapter_index`` stay untouched (COALESCE)
    — resume-point preservation (invariant 5). The batcher's OWN quota/
    circuit pause writes a different, pre-existing reason through
    ``result.paused`` and is never routed through here.
    """
    if action == "cancel":
        repo.update_job_status(job_id, JobStatus.CANCELLED)
        repo.append_job_log(job_id, JobLogLevel.INFO, "job cancelled")
        return
    repo.update_job_status(job_id, JobStatus.PAUSED, error_message="paused by user")
    repo.append_job_log(job_id, JobLogLevel.INFO, "job paused")


def _fail(repo: Repository, job_id: int, message: str) -> None:
    """Fatal failure. Invariant 4 (FAILED diagnosability): FAILED implies a
    non-empty ``error_message`` and at least one error-level job_logs row.

    The message is prefixed with the taxonomy code when one can be derived,
    so the UI attaches the right suggested fix without guessing.
    """
    code = error_taxonomy.code_from_message(message)
    if code is not None and not message.lower().startswith(code.lower()):
        message = f"{code}: {message}"
    repo.update_job_status(job_id, JobStatus.FAILED, error_message=message)
    repo.append_job_log(job_id, JobLogLevel.ERROR, message)


# ---------------------------------------------------------------------------
# Work units (durable engine)
# ---------------------------------------------------------------------------


def _mark_unit(
    repo: Repository,
    job_id: int,
    chapter_index: Optional[int],
    state: JobWorkUnitState,
    **kwargs,
) -> None:
    """Best-effort work-unit write.

    A missing/refused transition must never break the pipeline (it means the
    unit was already at a terminal state — exactly the idempotency we want),
    but a real DB error would still surface from the repository; failures are
    therefore swallowed only for the "already terminal" case by the method's
    own return value.
    """
    if chapter_index is None:
        return
    repo.set_job_unit_state(job_id, int(chapter_index), state, **kwargs)


def _progress_relay(repo: Repository, job, sink: Optional[Callable[[dict], None]]):
    """Wrap a progress sink so batcher events also drive the work units.

    The batcher emits ``chapter_start``/``chapter_saved``/``chapter_failed``
    around every chapter, which is exactly the before/after boundary the
    durable engine needs. The caller's sink (SSE bridge, tests) still sees
    every event unchanged.
    """
    job_id = job.id

    def relay(event: dict) -> None:
        kind = event.get("event")
        chapter_index = event.get("chapter_index")
        if kind == "chapter_start":
            _mark_unit(repo, job_id, chapter_index, JobWorkUnitState.SUMMARIZING)
        elif kind == "chapter_saved":
            _mark_unit(repo, job_id, chapter_index, JobWorkUnitState.DONE)
        elif kind == "chapter_failed":
            _mark_unit(
                repo,
                job_id,
                chapter_index,
                JobWorkUnitState.FAILED,
                error_code=event.get("error_code"),
                error_message=event.get("error_message"),
            )
        if sink is not None:
            sink(event)

    return relay


def _apply_pause_semantics(repo: Repository, job, result) -> None:
    """Attach the typed reason, fix and auto-resume schedule to a pause.

    The batcher already wrote PAUSED (quota/circuit/human step) and its log
    line; this adds what the UI and the scheduler need: the taxonomy code in
    ``error_message`` (so the message maps to exactly one suggested fix) and
    a ``resume_after`` timestamp for time-bound pauses while the app is open.
    """
    job_id = job.id
    code = getattr(result, "pause_code", None) or error_taxonomy.code_from_message(
        getattr(result, "pause_reason", None)
    )
    if code is None:
        return
    spec = error_taxonomy.describe(code)
    detail = getattr(result, "pause_reason", None) or spec.message
    target_status = JobStatus.NEEDS_ATTENTION if error_taxonomy.is_human_input(code) else JobStatus.PAUSED
    repo.update_job_status(
        job_id, target_status, error_message=f"{code}: {detail}"
    )

    resume_after = None
    if error_taxonomy.is_time_bound(code):
        try:
            # Multi-provider: the cooldown belongs to the provider that
            # paused (first recorded pause), not the global active one.
            pauses = getattr(result, "provider_pauses", None) or {}
            paused_pid = next(iter(pauses), None)
            cfg = (
                load_provider_config(repo, provider_id=paused_pid)
                if paused_pid
                else load_provider_config(repo)
            )
            cooldown = float(cfg.timing.cooldown_seconds)
        except Exception:
            cooldown = 0.0
        resume_after = resume_at_for(code, cooldown_seconds=cooldown)
        repo.set_job_resume_after(job_id, resume_after)

    if error_taxonomy.is_human_input(code):
        prefix = "run-when-away: waiting for you" if job.run_when_away else "needs you"
        repo.append_job_log(
            job_id,
            JobLogLevel.WARN,
            f"{prefix} — {spec.title}: {spec.suggested_fix} (code {code})",
        )
    elif resume_after is not None:
        repo.append_job_log(
            job_id,
            JobLogLevel.INFO,
            f"auto-resume scheduled at {resume_after} (code {code})",
        )
    else:
        repo.append_job_log(
            job_id, JobLogLevel.WARN, f"{spec.title} — {spec.suggested_fix} (code {code})"
        )


def _snapshot_allocations(snapshot) -> list[ProviderLaneAllocation]:
    """Per-provider lane allocation for a job snapshot.

    New snapshots carry ``provider_allocation``; legacy snapshots
    backfill a single allocation from the singular fields so the
    runner has one code path.
    """
    allocations = getattr(snapshot, "provider_allocation", None)
    if allocations:
        return list(allocations)
    return [
        ProviderLaneAllocation(
            provider_id=snapshot.provider_id,
            lanes=max(1, min(50, int(snapshot.lanes or 1))),
            browser_id=getattr(snapshot, "browser_id", None),
            preset_id=getattr(snapshot, "preset_id", None),
            custom_prompt=getattr(snapshot, "custom_prompt", None),
            resolved_prompt_hash=getattr(snapshot, "resolved_prompt_hash", None),
            profile_hash=getattr(snapshot, "provider_profile_hash", None),
        )
    ]


def _target_chapter_set(job) -> Optional[set[int]]:
    snapshot = getattr(job, "config_snapshot", None)
    indices = getattr(snapshot, "chapter_indices", None) if snapshot is not None else None
    return set(indices) if indices else None


def _filter_target_chapters(chapters: list, target_set: Optional[set[int]]) -> list:
    if target_set is None:
        return chapters
    return [c for c in chapters if c.chapter_index in target_set]


def _reconcile_units(
    repo: Repository, job, *, finalize_skipped: bool = False
) -> None:
    """Derive every unit's state from the persisted chapter rows.

    The chapter row is the source of truth (it is what the export and the
    reader read); the unit is the resume bookkeeping. Deriving the latter
    from the former after each phase means a missed progress event can never
    strand a unit in a working state, and a saved chapter can never be
    retried.
    """
    job_id = job.id
    target_set = _target_chapter_set(job)
    for chapter in _filter_target_chapters(
        repo.get_chapters(job.novel_id, job.start_chapter_index, job.end_chapter_index),
        target_set,
    ):
        unit = repo.get_job_unit(job_id, chapter.chapter_index)
        if unit is None:
            continue
        target: Optional[JobWorkUnitState] = None
        if chapter.summary_status == SummaryStatus.SUMMARIZED:
            target = JobWorkUnitState.DONE
        elif chapter.summary_status == SummaryStatus.SKIPPED and (
            job.output_mode == OutputMode.ORIGINAL or finalize_skipped
        ):
            target = JobWorkUnitState.SKIPPED
        elif (
            job.output_mode == OutputMode.ORIGINAL
            and chapter.scrape_status == ScrapeStatus.SCRAPED
        ):
            target = JobWorkUnitState.DONE
        elif chapter.scrape_status == ScrapeStatus.SCRAPED and unit.state in (
            JobWorkUnitState.PENDING,
            JobWorkUnitState.SUMMARIZING,
        ):
            target = JobWorkUnitState.SCRAPED
        if target is not None:
            repo.set_job_unit_state(job_id, chapter.chapter_index, target)


# ---------------------------------------------------------------------------
# Phase 1: SCRAPING
# ---------------------------------------------------------------------------


async def _run_scraping(
    repo: Repository,
    job,
    controls: Optional[RunnerControls],
    on_progress: Optional[Callable[[dict], None]],
) -> None:
    """SCRAPING phase → SUMMARIZING (via :func:`_run_summarizing`)."""
    job_id = job.id

    def _on_chapter_start(chapter_index: int) -> None:
        """Hook fired by ``scrape_range`` at the TOP of each chapter
        iteration (before the cache short-circuit).

        (a) Cooperative stop FIRST: raising ``JobInterrupted`` aborts
            ``scrape_range`` at this chapter boundary — a chapter is never
            left half-processed (invariant 11).
        (b) Write-then-run: record the chapter the runner is about to work
            on so crash recovery can name it ("Who writes what").
        (c) Durable engine: persist the work unit as ``scraping`` BEFORE the
            fetch, so a kill at this instant is known to be this chapter.
        """
        if controls is not None and controls.should_stop(job_id):
            raise JobInterrupted(controls.stop_action(job_id))
        repo.update_job_status(job_id, JobStatus.SCRAPING, current_chapter_index=chapter_index)
        _mark_unit(repo, job_id, chapter_index, JobWorkUnitState.SCRAPING)

    def _on_scrape_progress(chapter_index: int, kind: str, error_code: Optional[str]) -> None:
        """Post-step unit writes for the SCRAPING phase.

        ``skipped`` means the raw text was cached (already on disk) so the
        chapter is as good as scraped; ``failed`` records the scraper code.
        ORIGINAL jobs have no summary step, so a scraped chapter is finished
        work and its unit goes straight to ``done`` (the same rule as
        ``_initial_unit_state`` and :func:`_reconcile_units`); SUMMARY/BOTH
        keep it at ``scraped`` until the batcher summarizes it.
        """
        if kind in ("scraped", "skipped"):
            _mark_unit(
                repo,
                job_id,
                chapter_index,
                JobWorkUnitState.DONE
                if job.output_mode == OutputMode.ORIGINAL
                else JobWorkUnitState.SCRAPED,
            )
        elif kind == "failed":
            _mark_unit(
                repo,
                job_id,
                chapter_index,
                JobWorkUnitState.FAILED,
                error_code=error_code,
                error_message=f"scrape failed ({error_code or 'unknown'})",
            )
        if on_progress is not None:
            on_progress(
                {
                    "event": "scrape_progress",
                    "chapter_index": chapter_index,
                    "kind": kind,
                    "error_code": error_code,
                }
            )

    # A range containing zero chapter rows is a fatal condition — a job
    # over an empty range must not silently succeed ("Chapter-level
    # failure vs job-level failure").
    target_set = _target_chapter_set(job)
    if not _filter_target_chapters(
        repo.get_chapters(job.novel_id, job.start_chapter_index, job.end_chapter_index),
        target_set,
    ):
        _fail(repo, job_id, "no chapters in range")
        return

    from scraper.runner import ScrapeChallengePaused, scrape_range  # lazy: boot path

    scrape_kwargs: dict = {
        "job_id": job_id,
        "on_chapter_start": _on_chapter_start,
        "on_progress": _on_scrape_progress,
        "pause_on_challenge": True,
    }
    if target_set is not None:
        scrape_kwargs["chapter_indices"] = sorted(target_set)

    try:
        await scrape_range(
            repo,
            job.novel_id,
            job.start_chapter_index,
            job.end_chapter_index,
            **scrape_kwargs,
        )
    except ScrapeChallengePaused as challenge:
        # Cloudflare/CAPTCHA challenge: pause cleanly at this chapter so the
        # user can solve it in the visible browser window and resume. When the
        # scraper was headless, ``browser.render_html`` has already escalated
        # to a visible window and left the blocked tab open there.
        msg = (
            f"Challenge/CAPTCHA detected at chapter {challenge.chapter_index}: "
            "solve it in the visible browser window, then resume."
        )
        repo.update_job_status(
            job_id,
            JobStatus.PAUSED,
            current_chapter_index=challenge.chapter_index,
            current_phase="SCRAPING",
            error_message=msg,
        )
        repo.append_job_log(
            job_id, JobLogLevel.WARN, msg, chapter_index=challenge.chapter_index
        )
        return
    except JobInterrupted as interrupted:
        # Pause/cancel observed at a chapter boundary. Chapters already
        # processed keep their terminal statuses; resume/retry re-runs
        # scrape_range and the cache short-circuits SCRAPED chapters with
        # zero network.
        _write_stop(repo, job_id, interrupted.action)
        return

    # Every-chapter-failed rule: the job fails only if EVERY chapter in the
    # range has scrape_status = FAILED (nothing scraped, nothing skipped).
    # A single failed chapter NEVER fails the job — proceed.
    chapters = _filter_target_chapters(
        repo.get_chapters(job.novel_id, job.start_chapter_index, job.end_chapter_index),
        target_set,
    )
    if all(chapter.scrape_status == ScrapeStatus.FAILED for chapter in chapters):
        _fail(repo, job_id, "every chapter failed to scrape")
        return

    _reconcile_units(repo, job, finalize_skipped=True)
    await _run_summarizing(repo, job, controls, on_progress)


# ---------------------------------------------------------------------------
# Phase 2: SUMMARIZING
# ---------------------------------------------------------------------------


async def _run_summarizing(
    repo: Repository,
    job,
    controls: Optional[RunnerControls],
    on_progress: Optional[Callable[[dict], None]],
) -> None:
    """SUMMARIZING phase → EXPORTING (via :func:`_run_exporting`)."""
    job_id = job.id

    # Boundary check BEFORE the transition, so a pause here keeps
    # current_phase=SCRAPING for resume (resume-point preservation).
    if _checkpoint(repo, job_id, controls):
        return
    repo.update_job_status(job_id, JobStatus.SUMMARIZING, current_phase="SUMMARIZING")
    repo.append_job_log(job_id, JobLogLevel.INFO, "phase SUMMARIZING entered")

    if job.output_mode == OutputMode.ORIGINAL:
        # contracts/job-state-machine.md: ORIGINAL still TRAVERSES
        # SUMMARIZING — enter it, mark every in-range PENDING chapter
        # SKIPPED, immediately complete the phase. Zero chats are opened,
        # so the summarizer lock is NOT acquired. Pre-existing
        # SUMMARIZED/FAILED/SKIPPED statuses are preserved (history is not
        # rewritten).
        skipped = 0
        target_set = _target_chapter_set(job)
        for chapter in _filter_target_chapters(
            repo.get_chapters(job.novel_id, job.start_chapter_index, job.end_chapter_index),
            target_set,
        ):
            if chapter.summary_status == SummaryStatus.PENDING:
                repo.update_chapter_summary(
                    job.novel_id, chapter.chapter_index, "", SummaryStatus.SKIPPED
                )
                _mark_unit(repo, job_id, chapter.chapter_index, JobWorkUnitState.SKIPPED)
                skipped += 1
        repo.append_job_log(
            job_id,
            JobLogLevel.INFO,
            f"output_mode ORIGINAL: skipped summarization for {skipped} chapters",
        )
        await _run_exporting(repo, job, controls)
        return

    def _should_stop() -> bool:
        return controls is not None and controls.should_stop(job_id)

    # Summary style preset (Phase 2-C hand-off item 1): the Create-Job
    # dialog writes the prompt-template setting before creating the job; the
    # runner reads the job's snapshot so the style travels with the job.
    snapshot = get_or_backfill_snapshot(repo, job)
    template = snapshot.preset_id
    allocations = _snapshot_allocations(snapshot)
    # Total tabs = the snapshot's resolved total (per-job override or the
    # global setting at creation time), split across providers by the
    # allocation. The RAM estimate is advisory only — it never reduces
    # the value passed to the batcher (owner decision: warn, don't cap).
    requested_lanes = max(
        1, min(50, sum(int(a.lanes) for a in allocations) or int(snapshot.lanes or 1))
    )
    ram_estimate, ram_reason = SCHEDULER.effective_lanes_for(requested_lanes)
    ram_warning = ram_reason if ram_estimate < requested_lanes else None
    LANE_REGISTRY.target_lanes = requested_lanes
    LANE_REGISTRY.effective_lanes = requested_lanes
    LANE_REGISTRY.memory_guard_reason = ram_warning
    repo.append_job_log(
        job_id,
        JobLogLevel.INFO,
        f"prompt preset {template} (hash {getattr(snapshot, 'resolved_prompt_hash', '?')})",
    )
    repo.append_job_log(
        job_id,
        JobLogLevel.INFO,
        f"lanes requested={requested_lanes}, using={requested_lanes}"
        + (
            f" [warning: RAM estimate suggests ~{ram_estimate} safe; "
            f"lower the setting if tabs crash]"
            if ram_warning
            else ""
        ),
    )

    from summarizer.batcher import ProviderGroupSpec, summarize_range  # lazy: boot path

    target_set = _target_chapter_set(job)
    # Acquire one scheduler pool per provider in sorted order: a
    # multi-provider job holds all its pools for the whole phase, and
    # the global sort order makes cyclic waits impossible.
    pools = []
    try:
        for alloc in sorted(
            allocations, key=lambda a: (a.provider_id, a.browser_id or a.provider_id)
        ):
            pool = SCHEDULER.pool_for(
                alloc.provider_id, alloc.browser_id or alloc.provider_id
            )
            await pool.acquire(job_id, priority=getattr(job, "priority", 0))
            pools.append(pool)
        summarize_kwargs: dict = {
            "should_stop": _should_stop,
            "on_progress": _progress_relay(repo, job, on_progress),
            "prompt_template": template,
            "language": snapshot.language,
            "length_target": snapshot.length_target,
            "parallel_tabs": requested_lanes,
            # Reader v4: a single-chapter refresh must re-send a chapter
            # that is already SUMMARIZED (normal jobs never do).
            "force": getattr(job, "origin", None) == "reader",
        }
        if len(allocations) > 1:
            # Concurrent multi-provider mode: one group (provider
            # instance + guard + lane slice) per allocation.
            summarize_kwargs["provider_groups"] = [
                ProviderGroupSpec(
                    provider_id=a.provider_id,
                    config=load_provider_config(repo, provider_id=a.provider_id),
                    lanes=int(a.lanes),
                    custom_directive=a.custom_prompt,
                    preset_id=a.preset_id,
                )
                for a in allocations
            ]
        else:
            summarize_kwargs["custom_directive"] = snapshot.custom_prompt
            summarize_kwargs["config"] = load_provider_config(
                repo, provider_id=snapshot.provider_id
            )
        if target_set is not None:
            summarize_kwargs["chapter_indices"] = sorted(target_set)
        result = await summarize_range(
            repo,
            job.novel_id,
            job_id,
            job.start_chapter_index,
            job.end_chapter_index,
            **summarize_kwargs,
        )
    finally:
        for pool in reversed(pools):
            await pool.release(job_id)

    if result.paused:
        # HARD RULE (AGENTS.md + PHASE-1-B §9): the batcher has ALREADY set
        # the job to PAUSED with its notification log line (quota/circuit/
        # fatal). Do NOT change the status — only ADD the typed reason, the
        # suggested fix and the auto-resume schedule (durable engine).
        _apply_pause_semantics(repo, job, result)
        return

    # Multi-provider partial pause: some provider(s) paused but healthy
    # providers drained the shared queue. That is a clean DONE — unless
    # summarizable chapters are still PENDING (e.g. healthy lanes also
    # stopped early), in which case the job pauses resumably instead of
    # exporting an incomplete range as DONE.
    provider_pauses = getattr(result, "provider_pauses", None) or {}
    if provider_pauses:
        pending_now = [
            c
            for c in _filter_target_chapters(
                repo.get_chapters(
                    job.novel_id, job.start_chapter_index, job.end_chapter_index
                ),
                target_set,
            )
            if c.scrape_status == ScrapeStatus.SCRAPED
            and c.summary_status == SummaryStatus.PENDING
        ]
        if pending_now:
            first = next(iter(provider_pauses.values()))
            result.pause_code = result.pause_code or first.code
            result.pause_reason = result.pause_reason or (
                f"provider '{first.provider_id}' paused ({first.code}): {first.reason}"
            )
            repo.update_job_status(job_id, JobStatus.PAUSED)
            _apply_pause_semantics(repo, job, result)
            return

    # User pause/cancel observed mid-phase via the should_stop lambda (the
    # batcher stopped cleanly without touching the status — the runner
    # owns this write).
    if _checkpoint(repo, job_id, controls):
        return

    # Unsummarizable chapters: scrape FAILED/SKIPPED (i.e. NOT SCRAPED)
    # with summary still PENDING can never be summarized — without this
    # the phase-completion condition "every in-range chapter
    # summary_status ∈ {SUMMARIZED, FAILED, SKIPPED}" can never hold.
    chapters = _filter_target_chapters(
        repo.get_chapters(job.novel_id, job.start_chapter_index, job.end_chapter_index),
        target_set,
    )
    unsummarizable = [
        chapter
        for chapter in chapters
        if chapter.scrape_status in (ScrapeStatus.FAILED, ScrapeStatus.SKIPPED)
        and chapter.summary_status in (SummaryStatus.PENDING, SummaryStatus.SKIPPED)
    ]
    if unsummarizable:
        for chapter in unsummarizable:
            if chapter.summary_status != SummaryStatus.SKIPPED:
                repo.update_chapter_summary(
                    job.novel_id, chapter.chapter_index, "", SummaryStatus.SKIPPED
                )
            _mark_unit(repo, job_id, chapter.chapter_index, JobWorkUnitState.SKIPPED)
        repo.append_job_log(
            job_id,
            JobLogLevel.INFO,
            f"marked {len(unsummarizable)} unsummarizable chapters as summary SKIPPED",
        )

    # Every-chapter-failed rule (SUMMARY/BOTH only; for ORIGINAL summaries
    # are skipped and this rule never fires): the list is non-empty (the
    # empty-range case failed the job during SCRAPING) and EVERY chapter
    # ended summary_status = FAILED.
    if chapters and all(chapter.summary_status == SummaryStatus.FAILED for chapter in chapters):
        _fail(repo, job_id, "every chapter failed to summarize")
        return

    # Reader v4: a reader-initiated refresh is "re-summarize this chapter",
    # not "export something". Writing a fresh EPUB per refresh would clutter
    # the exports folder and the history, so the phase chain ends here.
    # Durable engine: reconcile every unit from the persisted chapter rows.
    # This is the authoritative post-phase write — even a missed progress
    # event cannot leave a saved chapter's unit marked ``summarizing``.
    _reconcile_units(repo, job, finalize_skipped=True)

    if getattr(job, "origin", None) == "reader":
        if _checkpoint(repo, job_id, controls):
            return
        repo.append_job_log(job_id, JobLogLevel.INFO, "reader refresh: export skipped")
        repo.update_job_status(job_id, JobStatus.DONE)
        repo.append_job_log(job_id, JobLogLevel.INFO, "job completed")
        return

    await _run_exporting(repo, job, controls)


# ---------------------------------------------------------------------------
# Phase 3: EXPORTING
# ---------------------------------------------------------------------------


def _select_export_chapters(chapters, mode: ContentMode) -> list[ExportChapter]:
    """Build the ExportChapter list EXACTLY like the POST /api/exports
    handler in ``sidecar/routers/api.py``: SUMMARY takes ``summary_text``
    of chapters with ``summary_status == SUMMARIZED``, ORIGINAL takes
    non-empty ``cleaned_text``; chapters without the requested content are
    skipped. SUMMARY chapters also carry ``body_html`` (the sanitized rich
    HTML of the AI response) so EPUB/PDF exports replicate its formatting —
    ORIGINAL text is scraper plain text and never has rich HTML."""
    from exporter import ExportChapter  # lazy: boot path

    export_chapters: list[ExportChapter] = []
    for chapter in chapters:
        if mode == ContentMode.SUMMARY:
            body = chapter.summary_text if chapter.summary_status == SummaryStatus.SUMMARIZED else None
            rich = (
                chapter.summary_html
                if chapter.summary_status == SummaryStatus.SUMMARIZED
                else None
            )
        else:  # ContentMode.ORIGINAL
            body = chapter.cleaned_text
            rich = None
        if body:
            export_chapters.append(
                ExportChapter(
                    index=chapter.chapter_index,
                    title=chapter.title,
                    body=body,
                    body_html=rich,
                )
            )
    return export_chapters


async def _generate_export_async(novel, job_id: int, export_chapters, fmt: ExportFormat, output_dir: Path):
    """``generate_export`` inside ``asyncio.to_thread`` (WeasyPrint is
    CPU-bound; blocking calls use ``asyncio.to_thread``).

    Filename uniqueness lives entirely in the exporter (Phase 4-B): its
    ``{slug}-j{job_id}-{yyyymmdd-HHMMSS}-{ffffff}.{ext}`` stamps carry
    microseconds, so back-to-back exports — BOTH mode's SUMMARY+ORIGINAL
    pair, or a runner re-export racing POST /api/exports — can never share
    a filename. The former runner-side probe ("wait out the second when a
    same-second artifact exists") is gone with it: it guarded the old
    second-resolution names only, and against the new names it could only
    have added a pointless 1.1 s wait per BOTH-mode run.
    """
    from exporter import generate_export  # lazy: boot path

    return await asyncio.to_thread(generate_export, novel, job_id, export_chapters, fmt, output_dir)


async def _run_exporting(repo: Repository, job, controls: Optional[RunnerControls]) -> None:
    """EXPORTING phase → DONE (or FAILED on any export-step failure)."""
    job_id = job.id

    # Boundary check BEFORE the transition, so a pause here keeps
    # current_phase=SUMMARIZING for resume (resume-point preservation).
    if _checkpoint(repo, job_id, controls):
        return
    repo.update_job_status(job_id, JobStatus.EXPORTING, current_phase="EXPORTING")
    repo.append_job_log(job_id, JobLogLevel.INFO, "phase EXPORTING entered")

    novel = repo.get_novel(job.novel_id)
    if novel is None:
        _fail(repo, job_id, f"novel {job.novel_id} not found")
        return

    target_set = _target_chapter_set(job)
    chapters = _filter_target_chapters(
        repo.get_chapters(job.novel_id, job.start_chapter_index, job.end_chapter_index),
        target_set,
    )
    snapshot = get_or_backfill_snapshot(repo, job)
    try:
        fmt = ExportFormat(snapshot.export_format)
    except ValueError:
        fmt = ExportFormat.EPUB
    repo.append_job_log(job_id, JobLogLevel.INFO, f"export format {fmt.value}")

    output_dir = Path(repo.db_path).parent / "exports"
    # PHASE-4-B (PHASE-2-A-DONE §9.4): re-entering EXPORTING via resume/retry
    # used to re-run EVERY export step — a BOTH job paused between exports
    # re-exported its finished artifact too (timestamped names kept both
    # files, but the work and a duplicate-looking row were wasted). The
    # persisted export history is the source of truth: a mode that already
    # has an exports row for this job is skipped. Keyed on content_mode
    # ALONE — a changed default export format between pause and resume must
    # not resurrect finished work (it applies only to modes not yet done).
    # A row whose file was deleted from disk still counts as finished: the
    # file-serving layer reports exists=False for it (Phase 2-B), and
    # re-exporting here would only pile on duplicate rows.
    already_exported = {export.content_mode for export in repo.list_exports(job.id)}
    errors: list[str] = []
    for mode in _MODES_BY_OUTPUT[job.output_mode]:
        if mode in already_exported:
            repo.append_job_log(
                job_id,
                JobLogLevel.INFO,
                f"export {mode.value} already exists for job — skipping",
            )
            continue
        export_chapters = _select_export_chapters(chapters, mode)
        if not export_chapters:
            message = f"no chapters with {mode.value} content in range"
            repo.append_job_log(job_id, JobLogLevel.ERROR, message)
            errors.append(message)
            # Best-effort: CONTINUE to the next mode — with BOTH mode a
            # failing summary export must not prevent the original export.
            continue
        try:
            path = await _generate_export_async(novel, job.id, export_chapters, fmt, output_dir)
            repo.create_export(job.id, fmt, mode, str(path))
            repo.append_job_log(
                job_id, JobLogLevel.INFO, f"export {mode.value} as {fmt.value} -> {path}"
            )
        except Exception as exc:  # record + CONTINUE (best-effort loop)
            message = str(exc)[:500]
            errors.append(message)
            repo.append_job_log(job_id, JobLogLevel.ERROR, f"export {mode.value} failed: {message}")

    if errors:
        # "Export failure": a single fatal event → EXPORTING → FAILED with
        # the first error message.
        _fail(repo, job_id, errors[0])
        return

    # Cancel/pause arriving during the export steps wins over DONE — the
    # contract's cooperative boundary before the final transition.
    if _checkpoint(repo, job_id, controls):
        return
    repo.update_job_status(job_id, JobStatus.DONE)
    repo.append_job_log(job_id, JobLogLevel.INFO, "job completed")


# ---------------------------------------------------------------------------
# Entry dispatch + public entry point
# ---------------------------------------------------------------------------


async def _execute(
    repo: Repository,
    job,
    controls: Optional[RunnerControls],
    on_progress: Optional[Callable[[dict], None]],
) -> None:
    """Entry dispatch (contracts/job-state-machine.md "Legal transitions").

    * QUEUED → START event: status AND current_phase written in the SAME
      ``update_job_status`` call that enters the running phase.
    * SCRAPING | SUMMARIZING | EXPORTING → resume/retry continuation: no
      transition write (the row is already in that phase), then run it.
    * PAUSED / CANCELLED / DONE / FAILED → return silently
      (paused-while-queued, cancelled-while-queued, stale rows).
    """
    job_id = job.id
    status = job.status
    # Durable engine: make sure every in-range chapter owns a work unit. The
    # call is idempotent (INSERT OR IGNORE), so resume/retry/restart reuse the
    # rows and their already-terminal states.
    repo.sync_job_units(job_id)
    if status == JobStatus.QUEUED:
        repo.update_job_status(job_id, JobStatus.SCRAPING, current_phase="SCRAPING")
        repo.append_job_log(job_id, JobLogLevel.INFO, "job started -> SCRAPING")
        await _run_scraping(repo, job, controls, on_progress)
        return
    if status == JobStatus.SCRAPING:
        repo.append_job_log(job_id, JobLogLevel.INFO, "continuing in phase SCRAPING")
        await _run_scraping(repo, job, controls, on_progress)
        return
    if status == JobStatus.SUMMARIZING:
        repo.append_job_log(job_id, JobLogLevel.INFO, "continuing in phase SUMMARIZING")
        await _run_summarizing(repo, job, controls, on_progress)
        return
    if status == JobStatus.EXPORTING:
        repo.append_job_log(job_id, JobLogLevel.INFO, "continuing in phase EXPORTING")
        await _run_exporting(repo, job, controls)
        return
    # PAUSED / CANCELLED / DONE / FAILED — nothing to do.


async def run_job(
    job_id: int,
    repo: Repository,
    *,
    controls: Optional[RunnerControls] = None,
    on_progress: Optional[Callable[[dict], None]] = None,
) -> None:
    """Run one job to a terminal-or-paused state. NEVER re-raises.

    ``controls`` is the queue's control surface; when None (direct/test
    usage) no global summarizer lock is taken and the runner never stops on
    its own. ``on_progress`` (dict events) is passed through to
    ``summarize_range`` for the UI.
    """
    with log_context(job_id=job_id):
        job = repo.get_job(job_id)
        if job is None:
            logger.warning("job not found; nothing to run")
            return

        try:
            # Pre-START boundary check: a control endpoint may signal
            # pause/cancel between the queue dequeuing the job and this task
            # actually starting (slot-wait) — applying the stop here prevents
            # the START transition below from overwriting an already-paused
            # row.
            if _checkpoint(repo, job_id, controls):
                return
            await _execute(repo, job, controls, on_progress)
        except JobInterrupted as interrupted:
            # Belt-and-braces: the SCRAPING phase handles its own interrupts;
            # any other escape still lands on the cooperative boundary write
            # (JobInterrupted must be handled as pause/cancel — hence it is
            # caught BEFORE the generic Exception clause).
            _write_stop(repo, job_id, interrupted.action)
        except Exception as exc:
            # Top-level exception safety ("Chapter-level failure vs job-level
            # failure" + PHASE-1-B §9): fatal browser errors and any other
            # unexpected exception mark the job FAILED; the error job_logs
            # line is mandatory. run_job never re-raises.
            message = str(exc)[:500]
            logger.error("job failed: %s", message)
            _fail(repo, job_id, message)
