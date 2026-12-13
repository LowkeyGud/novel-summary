"""False-alarm endpoint + pause-evidence tests (Round 1).

The one-click "this was a false alarm, resume and ignore this pattern"
button (AI usage panel / Queue) is backed by POST /api/summarizer/false-alarm:
the matched marker lands in the provider's quota_detect.ignore_patterns and
the paused job resumes in the same call.
"""

from __future__ import annotations

import json

from summarizer.anomalies import classify_anomaly_text
from summarizer.config import load_provider_config


def test_false_alarm_endpoint_ignores_pattern_and_resumes(
    auth_client, repo, auth_headers
) -> None:
    # Seed a provider row + a PAUSED job.
    novel = repo.create_novel("https://example.com/n", title="N")
    from contracts.entities import JobStatus, OutputMode

    job = repo.create_job(novel.id, 1, 1, OutputMode.SUMMARY)
    repo.update_job_status(job.id, JobStatus.PAUSED)

    response = auth_client.post(
        "/api/summarizer/false-alarm",
        headers=auth_headers,
        json={"pattern": "slow down", "job_id": job.id},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["ignored_pattern"] == "slow down"
    assert "slow down" in body["ignore_patterns"]
    assert body["resumed"] is True

    # The ignore list persists in the provider row and reaches the engine.
    cfg = load_provider_config(repo)
    assert "slow down" in cfg.quota_detect.ignore_patterns
    # Word-boundary semantics: the pattern suppresses matching region text.
    assert classify_anomaly_text(
        "Please slow down.",
        ignore_patterns=cfg.quota_detect.ignore_patterns,
    ) is None


def test_false_alarm_endpoint_dedupes_and_caps(auth_client, auth_headers) -> None:
    for i in range(60):
        response = auth_client.post(
            "/api/summarizer/false-alarm",
            headers=auth_headers,
            json={"pattern": f"marker-{i}"},
        )
        assert response.status_code == 200
    auth_client.post(
        "/api/summarizer/false-alarm",
        headers=auth_headers,
        json={"pattern": "marker-59"},  # duplicate — no second entry
    )
    setting = repo_setting(auth_client)
    patterns = setting["quota_detect"]["ignore_patterns"]
    assert len(patterns) == 50  # capped
    assert patterns.count("marker-59") == 1  # deduped


def repo_setting(auth_client) -> dict:
    response = auth_client.get("/api/settings")
    assert response.status_code == 200
    rows = response.json()["settings"]
    row = next(r for r in rows if r["key"] == "summarizer.provider")
    return json.loads(row["value"])


def test_false_alarm_rejects_empty_pattern(auth_client, auth_headers) -> None:
    response = auth_client.post(
        "/api/summarizer/false-alarm",
        headers=auth_headers,
        json={"pattern": "   "},
    )
    assert response.status_code == 422


def test_false_alarm_requires_auth(client) -> None:
    response = client.post(
        "/api/summarizer/false-alarm",
        json={"pattern": "slow down"},
    )
    assert response.status_code == 401


def test_pause_records_limit_evidence_in_timeline(memory_db, repo) -> None:
    """_apply_pause lands matched selector + snippet + screenshot in the timeline."""
    import asyncio
    from pathlib import Path

    from summarizer.batcher import BatchRunResult, _apply_pause
    from summarizer.config import load_provider_config
    from summarizer.errors import QuotaExhaustedError
    from summarizer.guard import build_guard

    cfg = load_provider_config(None)
    guard = build_guard(cfg)
    result = BatchRunResult(chapters_total=1)
    exc = QuotaExhaustedError(
        "AI site quota reached (matched: 'slow down')",
        details={
            "matched_selector": "[role='alert']",
            "snippet": "You've reached your usage cap. Slow down...",
            "marker": "slow down",
            "screenshot_path": str(Path("artifacts") / "limit.png"),
        },
        artifact_path="artifacts/limit.png",
    )
    novel = repo.create_novel("https://example.com/n2", title="N2")
    from contracts.entities import JobStatus, OutputMode

    job = repo.create_job(novel.id, 1, 1, OutputMode.SUMMARY)
    paused = _apply_pause(
        result, exc, guard=guard, repo=repo, job_id=job.id, on_progress=None
    )
    assert paused.quota_paused is True
    assert paused.pause_code == "quota_exceeded"
    assert repo.get_job(job.id).status == JobStatus.PAUSED

    steps = repo.list_automation_steps(job.id)
    evidence = [s for s in steps if s.step == "limit_banner"]
    assert evidence, "limit_banner timeline step missing"
    assert evidence[0].screenshot_path == "artifacts/limit.png"
    assert "[role='alert']" in evidence[0].detail
    assert "usage cap" in evidence[0].detail
