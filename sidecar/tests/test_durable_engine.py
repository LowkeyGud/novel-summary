"""Durable job engine: exact resume after a kill, controls, auto-resume.

The acceptance scenario is here, in-process: a summarizer dies mid-chapter
(CancelledError == what a ``kill -9`` of the sidecar leaves behind — nothing
after the raise can run), startup recovery parks the job as INTERRUPTED,
resume re-enters the phase, and the second run must save every chapter
EXACTLY once with none lost.

Offline only: no network, no real browser.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

import pytest

import jobs.queue as jobs_queue
import jobs.runner as jobs_runner
from jobs.plan import AUTO_RESUME_SETTING, auto_resume_enabled
from jobs.queue import INTERRUPTED_MESSAGE, JobQueue
from jobs.runner import run_job
from summarizer.batcher import BatchRunResult

from contracts.entities import (
    JobLogLevel,
    JobStatus,
    JobWorkUnitState,
    OutputMode,
    ScrapeStatus,
    SummaryStatus,
)
from tests.test_queue import (
    FakeAdapter,
    FakeExporter,
    install,
    install_fake_registry,
    make_contents,
    mark_scraped,
    seed_novel,
    spawned,
)


@pytest.fixture(autouse=True)
def _isolated_data_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("NOVEL_SUMMARY_DATA_DIR", str(tmp_path / "data"))


class ScriptedSummarizer:
    """Behaves like ``summarize_range`` for the chapters it is given.

    ``kill_after`` saves that many chapters and then dies mid-chapter by
    raising ``CancelledError`` (after emitting ``chapter_start`` for the next
    one) — the exact persisted state a ``kill -9`` leaves behind.
    """

    def __init__(self, kill_after: int | None = None) -> None:
        self.kill_after = kill_after
        self.prompts: list[int] = []
        self.saved: list[int] = []

    async def __call__(self, repo, novel_id, job_id, start, end, **kwargs):
        on_progress = kwargs.get("on_progress")
        for chapter in repo.get_chapters(novel_id, start, end):
            if chapter.scrape_status != ScrapeStatus.SCRAPED:
                continue
            if chapter.summary_status not in (SummaryStatus.PENDING, SummaryStatus.FAILED):
                continue
            self.prompts.append(chapter.chapter_index)
            # The real batcher writes the index before the send; the fake must
            # do the same or recovery cannot name the in-flight chapter.
            repo.update_job_status(
                job_id, JobStatus.SUMMARIZING, current_chapter_index=chapter.chapter_index
            )
            if on_progress is not None:
                on_progress(
                    {"event": "chapter_start", "chapter_index": chapter.chapter_index}
                )
            if self.kill_after is not None and len(self.saved) >= self.kill_after:
                raise asyncio.CancelledError()
            text = f"summary of chapter {chapter.chapter_index} for the durable test"
            repo.update_chapter_summary(
                novel_id, chapter.chapter_index, text, SummaryStatus.SUMMARIZED
            )
            self.saved.append(chapter.chapter_index)
            if on_progress is not None:
                on_progress(
                    {
                        "event": "chapter_saved",
                        "chapter_index": chapter.chapter_index,
                        "chars": len(text),
                    }
                )
        return BatchRunResult(saved=len(self.saved), failed=0)


def _prepare(repo, chapters: int = 5):
    novel = seed_novel(repo, chapters)
    mark_scraped(repo, novel.id, range(1, chapters + 1))
    job = repo.create_job(novel.id, 1, chapters, OutputMode.SUMMARY)
    return novel, job


def _unit_map(repo, job_id):
    return {unit.chapter_index: unit.state for unit in repo.list_job_units(job_id)}


# ---------------------------------------------------------------------------
# Acceptance: kill mid-job, restart, resume — zero duplicates, zero losses
# ---------------------------------------------------------------------------


async def test_kill_then_resume_is_exactly_once(repo, monkeypatch):
    novel, job = _prepare(repo, chapters=5)
    install_fake_registry(monkeypatch, FakeAdapter(make_contents(5)))
    install(monkeypatch, ScriptedSummarizer(kill_after=2), FakeExporter())

    # --- run 1: dies while chapter 3 is in flight -------------------------
    with pytest.raises(asyncio.CancelledError):
        await run_job(job.id, repo)

    assert repo.get_job(job.id).status == JobStatus.SUMMARIZING
    assert repo.get_job(job.id).current_chapter_index == 3
    units = _unit_map(repo, job.id)
    assert units[1] == JobWorkUnitState.DONE
    assert units[2] == JobWorkUnitState.DONE
    assert units[3] == JobWorkUnitState.SUMMARIZING  # the kill left it in-flight
    # Chapters 4-5 were scraped but not summarized yet (the scrape phase had
    # already completed and reconciled them).
    assert units[4] == JobWorkUnitState.SCRAPED
    assert units[5] == JobWorkUnitState.SCRAPED
    assert [c.chapter_index for c in repo.get_chapters(novel.id) if c.summary_status == SummaryStatus.SUMMARIZED] == [1, 2]

    # --- "restart": startup recovery -------------------------------------
    assert JobQueue.recover(repo) == []
    interrupted = repo.get_job(job.id)
    assert interrupted.status == JobStatus.INTERRUPTED
    assert interrupted.error_message == INTERRUPTED_MESSAGE
    assert interrupted.current_phase == "SUMMARIZING"
    assert interrupted.current_chapter_index == 3
    units = _unit_map(repo, job.id)
    assert units[3] == JobWorkUnitState.PENDING  # only the in-flight one is retried
    assert units[1] == JobWorkUnitState.DONE
    assert units[2] == JobWorkUnitState.DONE

    # --- resume + run 2 ---------------------------------------------------
    queue = JobQueue(repo)  # loop-less: performs the same legal writes
    ok, detail = queue.request_resume(job.id)
    assert ok and detail.endswith("SUMMARIZING")
    assert repo.get_job(job.id).status == JobStatus.SUMMARIZING

    second = ScriptedSummarizer()
    install(monkeypatch, second, FakeExporter())
    await run_job(job.id, repo)

    # Every chapter summarized exactly once, none lost, no duplicate prompts.
    chapters = repo.get_chapters(novel.id)
    assert [c.summary_status for c in chapters] == [SummaryStatus.SUMMARIZED] * 5
    assert second.prompts == [3, 4, 5]  # done chapters were never re-sent
    assert second.saved == [3, 4, 5]
    saved_texts = [c.summary_text for c in chapters]
    assert len(set(saved_texts)) == 5  # one distinct summary per chapter
    assert _unit_map(repo, job.id) == {i: JobWorkUnitState.DONE for i in range(1, 6)}

    final = repo.get_job(job.id)
    assert final.status == JobStatus.DONE
    assert len(repo.list_exports(final.id)) == 1


async def test_kill_during_scrape_resumes_at_the_exact_chapter(repo, monkeypatch):
    novel = seed_novel(repo, 4)
    job = repo.create_job(novel.id, 1, 4, OutputMode.SUMMARY)

    class DyingAdapter(FakeAdapter):
        def __init__(self, contents):
            super().__init__(contents)
            self.die_on = 3

        async def fetch_chapter(self, url):
            if len(self.calls) + 1 >= self.die_on:
                self.calls.append(url)
                raise asyncio.CancelledError()
            return await super().fetch_chapter(url)

    adapter = DyingAdapter(make_contents(4))
    install_fake_registry(monkeypatch, adapter)

    with pytest.raises(asyncio.CancelledError):
        await run_job(job.id, repo)

    assert repo.get_job(job.id).status == JobStatus.SCRAPING
    JobQueue.recover(repo)
    assert repo.get_job(job.id).status == JobStatus.INTERRUPTED

    # Resume continues at chapter 3: chapters 1-2 are on disk and never fetched.
    resumed_adapter = FakeAdapter(make_contents(4))
    install_fake_registry(monkeypatch, resumed_adapter)
    install(monkeypatch, ScriptedSummarizer(), FakeExporter())
    ok, _ = JobQueue(repo).request_resume(job.id)
    assert ok
    await run_job(job.id, repo)

    assert resumed_adapter.calls == [
        "https://fake.test/ch/3",
        "https://fake.test/ch/4",
    ]
    assert repo.get_job(job.id).status == JobStatus.DONE


# ---------------------------------------------------------------------------
# Graceful shutdown checkpoints instead of failing
# ---------------------------------------------------------------------------


async def test_shutdown_checkpoints_running_job_as_interrupted(repo, monkeypatch):
    novel = seed_novel(repo, 2)
    job = repo.create_job(novel.id, 1, 2, OutputMode.SUMMARY)
    release = asyncio.Event()

    async def stuck_run_job(job_id, repo_, *, controls=None, on_progress=None):
        repo_.update_job_status(
            job_id, JobStatus.SUMMARIZING, current_phase="SUMMARIZING",
            current_chapter_index=2,
        )
        repo_.sync_job_units(job_id)
        repo_.set_job_unit_state(job_id, 2, JobWorkUnitState.SUMMARIZING)
        await release.wait()

    monkeypatch.setattr(jobs_queue, "run_job", stuck_run_job)
    queue = JobQueue(repo)
    await queue.start()
    queue.enqueue(job.id)
    task = await spawned(queue, job.id)
    assert not task.done()

    await queue.shutdown()

    row = repo.get_job(job.id)
    assert row.status == JobStatus.INTERRUPTED
    assert row.current_phase == "SUMMARIZING"
    assert row.current_chapter_index == 2
    assert _unit_map(repo, job.id)[2] == JobWorkUnitState.PENDING
    logs = repo.list_job_logs(job.id)
    assert any("app shutdown" in log.message for log in logs)


# ---------------------------------------------------------------------------
# Queue controls: run-when-away, priority, reorder, resume-interrupted
# ---------------------------------------------------------------------------


def test_run_when_away_and_priority_endpoints(auth_client, repo):
    novel = seed_novel(repo, 2)
    job = repo.create_job(novel.id, 1, 2, OutputMode.SUMMARY)

    res = auth_client.post(f"/api/jobs/{job.id}/run-when-away", json={"enabled": True})
    assert res.status_code == 200
    assert res.json()["run_when_away"] is True
    assert repo.get_job(job.id).run_when_away is True

    res = auth_client.post(f"/api/jobs/{job.id}/priority", json={"priority": 42})
    assert res.status_code == 200
    assert res.json()["priority"] == 42
    assert repo.get_job(job.id).priority == 42


def test_reorder_puts_the_first_id_next(auth_client, repo):
    novel = seed_novel(repo, 2)
    first = repo.create_job(novel.id, 1, 1, OutputMode.SUMMARY)
    second = repo.create_job(novel.id, 2, 2, OutputMode.SUMMARY)
    third = repo.create_job(novel.id, 1, 2, OutputMode.SUMMARY)

    res = auth_client.post(
        "/api/jobs/reorder", json={"job_ids": [third.id, first.id, second.id]}
    )
    assert res.status_code == 200
    assert [job.id for job in repo.list_queued_jobs()] == [third.id, first.id, second.id]

    # Unknown ids are ignored; the order of the rest is preserved.
    res = auth_client.post("/api/jobs/reorder", json={"job_ids": [999, second.id]})
    assert res.status_code == 200
    assert repo.list_queued_jobs()[0].id == second.id


def test_resume_interrupted_endpoint(auth_client, repo):
    novel = seed_novel(repo, 2)
    job = repo.create_job(novel.id, 1, 2, OutputMode.SUMMARY)
    repo.update_job_status(
        job.id, JobStatus.SUMMARIZING, current_phase="SUMMARIZING", current_chapter_index=2
    )
    JobQueue.recover(repo)
    assert repo.get_job(job.id).status == JobStatus.INTERRUPTED

    res = auth_client.post("/api/jobs/resume-interrupted")
    assert res.status_code == 200
    body = res.json()
    assert body["resumed"] == [job.id]
    assert body["skipped"] == []
    assert repo.get_job(job.id).status == JobStatus.SUMMARIZING


def test_units_and_plan_endpoints(auth_client, repo):
    novel = seed_novel(repo, 3)
    job = repo.create_job(novel.id, 1, 3, OutputMode.SUMMARY)
    repo.sync_job_units(job.id)

    units = auth_client.get(f"/api/jobs/{job.id}/units")
    assert units.status_code == 200
    assert [u["chapter_index"] for u in units.json()["units"]] == [1, 2, 3]

    detail = auth_client.get(f"/api/jobs/{job.id}")
    assert detail.status_code == 200
    assert len(detail.json()["units"]) == 3

    plan = auth_client.get(f"/api/jobs/{job.id}/plan")
    assert plan.status_code == 200
    payload = plan.json()
    assert payload["job_id"] == job.id
    assert payload["chapters_remaining"] == 3
    assert payload["chapters_per_day"] >= 1
    assert payload["estimated_finish_at"] is not None


# ---------------------------------------------------------------------------
# Auto-resume (time-bound pauses) and the typed pause reason
# ---------------------------------------------------------------------------


def test_auto_resume_due_only_resumes_time_bound_pauses(repo):
    novel = seed_novel(repo, 3)

    due = repo.create_job(novel.id, 1, 3, OutputMode.SUMMARY)
    repo.update_job_status(
        due.id, JobStatus.SUMMARIZING, current_phase="SUMMARIZING", current_chapter_index=2
    )
    repo.update_job_status(due.id, JobStatus.PAUSED, error_message="quota_exceeded: cap")
    repo.set_job_resume_after(
        due.id, (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat(timespec="seconds")
    )

    later = repo.create_job(novel.id, 1, 3, OutputMode.SUMMARY)
    repo.update_job_status(later.id, JobStatus.PAUSED, current_phase="SCRAPING")
    repo.set_job_resume_after(
        later.id, (datetime.now(timezone.utc) + timedelta(hours=2)).isoformat(timespec="seconds")
    )

    human = repo.create_job(novel.id, 1, 3, OutputMode.SUMMARY)
    repo.update_job_status(human.id, JobStatus.PAUSED, error_message="login_required: sign in")

    queue = JobQueue(repo)
    assert queue._auto_resume_due() == [due.id]
    assert repo.get_job(due.id).status == JobStatus.SUMMARIZING
    assert repo.get_job(due.id).resume_after is None
    assert repo.get_job(later.id).status == JobStatus.PAUSED
    assert repo.get_job(human.id).status == JobStatus.PAUSED

    # The setting turns the whole mechanism off.
    repo.set_setting(AUTO_RESUME_SETTING, "false")
    repo.set_job_resume_after(
        later.id, (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat(timespec="seconds")
    )
    repo.update_job_status(later.id, JobStatus.PAUSED)
    assert auto_resume_enabled(repo) is False
    assert queue._auto_resume_due() == []
    assert repo.get_job(later.id).status == JobStatus.PAUSED


async def test_pause_reason_is_typed_and_runnable_when_away(repo, monkeypatch):
    novel, job = _prepare(repo, chapters=2)
    install_fake_registry(monkeypatch, FakeAdapter(make_contents(2)))
    repo.set_job_run_when_away(job.id, True)

    class LoginPauseSummarizer:
        async def __call__(self, repo_, novel_id, job_id, start, end, **kwargs):
            repo_.append_job_log(job_id, JobLogLevel.WARN, "human step required: sign in")
            repo_.update_job_status(job_id, JobStatus.PAUSED)
            return BatchRunResult(
                circuit_paused=True, pause_reason="sign in", pause_code="login_required"
            )

    install(monkeypatch, LoginPauseSummarizer(), FakeExporter())
    await run_job(job.id, repo)

    row = repo.get_job(job.id)
    # Human-step codes park the job in NEEDS_ATTENTION (not PAUSED).
    assert row.status == JobStatus.NEEDS_ATTENTION
    assert row.error_message is not None and row.error_message.startswith("login_required:")
    logs = [log.message for log in repo.list_job_logs(job.id)]
    assert any("run-when-away: waiting for you" in message for message in logs)
    assert any("Sign in inside the opened browser window" in message for message in logs)


async def test_quota_pause_schedules_auto_resume(repo, monkeypatch):
    novel, job = _prepare(repo, chapters=2)
    install_fake_registry(monkeypatch, FakeAdapter(make_contents(2)))

    class QuotaPauseSummarizer:
        async def __call__(self, repo_, novel_id, job_id, start, end, **kwargs):
            repo_.update_job_status(job_id, JobStatus.PAUSED)
            return BatchRunResult(
                quota_paused=True, pause_reason="cap", pause_code="quota_exceeded"
            )

    install(monkeypatch, QuotaPauseSummarizer(), FakeExporter())
    await run_job(job.id, repo)

    row = repo.get_job(job.id)
    assert row.status == JobStatus.PAUSED
    assert row.resume_after is not None
    assert datetime.fromisoformat(row.resume_after) > datetime.now(timezone.utc)
    assert row.error_message.startswith("quota_exceeded:")
