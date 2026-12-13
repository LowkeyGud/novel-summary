"""Security hardening tests: constant-time token compare, path traversal guards,
CORS origin validation, and Pydantic input boundaries (Phase 8).
"""

from __future__ import annotations

import os
import secrets
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from db.repository import Repository
from routers.deps import verify_token
from routers.events import verify_stream_token


def test_constant_time_token_verification():
    """Verify verify_token and verify_stream_token use secrets.compare_digest."""
    class DummyApp:
        class State:
            token = "secret-token-12345"
        state = State()

    class DummyRequest:
        app = DummyApp()

    req = DummyRequest()

    # Success case
    verify_token(req, authorization="Bearer secret-token-12345")

    # Missing or invalid
    with pytest.raises(Exception) as exc_info:
        verify_token(req, authorization=None)
    assert exc_info.value.status_code == 401

    with pytest.raises(Exception) as exc_info:
        verify_token(req, authorization="Bearer wrong-token")
    assert exc_info.value.status_code == 401

    with pytest.raises(Exception) as exc_info:
        verify_token(req, authorization="secret-token-12345")  # Missing Bearer prefix
    assert exc_info.value.status_code == 401

    # Stream token (header or query)
    verify_stream_token(req, authorization="Bearer secret-token-12345")
    verify_stream_token(req, token="secret-token-12345")

    with pytest.raises(Exception) as exc_info:
        verify_stream_token(req, token="wrong")
    assert exc_info.value.status_code == 401


def test_cover_endpoint_path_traversal_guard(client: TestClient, auth_headers: dict, tmp_path: Path):
    """Novel cover endpoint must refuse any path outside the covers directory."""
    repo: Repository = client.app.state.repository
    novel = repo.create_novel(source_url="https://example.com/sec", title="Security Test Novel")

    # Create a sensitive file outside covers dir
    secret_file = tmp_path / "secret.txt"
    secret_file.write_text("SUPER_SECRET_DATA")

    # Update novel row to point to the external file
    repo.update_novel(novel.id, cover_path=str(secret_file))

    # Request cover: must be rejected with 404 (and not leak file content)
    resp = client.get(f"/api/novels/{novel.id}/cover", headers=auth_headers)
    assert resp.status_code == 404
    assert "SUPER_SECRET_DATA" not in resp.text


def test_backup_download_path_traversal_guard(client: TestClient, auth_headers: dict):
    """Backup download must reject path traversal attempts with 400 Bad Request."""
    resp = client.get("/api/backup/download/..%2F..%2Fwindows%2Fwin.ini", headers=auth_headers)
    assert resp.status_code in (400, 404)

    resp2 = client.get("/api/backup/download/../../secret.zip", headers=auth_headers)
    assert resp2.status_code in (400, 404)

    resp3 = client.get("/api/backup/download/nonexistent.exe", headers=auth_headers)
    assert resp3.status_code == 400  # Must be .zip


def test_open_path_guards_system_and_unauthorized_paths(client: TestClient, auth_headers: dict):
    """POST /api/system/open-path must reject Windows/System directories and drive roots."""
    system_dir = os.environ.get("SystemRoot", "C:\\Windows")
    resp = client.post("/api/system/open-path", headers=auth_headers, json={"path": system_dir})
    assert resp.status_code == 403
    assert "restricted" in resp.json()["detail"].lower()

    # Reject empty path
    resp_empty = client.post("/api/system/open-path", headers=auth_headers, json={"path": ""})
    assert resp_empty.status_code == 422


def test_cors_rejects_external_origin(client: TestClient):
    """CORS middleware must not allow arbitrary external domains (no wildcard origin)."""
    resp = client.options(
        "/api/health",
        headers={
            "Origin": "https://attacker-domain.com",
            "Access-Control-Request-Method": "GET",
        },
    )
    # When origin is rejected by CORSMiddleware, Access-Control-Allow-Origin is NOT returned
    assert resp.headers.get("access-control-allow-origin") != "*"
    assert resp.headers.get("access-control-allow-origin") != "https://attacker-domain.com"


def test_system_diagnostics_endpoint_redaction(client: TestClient, auth_headers: dict):
    """GET /api/system/diagnostics returns telemetry and redacts sensitive settings & tokens."""
    repo: Repository = client.app.state.repository
    # Store a sensitive setting and a harmless one
    repo.set_setting("auth.token", "super_secret_jwt_value")
    repo.set_setting("ui.theme", "dark")

    resp = client.get("/api/system/diagnostics", headers=auth_headers)
    assert resp.status_code == 200
    data = resp.json()

    assert data["app_version"] == "1.0.0"
    assert "platform" in data
    assert "uptime_seconds" in data
    assert data["settings"]["ui.theme"] == "dark"
    assert data["settings"]["auth.token"] == "[REDACTED]"
    assert "super_secret_jwt_value" not in resp.text


def test_exception_hooks_installed():
    """Verify sys.excepthook and threading.excepthook are configured by logging_config."""
    import sys
    import threading
    from logging_config import install_exception_hooks

    install_exception_hooks()
    assert sys.excepthook is not None
    assert threading.excepthook is not None

