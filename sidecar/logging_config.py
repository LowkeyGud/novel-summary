"""Structured JSON logging to stderr and rotating log files.

Stdout discipline (hard rule): the sidecar's stdout is strictly reserved for
the single ``NOVEL_SUMMARY_HANDSHAKE {...}`` line. Every logger and handler
configured here writes ONLY to ``sys.stderr`` and ``<data_dir>/logs/sidecar.log``.

Correlation IDs: ``job_id`` and ``chapter_index`` live in ``contextvars`` so
async tasks and helper modules emit structured JSON lines carrying the active
job and chapter automatically.
"""

from __future__ import annotations

import contextvars
import json
import logging
import sys
from contextlib import contextmanager
from datetime import datetime, timezone
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Iterator, Optional

DEFAULT_LOG_MAX_BYTES = 2 * 1024 * 1024  # 2 MiB per file
DEFAULT_LOG_BACKUP_COUNT = 5

_UNSET = object()

_job_id_var: contextvars.ContextVar[Optional[int]] = contextvars.ContextVar(
    "ns_job_id", default=None
)
_chapter_index_var: contextvars.ContextVar[Optional[int]] = contextvars.ContextVar(
    "ns_chapter_index", default=None
)


def current_log_context() -> dict[str, Optional[int]]:
    """Return active correlation IDs from contextvars."""
    return {
        "job_id": _job_id_var.get(),
        "chapter_index": _chapter_index_var.get(),
    }


@contextmanager
def log_context(
    *,
    job_id: Optional[int] | object = _UNSET,
    chapter_index: Optional[int] | object = _UNSET,
) -> Iterator[None]:
    """Temporarily bind ``job_id`` and/or ``chapter_index`` for structured logs."""
    job_token = None
    chapter_token = None
    if job_id is not _UNSET:
        job_token = _job_id_var.set(job_id)  # type: ignore[arg-type]
    if chapter_index is not _UNSET:
        chapter_token = _chapter_index_var.set(chapter_index)  # type: ignore[arg-type]
    try:
        yield
    finally:
        if chapter_token is not None:
            _chapter_index_var.reset(chapter_token)
        if job_token is not None:
            _job_id_var.reset(job_token)


class JsonLogFormatter(logging.Formatter):
    """Render each LogRecord as a single compact JSON line."""

    def format(self, record: logging.LogRecord) -> str:
        ctx = current_log_context()
        job_id = getattr(record, "job_id", None)
        if job_id is None:
            job_id = ctx["job_id"]
        chapter_index = getattr(record, "chapter_index", None)
        if chapter_index is None:
            chapter_index = ctx["chapter_index"]

        payload: dict[str, object] = {
            "ts": datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat(
                timespec="milliseconds"
            ),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
            "job_id": job_id,
            "chapter_index": chapter_index,
        }
        if record.exc_info:
            payload["exc"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False)


def logs_dir_for(data_dir: Path | str) -> Path:
    """Return (and ensure) the ``logs/`` directory under ``data_dir``."""
    path = Path(data_dir) / "logs"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _close_managed_handlers(logger: logging.Logger) -> None:
    kept: list[logging.Handler] = []
    for handler in logger.handlers:
        if getattr(handler, "_ns_managed", False):
            try:
                handler.close()
            except Exception:
                pass
        else:
            kept.append(handler)
    logger.handlers = kept


def configure_logging(
    data_dir: Optional[Path | str] = None,
    *,
    level: int = logging.INFO,
    max_bytes: int = DEFAULT_LOG_MAX_BYTES,
    backup_count: int = DEFAULT_LOG_BACKUP_COUNT,
    stderr_stream=None,
) -> Optional[Path]:
    """Configure root + uvicorn logging with JSON stderr + optional rotating file.

    Returns the rotating log file path when ``data_dir`` is provided, else None.
    """
    root = logging.getLogger()
    _close_managed_handlers(root)
    root.setLevel(level)

    formatter = JsonLogFormatter()

    stderr_handler = logging.StreamHandler(stderr_stream if stderr_stream is not None else sys.stderr)
    stderr_handler.setLevel(level)
    stderr_handler.setFormatter(formatter)
    setattr(stderr_handler, "_ns_managed", True)
    root.addHandler(stderr_handler)

    log_file: Optional[Path] = None
    if data_dir is not None:
        log_dir = logs_dir_for(data_dir)
        log_file = log_dir / "sidecar.log"
        file_handler = RotatingFileHandler(
            log_file,
            maxBytes=max_bytes,
            backupCount=backup_count,
            encoding="utf-8",
        )
        file_handler.setLevel(level)
        file_handler.setFormatter(formatter)
        setattr(file_handler, "_ns_managed", True)
        root.addHandler(file_handler)

    # Ensure uvicorn never attaches stdout handlers or duplicates output.
    for uv_name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        uv_logger = logging.getLogger(uv_name)
        uv_logger.handlers.clear()
        uv_logger.propagate = True

    install_exception_hooks(data_dir)

    return log_file


def install_exception_hooks(data_dir: Path | str | None = None) -> None:
    """Register top-level and threading excepthooks to capture unhandled crashes."""
    import threading
    import traceback

    def _uncaught_exception(exc_type, exc_value, exc_traceback):
        logger = get_logger("sidecar.crash")
        logger.critical(
            "Uncaught top-level exception",
            exc_info=(exc_type, exc_value, exc_traceback),
        )
        if data_dir is not None:
            try:
                crash_log = logs_dir_for(data_dir) / "crash.log"
                with open(crash_log, "a", encoding="utf-8") as f:
                    ts = datetime.now(timezone.utc).isoformat()
                    f.write(f"\n--- PYTHON PROCESS CRASH [{ts}] ---\n")
                    traceback.print_exception(exc_type, exc_value, exc_traceback, file=f)
            except Exception:
                pass

    sys.excepthook = _uncaught_exception

    def _uncaught_thread_exception(args):
        logger = get_logger("sidecar.crash")
        logger.critical(
            "Uncaught thread exception in %s",
            getattr(args.thread, "name", "unknown"),
            exc_info=(args.exc_type, args.exc_value, args.exc_traceback),
        )
        if data_dir is not None:
            try:
                crash_log = logs_dir_for(data_dir) / "crash.log"
                with open(crash_log, "a", encoding="utf-8") as f:
                    ts = datetime.now(timezone.utc).isoformat()
                    f.write(
                        f"\n--- PYTHON THREAD CRASH [{ts}] thread={getattr(args.thread, 'name', 'unknown')} ---\n"
                    )
                    traceback.print_exception(args.exc_type, args.exc_value, args.exc_traceback, file=f)
            except Exception:
                pass

    threading.excepthook = _uncaught_thread_exception


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(name)
