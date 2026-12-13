"""System folder picker & disk-info endpoints (Task 6)."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from db.repository import Repository
from routers.deps import get_repo, verify_token

router = APIRouter(prefix="/api/system", dependencies=[Depends(verify_token)], tags=["system"])


class PickFolderResponse(BaseModel):
    path: Optional[str] = None
    cancelled: bool = False


class DiskInfoResponse(BaseModel):
    path: str
    free_bytes: int
    total_bytes: int


def validate_export_directory(raw_path: str) -> Path:
    """Validate that export.directory is absolute, path-traversal safe, and writable."""
    cleaned = (raw_path or "").strip()
    if not cleaned:
        raise ValueError("export.directory must not be empty")
    if ".." in Path(cleaned).parts:
        raise ValueError("export.directory must not contain '..' segments")
    p = Path(cleaned)
    if not p.is_absolute():
        raise ValueError("export.directory must be an absolute path")
    p.mkdir(parents=True, exist_ok=True)
    if not p.is_dir():
        raise ValueError("export.directory is not a directory")
    probe = p / ".ns_write_probe"
    try:
        probe.write_text("ok", encoding="utf-8")
        probe.unlink(missing_ok=True)
    except OSError as exc:
        raise ValueError(f"export.directory is not writable: {exc}") from exc
    return p


@router.post("/pick-folder", response_model=PickFolderResponse)
def pick_folder() -> PickFolderResponse:
    """Open a native Windows folder picker via a short-lived helper process (dev:web fallback)."""
    if sys.platform != "win32":
        return PickFolderResponse(path=None, cancelled=True)
    script = (
        "Add-Type -AssemblyName System.Windows.Forms; "
        "$d = New-Object System.Windows.Forms.FolderBrowserDialog; "
        "if ($d.ShowDialog() -eq 'OK') { Write-Output $d.SelectedPath }"
    )
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-Command", script],
            capture_output=True,
            text=True,
            timeout=120,
        )
        chosen = (proc.stdout or "").strip()
        if chosen:
            return PickFolderResponse(path=chosen, cancelled=False)
    except Exception:
        pass
    return PickFolderResponse(path=None, cancelled=True)


@router.get("/disk-info", response_model=DiskInfoResponse)
def disk_info(
    path: Optional[str] = Query(default=None),
    repo: Repository = Depends(get_repo),
) -> DiskInfoResponse:
    target = path
    if not target:
        setting = repo.get_setting("export.directory")
        if setting and setting.value:
            target = setting.value.strip().strip('"')
    if not target:
        target = str(Path.home() / "Documents" / "NovelSummary")
    p = Path(target)
    probe = p if p.exists() else p.parent
    while not probe.exists() and probe != probe.parent:
        probe = probe.parent
    usage = shutil.disk_usage(probe)
    return DiskInfoResponse(path=str(p), free_bytes=usage.free, total_bytes=usage.total)
