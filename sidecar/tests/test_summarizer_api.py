"""Tests for the Phase 1-B summarizer API endpoints:
POST /api/jobs (real persist-only), GET /api/summarizer/limits and
GET /api/summarizer/doctor.
"""

from __future__ import annotations

from fastapi.testclient import TestClient

from tests.fake_browser import VirtualClock

AUTH = {"Authorization": "Bearer test-token"}


# ---------------------------------------------------------------------------
# POST /api/jobs — real, persist-only
# ---------------------------------------------------------------------------


def test_create_job_persists_and_stays_queued(client: TestClient, repo):
    novel = repo.create_novel("https://example.com/novel/api-job", title="API")
    response = client.post(
        "/api/jobs",
        headers=AUTH,
        json={"novel_id": novel.id, "start_chapter_index": 3, "end_chapter_index": 12},
    )
    assert response.status_code == 200
    assert response.headers.get("X-Stub") is None
    body = response.json()
    assert body["status"] == "QUEUED"
    assert body["current_phase"] is None  # runner owns this; nothing started

    stored = repo.get_job(body["id"])
    assert stored is not None
    assert stored.output_mode.value == "SUMMARY"  # default from contract


def test_create_job_range_validation_order(client: TestClient, repo):
    # 404 (unknown novel) wins over nothing — but an inverted range is 422
    # regardless (pydantic model validator runs before the handler).
    novel = repo.create_novel("https://example.com/novel/api-job2", title="API2")
    response = client.post(
        "/api/jobs",
        headers=AUTH,
        json={"novel_id": novel.id, "start_chapter_index": 5, "end_chapter_index": 2},
    )
    assert response.status_code == 422


# ---------------------------------------------------------------------------
# GET /api/summarizer/limits
# ---------------------------------------------------------------------------


def test_limits_defaults_when_no_run(client: TestClient, app):
    response = client.get("/api/summarizer/limits", headers=AUTH)
    assert response.status_code == 200
    body = response.json()
    assert body["provider_name"] == "user-custom-chat"
    assert body["url"] == "https://user-ai-site.example.com"
    assert body["daily_quota"] == 40
    assert body["chats_created_today"] == 0
    assert body["quota_remaining"] == 40
    assert body["min_interval_seconds"] == 20
    assert body["cooldown_calls"] == 8
    assert body["cooldown_seconds"] == 180
    assert body["circuit_open"] is False
    assert body["guard_active"] is True  # the endpoint instantiates the guard
    assert len(body["quota_date"]) == 10


def test_limits_reflect_guard_state(client: TestClient, app, repo):
    # Simulate a run: drive the app-level guard directly, then read /limits.
    novel = repo.create_novel("https://example.com/novel/api-limits", title="L")
    from summarizer.config import load_provider_config
    from summarizer.guard import AntiAbuseGuard

    config = load_provider_config(repo)
    guard = AntiAbuseGuard(
        config, repo, clock=VirtualClock(), wall_clock=VirtualClock(),
        sleeper=VirtualClock().virtual_sleeper(), jitter_sampler=lambda: 0.0,
    )
    guard.on_chat_created()
    guard.on_chat_created()
    guard.record_failure(_timeout_error())
    guard.record_failure(_timeout_error())
    app.state.summarizer_guard = guard
    app.state.summarizer_guard_config = config.model_dump_json()

    response = client.get("/api/summarizer/limits", headers=AUTH)
    body = response.json()
    assert body["chats_created_today"] == 2
    assert body["quota_remaining"] == 38
    assert body["consecutive_failures"] == 2


def test_limits_guard_recreated_when_config_changes(client: TestClient, app, repo):
    client.get("/api/summarizer/limits", headers=AUTH)  # creates the guard
    old = app.state.summarizer_guard
    repo.set_setting(
        "summarizer.provider",
        '{"url":"https://other-site.example.com","timing":{"min_interval_seconds":30}}',
    )
    response = client.get("/api/summarizer/limits", headers=AUTH)
    body = response.json()
    assert body["url"] == "https://other-site.example.com"
    assert body["min_interval_seconds"] == 30
    assert app.state.summarizer_guard is not old


def _timeout_error():
    from summarizer.errors import ResponseTimeoutError

    return ResponseTimeoutError("no completion signal")


def test_limits_requires_token(client: TestClient):
    assert client.get("/api/summarizer/limits").status_code == 401


# ---------------------------------------------------------------------------
# POST /api/summarizer/reset-circuit (Phase 3 — Agent C hand-off item 2)
# ---------------------------------------------------------------------------


