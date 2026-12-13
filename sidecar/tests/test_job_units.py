"""Durable engine: per-chapter work units and the new job columns.

Offline only. Exercises ``Repository`` against a real migrated SQLite file:
the state machine is persisted data, so the test asserts on rows, not on
in-memory objects.
"""

from __future__ import annotations

from contracts.entities import (
    JobStatus,
    JobWorkUnitState,
    OutputMode,
    ScrapeStatus,
    SummaryStatus,
)


def _novel(repo, chapters: int = 3):
    novel = repo.create_novel("https://fake.test/book", title="Work Units")
    for index in range(1, chapters + 1):
        repo.upsert_chapter(
            novel.id,
            index,
            title=f"Chapter {index}",
            source_url=f"https://fake.test/book/{index}",
        )
    return novel


def _job(repo, novel_id: int, start: int = 1, end: int = 3, mode=OutputMode.SUMMARY):
    return repo.create_job(novel_id, start, end, mode)


def test_migration_adds_job_columns_and_table(repo):
    job = _job(repo, _novel(repo).id)
    assert job.priority == 0
    assert job.run_when_away is False
    assert job.resume_after is None
    assert repo.list_job_units(job.id) == []


def test_sync_job_units_derives_state_and_is_idempotent(repo):
    novel = _novel(repo)
    repo.update_chapter_summary(novel.id, 1, "already done", SummaryStatus.SUMMARIZED)
    repo.update_chapter_summary(novel.id, 2, "", SummaryStatus.SKIPPED)
    repo.update_chapter_scrape_status(novel.id, 3, ScrapeStatus.SCRAPED)
    job = _job(repo, novel.id)

    assert repo.sync_job_units(job.id) == 3
    units = repo.list_job_units(job.id)
    assert [unit.chapter_index for unit in units] == [1, 2, 3]
    # Chapter 2 had summary_status=SKIPPED with unscraped text -> PENDING so a
    # SUMMARY job retries it instead of short-circuiting to DONE.
    assert [unit.state for unit in units] == [
        JobWorkUnitState.DONE,
        JobWorkUnitState.PENDING,
        JobWorkUnitState.SCRAPED,
    ]

    # Second call inserts nothing and never rewrites an existing unit.
    assert repo.sync_job_units(job.id) == 0
    assert [unit.state for unit in repo.list_job_units(job.id)] == [
        JobWorkUnitState.DONE,
        JobWorkUnitState.PENDING,
        JobWorkUnitState.SCRAPED,
    ]


def test_original_mode_scraped_chapter_is_done(repo):
    novel = _novel(repo, chapters=1)
    repo.update_chapter_scrape_status(novel.id, 1, ScrapeStatus.SCRAPED)
    job = _job(repo, novel.id, 1, 1, OutputMode.ORIGINAL)
    repo.sync_job_units(job.id)
    assert repo.list_job_units(job.id)[0].state == JobWorkUnitState.DONE


def test_state_machine_is_forward_only_and_idempotent(repo):
    novel = _novel(repo, chapters=1)
    job = _job(repo, novel.id, 1, 1)
    repo.sync_job_units(job.id)

    unit = repo.list_job_units(job.id)[0]
    assert unit.state == JobWorkUnitState.PENDING
    assert unit.started_at is None

    assert repo.set_job_unit_state(job.id, 1, JobWorkUnitState.SCRAPING) is True
    in_flight = repo.list_job_units(job.id)[0]
    assert in_flight.state == JobWorkUnitState.SCRAPING
    assert in_flight.started_at is not None
    assert in_flight.finished_at is None

    # Same state again: refused (no timestamp churn), state unchanged.
    assert repo.set_job_unit_state(job.id, 1, JobWorkUnitState.SCRAPING) is False

    assert repo.set_job_unit_state(job.id, 1, JobWorkUnitState.SCRAPED) is True
    assert repo.set_job_unit_state(job.id, 1, JobWorkUnitState.SUMMARIZING) is True
    assert repo.set_job_unit_state(job.id, 1, JobWorkUnitState.DONE) is True
    done = repo.list_job_units(job.id)[0]
    assert done.finished_at is not None

    # Terminal closure: nothing may leave done.
    assert repo.set_job_unit_state(job.id, 1, JobWorkUnitState.SUMMARIZING) is False
    assert repo.set_job_unit_state(job.id, 1, JobWorkUnitState.FAILED) is False
    assert repo.list_job_units(job.id)[0].state == JobWorkUnitState.DONE


