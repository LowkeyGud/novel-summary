"""NovelSummary export engine — EPUB / PDF / TXT generation (Phase 1 Agent C).

Public API: :class:`ExportChapter` (the already-selected content of one
chapter) and :func:`generate_export` (format dispatcher). The FastAPI route
``POST /api/exports`` builds the chapter list from the repository (summaries
or original text per ``content_mode``), picks ``output_dir`` via
:func:`exporter.options.resolve_output_dir` (the ``export.directory``
setting, default ``<db dir>/exports``), loads the per-format composition
from the ``export.format_options`` setting and calls
:func:`generate_export`; the runner (Phase 2) reuses the same entry
point when jobs gain automatic exports.

Filename pattern: ``{slug}-j{job_id}-{yyyymmdd-HHMMSS}-{ffffff}.{ext}`` where
``slug`` is ``novel.title`` lowercased, non-alphanumerics collapsed to ``-``
and trimmed to <= 60 characters. The timestamp carries MICROSECONDS
(``%f``): two exports written back-to-back within the same wall-clock
second — BOTH mode's SUMMARY+ORIGINAL pair, or a runner re-export racing
the POST /api/exports handler — must never overwrite each other
(Phase 2-B hand-off item 3 / PHASE-3-DONE §4.6; the previous
second-resolution pattern let same-second exports clobber each other).
``output_dir`` is created (parents included) if missing. An unsupported
format raises ``ValueError`` (the pydantic ``ExportFormat`` enum already
guards the HTTP boundary — FastAPI maps ValueError routing to 422 there;
this dispatcher is also runner-callable, hence the explicit guard).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Sequence

from contracts.entities import ExportFormat, Novel

from exporter.epub import export_epub
from exporter.html import export_html
from exporter.markdown import export_markdown
from exporter.options import (
    EpubFormatOptions,
    ExportFormatOptions,
    HtmlFormatOptions,
    MarkdownFormatOptions,
    PdfFormatOptions,
    TxtFormatOptions,
)
from exporter.pdf import export_pdf
from exporter.txt import export_txt

__all__ = ["ExportChapter", "generate_export"]


@dataclass(frozen=True)
class ExportChapter:
    """One chapter's already-selected content for an export.

    ``index`` is ``chapters.chapter_index`` (1-based); ``body`` is the
    final export text (summary or original text) — the exporter
    never reads the database.

    ``body_html`` (additive) is the chapter's sanitized rich HTML — the AI
    response's rendered formatting (headings, lists, bold, tables), captured
    verbatim and whitelisted by :mod:`rich_text`. EPUB/PDF embed it as-is so
    the formatting is replicated exactly; TXT ignores it (body text is
    already plain). ``None``/empty → the plain-text paragraph fallback.
    """

    index: int  # chapter_index (1-based)
    title: str | None
    body: str  # already-selected content (summary or original text)
    body_html: str | None = None  # sanitized rich HTML (None = text-only)
    volume: str | None = None  # optional volume grouping
    annotations: Sequence[Any] | None = None  # optional reader highlights / notes
    summary: str | None = None  # optional summary (for BOTH mode)
    original: str | None = None  # optional original text (for BOTH mode)


_EXPORTERS = {
    ExportFormat.EPUB: (export_epub, "epub"),
    ExportFormat.PDF: (export_pdf, "pdf"),
    ExportFormat.TXT: (export_txt, "txt"),
    ExportFormat.MARKDOWN: (export_markdown, "md"),
    ExportFormat.HTML: (export_html, "html"),
}

_SLUG_MAX_LENGTH = 60


def _title_slug(title: str) -> str:
    """Filename slug: lowercase, non-alphanumerics -> '-', trimmed to 60."""
    slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")
    slug = slug[:_SLUG_MAX_LENGTH].rstrip("-")
    return slug or "export"


def generate_export(
    novel: Novel,
    job_id: int,
    chapters: list[ExportChapter],
    format: ExportFormat,
    output_dir: Path,
    options: EpubFormatOptions | PdfFormatOptions | TxtFormatOptions | None = None,
) -> Path:
    """Dispatch to the format exporter, write the artifact, return its path.

    ``format`` is the frozen ``ExportFormat`` enum; anything it does not know
    (e.g. a raw string smuggled past the enum) raises ``ValueError``.
    ``options`` is the matching per-format block from the
    ``export.format_options`` setting (``None`` → the defaults).
    """
    try:
        exporter, extension = _EXPORTERS[format]
    except (KeyError, TypeError) as exc:
        raise ValueError(f"unsupported export format: {format!r}") from exc

    if options is None:
        options = {
            ExportFormat.EPUB: EpubFormatOptions(),
            ExportFormat.PDF: PdfFormatOptions(),
            ExportFormat.TXT: TxtFormatOptions(),
            ExportFormat.MARKDOWN: MarkdownFormatOptions(),
            ExportFormat.HTML: HtmlFormatOptions(),
        }[format]

    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    timestamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    filename = f"{_title_slug(novel.title)}-j{job_id}-{timestamp}.{extension}"
    output_path = output_dir / filename

    return exporter(novel, job_id, chapters, output_path, options)