def test_reset_circuit_endpoint(client: TestClient, app, repo):
    # No guard yet — the endpoint must answer 200 with reset=false, never
    # a 4xx: the RateLimitPanel treats ANY failure as "endpoint
    # unavailable". (main.app is module-level, so earlier limits tests in
    # this file materialized a guard on app.state — clear it explicitly.)
    app.state.summarizer_guard = None
    response = client.post("/api/summarizer/reset-circuit", headers=AUTH)
    assert response.status_code == 200
    assert response.json() == {"reset": False, "reason": "no active guard"}

    # An active guard with a tripped circuit — reset=true clears it.
    from summarizer.config import load_provider_config
    from summarizer.guard import AntiAbuseGuard

    config = load_provider_config(repo)
    guard = AntiAbuseGuard(
        config, repo, clock=VirtualClock(), wall_clock=VirtualClock(),
        sleeper=VirtualClock().virtual_sleeper(), jitter_sampler=lambda: 0.0,
    )
    for _ in range(3):  # CIRCUIT_FAILURE_THRESHOLD consecutive failures trip it
        guard.record_failure(_timeout_error())
    assert guard.circuit_open is True
    app.state.summarizer_guard = guard
    app.state.summarizer_guard_config = config.model_dump_json()

    response = client.post("/api/summarizer/reset-circuit", headers=AUTH)
    assert response.status_code == 200
    assert response.json() == {"reset": True, "reason": None}
    assert app.state.summarizer_guard.circuit_open is False
    assert app.state.summarizer_guard.circuit_reason is None


# ---------------------------------------------------------------------------
# GET /api/summarizer/doctor
# ---------------------------------------------------------------------------


def test_doctor_endpoint_serializes_report(client: TestClient, monkeypatch):
    from contracts.entities import SelectorAlternative, SelectorCheckResult

    fake_report = {
        "url": "https://user-ai-site.example.com",
        "provider_name": "user-custom-chat",
        "status": "selectors_stale",
        "message": "1 selector key(s) match nothing: input.",
        "logged_in": True,
        "checks": [
            {
                "key": "input",
                "selector": "textarea, [contenteditable='true']",
                "alternatives": [
                    {"selector": "textarea", "match_count": 0},
                    {"selector": "[contenteditable='true']", "match_count": 0},
                ],
                "matched_selector": None,
                "match_count": 0,
                "visible": False,
            }
        ],
        "screenshot_path": "C:/artifacts/doctor.png",
        "html_path": "C:/artifacts/doctor.html",
    }
    monkeypatch.setattr(
        # Round 1 lazy import: the endpoint imports the doctor function-locally
        # from its source module, so the patch lands there.
        "summarizer.selector_doctor.run_selector_doctor_sync",
        lambda config=None, repo=None: fake_report,
    )

    response = client.get("/api/summarizer/doctor", headers=AUTH)
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "selectors_stale"
    assert body["checks"][0]["key"] == "input"
    assert body["checks"][0]["alternatives"][0]["match_count"] == 0
    assert body["screenshot_path"].endswith("doctor.png")


def test_doctor_endpoint_requires_token(client: TestClient):
    assert client.get("/api/summarizer/doctor").status_code == 401


def test_doctor_accept_selectors_updates_provider(client: TestClient, repo):
    import json

    res = client.post(
        "/api/summarizer/doctor/accept",
        headers=AUTH,
        json={"selectors": {"input": "textarea.healed", "send_button": "button.healed"}},
    )
    assert res.status_code == 200
    saved = json.loads(repo.get_setting("summarizer.provider").value)
    assert saved["selectors"]["input"] == "textarea.healed"
    assert saved["selectors"]["send_button"] == "button.healed"


def test_job_steps_and_summarizer_health_endpoints(client: TestClient, repo):
    from contracts.entities import OutputMode

    novel = repo.create_novel("https://example.com/novel/steps-api", title="Steps API")
    job = repo.create_job(novel.id, 1, 3, OutputMode.SUMMARY)
    repo.append_automation_step(job.id, "open_chat", status="ok", detail="ready", chapter_index=1)
    repo.append_automation_step(job.id, "chapter_saved", status="ok", detail="saved", chapter_index=1, duration_ms=950)
    repo.record_provider_attempt("chatgpt", "ChatGPT", "https://chatgpt.com/", ok=True, response_ms=950)

    steps_res = client.get(f"/api/jobs/{job.id}/steps", headers=AUTH)
    assert steps_res.status_code == 200
    assert len(steps_res.json()["steps"]) == 2

    health_res = client.get("/api/summarizer/health", headers=AUTH)
    assert health_res.status_code == 200
    providers = health_res.json()["providers"]
    assert any(p["provider_id"] == "chatgpt" and p["success_rate"] == 1.0 for p in providers)


def test_preset_duplicate_export_import_and_failover_settings(client: TestClient, repo):
    dup = client.post(
        "/api/summarizer/presets/chatgpt/duplicate",
        headers=AUTH,
        json={"id": "chatgpt-copy", "name": "ChatGPT Copy"},
    )
    assert dup.status_code == 201
    assert any(p["id"] == "chatgpt-copy" for p in dup.json()["presets"])

    exp = client.get("/api/summarizer/presets/chatgpt-copy/export", headers=AUTH)
    assert exp.status_code == 200
    exported = exp.json()
    exported["id"] = "chatgpt-imported"
    exported["name"] = "ChatGPT Imported"

    imp = client.post(
        "/api/summarizer/presets/import",
        headers=AUTH,
        json={"profile": exported},
    )
    assert imp.status_code == 201
    assert any(p["id"] == "chatgpt-imported" for p in imp.json()["presets"])

    s1 = client.put(
        "/api/settings",
        headers=AUTH,
        json={"key": "summarizer.failover_enabled", "value": "true"},
    )
    assert s1.status_code == 200
    s2 = client.put(
        "/api/settings",
        headers=AUTH,
        json={"key": "summarizer.failover_order", "value": '["chatgpt", "duck-ai"]'},
    )
    assert s2.status_code == 200
