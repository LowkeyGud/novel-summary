"""Library backup and restore engine (Phase 6).

Handles:
1. One-click export of the entire library (DB + settings + covers) as a single
   timestamped .zip archive containing novel-summary.db, manifest.json, and covers.
2. Safe atomic restore from a backup zip, validating manifest and db checksums.
3. Automatic weekly backup creation and rotation (keeping last 4 weekly backups).
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Optional

from contracts.entities import BackupInfo, BackupRestoreResponse
from db.connection import SCHEMA_VERSION, connect
from logging_config import get_logger

logger = get_logger("sidecar.backup")


def _get_data_dir() -> Path:
    override = os.environ.get("NOVEL_SUMMARY_DATA_DIR")
    if override:
        return Path(override)
    appdata = os.environ.get("APPDATA")
    base = Path(appdata) if appdata else Path.home() / ".novel-summary"
    return base / "NovelSummary"


def get_backup_dir() -> Path:
    bdir = _get_data_dir() / "backups" / "library"
    bdir.mkdir(parents=True, exist_ok=True)
    return bdir


def get_weekly_backup_dir() -> Path:
    wdir = _get_data_dir() / "backups" / "weekly"
    wdir.mkdir(parents=True, exist_ok=True)
    return wdir


def _compute_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()


def create_library_backup(
    db_path: Path,
    output_dir: Optional[Path] = None,
    include_covers: bool = True,
    prefix: str = "novel_summary_backup",
) -> BackupInfo:
    """Creates a consistent backup zip containing the database, manifest, and covers.

    Uses WAL checkpoint / online backup so data is completely consistent even
    while connections are open.
    """
    dest_dir = output_dir or get_backup_dir()
    dest_dir.mkdir(parents=True, exist_ok=True)

    now = datetime.now(timezone.utc)
    ts_str = now.strftime("%Y%m%d_%H%M%S")
    zip_filename = f"{prefix}_v{SCHEMA_VERSION}_{ts_str}.zip"
    zip_path = dest_dir / zip_filename

    # Step 1: Create a consistent SQLite snapshot file via SQLite backup API
    temp_db_path = dest_dir / f"snapshot_{ts_str}_{os.getpid()}.db"
    src_conn = connect(db_path)
    try:
        # Checkpoint WAL first to flush all commits
        try:
            src_conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        except sqlite3.Error:
            pass
        dst_conn = sqlite3.connect(str(temp_db_path))
        try:
            src_conn.backup(dst_conn)
            dst_conn.commit()
        finally:
            dst_conn.close()

        # Query stats for manifest
        novel_count = src_conn.execute("SELECT COUNT(*) FROM novels").fetchone()[0]
        chapter_count = src_conn.execute("SELECT COUNT(*) FROM chapters").fetchone()[0]
    finally:
        src_conn.close()

    try:
        db_checksum = _compute_sha256(temp_db_path)

        manifest = {
            "version": SCHEMA_VERSION,
            "created_at": now.isoformat(),
            "app_version": "1.0.0",
            "db_sha256": db_checksum,
            "novel_count": int(novel_count),
            "chapter_count": int(chapter_count),
            "includes_covers": bool(include_covers),
        }

        # Step 2: Package into zip archive
        temp_zip = zip_path.with_suffix(".tmp")
        with zipfile.ZipFile(temp_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.write(temp_db_path, arcname="novel-summary.db")
            zf.writestr("manifest.json", json.dumps(manifest, indent=2))

            if include_covers:
                covers_folder = _get_data_dir() / "covers"
                if covers_folder.exists():
                    for cover_file in covers_folder.glob("*.*"):
                        if cover_file.is_file() and not cover_file.name.endswith(".tmp"):
                            zf.write(cover_file, arcname=f"covers/{cover_file.name}")

        temp_zip.replace(zip_path)
    finally:
        if temp_db_path.exists():
            try:
                temp_db_path.unlink()
            except OSError:
                pass

    size = zip_path.stat().st_size
    logger.info("Created library backup %s (%d bytes)", zip_filename, size)
    return BackupInfo(
        file_path=str(zip_path.resolve()),
        filename=zip_filename,
        size_bytes=size,
        created_at=now.isoformat(),
        version=SCHEMA_VERSION,
    )


def restore_library_backup(
    zip_path: Path,
    db_path: Path,
) -> BackupRestoreResponse:
    """Restore database and covers from a backup zip archive.

    Validates archive contents, integrity, and manifest before restoring files.
    """
    if not zip_path.exists() or not zipfile.is_zipfile(zip_path):
        raise ValueError(f"Invalid or non-existent backup zip: {zip_path}")

    with zipfile.ZipFile(zip_path, "r") as zf:
        namelist = zf.namelist()
        if "novel-summary.db" not in namelist or "manifest.json" not in namelist:
            raise ValueError("Backup zip is missing novel-summary.db or manifest.json")

        manifest_data = json.loads(zf.read("manifest.json").decode("utf-8"))
        version = int(manifest_data.get("version", 0))
        expected_sha = manifest_data.get("db_sha256")

        # Extract db to temp file first to verify checksum
        temp_extracted_db = db_path.parent / f"restore_temp_{os.getpid()}.db"
        try:
            with open(temp_extracted_db, "wb") as f:
                f.write(zf.read("novel-summary.db"))

            if expected_sha:
                actual_sha = _compute_sha256(temp_extracted_db)
                if actual_sha != expected_sha:
                    raise ValueError(
                        f"Checksum mismatch for database: expected {expected_sha}, got {actual_sha}"
                    )

            # Test database integrity
            test_conn = sqlite3.connect(str(temp_extracted_db))
            try:
                check = test_conn.execute("PRAGMA integrity_check").fetchone()[0]
                if check != "ok":
                    raise ValueError(f"SQLite PRAGMA integrity_check failed: {check}")
            finally:
                test_conn.close()

            # Restore into target db using SQLite Online Backup API:
            # Handles open connections gracefully on Windows without OS lock conflicts.
            restore_conn = sqlite3.connect(str(temp_extracted_db))
            target_conn = connect(db_path)
            try:
                restore_conn.backup(target_conn)
                target_conn.commit()
            finally:
                target_conn.close()
                restore_conn.close()

            # Extract covers if present
            covers_folder = _get_data_dir() / "covers"
            covers_folder.mkdir(parents=True, exist_ok=True)
            for item in namelist:
                if item.startswith("covers/") and len(item) > 7:
                    filename = Path(item).name
                    if filename:
                        cover_dest = covers_folder / filename
                        with open(cover_dest, "wb") as cf:
                            cf.write(zf.read(item))

        finally:
            if temp_extracted_db.exists():
                try:
                    temp_extracted_db.unlink()
                except OSError:
                    pass

    logger.info("Successfully restored library backup from %s (v%d)", zip_path.name, version)
    return BackupRestoreResponse(
        success=True,
        message=f"Library restored successfully from {zip_path.name}",
        restored_version=version,
    )


def list_library_backups(output_dir: Optional[Path] = None) -> List[BackupInfo]:
    """List available library backup archives sorted by creation time descending."""
    bdir = output_dir or get_backup_dir()
    if not bdir.exists():
        return []

    backups: List[BackupInfo] = []
    for zp in bdir.glob("*.zip"):
        try:
            st = zp.stat()
            # Attempt to read manifest for exact version and timestamp
            ver = SCHEMA_VERSION
            created_at = datetime.fromtimestamp(st.st_mtime, timezone.utc).isoformat()
            if zipfile.is_zipfile(zp):
                try:
                    with zipfile.ZipFile(zp, "r") as zf:
                        if "manifest.json" in zf.namelist():
                            m = json.loads(zf.read("manifest.json").decode("utf-8"))
                            ver = int(m.get("version", ver))
                            created_at = m.get("created_at", created_at)
                except Exception:
                    pass
            backups.append(
                BackupInfo(
                    file_path=str(zp.resolve()),
                    filename=zp.name,
                    size_bytes=st.st_size,
                    created_at=created_at,
                    version=ver,
                )
            )
        except OSError:
            continue

    backups.sort(key=lambda b: b.created_at, reverse=True)
    return backups


def prune_old_weekly_backups(keep: int = 4) -> None:
    """Retain the most recent `keep` weekly backups and delete older ones."""
    wdir = get_weekly_backup_dir()
    all_weekly = list_library_backups(wdir)
    for old in all_weekly[keep:]:
        try:
            Path(old.file_path).unlink()
        except OSError:
            pass


def run_weekly_backup_if_due(db_path: Path) -> Optional[BackupInfo]:
    """Check if 7+ days have elapsed since the last weekly backup, and run one if due."""
    wdir = get_weekly_backup_dir()
    existing = list_library_backups(wdir)

    now = datetime.now(timezone.utc)
    if existing:
        latest = existing[0]
        try:
            latest_dt = datetime.fromisoformat(latest.created_at)
            days = (now - latest_dt).total_seconds() / 86400.0
            if days < 7.0:
                prune_old_weekly_backups(keep=4)
                return None  # not due yet
        except ValueError:
            pass

    # Create new weekly backup
    info = create_library_backup(db_path, output_dir=wdir, prefix="weekly_backup")
    prune_old_weekly_backups(keep=4)
    return info
