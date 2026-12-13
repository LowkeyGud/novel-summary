"""Tests for export folder picker & disk-info (Task 6)."""

from __future__ import annotations

from pathlib import Path
from fastapi.testclient import TestClient

from routers.deps import verify_token
from routers.system_dialog import validate_export_directory


def test_validate_export_directory_accepts_writable_dir(tmp_path: Path) -> None:
    target = tmp_path / "exports"
    resolved = validate_export_directory(str(target))
    assert resolved == target
    assert target.is_dir()


def test_validate_export_directory_rejects_traversal() -> None:
    import pytest
    with pytest.raises(ValueError, match="\\.\\."):
        validate_export_directory("C:\\temp\\..\\evil")


def test_disk_info_endpoint(auth_client: TestClient, auth_headers: dict[str, str], tmp_path: Path) -> None:
    app = auth_client.app
    app.dependency_overrides[verify_token] = lambda: None
    try:
        resp = auth_client.get(f"/api/system/disk-info?path={tmp_path}", headers=auth_headers)
        assert resp.status_code == 200
        data = resp.json()
        assert data["free_bytes"] > 0
        assert data["total_bytes"] >= data["free_bytes"]
    finally:
        app.dependency_overrides.pop(verify_token, None)
