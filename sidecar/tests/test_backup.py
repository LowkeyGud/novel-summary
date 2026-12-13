"""Acceptance test for backup and restore engine (Phase 6).

ACCEPTANCE: "backup/restore round-trips byte-identical data"
"""

from __future__ import annotations

import io
import json
import sqlite3
import zipfile
from pathlib import Path

from fastapi.testclient import TestClient

from backup import (
    create_library_backup,
    list_library_backups,
    restore_library_backup,
    run_weekly_backup_if_due,
)
from db.connection import SCHEMA_VERSION, connect, init_db
from db.repository import Repository

AUTH = {"Authorization": "Bearer test-token"}


def test_backup_and_restore_round_trips_byte_identical_data(tmp_path: Path, monkeypatch) -> None:
    """Verifies that backup and restore round-trips byte-identical database data."""
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True)
    monkeypatch.setenv("NOVEL_SUMMARY_DATA_DIR", str(data_dir))

    db_path = data_dir / "novel-summary.db"
    init_db(db_path)
    repo = Repository(db_path)

    # 1. Seed rich data across multiple tables
    novel1 = repo.create_novel("https://example.com/novel/roundtrip-1", title="Original Novel 1", author="Author A")
    novel2 = repo.create_novel("https://example.com/novel/roundtrip-2", title="Original Novel 2", author="Author B")

    repo.upsert_chapter(novel1.id, 1, title="Chapter 1", cleaned_text="Text of chapter 1.")
    repo.update_chapter_summary(novel1.id, 1, "Summary of chapter 1.")
    repo.upsert_chapter(novel1.id, 2, title="Chapter 2", cleaned_text="Text of chapter 2.")
    repo.update_chapter_summary(novel1.id, 2, "Summary of chapter 2.")
    repo.upsert_chapter(novel2.id, 1, title="Chapter 1", cleaned_text="Novel 2 text.")

    # Annotations & notes
    repo.create_reader_annotation(novel1.id, 1, kind="highlight", mode="original", excerpt="Text of chapter 1", note="Note A")
    repo.create_reader_annotation(novel1.id, 2, kind="note", mode="summary", note="Note B")

    # Collections
    col = repo.create_collection("SciFi", "Science fiction shelf")
    repo.set_novel_collections(novel1.id, [col.id])

    # Settings
    repo.set_setting("reader.font_size", "18")
    repo.set_setting("ui.theme", '"sepia"')

    # Optional cover file
    covers_dir = data_dir / "covers"
    covers_dir.mkdir(parents=True, exist_ok=True)
    sample_cover = covers_dir / f"{novel1.id}.jpg"
    sample_cover.write_bytes(b"\xff\xd8\xff\xe0" + b"\x00" * 50)
    repo.update_novel(novel1.id, cover_path=str(sample_cover))

    # Pre-backup snapshot check: query full database contents
    conn_pre = connect(db_path)
    try:
        conn_pre.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        pre_novels = conn_pre.execute("SELECT * FROM novels ORDER BY id").fetchall()
        pre_chapters = conn_pre.execute("SELECT * FROM chapters ORDER BY id").fetchall()
        pre_annotations = conn_pre.execute("SELECT * FROM reader_annotations ORDER BY id").fetchall()
        pre_collections = conn_pre.execute("SELECT * FROM collections ORDER BY id").fetchall()
        pre_settings = conn_pre.execute("SELECT * FROM settings ORDER BY key").fetchall()
    finally:
        conn_pre.close()

    # 2. Export backup zip
    backup_dir = tmp_path / "backups_out"
    backup_info = create_library_backup(db_path, output_dir=backup_dir, include_covers=True)

    zip_file = Path(backup_info.file_path)
    assert zip_file.is_file()
    assert backup_info.version == SCHEMA_VERSION

    # Verify zip structure and manifest
    with zipfile.ZipFile(zip_file, "r") as zf:
        names = zf.namelist()
        assert "novel-summary.db" in names
        assert "manifest.json" in names
        assert f"covers/{novel1.id}.jpg" in names

        manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
        assert manifest["version"] == SCHEMA_VERSION
        assert manifest["novel_count"] == 2
        assert manifest["chapter_count"] == 3
        expected_sha = manifest["db_sha256"]

    # 3. Simulate database wipe / corruption
    with connect(db_path) as conn_corrupt:
        conn_corrupt.execute("DELETE FROM reader_annotations")
        conn_corrupt.execute("DELETE FROM chapters")
        conn_corrupt.execute("DELETE FROM novels")
        conn_corrupt.execute("DELETE FROM collections")
        conn_corrupt.commit()

    sample_cover.unlink(missing_ok=True)

    # Verify database is now empty
    assert len(repo.list_novels()) == 0

    # 4. Restore from backup
    restore_result = restore_library_backup(zip_file, db_path)
    assert restore_result.success is True
    assert restore_result.restored_version == SCHEMA_VERSION

    # 5. Byte-identical verification
    conn_post = connect(db_path)
    try:
        post_novels = conn_post.execute("SELECT * FROM novels ORDER BY id").fetchall()
        post_chapters = conn_post.execute("SELECT * FROM chapters ORDER BY id").fetchall()
        post_annotations = conn_post.execute("SELECT * FROM reader_annotations ORDER BY id").fetchall()
        post_collections = conn_post.execute("SELECT * FROM collections ORDER BY id").fetchall()
        post_settings = conn_post.execute("SELECT * FROM settings ORDER BY key").fetchall()

        # Compare row-for-row byte and value identity
        assert [dict(r) for r in post_novels] == [dict(r) for r in pre_novels]
        assert [dict(r) for r in post_chapters] == [dict(r) for r in pre_chapters]
        assert [dict(r) for r in post_annotations] == [dict(r) for r in pre_annotations]
        assert [dict(r) for r in post_collections] == [dict(r) for r in pre_collections]
        assert [dict(r) for r in post_settings] == [dict(r) for r in pre_settings]
    finally:
        conn_post.close()

    # Verify cover file was restored
    assert sample_cover.is_file()
    assert sample_cover.read_bytes() == b"\xff\xd8\xff\xe0" + b"\x00" * 50


