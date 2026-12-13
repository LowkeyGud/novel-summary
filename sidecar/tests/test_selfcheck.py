"""Tests for GET /api/system/selfcheck."""

from __future__ import annotations

from fastapi.testclient import TestClient

from main import app
from routers.deps import verify_token


def test_system_selfcheck_returns_all_checks():
    app.dependency_overrides[verify_token] = lambda: None
    try:
        client = TestClient(app)
        resp = client.get("/api/system/selfcheck")
        assert resp.status_code == 200
        data = resp.json()
        ids = {c["id"] for c in data["checks"]}
        expected = {
            "browser",
            "webview2",
            "providers",
            "tts_model",
            "disk_space",
            "db_integrity",
            "fts_integrity",
            "log_folder_writable",
        }
        assert expected.issubset(ids)
        for item in data["checks"]:
            assert item["status"] in ("ok", "info", "warn", "error")
            if item["id"] == "tts_model" and item["status"] == "info":
                assert item.get("fix_action") == "settings.voice"
            assert isinstance(item["detail"], str)
    finally:
        app.dependency_overrides.pop(verify_token, None)
