"""Tests for the Phase 2 job queue (``sidecar/jobs/queue.py``).

Offline only: NO network and NO real browser.

* Pure-queue tests monkeypatch ``jobs.queue.run_job`` with fakes — the
  wrapper/slot/intent machinery is what is under test, not the pipeline.
* End-to-end mini-pipelines use the REAL ``run_job`` with a fake site
  adapter installed into a faked ``scraper.registry`` and fake
  summarizer/exporter monkeypatched AS IMPORTED IN ``jobs.runner``
  (``jobs.runner.summarize_range`` / ``jobs.runner.generate_export`` —
  same pattern as test_runner.py).

Fakes in this module yield via REAL ``asyncio.sleep`` so a live wrapper
task always overlaps the ``spawned()`` poll window — ``task_for`` is
therefore deterministic (the wrapper is created by a
``call_soon_threadsafe`` callback and may not exist on the very next line).
"""

from __future__ import annotations

import asyncio
import sys
import types
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import jobs.queue as jobs_queue
from jobs.queue import JobQueue
from jobs.scheduler import SCHEDULER
from scraper.base import ChapterContent, NovelAdapter
from summarizer.batcher import BatchRunResult

from contracts.entities import (
    JobLogLevel,
    JobStatus,
    OutputMode,
    ScrapeStatus,
    SummaryStatus,
)

AUTH = {"Authorization": "Bearer test-token"}

BASE = "https://fake.test/ch"


# ---------------------------------------------------------------------------
# Fixtures / shared helpers (fake patterns from test_runner.py)
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _isolated_data_dir(tmp_path, monkeypatch):
    """Raw scrape files must never land in the real user data dir."""
    monkeypatch.setenv("NOVEL_SUMMARY_DATA_DIR", str(tmp_path / "data"))


def install_fake_registry(monkeypatch, adapter):
    """Point ``scraper.registry.resolve`` at ``adapter`` (same pattern as
    test_runner.py / test_api_stubs.py)."""
    import scraper

    fake = types.ModuleType("scraper.registry")
    fake.resolve = lambda url: adapter
    monkeypatch.setitem(sys.modules, "scraper.registry", fake)
    monkeypatch.setattr(scraper, "registry", fake, raising=False)
    return fake


class FakeAdapter(NovelAdapter):
    """Canned adapter: per-URL ChapterContent, with a call counter and a
    REAL sleep per fetch (the wrapper must stay observable while alive)."""

    name = "fake"
    sites = ("fake.test",)

    def __init__(self, contents=None):
        self.contents: dict[str, ChapterContent] = dict(contents or {})
        self.calls: list[str] = []

    def can_handle(self, url: str) -> bool:
        return True

    async def fetch_toc(self, url: str):
        return []

    async def fetch_chapter(self, url: str) -> ChapterContent:
        self.calls.append(url)
        await asyncio.sleep(0.02)  # real yield: the task stays poll-observable
        return self.contents[url]

    async def fetch_metadata(self, url: str):
        return None


class FakeSummarizer:
    """Stands in for ``jobs.runner.summarize_range``: marks SCRAPED+PENDING
    chapters SUMMARIZED like the real batcher would, returns a matching
    ``BatchRunResult``, records every call."""

    def __init__(self):
        self.calls: list[int] = []

    async def __call__(self, repo, novel_id, job_id, start, end, **kwargs):
        self.calls.append(job_id)
        await asyncio.sleep(0.02)  # real yield: the task stays poll-observable
        saved = 0
        for chapter in repo.get_chapters(novel_id, start, end):
            if (
                chapter.scrape_status == ScrapeStatus.SCRAPED
                and chapter.summary_status in (SummaryStatus.PENDING, SummaryStatus.FAILED)
            ):
                repo.update_chapter_summary(
                    novel_id,
                    chapter.chapter_index,
                    f"summary of chapter {chapter.chapter_index} for the test",
                    SummaryStatus.SUMMARIZED,
                )
                saved += 1
        return BatchRunResult(saved=saved, failed=0)


