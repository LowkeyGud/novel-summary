"""Tests for crash recovery + startup wiring (durable engine).

* ``JobQueue.recover`` — running rows → INTERRUPTED (resumable at the exact
  phase/chapter; contracts/durable-jobs-amendment.md supersedes the old
  FAILED behaviour), a log line naming phase/chapter, in-flight work units
  returned to pending, QUEUED ids returned, PAUSED/terminal rows untouched.
* ``queue.start()`` — enqueues exactly the QUEUED ids.
* ``sidecar/main.py`` lifespan — recover() before serving, QUEUED pickup,
  and queue teardown on exit.

Offline only: NO network and NO real browser (fake patterns shared with
test_queue.py).
"""

from __future__ import annotations

import asyncio
import time

import pytest
from fastapi.testclient import TestClient

import jobs.queue as jobs_queue
from jobs.queue import JobQueue

from contracts.entities import (
    JobLogLevel,
    JobStatus,
    OutputMode,
    ScrapeStatus,
)

from tests.test_queue import (
    FakeAdapter,
    FakeExporter,
    FakeSummarizer,
    install,
    install_fake_registry,
    make_contents,
    mark_scraped,
    seed_novel,
    spawned,
)


@pytest.fixture(autouse=True)
def _isolated_data_dir(tmp_path, monkeypatch):
    """Raw scrape files must never land in the real user data dir."""
    monkeypatch.setenv("NOVEL_SUMMARY_DATA_DIR", str(tmp_path / "data"))


# ---------------------------------------------------------------------------
# recover(): running rows -> FAILED, QUEUED ids returned
# ---------------------------------------------------------------------------


def test_running_jobs_recovered_to_interrupted(repo):
    novel = seed_novel(repo, 5)
    scraping = repo.create_job(novel.id, 1, 3, OutputMode.SUMMARY)
    repo.update_job_status(
        scraping.id, JobStatus.SCRAPING, current_chapter_index=2, current_phase="SCRAPING"
    )
    summarizing = repo.create_job(novel.id, 1, 3, OutputMode.SUMMARY)
    repo.update_job_status(
        summarizing.id, JobStatus.SUMMARIZING, current_chapter_index=5, current_phase="SUMMARIZING"
    )
    exporting = repo.create_job(novel.id, 1, 3, OutputMode.SUMMARY)
    repo.update_job_status(exporting.id, JobStatus.EXPORTING, current_phase="EXPORTING")
    queued = repo.create_job(novel.id, 1, 3, OutputMode.SUMMARY)  # never started

    result = JobQueue.recover(repo)

    assert result == [queued.id]  # QUEUED ids returned for enqueue
    for job in (scraping, summarizing, exporting):
        row = repo.get_job(job.id)
        assert row.status == JobStatus.INTERRUPTED
        assert row.current_phase in ("SCRAPING", "SUMMARIZING", "EXPORTING")
        logs = repo.list_job_logs(job.id)  # newest first
        assert any(log.level == JobLogLevel.WARN for log in logs)

    messages = {job.id: repo.list_job_logs(job.id)[0].message for job in (scraping, summarizing, exporting)}
    # The log names the interrupted phase and chapter (idx "-" when NULL).
    assert messages[scraping.id] == (
        f"interrupted: {jobs_queue.INTERRUPTED_MESSAGE} — phase SCRAPING at chapter 2"
    )
    assert messages[summarizing.id] == (
        f"interrupted: {jobs_queue.INTERRUPTED_MESSAGE} — phase SUMMARIZING at chapter 5"
    )
    assert messages[exporting.id] == (
        f"interrupted: {jobs_queue.INTERRUPTED_MESSAGE} — phase EXPORTING at chapter -"
    )
    # QUEUED rows are left untouched (they never started).
    assert repo.get_job(queued.id).status == JobStatus.QUEUED