def test_failed_unit_can_be_retried(repo):
    novel = _novel(repo, chapters=1)
    job = _job(repo, novel.id, 1, 1)
    repo.sync_job_units(job.id)
    repo.set_job_unit_state(job.id, 1, JobWorkUnitState.SCRAPING)
    assert repo.set_job_unit_state(
        job.id,
        1,
        JobWorkUnitState.FAILED,
        error_code="TIMEOUT",
        error_message="scrape timed out",
    )
    failed = repo.list_job_units(job.id)[0]
    assert failed.error_code == "TIMEOUT" and failed.error_message == "scrape timed out"

    # retry-failed re-collects the chapter
    assert repo.set_job_unit_state(job.id, 1, JobWorkUnitState.SCRAPING) is True
    assert repo.set_job_unit_state(job.id, 1, JobWorkUnitState.SCRAPED) is True


def test_reset_inflight_only_touches_working_units(repo):
    novel = _novel(repo)
    job = _job(repo, novel.id)
    repo.sync_job_units(job.id)
    repo.set_job_unit_state(job.id, 1, JobWorkUnitState.SCRAPING)
    repo.set_job_unit_state(job.id, 2, JobWorkUnitState.SCRAPING)
    repo.set_job_unit_state(job.id, 2, JobWorkUnitState.SCRAPED)
    repo.set_job_unit_state(job.id, 3, JobWorkUnitState.SUMMARIZING)

    assert repo.reset_inflight_job_units(job.id) == [1, 3]
    states = {unit.chapter_index: unit.state for unit in repo.list_job_units(job.id)}
    assert states == {
        1: JobWorkUnitState.PENDING,
        2: JobWorkUnitState.SCRAPED,
        3: JobWorkUnitState.PENDING,
    }


def test_counts_priority_and_flags(repo):
    novel = _novel(repo)
    job = _job(repo, novel.id)
    repo.sync_job_units(job.id)
    repo.set_job_unit_state(job.id, 1, JobWorkUnitState.SKIPPED)
    repo.set_job_unit_state(job.id, 2, JobWorkUnitState.SCRAPING)
    assert repo.job_unit_counts(job.id) == {"skipped": 1, "scraping": 1, "pending": 1}

    assert repo.set_job_priority(job.id, 25).priority == 25
    assert repo.set_job_run_when_away(job.id, True).run_when_away is True
    repo.set_job_resume_after(job.id, "2026-01-02T00:00:00+00:00")
    assert repo.get_job(job.id).resume_after == "2026-01-02T00:00:00+00:00"
    repo.set_job_resume_after(job.id, None)
    assert repo.get_job(job.id).resume_after is None

    listed = repo.list_jobs()[0]
    assert listed.units_total == 3
    assert listed.units_done == 1


def test_queued_jobs_ordered_by_priority_then_id(repo):
    novel = _novel(repo, chapters=2)
    first = _job(repo, novel.id, 1, 1)
    second = _job(repo, novel.id, 2, 2)
    third = _job(repo, novel.id, 1, 2)
    repo.set_job_priority(third.id, 5)
    repo.set_job_priority(second.id, 1)

    assert [job.id for job in repo.list_queued_jobs()] == [third.id, second.id, first.id]


def test_delete_novel_removes_work_units(repo):
    novel = _novel(repo)
    job = _job(repo, novel.id)
    repo.sync_job_units(job.id)
    repo.delete_novel(novel.id)
    conn = repo._conn()  # noqa: SLF001 — asserting on raw rows on purpose
    with conn as handle:
        assert handle.execute("SELECT COUNT(*) FROM job_chapters").fetchone()[0] == 0


def test_interrupted_is_a_real_status_value(repo):
    """INTERRUPTED must round-trip through update_job_status and queries."""
    novel = _novel(repo, chapters=1)
    job = _job(repo, novel.id, 1, 1)
    repo.update_job_status(
        job.id,
        JobStatus.INTERRUPTED,
        error_message="sidecar restarted mid-run",
    )
    assert repo.get_job(job.id).status == JobStatus.INTERRUPTED
    assert [row.id for row in repo.list_interrupted_jobs()] == [job.id]
    assert repo.has_any_active_jobs() is True
    assert repo.has_active_jobs(novel.id) is True
