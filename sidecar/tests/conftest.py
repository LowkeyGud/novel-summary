"""Pytest bootstrap + shared fixtures for the sidecar test suite.

sys.path handling: this suite must pass both as
``python -m pytest sidecar/tests -q`` (from the repo root) and as
``python -m pytest -q`` (from sidecar/). Path insertion below is computed
from ``__file__`` so it works regardless of the caller's cwd:

* repo root  -> lets ``contracts.entities`` resolve (namespace package)
* sidecar/   -> lets ``db.*``, ``routers.*`` and ``import main`` resolve
"""

from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

SIDECAR_DIR = Path(__file__).resolve().parent.parent          # .../sidecar
REPO_ROOT = SIDECAR_DIR.parent                                # repo root

for _p in (str(REPO_ROOT), str(SIDECAR_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

TEST_TOKEN = "test-token"


@pytest.fixture()
def temp_data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Isolated NOVEL_SUMMARY_DATA_DIR per test."""
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("NOVEL_SUMMARY_DATA_DIR", str(data_dir))
    return data_dir


@pytest.fixture()
def memory_db():
    """In-memory SQLite connection initialized with the frozen schema."""
    from db.connection import get_schema_path

    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    conn.executescript(get_schema_path().read_text(encoding="utf-8"))
    try:
        yield conn
    finally:
        conn.close()


@pytest.fixture()
def db_path(tmp_path: Path) -> Path:
    """Fresh database file with the frozen schema applied."""
    from db.connection import init_db

    path = tmp_path / "test.db"
    init_db(path)
    return path


@pytest.fixture()
def repo(db_path: Path):
    from db.repository import Repository

    return Repository(db_path)


@pytest.fixture()
def app(repo, db_path: Path):
    """The real FastAPI app object from sidecar/main.py, wired for tests.

    ``import main`` triggers sidecar/main.py's module-level imports (which
    also add the repo root to sys.path); the app object itself is created at
    module import time, so no server/threading machinery runs.
    """
    import main

    main.app.state.token = TEST_TOKEN
    main.app.state.repository = repo
    main.app.state.db_path = db_path
    # NOTE: main.app.state.server is intentionally left unset here so the
    # POST /api/shutdown "server absent" path stays covered by tests.
    return main.app


@pytest.fixture()
def auth_headers() -> dict[str, str]:
    """Bearer auth headers matching the test FastAPI app token."""
    return {"Authorization": f"Bearer {TEST_TOKEN}"}


@pytest.fixture()
def client(app) -> TestClient:
    return TestClient(app)


@pytest.fixture()
def auth_client(app, auth_headers: dict[str, str]) -> TestClient:
    """TestClient pre-configured with the sidecar bearer token."""
    tc = TestClient(app)
    tc.headers.update(auth_headers)
    return tc


@pytest.fixture()
def fake_sites_server():
    """Local HTTP server serving the fake AI chat and fake novel sites."""
    from tests.fake_sites_server import FakeSitesServer

    with FakeSitesServer() as server:
        yield server
