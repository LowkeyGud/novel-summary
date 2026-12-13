"""Observability helpers: rolling failure screenshots, job step timeline, provider health."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any, Optional

from logging_config import get_logger
from summarizer.browser import get_data_dir

logger = get_logger("sidecar.summarizer.observability")

DEFAULT_FAILURE_SCREENSHOT_MAX_FILES = 50
DEFAULT_FAILURE_SCREENSHOT_MAX_BYTES = 25 * 1024 * 1024  # 25 MiB


def failure_screenshots_dir(data_dir: Optional[Path] = None) -> Path:
    base = Path(data_dir) if data_dir is not None else get_data_dir()
    folder = base / "artifacts" / "failures"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def prune_failure_screenshots(
    folder: Path,
    *,
    max_files: int = DEFAULT_FAILURE_SCREENSHOT_MAX_FILES,
    max_bytes: int = DEFAULT_FAILURE_SCREENSHOT_MAX_BYTES,
) -> int:
    """Enforce rolling file-count and byte-size caps on failure PNGs (oldest first)."""
    if not folder.is_dir():
        return 0
    files = sorted(
        (p for p in folder.glob("*.png") if p.is_file()),
        key=lambda p: (p.stat().st_mtime, p.name),
    )
    removed = 0
    total_bytes = sum(p.stat().st_size for p in files)
    while files and (len(files) > max_files or total_bytes > max_bytes):
        oldest = files.pop(0)
        try:
            size = oldest.stat().st_size
            oldest.unlink()
            total_bytes -= size
            removed += 1
        except OSError:
            pass
    return removed


async def capture_failure_screenshot(
    page: Any,
    *,
    data_dir: Optional[Path] = None,
    job_id: Optional[int] = None,
    chapter_index: Optional[int] = None,
    label: str = "fail",
    max_files: int = DEFAULT_FAILURE_SCREENSHOT_MAX_FILES,
    max_bytes: int = DEFAULT_FAILURE_SCREENSHOT_MAX_BYTES,
) -> Optional[str]:
    """Capture a rolling, size-capped PNG screenshot on failure; never raises."""
    if page is None:
        return None
    screenshot_fn = getattr(page, "screenshot", None)
    if not callable(screenshot_fn):
        return None
    try:
        folder = failure_screenshots_dir(data_dir)
        stamp = time.strftime("%Y%m%d-%H%M%S", time.gmtime())
        ms = int((time.time() % 1) * 1000)
        jpart = f"j{job_id}" if job_id is not None else "j0"
        cpart = f"ch{chapter_index}" if chapter_index is not None else "ch0"
        target = folder / f"{label}-{jpart}-{cpart}-{stamp}-{ms:03d}.png"
        await screenshot_fn(path=str(target), full_page=True)
        if target.is_file():
            prune_failure_screenshots(folder, max_files=max_files, max_bytes=max_bytes)
            return str(target)
    except Exception as exc:
        logger.debug("failure screenshot capture skipped: %s", exc)
    return None


def provider_id_for_config(config: Any) -> str:
    """Stable identifier for health tracking."""
    pid = getattr(config, "id", None)
    if isinstance(pid, str) and pid.strip() and pid != "custom":
        return pid.strip()
    name = getattr(config, "name", None)
    if isinstance(name, str) and name.strip():
        return name.strip().lower().replace(" ", "-")
    return "custom"


def record_step(
    repo: Any,
    job_id: Optional[int],
    step: str,
    *,
    status: str = "info",
    detail: str = "",
    chapter_index: Optional[int] = None,
    provider_id: Optional[str] = None,
    duration_ms: Optional[int] = None,
    screenshot_path: Optional[str] = None,
) -> None:
    """Best-effort append of an automation step to the job timeline."""
    if repo is None or job_id is None:
        return
    append_fn = getattr(repo, "append_automation_step", None)
    if not callable(append_fn):
        return
    try:
        append_fn(
            job_id,
            step,
            status=status,
            detail=detail,
            chapter_index=chapter_index,
            provider_id=provider_id,
            duration_ms=duration_ms,
            screenshot_path=screenshot_path,
        )
    except Exception as exc:
        logger.debug("record_step skipped: %s", exc)


def record_attempt_health(
    repo: Any,
    config: Any,
    *,
    ok: bool,
    response_ms: Optional[int] = None,
    error: Optional[str] = None,
) -> None:
    if repo is None:
        return
    fn = getattr(repo, "record_provider_attempt", None)
    if not callable(fn):
        return
    try:
        fn(
            provider_id_for_config(config),
            getattr(config, "name", "custom"),
            getattr(config, "url", ""),
            ok=ok,
            response_ms=response_ms,
            error=error,
        )
    except Exception as exc:
        logger.debug("record_attempt_health skipped: %s", exc)


def record_doctor_health(
    repo: Any,
    config: Any,
    *,
    status: str,
    message: str = "",
) -> None:
    if repo is None:
        return
    fn = getattr(repo, "record_provider_doctor", None)
    if not callable(fn):
        return
    try:
        fn(
            provider_id_for_config(config),
            getattr(config, "name", "custom"),
            getattr(config, "url", ""),
            status=status,
            message=message,
        )
    except Exception as exc:
        logger.debug("record_doctor_health skipped: %s", exc)
