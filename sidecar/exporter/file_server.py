"""Content-addressed helpers for serving generated exports (Phase 2 Agent B).

Exporter-level module — deliberately NO HTTP imports here. Resolving which
file backs an ``exports`` row, and which media type serves it, is business
logic; the FastAPI layer (``routers.exports_files``) only maps the outcome to
HTTP responses. That keeps every decision in this module unit-testable
without spinning up the app.

Why the path guard lives HERE and not in the router:

* Database rows are "trusted-ish" — they are written by the sidecar itself
  (``POST /api/exports`` stores ``generate_export``'s path) — but a tampered
  or corrupted row must never make the sidecar serve an arbitrary file from
  the user's disk. The stored ``file_path`` is only honoured when it resolves
  INSIDE ``<db dir>/exports``; anything else is refused.
* 404-without-path-leak semantics: when the stored path escapes the exports
  directory (or the file is simply gone), callers raise/answer 404 with the
  generic messages produced by :class:`ExportFileUnavailable`. Those messages
  never contain the resolved absolute path, so an attacker probing the file
  endpoint learns nothing about the filesystem layout.
* The LIST endpoint (:func:`build_export_file`) additionally treats a
  non-servable row as ``exists=False`` instead of an error: one stale row
  (file deleted by the user) must not fail the whole export history.
"""

from __future__ import annotations

from pathlib import Path
from typing import Optional

from contracts.entities import Export, ExportFile, ExportFormat

__all__ = [
    "CONTENT_TYPES",
    "ExportFileUnavailable",
    "resolve_export_file",
    "build_export_file",
]

# Media types served by GET /api/exports/{export_id}/file (mirrors
# contracts/api-v1.yaml).
CONTENT_TYPES: dict[ExportFormat, str] = {
    ExportFormat.EPUB: "application/epub+zip",
    ExportFormat.PDF: "application/pdf",
    ExportFormat.TXT: "text/plain",
    ExportFormat.MARKDOWN: "text/markdown; charset=utf-8",
    ExportFormat.HTML: "text/html; charset=utf-8",
}


class ExportFileUnavailable(Exception):
    """A stored export row cannot be turned into a servable file.

    ``reason`` is one of:

    * ``outside_exports_dir`` — the stored path resolves outside the exports
      directory (path-traversal guard tripped; never answer these with path
      details).
    * ``missing_on_disk`` — the path is inside the exports directory but the
      artifact no longer exists (or cannot be stat-ed).
    * ``unknown_format`` — the row's format has no entry in
      :data:`CONTENT_TYPES` (defence in depth: the pydantic ``ExportFormat``
      enum already guards the HTTP boundary).

    The ``message`` carried by this exception is intentionally generic — it is
    safe to return verbatim as an HTTP 404 detail.
    """

    def __init__(self, message: str, reason: str) -> None:
        super().__init__(message)
        self.message = message
        self.reason = reason


def resolve_export_file(export: Export, exports_root: Path) -> Path:
    """Resolve an export row's ``file_path`` to a servable file, or raise.

    The guard sequence (fail fast, generic messages):

    1. **Path traversal** — the resolved path must be ``is_relative_to`` the
       exports root. The exports table stores an absolute path written by
       ``generate_export``, but SQLite rows can drift (hand-edited db,
       migrated dir): a row pointing at e.g. ``C:\\Users\\...\\secret.pdf``
       MUST be refused, not served.
    2. **Existence** — the row may outlive its artifact (user deleted files
       under ``<db dir>/exports``); serving a phantom path would 500 inside
       ``FileResponse`` instead, so it is checked here.
    """
    candidate = Path(export.file_path)
    resolved = candidate.resolve()
    root = exports_root.resolve()

    if not resolved.is_relative_to(root):
        raise ExportFileUnavailable(
            "export file is not accessible",
            reason="outside_exports_dir",
        )

    if not resolved.is_file():
        raise ExportFileUnavailable(
            "export file is missing on disk",
            reason="missing_on_disk",
        )

    return resolved


def build_export_file(export: Export, exports_root: Path) -> ExportFile:
    """Enrich one export row into the contract's ``ExportFile`` model.

    Used by the LIST endpoint, so it never raises for file-level problems: a
    row whose file is missing on disk — or whose stored path escapes the
    exports directory — is simply reported as ``exists=False``,
    ``size_bytes=None``. Only an unknown format (a contract-level fault) is
    raised to the caller.
    """
    content_type = CONTENT_TYPES.get(export.format)
    if content_type is None:
        raise ExportFileUnavailable(
            f"unsupported export format: {export.format!r}",
            reason="unknown_format",
        )

    size_bytes: Optional[int] = None
    exists = False
    try:
        resolved = resolve_export_file(export, exports_root)
    except ExportFileUnavailable as exc:
        if exc.reason not in ("outside_exports_dir", "missing_on_disk"):
            raise
    else:
        try:
            size_bytes = resolved.stat().st_size
            exists = True
        except OSError:
            # Raced between is_file() and stat() (or unreadable): report the
            # row as non-servable rather than failing the whole list.
            size_bytes = None
            exists = False

    return ExportFile(
        id=export.id,
        job_id=export.job_id,
        format=export.format,
        content_mode=export.content_mode,
        file_path=export.file_path,
        file_name=Path(export.file_path).name,
        size_bytes=size_bytes,
        content_type=content_type,
        exists=exists,
        created_at=export.created_at,
    )