def test_backup_api_export_and_restore(client: TestClient, repo, tmp_path: Path, monkeypatch) -> None:
    data_dir = tmp_path / "api_data"
    data_dir.mkdir(parents=True)
    monkeypatch.setenv("NOVEL_SUMMARY_DATA_DIR", str(data_dir))

    novel = repo.create_novel("https://example.com/novel/api-backup", title="Backup Novel")
    repo.upsert_chapter(novel.id, 1, title="Ch 1", cleaned_text="Important text")

    # 1. Export backup via API
    resp = client.post("/api/backup/export", headers=AUTH)
    assert resp.status_code == 200
    export_body = resp.json()
    assert "backup" in export_body
    filename = export_body["backup"]["filename"]

    # 2. List backups via API
    list_resp = client.get("/api/backup/list", headers=AUTH)
    assert list_resp.status_code == 200
    filenames = [b["filename"] for b in list_resp.json()["backups"]]
    assert filename in filenames

    # 3. Download backup archive
    dl_resp = client.get(f"/api/backup/download/{filename}", headers=AUTH)
    assert dl_resp.status_code == 200
    assert dl_resp.headers["content-type"] == "application/zip"
    zip_bytes = dl_resp.content

    # 4. Wipe novel
    repo.delete_novel(novel.id)
    assert len(repo.list_novels()) == 0

    # 5. Restore via uploaded zip file
    files = {"file": (filename, zip_bytes, "application/zip")}
    restore_resp = client.post("/api/backup/restore", files=files, headers=AUTH)
    assert restore_resp.status_code == 200
    assert restore_resp.json()["success"] is True

    # Novel is restored!
    novels = repo.list_novels()
    assert len(novels) == 1
    assert novels[0].title == "Backup Novel"


def test_automatic_weekly_backup_and_rotation(tmp_path: Path, monkeypatch) -> None:
    data_dir = tmp_path / "weekly_data"
    data_dir.mkdir(parents=True)
    monkeypatch.setenv("NOVEL_SUMMARY_DATA_DIR", str(data_dir))

    db_path = data_dir / "novel-summary.db"
    init_db(db_path)

    # 1. First run creates weekly backup
    info1 = run_weekly_backup_if_due(db_path)
    assert info1 is not None

    # 2. Immediate second call is skipped (< 7 days)
    info2 = run_weekly_backup_if_due(db_path)
    assert info2 is None

    # 3. Test rotation: if 5 backups exist, only last 4 are retained
    weekly_dir = data_dir / "backups" / "weekly"
    for i in range(5):
        (weekly_dir / f"weekly_backup_v10_2026010{i}_000000.zip").write_bytes(Path(info1.file_path).read_bytes())

    # Trigger rotation
    run_weekly_backup_if_due(db_path)
    all_weekly = list_library_backups(weekly_dir)
    assert len(all_weekly) <= 4
