"""Tests for startup DB backup (keep last 5), schema_version, and SQL migrations."""

from __future__ import annotations

import shutil
import sqlite3
from pathlib import Path

import pytest

from db.connection import SCHEMA_VERSION, backup_database, connect, init_db, run_migrations
from db.repository import Repository


def _seed_populated_v1_db(path: Path) -> None:
    """Create a full populated v1-era database (pre-summary_html, pre-v3, pre-origin)."""
    conn = sqlite3.connect(str(path))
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
        CREATE TABLE chapters (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          novel_id INTEGER NOT NULL REFERENCES novels(id),
          chapter_index INTEGER NOT NULL,
          title TEXT,
          source_url TEXT,
          raw_html_path TEXT,
          cleaned_text TEXT,
          word_count INTEGER,
          scrape_status TEXT NOT NULL DEFAULT 'PENDING',
          summary_status TEXT NOT NULL DEFAULT 'PENDING',
          summary_text TEXT,
          summarized_at TEXT,
          error_code TEXT,
          error_message TEXT,
          UNIQUE(novel_id, chapter_index)
        );
        CREATE TABLE jobs (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          novel_id INTEGER NOT NULL REFERENCES novels(id),
          start_chapter_index INTEGER NOT NULL,
          end_chapter_index INTEGER NOT NULL,
          output_mode TEXT NOT NULL,
          status TEXT NOT NULL DEFAULT 'QUEUED',
          current_chapter_index INTEGER,
          current_phase TEXT,
          error_message TEXT,
          created_at TEXT NOT NULL DEFAULT (datetime('now')),
          updated_at TEXT NOT NULL DEFAULT (datetime('now'))
        );
        CREATE TABLE exports (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          job_id INTEGER NOT NULL REFERENCES jobs(id),
          format TEXT NOT NULL,
          content_mode TEXT NOT NULL,
          file_path TEXT NOT NULL,
          created_at TEXT NOT NULL DEFAULT (datetime('now'))
        );
        CREATE TABLE glossary (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          novel_id INTEGER NOT NULL REFERENCES novels(id),
          term TEXT NOT NULL,
          definition TEXT,
          term_type TEXT,
          first_seen_chapter INTEGER,
          updated_at TEXT NOT NULL DEFAULT (datetime('now')),
          UNIQUE(novel_id, term)
        );
        CREATE TABLE job_logs (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          job_id INTEGER NOT NULL REFERENCES jobs(id),
          level TEXT NOT NULL,
          message TEXT NOT NULL,
          chapter_index INTEGER,
          created_at TEXT NOT NULL DEFAULT (datetime('now'))
        );
        CREATE TABLE settings (
          key TEXT PRIMARY KEY,
          value TEXT NOT NULL
        );
        CREATE TABLE reading_progress (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          novel_id INTEGER NOT NULL REFERENCES novels(id),
          chapter_index INTEGER NOT NULL,
          position REAL DEFAULT 0,
          updated_at TEXT NOT NULL DEFAULT (datetime('now')),
          UNIQUE(novel_id, chapter_index)
        );
        CREATE VIRTUAL TABLE chapters_fts USING fts5(
          title, summary_text, cleaned_text,
          content='chapters', content_rowid='id'
        );
        CREATE TRIGGER chapters_fts_ai AFTER INSERT ON chapters BEGIN
          INSERT INTO chapters_fts(rowid, title, summary_text, cleaned_text)
          VALUES (new.id, new.title, new.summary_text, new.cleaned_text);
        END;

        INSERT INTO novels (id, title, author, source_url)
          VALUES (1, 'Chronicles of Migration', 'Archivist', 'https://example.com/novel/1');
        INSERT INTO chapters (id, novel_id, chapter_index, title, cleaned_text, scrape_status, summary_status, summary_text)
          VALUES
            (1, 1, 1, 'Ch 1', 'First chapter original text about dawn.', 'SCRAPED', 'SUMMARIZED', 'First chapter summary.'),
            (2, 1, 2, 'Ch 2', 'Second chapter original text about dusk.', 'SCRAPED', 'PENDING', NULL);
        INSERT INTO jobs (id, novel_id, start_chapter_index, end_chapter_index, output_mode, status)
          VALUES (1, 1, 1, 2, 'BOTH', 'DONE');
        INSERT INTO exports (id, job_id, format, content_mode, file_path)
          VALUES (1, 1, 'EPUB', 'SUMMARY', 'C:/exports/chronicles.epub');
        INSERT INTO glossary (id, novel_id, term, definition, term_type, first_seen_chapter)
          VALUES (1, 1, 'Dawn Seal', 'Ancient magistrate badge', 'item', 1);
        INSERT INTO job_logs (id, job_id, level, message, chapter_index)
          VALUES (1, 1, 'info', 'completed', 2);
        INSERT INTO settings (key, value)
          VALUES ('ui.theme', '"dark"');
        INSERT INTO reading_progress (id, novel_id, chapter_index, position)
          VALUES (1, 1, 1, 0.75);
        PRAGMA user_version = 1;
        """
    )
    conn.commit()
    conn.close()


def test_upgrade_populated_old_schema_db_copy_preserves_all_data(tmp_path: Path) -> None:
    seed_db = tmp_path / "seed_v1.db"
    _seed_populated_v1_db(seed_db)

    # Upgrade a COPY of the populated DB (never mutating the seed fixture).
    work_dir = tmp_path / "live"
    work_dir.mkdir()
    live_db = work_dir / "novel-summary.db"
    shutil.copy2(seed_db, live_db)

    init_db(live_db)

    # Pre-migration backup was created and holds the v1 pre-upgrade data.
    backups = list((work_dir / "backups").glob("novel-summary-*.db"))
    assert len(backups) == 1
    b_conn = sqlite3.connect(str(backups[0]))
    assert int(b_conn.execute("PRAGMA user_version").fetchone()[0]) == 1
    assert b_conn.execute("SELECT title FROM novels WHERE id = 1").fetchone()[0] == "Chronicles of Migration"
    b_conn.close()

    # Upgraded DB has schema_version rows 1..10 + all preserved data.
    conn = connect(live_db)
    try:
        assert int(conn.execute("PRAGMA user_version").fetchone()[0]) == SCHEMA_VERSION == 10
        versions = conn.execute(
            "SELECT version, name, checksum FROM schema_version ORDER BY version"
        ).fetchall()
        assert [row["version"] for row in versions] == [1, 2, 3, 4, 5, 6, 7, 8, 9, 10]
        assert versions[-1]["name"] == "0010_phase6_library_search.sql"
        assert all(len(row["checksum"]) == 64 for row in versions)
    finally:
        conn.close()

    repo = Repository(live_db)
    novel = repo.get_novel(1)
    assert novel is not None and novel.title == "Chronicles of Migration"
    novels_with_progress = repo.list_novels()
    assert novels_with_progress[0].new_chapters_count == 0
    assert novels_with_progress[0].last_checked_at is None
    chapters = repo.get_chapters(1)
    assert len(chapters) == 2
    assert chapters[0].summary_text == "First chapter summary."
    assert chapters[0].summary_html is None
    assert chapters[0].volume is None
    assert chapters[0].toc_changed is False
    assert chapters[0].quality_flag is None
    job = repo.get_job(1)
    assert job is not None and job.origin == "job"
    assert len(repo.list_exports(1)) == 1
    assert len(repo.get_glossary(1)) == 1
    assert len(repo.list_job_logs(1)) == 1
    assert repo.get_setting("ui.theme").value == '"dark"'
    progress = repo.list_reading_progress(1)
    assert len(progress) == 1 and progress[0].position == 0.75 and progress[0].reading_mode == "summary"
    assert len(repo.search_chapters("dawn")) >= 1

    # Re-running init_db is idempotent.
    init_db(live_db)
    conn = connect(live_db)
    try:
        count = conn.execute("SELECT COUNT(*) FROM schema_version").fetchone()[0]
        assert count == 10
    finally:
        conn.close()

    # v7 observability tables work cleanly via Repository.
    step = repo.append_automation_step(1, "open_chat", status="ok", detail="ready", chapter_index=1, provider_id="chatgpt")
    assert step is not None and step.step == "open_chat"
    assert len(repo.list_automation_steps(1)) == 1
    health = repo.record_provider_attempt("chatgpt", "ChatGPT", "https://chatgpt.com/", ok=True, response_ms=1200)
    assert health is not None and health.success_rate == 1.0 and health.avg_response_ms == 1200
    assert repo.delete_novel(1).novel_id == 1  # cascades cleanly including automation_steps


def test_backup_database_keeps_last_five_on_repeated_startups(tmp_path: Path) -> None:
    db_file = tmp_path / "novel-summary.db"
    init_db(db_file)  # fresh file -> no backup yet
    assert not (tmp_path / "backups").exists()

    # Simulate 7 subsequent startups.
    for i in range(7):
        created = backup_database(db_file, keep=5)
        assert created is not None and created.is_file()

    backups = sorted((tmp_path / "backups").glob("novel-summary-*.db"))
    assert len(backups) == 5


def test_forward_only_numbered_sql_runner_and_downgrade_guard(tmp_path: Path) -> None:
    db_file = tmp_path / "app.db"
    init_db(db_file)

    mig_dir = tmp_path / "migrations"
    mig_dir.mkdir()
    (mig_dir / "0011_add_audit_notes.sql").write_text(
        "CREATE TABLE audit_notes (id INTEGER PRIMARY KEY, body TEXT NOT NULL);\n"
        "INSERT INTO audit_notes (body) VALUES ('migrated');\n",
        encoding="utf-8",
    )

    conn = connect(db_file)
    try:
        new_ver = run_migrations(conn, migrations_dir=mig_dir)
        assert new_ver == 11
        rows = conn.execute("SELECT body FROM audit_notes").fetchall()
        assert [r["body"] for r in rows] == ["migrated"]
        recorded = conn.execute("SELECT name FROM schema_version WHERE version = 11").fetchone()
        assert recorded is not None and recorded["name"] == "0011_add_audit_notes.sql"

        # Running again is a no-op (never re-inserts 'migrated').
        assert run_migrations(conn, migrations_dir=mig_dir) == 11
        assert conn.execute("SELECT COUNT(*) FROM audit_notes").fetchone()[0] == 1

        # Opening with a build that only supports <= 10 raises RuntimeError.
        with pytest.raises(RuntimeError, match="newer schema version"):
            run_migrations(conn, migrations_dir=mig_dir, max_supported_version=10)
    finally:
        conn.close()
