"""Backup and restore endpoints (Phase 6)."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse

from backup import (
    create_library_backup,
    get_backup_dir,
    get_weekly_backup_dir,
    list_library_backups,
    restore_library_backup,
    run_weekly_backup_if_due,
)
from contracts.entities import BackupExportResponse, BackupRestoreResponse, BackupsListResponse
from db.repository import Repository
from routers.deps import get_repo, verify_token

router = APIRouter(prefix="/api/backup", dependencies=[Depends(verify_token)])


@router.post("/export", response_model=BackupExportResponse, tags=["backup"])
def export_backup(
    include_covers: bool = Query(default=True),
    repo: Repository = Depends(get_repo),
) -> BackupExportResponse:
    """One-click export of the entire library into a single zip with version stamp."""
    try:
        info = create_library_backup(repo.db_path, include_covers=include_covers)
        return BackupExportResponse(backup=info)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Failed to create backup: {exc}") from exc


@router.get("/list", response_model=BackupsListResponse, tags=["backup"])
def list_backups(repo: Repository = Depends(get_repo)) -> BackupsListResponse:
    """List all available library backups and check weekly backup status."""
    backups = list_library_backups()
    weekly = list_library_backups(get_weekly_backup_dir())
    last_weekly = weekly[0].created_at if weekly else None
    return BackupsListResponse(backups=backups, last_weekly_backup_at=last_weekly)


@router.get("/download/{filename}", tags=["backup"])
def download_backup_file(filename: str, repo: Repository = Depends(get_repo)) -> FileResponse:
    """Download a backup zip archive file."""
    # Sanitize filename and guard against path traversal
    if ".." in filename or "/" in filename or "\\" in filename or not filename.endswith(".zip"):
        raise HTTPException(status_code=400, detail="Invalid backup filename")

    clean_name = Path(filename).name
    backup_dir = get_backup_dir().resolve()
    weekly_dir = get_weekly_backup_dir().resolve()

    target_file: Optional[Path] = None
    for candidate_dir in (backup_dir, weekly_dir):
        candidate = (candidate_dir / clean_name).resolve()
        if candidate.is_file() and candidate.is_relative_to(candidate_dir):
            target_file = candidate
            break

    if target_file is None:
        raise HTTPException(status_code=404, detail="Backup file not found")

    return FileResponse(
        path=str(target_file),
        filename=clean_name,
        media_type="application/zip",
    )


@router.post("/restore", response_model=BackupRestoreResponse, tags=["backup"])
async def restore_backup(
    file: Optional[UploadFile] = File(default=None),
    filename: Optional[str] = Query(default=None),
    repo: Repository = Depends(get_repo),
) -> BackupRestoreResponse:
    """Restore the library from an uploaded zip or an existing backup filename."""
    if file is not None:
        temp_dest = get_backup_dir() / f"upload_restore_{os.getpid()}.zip"
        try:
            content = await file.read()
            temp_dest.write_bytes(content)
            result = restore_library_backup(temp_dest, repo.db_path)
            return result
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        finally:
            if temp_dest.exists():
                try:
                    temp_dest.unlink()
                except OSError:
                    pass

    if filename:
        if ".." in filename or "/" in filename or "\\" in filename or not filename.endswith(".zip"):
            raise HTTPException(status_code=400, detail="Invalid backup filename")
        clean_name = Path(filename).name
        backup_dir = get_backup_dir().resolve()
        weekly_dir = get_weekly_backup_dir().resolve()

        target_file: Optional[Path] = None
        for candidate_dir in (backup_dir, weekly_dir):
            candidate = (candidate_dir / clean_name).resolve()
            if candidate.is_file() and candidate.is_relative_to(candidate_dir):
                target_file = candidate
                break

        if target_file is None:
            raise HTTPException(status_code=404, detail=f"Backup file '{clean_name}' not found")
        try:
            return restore_library_backup(target_file, repo.db_path)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    raise HTTPException(status_code=422, detail="Either a file upload or filename parameter is required")


@router.post("/weekly-check", tags=["backup"])
def trigger_weekly_backup_check(repo: Repository = Depends(get_repo)) -> dict:
    """Trigger the automatic weekly backup check."""
    info = run_weekly_backup_if_due(repo.db_path)
    return {"created": info is not None, "backup": info.model_dump() if info else None}