class FakeExporter:
    """Stands in for ``jobs.runner.generate_export``: writes a REAL file
    into output_dir, records each call. (Runs via ``asyncio.to_thread``
    inside the runner, so it yields on its own.)"""

    def __init__(self):
        self.calls: list[int] = []

    def __call__(self, novel, job_id, export_chapters, fmt, output_dir):
        self.calls.append(job_id)
        output_dir = Path(output_dir)
        output_dir.mkdir(parents=True, exist_ok=True)
        path = output_dir / f"fake-j{job_id}-{len(self.calls)}.{fmt.value.lower()}"
        path.write_text("fake export", encoding="utf-8")
        return path


def install(monkeypatch, summarizer=None, exporter=None) -> None:
    """Patch the engines' SOURCE modules (Round 1 lazy imports: jobs.runner
    imports them function-locally at phase time, so the patch must land on
    ``summarizer.batcher`` / ``exporter`` for the fakes to apply)."""
    if summarizer is not None:
        monkeypatch.setattr("summarizer.batcher.summarize_range", summarizer)
    if exporter is not None:
        monkeypatch.setattr("exporter.generate_export", exporter)


def seed_novel(repo, n_chapters: int = 3):
    novel = repo.create_novel(f"{BASE}/novel/demo", title="Demo Novel")
    for i in range(1, n_chapters + 1):
        repo.upsert_chapter(novel.id, i, title=f"Chapter {i}", source_url=f"{BASE}/{i}")
    return novel


def make_contents(n_chapters: int = 3) -> dict[str, ChapterContent]:
    return {
        f"{BASE}/{i}": ChapterContent(
            url=f"{BASE}/{i}",
            title=f"Chapter {i}",
            raw_html=f"<html><body>raw {i}</body></html>",
            cleaned_text=f"cleaned text of chapter {i} with words",
        )
        for i in range(1, n_chapters + 1)
    }


def mark_scraped(repo, novel_id: int, indexes) -> None:
    """Seed chapters as already scraped (cache short-circuit: zero network)."""
    for i in indexes:
        repo.upsert_chapter(novel_id, i, cleaned_text=f"cleaned text of chapter {i} with words")
        repo.update_chapter_scrape_status(novel_id, i, ScrapeStatus.SCRAPED)


def log_entries(repo, job_id) -> list:
    """job_logs oldest-first (``list_job_logs`` returns newest-first)."""
    return list(reversed(repo.list_job_logs(job_id)))


