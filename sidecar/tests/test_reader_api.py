"""HTTP + migration tests for the reader feature routes (v3, additive).

Covers the three reader data groups over the wire (the real app from
``sidecar/main.py``): original chapter content, per-mode reading progress,
and bookmark/highlight/note CRUD — plus the v2→v3 database migration that
rebuilds ``reading_progress`` with the per-mode unique key and creates
``reader_annotations`` while preserving existing rows.
"""

from __future__ import annotations

import sqlite3

from fastapi.testclient import TestClient

AUTH = {"Authorization": "Bearer test-token"}

SUMMARY_TEXT = (
    "The protagonist travels north, trades at the river ford and follows "
    "shrine markings toward the magistrate's estate."
)

CHAPTER_TEXT = (
    "Chapter one of the ledger begins at dawn. The hero walked north through "
    "the valley of stone markers, crossed the river at the old ford, and "
    "traded bread for gossip about the mountain pass. Numbers scribbled on "
    "the shrine wall pointed toward the estate of the grain magistrate."
)


def _seed_novel(repo, *, scraped: bool = True, summarized: bool = True):
    novel = repo.create_novel("https://example.com/novel/reader", title="Reader Tales")
    repo.upsert_chapter(
        repo.list_novels()[0].id if False else novel.id,
        1,
        title="The Ford",
        cleaned_text=CHAPTER_TEXT if scraped else None,
        word_count=len(CHAPTER_TEXT.split()) if scraped else None,
    )
    if summarized:
        repo.update_chapter_summary(novel.id, 1, SUMMARY_TEXT)
    return novel


# ---------------------------------------------------------------------------
# Chapter content — the Original pane
# ---------------------------------------------------------------------------


def test_chapter_content_returns_cleaned_text(client: TestClient, repo):
    novel = _seed_novel(repo)
    response = client.get(f"/api/chapters/{novel.id}/1", headers=AUTH)
    assert response.status_code == 200
    body = response.json()
    assert body["novel_id"] == novel.id
    assert body["chapter_index"] == 1
    assert body["title"] == "The Ford"
    assert body["text"].startswith("Chapter one of the ledger")
    assert body["word_count"] > 0


def test_chapter_content_404_for_missing_chapter(client: TestClient, repo):
    novel = _seed_novel(repo)
    response = client.get(f"/api/chapters/{novel.id}/99", headers=AUTH)
    assert response.status_code == 404


def test_chapter_content_404_when_not_scraped(client: TestClient, repo):
    novel = _seed_novel(repo, scraped=False)
    response = client.get(f"/api/chapters/{novel.id}/1", headers=AUTH)
    assert response.status_code == 404


def test_chapter_content_requires_token(client: TestClient, repo):
    novel = _seed_novel(repo)
    response = client.get(f"/api/chapters/{novel.id}/1")
    assert response.status_code == 401


# ---------------------------------------------------------------------------
# Reading progress — independent per (chapter, reading mode)
# ---------------------------------------------------------------------------


def test_progress_upsert_and_list_round_trip(client: TestClient, repo):
    novel = _seed_novel(repo)
    put = client.put(
        f"/api/reader/progress/{novel.id}",
        json={"chapter_index": 1, "position": 0.42, "reading_mode": "summary"},
        headers=AUTH,
    )
    assert put.status_code == 200
    body = put.json()
    assert body["last"]["chapter_index"] == 1
    assert body["last"]["reading_mode"] == "summary"
    assert abs(body["last"]["position"] - 0.42) < 1e-6

    # The original pane stores an INDEPENDENT position for the same chapter.
    put2 = client.put(
        f"/api/reader/progress/{novel.id}",
        json={"chapter_index": 1, "position": 0.9, "reading_mode": "original"},
        headers=AUTH,
    )
    positions = put2.json()["positions"]
    modes = {(p["chapter_index"], p["reading_mode"]): p["position"] for p in positions}
    assert abs(modes[(1, "summary")] - 0.42) < 1e-6
    assert abs(modes[(1, "original")] - 0.9) < 1e-6

    # Re-putting the same (chapter, mode) UPDATES the row — no duplicates.
    client.put(
        f"/api/reader/progress/{novel.id}",
        json={"chapter_index": 1, "position": 0.55, "reading_mode": "summary"},
        headers=AUTH,
    )
    final = client.get(f"/api/reader/progress/{novel.id}", headers=AUTH).json()
    summary_rows = [p for p in final["positions"] if p["reading_mode"] == "summary"]
    assert len(summary_rows) == 1
    assert abs(summary_rows[0]["position"] - 0.55) < 1e-6


