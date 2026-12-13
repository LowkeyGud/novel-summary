"""Tests verifying the shared Phase 0 test harness fixtures."""

from __future__ import annotations

import os
from pathlib import Path


def test_temp_data_dir_sets_env_and_creates_directory(temp_data_dir: Path) -> None:
    assert temp_data_dir.is_dir()
    assert os.environ["NOVEL_SUMMARY_DATA_DIR"] == str(temp_data_dir)


def test_memory_db_has_schema_and_seeded_settings(memory_db) -> None:
    row = memory_db.execute(
        "SELECT value FROM settings WHERE key = 'summarizer.provider'"
    ).fetchone()
    assert row is not None
    assert "user-custom-chat" in row["value"]


def test_auth_client_authenticates_while_bare_client_gets_401(client, auth_client, auth_headers) -> None:
    assert auth_headers["Authorization"].startswith("Bearer ")
    assert client.get("/api/novels").status_code == 401
    res = auth_client.get("/api/novels")
    assert res.status_code == 200
    assert res.json() == {"novels": []}
