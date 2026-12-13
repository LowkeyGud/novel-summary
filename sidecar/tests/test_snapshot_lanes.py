"""Tests for resolved job lanes.

Resolution order: per-job ``CreateJobRequest.lanes`` when present
(the CreateJobDialog's total-tabs control), else the global setting
``summarizer.parallel_lanes``. Per-novel (``Novel.default_lanes``)
and legacy (``summarizer.parallel_tabs``) values never override.
"""

from __future__ import annotations

from contracts.entities import CreateJobRequest, OutputMode
from db.connection import connect
from jobs.snapshot import resolve_job_snapshot
from summarizer.lanes import DEFAULT_PARALLEL_LANES


def _req(novel_id: int, lanes: int | None = None) -> CreateJobRequest:
    return CreateJobRequest(
        novel_id=novel_id,
        start_chapter_index=1,
        end_chapter_index=2,
        output_mode=OutputMode.SUMMARY,
        lanes=lanes,
    )


def test_lanes_default_is_three_when_setting_missing(repo):
    novel = repo.create_novel("https://example.com/novel/lanes-default", title="Default Lanes")

    snap = resolve_job_snapshot(repo, _req(novel.id))

    assert snap.lanes == DEFAULT_PARALLEL_LANES == 3


def test_lanes_reads_global_setting(repo):
    novel = repo.create_novel("https://example.com/novel/lanes-global", title="Global Lanes")
    repo.set_setting("summarizer.parallel_lanes", "20")

    snap = resolve_job_snapshot(repo, _req(novel.id))

    assert snap.lanes == 20


def test_lanes_per_job_overrides_global_but_per_novel_still_ignored(repo):
    novel = repo.create_novel("https://example.com/novel/lanes-override", title="Override Lanes")
    repo.set_setting("summarizer.parallel_lanes", "20")
    with connect(repo.db_path) as conn:
        conn.execute("UPDATE novels SET default_lanes = 9 WHERE id = ?", (novel.id,))
        conn.commit()

    # Per-job lanes (the dialog's total-tabs control) wins over the
    # global setting; the per-novel default never applies.
    snap = resolve_job_snapshot(repo, _req(novel.id, lanes=7))
    assert snap.lanes == 7

    snap_global = resolve_job_snapshot(repo, _req(novel.id))
    assert snap_global.lanes == 20


def test_lanes_ignores_legacy_parallel_tabs(repo):
    novel = repo.create_novel("https://example.com/novel/lanes-legacy", title="Legacy Lanes")
    repo.set_setting("summarizer.parallel_tabs", "12")
    repo.set_setting("summarizer.parallel_lanes", "20")

    snap = resolve_job_snapshot(repo, _req(novel.id))

    assert snap.lanes == 20


def test_lanes_clamped_and_corrupt_values_degrade(repo):
    novel = repo.create_novel("https://example.com/novel/lanes-clamp", title="Clamp Lanes")

    repo.set_setting("summarizer.parallel_lanes", '"not-an-int"')
    assert resolve_job_snapshot(repo, _req(novel.id)).lanes == DEFAULT_PARALLEL_LANES

    repo.set_setting("summarizer.parallel_lanes", "999")
    assert resolve_job_snapshot(repo, _req(novel.id)).lanes == 50

    repo.set_setting("summarizer.parallel_lanes", "0")
    assert resolve_job_snapshot(repo, _req(novel.id)).lanes == 1