def test_progress_clamps_out_of_range_positions(client: TestClient, repo):
    novel = _seed_novel(repo)
    client.put(
        f"/api/reader/progress/{novel.id}",
        json={"chapter_index": 1, "position": 7.5},
        headers=AUTH,
    )
    body = client.get(f"/api/reader/progress/{novel.id}", headers=AUTH).json()
    assert body["positions"][0]["position"] == 1.0


def test_progress_empty_list_for_fresh_novel(client: TestClient, repo):
    novel = _seed_novel(repo)
    body = client.get(f"/api/reader/progress/{novel.id}", headers=AUTH).json()
    assert body["positions"] == []
    assert body["last"] is None


# ---------------------------------------------------------------------------
# Annotations — bookmarks / highlights / notes CRUD
# ---------------------------------------------------------------------------


def test_highlight_round_trip(client: TestClient, repo):
    novel = _seed_novel(repo)
    created = client.post(
        "/api/reader/annotations",
        json={
            "novel_id": novel.id,
            "chapter_index": 1,
            "kind": "highlight",
            "mode": "summary",
            "color": "yellow",
            "start_offset": 12,
            "end_offset": 48,
            "excerpt": SUMMARY_TEXT[12:48],
        },
        headers=AUTH,
    )
    assert created.status_code == 201
    body = created.json()
    assert body["kind"] == "highlight"
    assert body["color"] == "yellow"
    annotation_id = body["id"]

    listed = client.get(
        f"/api/reader/annotations", params={"novel_id": novel.id}, headers=AUTH
    ).json()
    assert [a["id"] for a in listed["annotations"]] == [annotation_id]

    # Edit the color, then delete — delete twice is a no-op ack.
    recolored = client.put(
        f"/api/reader/annotations/{annotation_id}",
        json={"color": "pink"},
        headers=AUTH,
    )
    assert recolored.json()["color"] == "pink"
    assert client.delete(f"/api/reader/annotations/{annotation_id}", headers=AUTH).json()[
        "deleted"
    ] is True
    assert (
        client.delete(f"/api/reader/annotations/{annotation_id}", headers=AUTH).json()["deleted"]
        is False
    )
    assert client.get("/api/reader/annotations", params={"novel_id": novel.id}, headers=AUTH).json()[
        "annotations"
    ] == []


def test_bookmark_and_chapter_note_round_trip(client: TestClient, repo):
    novel = _seed_novel(repo)
    bookmark = client.post(
        "/api/reader/annotations",
        json={
            "novel_id": novel.id,
            "chapter_index": 1,
            "kind": "bookmark",
            "mode": "original",
            "position": 0.75,
            "note": "the ford scene",
        },
        headers=AUTH,
    )
    assert bookmark.status_code == 201
    note = client.post(
        "/api/reader/annotations",
        json={
            "novel_id": novel.id,
            "chapter_index": 1,
            "kind": "note",
            "mode": "original",
            "note": "Who is the grain magistrate?",
        },
        headers=AUTH,
    )
    assert note.status_code == 201
    listed = client.get("/api/reader/annotations", params={"novel_id": novel.id}, headers=AUTH)
    kinds = sorted(a["kind"] for a in listed.json()["annotations"])
    assert kinds == ["bookmark", "note"]


def test_highlight_requires_offsets(client: TestClient, repo):
    novel = _seed_novel(repo)
    response = client.post(
        "/api/reader/annotations",
        json={"novel_id": novel.id, "chapter_index": 1, "kind": "highlight"},
        headers=AUTH,
    )
    assert response.status_code == 422


def test_annotation_unknown_chapter_404(client: TestClient, repo):
    novel = _seed_novel(repo)
    response = client.post(
        "/api/reader/annotations",
        json={"novel_id": novel.id, "chapter_index": 77, "kind": "bookmark"},
        headers=AUTH,
    )
    assert response.status_code == 404


def test_update_unknown_annotation_404(client: TestClient, repo):
    response = client.put("/api/reader/annotations/4242", json={"note": "x"}, headers=AUTH)
    assert response.status_code == 404


def test_delete_novel_cascade_includes_annotations(client: TestClient, repo):
    novel = _seed_novel(repo)
    client.post(
        "/api/reader/annotations",
        json={"novel_id": novel.id, "chapter_index": 1, "kind": "bookmark", "position": 0.1},
        headers=AUTH,
    )
    from db.repository import Repository

    report: Repository = repo.delete_novel(novel.id)
    assert report.reader_annotations == 1


