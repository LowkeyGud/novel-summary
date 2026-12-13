"""Throughput planner: chapters/day and finish-date estimates."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

from contracts.entities import OutputMode
from jobs import plan
from summarizer.config import parse_provider_config


def _seed(repo, chapters: int = 20):
    novel = repo.create_novel("https://fake.test/plan", title="Plan")
    for index in range(1, chapters + 1):
        repo.upsert_chapter(novel.id, index, title=f"Chapter {index}")
    return novel, repo.create_job(novel.id, 1, chapters, OutputMode.SUMMARY)


def _config(**timing):
    payload = {
        "id": "plan",
        "name": "Plan",
        "url": "https://chat.example.com/",
        "selectors": {
            "input": "textarea",
            "send_button": "button",
            "response_container": "div.reply",
        },
        "timing": {
            "min_interval_seconds": 20,
            "cooldown_calls": 8,
            "cooldown_seconds": 180,
            "daily_quota": 0,
            "response_stability_polls": 3,
            **timing,
        },
    }
    return parse_provider_config(json.dumps(payload))


def test_next_utc_midnight_is_the_next_day_boundary():
    now = datetime(2026, 1, 1, 23, 59, 30, tzinfo=timezone.utc)
    assert plan.next_utc_midnight(now) == datetime(
        2026, 1, 2, tzinfo=timezone.utc
    )
    naive = datetime(2026, 1, 1, 12, 0, 0)
    assert plan.next_utc_midnight(naive).tzinfo is timezone.utc


def test_resume_at_for_time_bound_codes_only():
    now = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)
    assert plan.resume_at_for("quota_exceeded", now=now) == datetime(
        2026, 1, 2, tzinfo=timezone.utc
    ).isoformat(timespec="seconds")
    rate = plan.resume_at_for("rate_limited", now=now, cooldown_seconds=120)
    assert datetime.fromisoformat(rate) == now + timedelta(seconds=120)
    # A cooldown below the floor is clamped to one minute.
    flored = plan.resume_at_for("rate_limited", now=now, cooldown_seconds=1)
    assert datetime.fromisoformat(flored) == now + timedelta(seconds=60)
    assert plan.resume_at_for("login_required", now=now) is None
    assert plan.resume_at_for(None, now=now) is None


def test_plan_without_quota_is_interval_limited(repo):
    novel, job = _seed(repo, chapters=20)
    repo.sync_job_units(job.id)
    result = plan.plan_for_job(
        repo, job, config=_config(min_interval_seconds=20, daily_quota=0)
    )
    assert result["job_id"] == job.id
    assert result["chapters_total"] == 20
    assert result["chapters_remaining"] == 20
    assert result["daily_quota"] == 0
    assert result["quota_remaining_today"] == 0
    # 20 s interval + 4 s jitter + 45 s response + amortised cooldown ≈ 71 s.
    assert 60 <= result["seconds_per_chapter"] <= 90
    assert result["chapters_per_day"] > 100  # a full day at that pace
    assert result["estimated_finish_at"] is not None
    assert any("throughput-based ETA" in note for note in result["notes"])
    assert result["chapters_per_min"] > 0


def test_plan_ignores_daily_quota(repo):
    novel, job = _seed(repo, chapters=200)
    repo.sync_job_units(job.id)
    result = plan.plan_for_job(
        repo, job, config=_config(min_interval_seconds=0, daily_quota=2)
    )
    assert result["daily_quota"] == 0
    assert result["quota_remaining_today"] == 0
    assert result["chapters_per_min"] > 0


def test_plan_reports_nothing_left(repo):
    novel, job = _seed(repo, chapters=1)
    repo.sync_job_units(job.id)
    repo.set_job_unit_state(job.id, 1, __import__(
        "contracts.entities", fromlist=["JobWorkUnitState"]
    ).JobWorkUnitState.SKIPPED)
    result = plan.plan_for_job(repo, job, config=_config())
    assert result["chapters_remaining"] == 0
    assert result["estimated_seconds_remaining"] == 0
    assert any("nothing left" in note for note in result["notes"])


def test_plan_prefers_the_measured_response_time(repo):
    novel, job = _seed(repo, chapters=10)
    repo.sync_job_units(job.id)
    repo.record_provider_attempt(
        "plan", "Plan", "https://chat.example.com/", ok=True, response_ms=5000
    )
    result = plan.plan_for_job(
        repo, job, config=_config(min_interval_seconds=0, daily_quota=0, cooldown_seconds=0)
    )
    assert result["seconds_per_chapter"] < 20  # 5 s response, no quota, no cooldown
    assert not any("response time is an estimate" in note for note in result["notes"])


def test_auto_resume_setting_defaults_true(repo):
    assert plan.auto_resume_enabled(repo) is True
    repo.set_setting(plan.AUTO_RESUME_SETTING, "false")
    assert plan.auto_resume_enabled(repo) is False
    repo.set_setting(plan.AUTO_RESUME_SETTING, "not-json")
    assert plan.auto_resume_enabled(repo) is True


def test_plan_counts_persisted_chats_for_today(repo):
    novel, job = _seed(repo, chapters=10)
    repo.sync_job_units(job.id)
    now = datetime.now(timezone.utc)
    repo.set_setting("summarizer.quota_date", json.dumps(now.strftime("%Y-%m-%d")))
    repo.set_setting("summarizer.chats_today", json.dumps(3))
    result = plan.plan_for_job(
        repo, job, now=now, config=_config(daily_quota=5)
    )
    assert result["quota_remaining_today"] == 0
    assert result["daily_quota"] == 0