def test_paused_and_queued_untouched(repo):
    novel = seed_novel(repo, 5)
    paused = repo.create_job(novel.id, 1, 3, OutputMode.SUMMARY)
    repo.update_job_status(
        paused.id, JobStatus.PAUSED, current_chapter_index=4, current_phase="SUMMARIZING"
    )
    queued = repo.create_job(novel.id, 1, 3, OutputMode.SUMMARY)

    result = JobQueue.recover(repo)

    assert result == [queued.id]
    # A paused job survives a restart byte-identical — recovery must NOT
    # "resume" it automatically (crash-recovery section, batching invariant 8).
    row = repo.get_job(paused.id)
    assert row.status == JobStatus.PAUSED
    assert row.current_phase == "SUMMARIZING"
    assert row.current_chapter_index == 4
    assert row.error_message is None
    assert repo.list_job_logs(paused.id) == []  # no recovery line appended
    assert repo.get_job(queued.id).status == JobStatus.QUEUED


def test_terminal_rows_ignored(repo):
    novel = seed_novel(repo, 3)
    done = repo.create_job(novel.id, 1, 3, OutputMode.SUMMARY)
    repo.update_job_status(done.id, JobStatus.DONE)
    cancelled = repo.create_job(novel.id, 1, 3, OutputMode.SUMMARY)
    repo.update_job_status(cancelled.id, JobStatus.CANCELLED)
    failed = repo.create_job(novel.id, 1, 3, OutputMode.SUMMARY)
    repo.update_job_status(failed.id, JobStatus.FAILED, error_message="boom")

    result = JobQueue.recover(repo)

    assert result == []
    assert repo.get_job(done.id).status == JobStatus.DONE
    assert repo.get_job(cancelled.id).status == JobStatus.CANCELLED
    failed_row = repo.get_job(failed.id)
    assert failed_row.status == JobStatus.FAILED
    assert failed_row.error_message == "boom"  # NOT overwritten by recovery
    assert repo.list_job_logs(failed.id) == []


# ---------------------------------------------------------------------------
# start(): enqueue exactly the QUEUED ids
# ---------------------------------------------------------------------------


async def test_start_enqueues_queued_jobs(repo, monkeypatch):
    novel = seed_novel(repo, 3)
    queued1 = repo.create_job(novel.id, 1, 3, OutputMode.SUMMARY)
    queued2 = repo.create_job(novel.id, 1, 3, OutputMode.SUMMARY)
    stale = repo.create_job(novel.id, 1, 3, OutputMode.SUMMARY)
    repo.update_job_status(stale.id, JobStatus.SCRAPING, current_phase="SCRAPING")

    recovered = JobQueue.recover(repo)  # stale -> INTERRUPTED; QUEUED ids returned
    assert set(recovered) == {queued1.id, queued2.id}

    ran: list[int] = []

    async def fake_run_job(job_id, repo_, *, controls=None, on_progress=None):
        await asyncio.sleep(0.02)  # yield first: the wrapper stays observable
        ran.append(job_id)
        repo_.update_job_status(job_id, JobStatus.DONE)

    monkeypatch.setattr(jobs_queue, "run_job", fake_run_job)
    queue = JobQueue(repo)
    await queue.start()
    try:
        task1 = await spawned(queue, queued1.id)
        task2 = await spawned(queue, queued2.id)
        await asyncio.gather(task1, task2)
        # Each QUEUED id got exactly ONE task; the INTERRUPTED row never ran
        # on its own (a human resumes interrupted work).
        assert sorted(ran) == sorted([queued1.id, queued2.id])
        assert repo.get_job(stale.id).status == JobStatus.INTERRUPTED
    finally:
        await queue.shutdown()


# ---------------------------------------------------------------------------
# recover() -> retry-failed integration
# ---------------------------------------------------------------------------