# ---------------------------------------------------------------------------
# v2 -> v3 migration — reading_progress rebuild + annotations table
# ---------------------------------------------------------------------------


def test_migration_v2_to_v3_preserves_progress_rows(tmp_path):
    from db.connection import MIGRATIONS, init_db

    db = tmp_path / "v2.db"
    conn = sqlite3.connect(str(db))
    # Build the OLD v2 shape by hand and stamp user_version = 2.
    conn.executescript(
        """
        CREATE TABLE novels (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          title TEXT NOT NULL,
          author TEXT,
          source_url TEXT NOT NULL UNIQUE,
          cover_path TEXT,
          language TEXT DEFAULT 'en',
          created_at TEXT NOT NULL DEFAULT (datetime('now')),
          updated_at TEXT NOT NULL DEFAULT (datetime('now'))
        );
        CREATE TABLE reading_progress (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          novel_id INTEGER NOT NULL REFERENCES novels(id),
          chapter_index INTEGER NOT NULL,
          position REAL DEFAULT 0,
          updated_at TEXT NOT NULL DEFAULT (datetime('now')),
          UNIQUE(novel_id, chapter_index)
        );
        INSERT INTO novels (title, source_url) VALUES ('Legacy', 'https://example.com/legacy');
        INSERT INTO reading_progress (novel_id, chapter_index, position)
          VALUES (1, 3, 0.64);
        PRAGMA user_version = 2;
        """
    )
    conn.commit()
    conn.close()

    init_db(db)  # migrates 2 -> current

    from db.connection import SCHEMA_VERSION

    conn = sqlite3.connect(str(db))
    version = int(conn.execute("PRAGMA user_version").fetchone()[0])
    columns = {row[1] for row in conn.execute("PRAGMA table_info(reading_progress)").fetchall()}
    # v4 also lands in this same run (reader v4: jobs.origin).
    job_columns = {row[1] for row in conn.execute("PRAGMA table_info(jobs)").fetchall()}
    rows = conn.execute("SELECT novel_id, chapter_index, position, reading_mode FROM reading_progress").fetchall()
    annotations_table = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name='reader_annotations'"
    ).fetchone()
    conn.close()

    assert version == SCHEMA_VERSION == 10
    assert "reading_mode" in columns
    # This hand-built v2 fixture has no jobs table, so the v4 step is a
    # documented no-op here (the fresh-database test covers the column).
    assert job_columns == set()
    assert rows == [(1, 3, 0.64, "summary")]  # old row preserved as summary-pane
    assert annotations_table is not None


def test_migration_registry_runs_v3_step():
    from db.connection import MIGRATIONS

    assert 2 in MIGRATIONS and len(MIGRATIONS[2]) > 0


def test_fresh_database_gets_v3_schema(tmp_path):
    from db.connection import init_db

    db = tmp_path / "fresh.db"
    init_db(db)
    from db.connection import SCHEMA_VERSION

    conn = sqlite3.connect(str(db))
    version = int(conn.execute("PRAGMA user_version").fetchone()[0])
    job_columns = {row[1] for row in conn.execute("PRAGMA table_info(jobs)").fetchall()}
    annotations = conn.execute(
        "SELECT count(*) FROM sqlite_master WHERE type='table' AND name='reader_annotations'"
    ).fetchone()[0]
    # The v3 unique key: a duplicate (novel, chapter, mode) insert must fail.
    conn.execute("INSERT INTO novels (title, source_url) VALUES ('U', 'https://example.com/u')")
    conn.execute(
        "INSERT INTO reading_progress (novel_id, chapter_index, position, reading_mode)"
        " VALUES (1, 1, 0.1, 'summary')"
    )
    duplicate_failed = False
    try:
        conn.execute(
            "INSERT INTO reading_progress (novel_id, chapter_index, position, reading_mode)"
            " VALUES (1, 1, 0.2, 'summary')"
        )
    except sqlite3.IntegrityError:
        duplicate_failed = True
    # ... while the other pane's position for the same chapter is fine.
    conn.execute(
        "INSERT INTO reading_progress (novel_id, chapter_index, position, reading_mode)"
        " VALUES (1, 1, 0.3, 'original')"
    )
    conn.close()
    assert version == SCHEMA_VERSION == 10
    assert "origin" in job_columns  # a fresh DB gets the additive v4 column
    assert annotations == 1
    assert duplicate_failed
