"""TDD tests for Step 0 audit defects in the job engine.

These tests start RED and turn GREEN as Tasks 1-4 are implemented.
"""

from __future__ import annotations

from pathlib import Path

SIDECAR_ROOT = Path(__file__).resolve().parents[1]


def test_no_job_scoped_global_setting_reads_in_runner_or_batcher() -> None:
    """Task 1: runner and batcher must read job-scoped config from JobConfigSnapshot only."""
    runner_src = (SIDECAR_ROOT / "jobs" / "runner.py").read_text(encoding="utf-8")
    batcher_src = (SIDECAR_ROOT / "summarizer" / "batcher.py").read_text(encoding="utf-8")

    forbidden = [
        "summarizer.prompt_template",
        "summarizer.custom_prompt",
        "export.default_format",
        "load_parallel_tabs(",
    ]
    for token in forbidden:
        assert token not in runner_src, f"runner.py still reads {token}"
        assert token not in batcher_src, f"batcher.py still reads {token}"


def test_no_quota_planner_imports_in_jobs() -> None:
    """Task 3: dead quota_planner must be removed."""
    runner_src = (SIDECAR_ROOT / "jobs" / "runner.py").read_text(encoding="utf-8")
    queue_src = (SIDECAR_ROOT / "jobs" / "queue.py").read_text(encoding="utf-8")
    assert "quota_planner" not in runner_src
    assert "quota_planner" not in queue_src
    assert not (SIDECAR_ROOT / "jobs" / "quota_planner.py").exists()


def test_no_global_summarizer_lock_in_runner() -> None:
    """Task 2: SUMMARIZER_LOCK replaced by per-(provider_id, profile) Scheduler."""
    runner_src = (SIDECAR_ROOT / "jobs" / "runner.py").read_text(encoding="utf-8")
    assert "SUMMARIZER_LOCK" not in runner_src