async def spawned(queue: JobQueue, job_id: int, *, timeout: float = 2.0) -> asyncio.Task:
    """Wait for the wrapper task of ``job_id`` to exist and return it."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while True:
        task = queue.task_for(job_id)
        if task is not None:
            return task
        if loop.time() > deadline:
            raise AssertionError(f"wrapper task for job {job_id} never spawned")
        await asyncio.sleep(0.005)


# ---------------------------------------------------------------------------
# Concurrency + intake
# ---------------------------------------------------------------------------


async def test_concurrency_limit(repo, monkeypatch):
    novel = seed_novel(repo, 3)
    jobs = [repo.create_job(novel.id, 1, 3, OutputMode.SUMMARY) for _ in range(4)]

    state = {"current": 0, "peak": 0, "ran": []}

    async def fake_run_job(job_id, repo_, *, controls=None, on_progress=None):
        state["current"] += 1
        state["peak"] = max(state["peak"], state["current"])
        state["ran"].append(job_id)
        await asyncio.sleep(0.05)
        state["current"] -= 1

    monkeypatch.setattr(jobs_queue, "run_job", fake_run_job)
    queue = JobQueue(repo, concurrency=2)
    await queue.start()
    try:
        tasks = [await spawned(queue, job.id) for job in jobs]
        await asyncio.gather(*tasks)
        assert sorted(state["ran"]) == sorted(job.id for job in jobs)  # all 4 ran
        assert state["peak"] == 2  # never more than the slot limit
    finally:
        await queue.shutdown()


def test_default_concurrency_and_env_override(repo, monkeypatch):
    monkeypatch.delenv("NOVEL_SUMMARY_JOB_CONCURRENCY", raising=False)
    assert JobQueue(repo).concurrency == 2  # default

    monkeypatch.setenv("NOVEL_SUMMARY_JOB_CONCURRENCY", "3")
    assert JobQueue(repo).concurrency == 3

    monkeypatch.setenv("NOVEL_SUMMARY_JOB_CONCURRENCY", "not-a-number")
    assert JobQueue(repo).concurrency == 2  # invalid -> default

    monkeypatch.setenv("NOVEL_SUMMARY_JOB_CONCURRENCY", "0")
    assert JobQueue(repo).concurrency == 2  # < 1 -> default

    monkeypatch.setenv("NOVEL_SUMMARY_JOB_CONCURRENCY", "5")
    assert JobQueue(repo, concurrency=2).concurrency == 2  # explicit kwarg wins


async def test_enqueue_dedupe(repo, monkeypatch):
    novel = seed_novel(repo, 2)
    job = repo.create_job(novel.id, 1, 2, OutputMode.SUMMARY)
    release = asyncio.Event()

    async def fake_run_job(job_id, repo_, *, controls=None, on_progress=None):
        await release.wait()

    monkeypatch.setattr(jobs_queue, "run_job", fake_run_job)
    queue = JobQueue(repo)
    await queue.start()
    try:
        queue.enqueue(job.id)
        queue.enqueue(job.id)  # duplicate — must be a no-op
        task = await spawned(queue, job.id)
        live = [t for t in queue._running.values() if t is not None]
        assert len(live) == 1
        release.set()
        await asyncio.gather(task)
    finally:
        await queue.shutdown()


def test_scheduler_isolates_pools_per_provider_and_profile():
    # The old global SUMMARIZER_LOCK was replaced by one LanePool per
    # (provider_id, browser_profile); distinct keys must never share a pool.
    same = SCHEDULER.pool_for("prov-a", "chrome")
    assert SCHEDULER.pool_for("prov-a", "chrome") is same
    assert SCHEDULER.pool_for("prov-b", "chrome") is not same
    assert SCHEDULER.pool_for("prov-a", "msedge") is not same


# ---------------------------------------------------------------------------
# Control requests: signalling vs direct writes
# ---------------------------------------------------------------------------


async def test_pause_running_job_signals_intent(repo, monkeypatch):
    novel = seed_novel(repo, 2)
    job = repo.create_job(novel.id, 1, 2, OutputMode.SUMMARY)
    started = asyncio.Event()
    release = asyncio.Event()

    async def fake_run_job(job_id, repo_, *, controls=None, on_progress=None):
        repo_.update_job_status(job_id, JobStatus.SCRAPING)  # the fake's own write
        started.set()
        await release.wait()

    monkeypatch.setattr(jobs_queue, "run_job", fake_run_job)
    queue = JobQueue(repo)
    await queue.start()
    try:
        queue.enqueue(job.id)
        await asyncio.wait_for(started.wait(), timeout=2)

        ok, detail = queue.request_pause(job.id)
        assert ok is True
        assert detail == (
            f"job {job.id} pause requested — in-flight chapters are interrupted within a few seconds (their progress is kept)"
        )
        # The endpoint did NOT write the row: it still holds the fake's write.
        assert repo.get_job(job.id).status == JobStatus.SCRAPING
        # The intent is observable through the RunnerControls surface.
        assert queue.should_stop(job.id) is True
        assert queue.stop_action(job.id) == "pause"

        task = queue.task_for(job.id)
        release.set()
        await asyncio.gather(task)
        # The wrapper finished -> intents cleaned up.
        assert queue.should_stop(job.id) is False
        assert job.id not in queue._running
    finally:
        release.set()
        await queue.shutdown()


async def test_pause_queued_job_writes_immediately(repo, monkeypatch):
    novel = seed_novel(repo, 2)
    first = repo.create_job(novel.id, 1, 2, OutputMode.SUMMARY)
    second = repo.create_job(novel.id, 1, 2, OutputMode.SUMMARY)
    started = asyncio.Event()
    release = asyncio.Event()

    async def fake_run_job(job_id, repo_, *, controls=None, on_progress=None):
        # Whichever wrapper gets the single slot blocks in it; the other
        # stays spawned-but-slotless (start() enqueues newest-first, so
        # which one holds the slot is not fixed — detected below).
        started.set()
        await release.wait()

    monkeypatch.setattr(jobs_queue, "run_job", fake_run_job)
    queue = JobQueue(repo, concurrency=1)
    await queue.start()
    try:
        await asyncio.wait_for(started.wait(), timeout=2)
        assert len(queue._started) == 1
        (holder,) = queue._started
        waiting = second.id if holder == first.id else first.id
        assert waiting in queue._running  # spawned...
        assert waiting not in queue._started  # ...but no slot yet: runner-unowned

        ok, detail = queue.request_pause(waiting)
        assert ok is True
        assert detail == f"job {waiting} paused"  # written DIRECTLY
        row = repo.get_job(waiting)
        assert row.status == JobStatus.PAUSED
        logs = repo.list_job_logs(waiting)
        assert logs[0].message == "job paused"  # newest first
        assert logs[0].level == JobLogLevel.INFO
    finally:
        release.set()
        await queue.shutdown()


async def test_request_methods_409_semantics(repo):
    novel = seed_novel(repo, 3)
    done = repo.create_job(novel.id, 1, 3, OutputMode.SUMMARY)
    repo.update_job_status(done.id, JobStatus.DONE)
    failed = repo.create_job(novel.id, 1, 3, OutputMode.SUMMARY)
    repo.update_job_status(failed.id, JobStatus.FAILED, error_message="boom")
    cancelled = repo.create_job(novel.id, 1, 3, OutputMode.SUMMARY)
    repo.update_job_status(cancelled.id, JobStatus.CANCELLED)
    queued = repo.create_job(novel.id, 1, 3, OutputMode.SUMMARY)

    queue = JobQueue(repo)  # request methods are loop-independent

    # Pause is legal only from non-terminal states (invariant 12).
    assert queue.request_pause(done.id) == (False, "cannot pause job in status DONE")
    assert queue.request_pause(failed.id) == (False, "cannot pause job in status FAILED")
    assert queue.request_pause(cancelled.id) == (False, "cannot pause job in status CANCELLED")
    # Resume is legal only from PAUSED.
    assert queue.request_resume(queued.id) == (False, "cannot resume job in status QUEUED")
    # Cancel: DONE/FAILED are terminal with no cancel transition.
    assert queue.request_cancel(done.id) == (False, "cannot cancel job in status DONE")
    # Retry is legal only from FAILED.
    assert queue.request_retry_failed(queued.id) == (
        False,
        "cannot retry-failed job in status QUEUED",
    )

    # "nothing to retry": ORIGINAL mode with everything scraped -> stays FAILED.
    for idx in (1, 2, 3):
        repo.update_chapter_scrape_status(novel.id, idx, ScrapeStatus.SCRAPED)
    original = repo.create_job(novel.id, 1, 3, OutputMode.ORIGINAL)
    repo.update_job_status(original.id, JobStatus.FAILED, error_message="boom")
    assert queue.request_retry_failed(original.id) == (False, "nothing to retry")
    assert repo.get_job(original.id).status == JobStatus.FAILED  # job left FAILED


# ---------------------------------------------------------------------------
# Real mini-pipelines driven through the queue (resume / retry / cancel)
# ---------------------------------------------------------------------------


async def test_resume_reenters_stored_phase_and_runs(repo, monkeypatch):
    novel = seed_novel(repo, 3)
    mark_scraped(repo, novel.id, [1, 2, 3])
    job = repo.create_job(novel.id, 1, 3, OutputMode.SUMMARY)
    # Pause left the resume point behind (status-only write):
    repo.update_job_status(job.id, JobStatus.PAUSED, current_phase="SUMMARIZING")

    adapter = FakeAdapter(make_contents(3))  # would fetch if scraping re-ran
    install_fake_registry(monkeypatch, adapter)
    summarizer = FakeSummarizer()
    exporter = FakeExporter()
    install(monkeypatch, summarizer, exporter)

    queue = JobQueue(repo)
    await queue.start()
    try:
        ok, detail = queue.request_resume(job.id)
        assert ok is True
        assert detail == f"job {job.id} resumed -> SUMMARIZING"
        row = repo.get_job(job.id)
        assert row.status == JobStatus.SUMMARIZING
        assert row.current_phase == "SUMMARIZING"  # untouched by resume

        task = await spawned(queue, job.id)
        await asyncio.gather(task)

        row = repo.get_job(job.id)
        assert row.status == JobStatus.DONE
        assert summarizer.calls == [job.id]  # the phase re-entered and ran
        assert adapter.calls == []  # scraping was NEVER re-fetched
    finally:
        await queue.shutdown()


async def test_resume_paused_queued_job_returns_to_queued_then_starts(repo, monkeypatch):
    novel = seed_novel(repo, 2)
    job = repo.create_job(novel.id, 1, 2, OutputMode.SUMMARY)
    # Paused straight out of QUEUED: no phase stored yet.
    repo.update_job_status(job.id, JobStatus.PAUSED)

    adapter = FakeAdapter(make_contents(2))
    install_fake_registry(monkeypatch, adapter)
    summarizer = FakeSummarizer()
    exporter = FakeExporter()
    install(monkeypatch, summarizer, exporter)

    queue = JobQueue(repo)
    await queue.start()
    try:
        ok, detail = queue.request_resume(job.id)
        assert ok is True
        assert detail == f"job {job.id} resumed -> QUEUED"
        row = repo.get_job(job.id)
        assert row.status == JobStatus.QUEUED
        assert row.current_phase is None  # resume wrote ONLY the status

        task = await spawned(queue, job.id)  # the queue picked it back up
        await asyncio.gather(task)

        row = repo.get_job(job.id)
        assert row.status == JobStatus.DONE
        # The runner's START write supplied the transition out of QUEUED.
        assert "job started -> SCRAPING" in [e.message for e in log_entries(repo, job.id)]
    finally:
        await queue.shutdown()


async def test_retry_failed_reenters_scraping_and_runs(repo, monkeypatch):
    novel = seed_novel(repo, 3)
    mark_scraped(repo, novel.id, [1])  # chapter 1 cached; 2/3 still PENDING
    job = repo.create_job(novel.id, 1, 3, OutputMode.SUMMARY)
    repo.update_job_status(job.id, JobStatus.FAILED, error_message="boom")

    adapter = FakeAdapter(make_contents(3))
    install_fake_registry(monkeypatch, adapter)
    summarizer = FakeSummarizer()
    exporter = FakeExporter()
    install(monkeypatch, summarizer, exporter)

    queue = JobQueue(repo)
    await queue.start()
    try:
        ok, detail = queue.request_retry_failed(job.id)
        assert ok is True
        assert detail == f"job {job.id} retry-failed -> SCRAPING"
        row = repo.get_job(job.id)
        assert row.status == JobStatus.SCRAPING
        assert row.current_phase == "SCRAPING"  # written in the SAME update call
        assert row.error_message == "boom"  # NOT cleared (COALESCE contract)
        logs = repo.list_job_logs(job.id)  # newest first
        assert logs[0].message == "retry-failed: re-entering SCRAPING"
        assert logs[0].level == JobLogLevel.INFO

        task = await spawned(queue, job.id)
        await asyncio.gather(task)

        row = repo.get_job(job.id)
        assert row.status == JobStatus.DONE
        assert row.error_message == "boom"  # still preserved through DONE
        assert sorted(adapter.calls) == [f"{BASE}/2", f"{BASE}/3"]  # chapter 1 cached
        assert summarizer.calls == [job.id]
    finally:
        await queue.shutdown()


async def test_cancel_running_job_interrupts_in_flight_chapter(repo, monkeypatch):
    novel = seed_novel(repo, 3)
    job = repo.create_job(novel.id, 1, 3, OutputMode.SUMMARY)
    entered = asyncio.Event()
    release = asyncio.Event()

    class BlockingAdapter(FakeAdapter):
        """Blocks INSIDE chapter 1's fetch so cancel lands while the chapter
        is in flight. Cancelling interrupts the in-flight fetch immediately
        (it is NOT saved); chapter 2 is never fetched."""

        async def fetch_chapter(self, url: str) -> ChapterContent:
            self.calls.append(url)
            if len(self.calls) == 1:
                entered.set()
                await release.wait()
            return self.contents[url]

    adapter = BlockingAdapter(make_contents(3))
    install_fake_registry(monkeypatch, adapter)
    # Belt and braces: the real run_job stops at SCRAPING; the fakes make
    # sure no browser could ever be opened if it did not.
    install(monkeypatch, FakeSummarizer(), FakeExporter())

    queue = JobQueue(repo)
    await queue.start()
    try:
        queue.enqueue(job.id)
        await asyncio.wait_for(entered.wait(), timeout=2)

        ok, detail = queue.request_cancel(job.id)
        assert ok is True
        assert detail == (
            f"job {job.id} cancel requested — in-flight chapters are interrupted within a few seconds"
        )

        task = queue.task_for(job.id)  # alive: blocked inside the adapter
        assert task is not None
        # request_cancel interrupts the in-flight chapter immediately (the
        # later maintainer fix); the wrapper writes CANCELLED, then re-raises.
        with pytest.raises(asyncio.CancelledError):
            await task

        row = repo.get_job(job.id)
        assert row.status == JobStatus.CANCELLED
        assert adapter.calls == [f"{BASE}/1"]  # chapter 2 was never fetched
        assert "job cancelled" in [e.message for e in log_entries(repo, job.id)]
        assert job.id not in queue._running  # wrapper cleaned up
        assert queue.should_stop(job.id) is False  # intents cleared
    finally:
        release.set()
        await queue.shutdown()


# ---------------------------------------------------------------------------
# Shutdown + HTTP surface with a started queue
# ---------------------------------------------------------------------------


async def test_shutdown_cancels_tasks(repo, monkeypatch):
    novel = seed_novel(repo, 2)
    job = repo.create_job(novel.id, 1, 2, OutputMode.SUMMARY)
    started = asyncio.Event()

    async def fake_run_job(job_id, repo_, *, controls=None, on_progress=None):
        started.set()
        await asyncio.sleep(60)  # blocks until the shutdown cancellation

    monkeypatch.setattr(jobs_queue, "run_job", fake_run_job)
    queue = JobQueue(repo)
    await queue.start()
    queue.enqueue(job.id)
    await asyncio.wait_for(started.wait(), timeout=2)
    task = queue.task_for(job.id)
    assert task is not None

    await asyncio.wait_for(queue.shutdown(), timeout=2)

    assert task.done() and task.cancelled()  # gather swallowed the CancelledError
    assert queue._running == {}
    assert queue._intents == {}
    assert queue._started == set()


async def test_control_endpoints_with_started_queue(app, client, repo, monkeypatch):
    """The HTTP handlers delegate to the STARTED queue on app.state: a
    runner-unowned QUEUED row is written directly; resume hands the row
    back to the queue and the wrapper runs; 409s flow through the queue."""
    novel = seed_novel(repo, 3)
    started = asyncio.Event()
    release = asyncio.Event()

    async def fake_run_job(job_id, repo_, *, controls=None, on_progress=None):
        started.set()
        await release.wait()

    monkeypatch.setattr(jobs_queue, "run_job", fake_run_job)
    queue = JobQueue(repo)
    await queue.start()
    app.state.job_queue = queue
    try:
        job = repo.create_job(novel.id, 1, 3, OutputMode.SUMMARY)

        # Pause a QUEUED row no runner owns -> direct write through the queue.
        response = client.post(f"/api/jobs/{job.id}/pause", headers=AUTH)
        assert response.status_code == 200
        assert response.json() == {"ok": True, "detail": f"job {job.id} paused"}
        assert repo.get_job(job.id).status == JobStatus.PAUSED

        # Resume hands the row to the queue -> the wrapper runs the fake.
        response = client.post(f"/api/jobs/{job.id}/resume", headers=AUTH)
        assert response.status_code == 200
        assert response.json() == {"ok": True, "detail": f"job {job.id} resumed -> QUEUED"}
        task = await spawned(queue, job.id)
        release.set()
        await asyncio.gather(task)

        # 409s still enforced through the queue path (job is QUEUED again).
        assert client.post(f"/api/jobs/{job.id}/resume", headers=AUTH).status_code == 409
        assert client.post(f"/api/jobs/{job.id}/retry-failed", headers=AUTH).status_code == 409
        done = repo.create_job(novel.id, 1, 3, OutputMode.SUMMARY)
        repo.update_job_status(done.id, JobStatus.DONE)
        response = client.post(f"/api/jobs/{done.id}/cancel", headers=AUTH)
        assert response.status_code == 409
        assert response.json()["detail"] == "cannot cancel job in status DONE"
    finally:
        release.set()
        await queue.shutdown()
        app.state.job_queue = None


async def test_created_job_gets_picked_up_via_api(app, client, repo, monkeypatch):
    """POST /api/jobs hands the new row to the running queue — the START
    event ("runner dequeues an eligible QUEUED job") with no scan delay."""
    novel = seed_novel(repo, 2)
    ran: list[int] = []

    async def fake_run_job(job_id, repo_, *, controls=None, on_progress=None):
        await asyncio.sleep(0.02)  # yield first: the wrapper stays observable
        ran.append(job_id)
        repo_.update_job_status(job_id, JobStatus.DONE)

    monkeypatch.setattr(jobs_queue, "run_job", fake_run_job)
    queue = JobQueue(repo)
    await queue.start()
    app.state.job_queue = queue
    try:
        response = client.post(
            "/api/jobs",
            headers=AUTH,
            json={
                "novel_id": novel.id,
                "start_chapter_index": 1,
                "end_chapter_index": 2,
                "output_mode": "SUMMARY",
            },
        )
        assert response.status_code == 200
        job_id = response.json()["id"]

        task = await spawned(queue, job_id)
        await asyncio.gather(task)
        assert ran == [job_id]
        assert repo.get_job(job_id).status == JobStatus.DONE
    finally:
        await queue.shutdown()
        app.state.job_queue = None


async def test_supervisor_enqueues_queued_row_after_start(repo, monkeypatch):
    """A QUEUED row that appears AFTER start() (missed handoff) is healed
    by the supervisor scan — the standing "runner dequeues eligible QUEUED
    jobs" safety net."""
    novel = seed_novel(repo, 2)
    ran: list[int] = []

    async def fake_run_job(job_id, repo_, *, controls=None, on_progress=None):
        await asyncio.sleep(0.02)  # yield first: the wrapper stays observable
        ran.append(job_id)

    monkeypatch.setattr(jobs_queue, "run_job", fake_run_job)
    queue = JobQueue(repo, poll_seconds=0.05)  # fast poll for tests
    await queue.start()
    try:
        job = repo.create_job(novel.id, 1, 2, OutputMode.SUMMARY)  # after start()
        task = await spawned(queue, job.id)
        await asyncio.gather(task)
        assert ran == [job.id]
    finally:
        await queue.shutdown()
