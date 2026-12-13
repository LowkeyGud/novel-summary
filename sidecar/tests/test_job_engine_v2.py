"""Tests for Job Engine v2: snapshots, scheduler, RAM guard, strict transitions, leases, attempts."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from contracts.entities import CreateJobRequest, JobStatus, JobWorkUnitState, OutputMode
from db.connection import init_db
from db.repository import Repository
from jobs.scheduler import HARD_CAP_LANES, Scheduler, compute_effective_lanes
from jobs.snapshot import get_or_backfill_snapshot, resolve_job_snapshot


@pytest.fixture()
def repo(tmp_path: Path) -> Repository:
    db_path = tmp_path / "test.db"
    init_db(db_path)
    return Repository(db_path)


def test_snapshot_immutable_against_global_setting_edits(repo: Repository) -> None:
    """Snapshots freeze the resolved prompt at creation: later global
    setting edits never leak into an already-queued job. (Per-job preset
    ids are ignored under the settings-only control surface; the one-off
    explicit custom_prompt text is what differs here.)"""
    novel = repo.create_novel("https://example.com/n1", title="N1")
    repo.set_setting("summarizer.prompt_template", '"detailed_prose"')

    req_a = CreateJobRequest(
        novel_id=novel.id,
        start_chapter_index=1,
        end_chapter_index=2,
        output_mode=OutputMode.SUMMARY,
        custom_prompt="STYLE A TEXT",
    )
    snap_a = resolve_job_snapshot(repo, req_a)
    job_a = repo.create_job(
        novel.id, 1, 2, OutputMode.SUMMARY, prompt_preset=snap_a.preset_id, config_snapshot=snap_a
    )

    # Mutate global settings after job_a is queued
    repo.set_setting("summarizer.prompt_template", '"cliffhanger_aware"')
    repo.set_setting("summarizer.custom_prompt", '"override"')

    req_b = CreateJobRequest(
        novel_id=novel.id,
        start_chapter_index=3,
        end_chapter_index=4,
        output_mode=OutputMode.SUMMARY,
        custom_prompt="STYLE B TEXT",
    )
    snap_b = resolve_job_snapshot(repo, req_b)
    job_b = repo.create_job(
        novel.id, 3, 4, OutputMode.SUMMARY, prompt_preset=snap_b.preset_id, config_snapshot=snap_b
    )

    reloaded_a = repo.get_job(job_a.id)
    reloaded_b = repo.get_job(job_b.id)
    assert reloaded_a is not None and reloaded_a.config_snapshot is not None
    assert reloaded_b is not None and reloaded_b.config_snapshot is not None
    assert reloaded_a.config_snapshot.custom_prompt == "STYLE A TEXT"
    assert reloaded_b.config_snapshot.custom_prompt == "STYLE B TEXT"
    assert reloaded_a.config_snapshot.resolved_prompt_hash != reloaded_b.config_snapshot.resolved_prompt_hash


def test_legacy_job_backfills_snapshot(repo: Repository) -> None:
    novel = repo.create_novel("https://example.com/n2", title="N2")
    job = repo.create_job(novel.id, 1, 1, OutputMode.SUMMARY)
    assert job.config_snapshot is None
    snap = get_or_backfill_snapshot(repo, job)
    assert snap.backfilled is True
    assert snap.schema_version == 1


@pytest.mark.asyncio
async def test_scheduler_concurrent_different_providers_and_priority() -> None:
    sched = Scheduler()
    pool_a = sched.pool_for("deepseek", "prof-a")
    pool_b = sched.pool_for("claude", "prof-b")

    await pool_a.acquire(1, priority=0)
    # Different provider/profile acquires immediately without blocking
    await asyncio.wait_for(pool_b.acquire(2, priority=0), timeout=0.2)
    await pool_a.release(1)
    await pool_b.release(2)


def test_ram_guard_low_memory_caps_effective_lanes() -> None:
    total = 8 * 1024 * 1024 * 1024  # 8 GB
    free = 2 * 1024 * 1024 * 1024   # 2 GB (reserve is 1.5 GB -> 512 MB available)
    per_tab = 250 * 1024 * 1024     # 250 MB -> floor(512/250) = 2
    eff, reason = compute_effective_lanes(
        10, free_ram_bytes=free, total_ram_bytes=total, per_tab_bytes=per_tab
    )
    assert eff == 2
    assert reason is not None and "RAM guard" in reason

    eff_cap, _ = compute_effective_lanes(
        99, free_ram_bytes=64 * 1024**3, total_ram_bytes=64 * 1024**3, per_tab_bytes=per_tab
    )
    assert eff_cap == HARD_CAP_LANES


@pytest.mark.parametrize(
    ("start", "from_states", "to_state", "should_succeed"),
    [
        (JobStatus.QUEUED, [JobStatus.QUEUED], JobStatus.SCRAPING, True),
        (JobStatus.QUEUED, [JobStatus.SCRAPING], JobStatus.SUMMARIZING, False),
        (JobStatus.SCRAPING, [JobStatus.SCRAPING], JobStatus.NEEDS_ATTENTION, True),
        (JobStatus.NEEDS_ATTENTION, [JobStatus.NEEDS_ATTENTION], JobStatus.QUEUED, True),
        (JobStatus.DONE, [JobStatus.QUEUED, JobStatus.PAUSED], JobStatus.SCRAPING, False),
    ],
)
def test_strict_transition_table(
    repo: Repository,
    start: JobStatus,
    from_states: list[JobStatus],
    to_state: JobStatus,
    should_succeed: bool,
) -> None:
    novel = repo.create_novel("https://example.com/n3", title="N3")
    job = repo.create_job(novel.id, 1, 1, OutputMode.SUMMARY)
    if start != JobStatus.QUEUED:
        repo.update_job_status(job.id, start)
    if should_succeed:
        updated = repo.transition(job.id, from_states, to_state, reason="test")
        assert updated.status == to_state
    else:
        with pytest.raises(ValueError, match="illegal transition"):
            repo.transition(job.id, from_states, to_state, reason="test")


def test_work_unit_lease_claim_and_expiry(repo: Repository) -> None:
    novel = repo.create_novel("https://example.com/n4", title="N4")
    job = repo.create_job(novel.id, 1, 2, OutputMode.SUMMARY)
    with repo._conn() as conn:
        conn.execute(
            "INSERT INTO job_chapters (job_id, novel_id, chapter_index, state) VALUES (?, ?, 1, 'pending'), (?, ?, 2, 'pending')",
            (job.id, novel.id, job.id, novel.id),
        )

    assert repo.claim_work_unit(job.id, 1, lane_id=1, lease_seconds=-5) is True
    # Already claimed -> cannot claim again
    assert repo.claim_work_unit(job.id, 1, lane_id=2, lease_seconds=60) is False
    # Watchdog releases expired lease back to pending
    released = repo.release_expired_work_unit_leases(job.id)
    assert released == 1
    assert repo.claim_work_unit(job.id, 1, lane_id=2, lease_seconds=60) is True


def test_summary_attempts_record_and_list(repo: Repository) -> None:
    novel = repo.create_novel("https://example.com/n5", title="N5")
    ch = repo.upsert_chapter(novel.id, 1, cleaned_text="hello")
    job = repo.create_job(novel.id, 1, 1, OutputMode.SUMMARY)

    aid = repo.record_summary_attempt(
        job_id=job.id,
        chapter_id=ch.id,
        lane=1,
        provider="deepseek",
        profile_hash="abc123",
        prompt_hash="def456",
        response_length=420,
        validator_verdict="ok",
        duration_ms=1500,
        retry_index=0,
    )
    assert aid > 0
    rows, total = repo.list_summary_attempts(job.id, limit=10, offset=0)
    assert total == 1
    assert rows[0]["provider"] == "deepseek"
    assert rows[0]["prompt_hash"] == "def456"