async def test_recovery_then_resume_flow(repo, monkeypatch):
    novel = seed_novel(repo, 3)
    mark_scraped(repo, novel.id, [1])  # chapter 1 cached; 2/3 still PENDING
    job = repo.create_job(novel.id, 1, 3, OutputMode.SUMMARY)
    repo.update_job_status(
        job.id, JobStatus.SCRAPING, current_chapter_index=2, current_phase="SCRAPING"
    )

    # The job was RUNNING (SCRAPING), so recovery parks it as INTERRUPTED and
    # does NOT return its id — only QUEUED ids are returned for enqueue.
    assert JobQueue.recover(repo) == []
    row = repo.get_job(job.id)
    assert row.status == JobStatus.INTERRUPTED
    assert row.error_message == jobs_queue.INTERRUPTED_MESSAGE

    adapter = FakeAdapter(make_contents(3))
    install_fake_registry(monkeypatch, adapter)
    summarizer = FakeSummarizer()
    exporter = FakeExporter()
    install(monkeypatch, summarizer, exporter)

    queue = JobQueue(repo)
    await queue.start()
    try:
        # resume re-enters the phase the job was interrupted in.
        ok, detail = queue.request_resume(job.id)
        assert ok is True
        assert detail == f"job {job.id} resumed -> SCRAPING"
        row = repo.get_job(job.id)
        assert row.status == JobStatus.SCRAPING
        assert row.current_phase == "SCRAPING"
        assert row.error_message == jobs_queue.INTERRUPTED_MESSAGE  # history kept

        task = await spawned(queue, job.id)
        await asyncio.gather(task)

        assert repo.get_job(job.id).status == JobStatus.DONE
        # Chapters 2/3 were fetched (chapter 1 was cached; not re-fetched).
        assert sorted(adapter.calls) == ["https://fake.test/ch/2", "https://fake.test/ch/3"]
    finally:
        await queue.shutdown()


# ---------------------------------------------------------------------------
# main.py lifespan: recover before serving, pickup, teardown
# ---------------------------------------------------------------------------


def test_main_lifespan_wires_queue_and_recovery(app, repo, monkeypatch):
    """``with TestClient(app)`` runs the real lifespan: recover() has
    already transcribed the stale row before the first request can be
    served (uvicorn accepts connections only after startup completes),
    the QUEUED row is picked up by the lifespan's queue, and the queue is
    removed on exit (nothing leaks into the next test/user)."""
    from main import app as main_app

    novel = seed_novel(repo, 2)
    mark_scraped(repo, novel.id, [1, 2])
    stale = repo.create_job(novel.id, 1, 2, OutputMode.SUMMARY)
    repo.update_job_status(
        stale.id, JobStatus.SCRAPING, current_chapter_index=2, current_phase="SCRAPING"
    )
    fresh = repo.create_job(novel.id, 1, 2, OutputMode.SUMMARY)  # stays QUEUED

    ran: list[int] = []

    async def fake_run_job(job_id, repo_, *, controls=None, on_progress=None):
        ran.append(job_id)
        repo_.update_job_status(job_id, JobStatus.DONE)

    # Patched BEFORE entering so the lifespan's spawn uses the fake.
    monkeypatch.setattr(jobs_queue, "run_job", fake_run_job)

    with TestClient(main_app) as client:
        assert isinstance(main_app.state.job_queue, JobQueue)

        # Crash recovery already ran: serving starts AFTER startup.
        stale_row = repo.get_job(stale.id)
        assert stale_row.status == JobStatus.INTERRUPTED
        assert stale_row.error_message == jobs_queue.INTERRUPTED_MESSAGE
        logs = repo.list_job_logs(stale.id)
        assert any(log.level == JobLogLevel.WARN for log in logs)
        assert logs[0].message == (
            f"interrupted: {jobs_queue.INTERRUPTED_MESSAGE} — phase SCRAPING at chapter 2"
        )
        assert client.get("/api/health").status_code == 200

        # The QUEUED row got picked up by queue.start() and ran to completion.
        deadline = time.time() + 5
        while not ran and time.time() < deadline:
            time.sleep(0.02)
        assert ran == [fresh.id]
        assert repo.get_job(fresh.id).status == JobStatus.DONE

    assert main_app.state.job_queue is None
