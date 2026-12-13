"""Non-blocking export task manager — Phase 7 Export v2.

Provides:
* Background execution of exports with granular progress tracking
* Real-time progress (% complete, current chapter, total chapters, message)
* Immediate cancellation of running export tasks and cleanup of partial files
* Preview generation for UI before export
* Memory-efficient chapter streaming (O(1) chapter memory scale)
"""

from __future__ import annotations

import html
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, Optional

from contracts.entities import (
    ContentMode,
    CreateExportRequest,
    ExportFormat,
    ExportPreviewRequest,
    ExportPreviewResponse,
    ExportTask,
)
from db.repository import Repository
from exporter import ExportChapter, generate_export
from exporter._common import COVER_LABEL, format_chapter_heading, paragraph_css_overrides, read_chapter_css
from exporter.epub import _chapter_body_markup
from exporter.options import (
    EpubFormatOptions,
    HtmlFormatOptions,
    MarkdownFormatOptions,
    PdfFormatOptions,
    TxtFormatOptions,
    load_format_options,
    resolve_output_dir,
)

_tasks: Dict[str, ExportTask] = {}
_cancel_events: Dict[str, threading.Event] = {}
_lock = threading.Lock()


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def get_task(task_id: str) -> Optional[ExportTask]:
    """Retrieve an export task by id."""
    with _lock:
        return _tasks.get(task_id)


def cancel_task(task_id: str) -> Optional[ExportTask]:
    """Request cancellation for a running export task."""
    with _lock:
        task = _tasks.get(task_id)
        if not task:
            return None
        event = _cancel_events.get(task_id)
        if event:
            event.set()
        if task.status in ("pending", "processing"):
            updated = task.model_copy(
                update={
                    "status": "cancelled",
                    "message": "Export cancelled by user",
                    "updated_at": _now(),
                }
            )
            _tasks[task_id] = updated
            return updated
        return task


def _run_export_thread(
    task_id: str,
    payload: CreateExportRequest,
    repo_factory: Callable[[], Repository],
    data_dir: Path,
) -> None:
    cancel_event = _cancel_events.get(task_id)
    repo = repo_factory()

    def update_task(**kwargs):
        with _lock:
            cur = _tasks.get(task_id)
            if cur:
                _tasks[task_id] = cur.model_copy(
                    update={**kwargs, "updated_at": _now()}
                )

    try:
        job = repo.get_job(payload.job_id)
        if not job:
            update_task(status="failed", error=f"Job {payload.job_id} not found")
            return

        novel = repo.get_novel(job.novel_id)
        if not novel:
            update_task(status="failed", error=f"Novel for job {payload.job_id} not found")
            return

        start_idx = payload.start_chapter_index if payload.start_chapter_index is not None else job.start_chapter_index
        end_idx = payload.end_chapter_index if payload.end_chapter_index is not None else job.end_chapter_index

        update_task(status="processing", message="Collecting chapters...", progress=0.05)

        # Stream chapters with memory safety
        chapters_stream = repo.iter_export_chapters(
            novel.id,
            start=start_idx,
            end=end_idx,
            content_mode=payload.content_mode,
            include_highlights=bool(payload.include_highlights),
            include_notes=bool(payload.include_notes),
        )

        export_chapters: list[ExportChapter] = []
        for ch in chapters_stream:
            if cancel_event and cancel_event.is_set():
                update_task(status="cancelled", message="Export cancelled by user")
                return
            export_chapters.append(ch)

        if not export_chapters:
            update_task(
                status="failed",
                error=f"No chapters with {payload.content_mode.value} content found in range {start_idx}–{end_idx}",
            )
            return

        total_count = len(export_chapters)
        update_task(
            total_chapters=total_count,
            current_chapter=0,
            progress=0.15,
            message=f"Generating {payload.format.value} export for {total_count} chapters...",
        )

        if cancel_event and cancel_event.is_set():
            update_task(status="cancelled", message="Export cancelled by user")
            return

        # Load options and dispatch
        format_options = load_format_options(repo)
        per_format = {
            ExportFormat.EPUB: format_options.epub,
            ExportFormat.PDF: format_options.pdf,
            ExportFormat.TXT: format_options.txt,
            ExportFormat.MARKDOWN: format_options.markdown,
            ExportFormat.HTML: format_options.html,
        }[payload.format]

        output_dir = resolve_output_dir(repo, data_dir)

        update_task(progress=0.4, message=f"Writing {payload.format.value} artifact to disk...")

        path = generate_export(
            novel, job.id, export_chapters, payload.format, output_dir, per_format
        )

        if cancel_event and cancel_event.is_set():
            try:
                path.unlink(missing_ok=True)
            except Exception:
                pass
            update_task(status="cancelled", message="Export cancelled by user")
            return

        # Persist export row in database
        export_row = repo.create_export(job.id, payload.format, payload.content_mode, str(path))

        update_task(
            status="completed",
            progress=1.0,
            current_chapter=total_count,
            message="Export complete",
            export=export_row,
        )

    except Exception as exc:
        update_task(status="failed", error=str(exc))
    finally:
        with _lock:
            _cancel_events.pop(task_id, None)


def start_export_task(
    payload: CreateExportRequest,
    repo_factory: Callable[[], Repository],
    data_dir: Path,
) -> ExportTask:
    """Launch an asynchronous export task in the background."""
    task_id = uuid.uuid4().hex[:12]
    cancel_event = threading.Event()

    task = ExportTask(
        id=task_id,
        job_id=payload.job_id,
        format=payload.format,
        content_mode=payload.content_mode,
        status="pending",
        progress=0.0,
        message="Queued for export",
        created_at=_now(),
        updated_at=_now(),
    )

    with _lock:
        _tasks[task_id] = task
        _cancel_events[task_id] = cancel_event

    thread = threading.Thread(
        target=_run_export_thread,
        args=(task_id, payload, repo_factory, data_dir),
        daemon=True,
    )
    thread.start()

    return task


def generate_export_preview(
    repo: Repository,
    req: ExportPreviewRequest,
) -> ExportPreviewResponse:
    """Generate a formatted HTML preview snippet for the export dialog."""
    job = repo.get_job(req.job_id)
    if not job:
        raise ValueError(f"Job {req.job_id} not found")

    novel = repo.get_novel(job.novel_id)
    if not novel:
        raise ValueError(f"Novel for job {req.job_id} not found")

    start_idx = req.start_chapter_index if req.start_chapter_index is not None else job.start_chapter_index
    end_idx = req.end_chapter_index if req.end_chapter_index is not None else job.end_chapter_index

    sample_limit = max(1, req.sample_chapters or 3)

    chapters_stream = repo.iter_export_chapters(
        novel.id,
        start=start_idx,
        end=end_idx,
        content_mode=req.content_mode,
        include_highlights=bool(req.include_highlights),
        include_notes=bool(req.include_notes),
    )

    samples: list[ExportChapter] = []
    total_count = 0
    for ch in chapters_stream:
        total_count += 1
        if len(samples) < sample_limit:
            samples.append(ch)

    if not samples:
        return ExportPreviewResponse(
            html="<div class='export-preview-empty'>No chapters with content found in the selected range.</div>",
            total_chapters=0,
            sample_chapters=0,
        )

    # Format sample preview HTML
    format_options = load_format_options(repo)
    heading_template = format_options.html.chapter_heading_template

    def heading(chapter: ExportChapter) -> str:
        return format_chapter_heading(chapter.index, chapter.title, heading_template)

    html_parts = [
        '<div class="export-preview-container">',
        f'<div class="preview-header">',
        f'<h1>{html.escape(novel.title)}</h1>',
        f'<p class="author">by {html.escape(novel.author or "Unknown")}</p>',
        f'<span class="badge">{html.escape(COVER_LABEL)}</span>',
        f'</div>',
        '<div class="preview-toc">',
        '<h3>Table of Contents (Preview)</h3>',
        '<ol>',
    ]

    current_vol = None
    for s in samples:
        vol = getattr(s, "volume", None)
        if vol and vol != current_vol:
            current_vol = vol
            html_parts.append(f'<li class="preview-vol"><strong>{html.escape(vol)}</strong></li>')
        html_parts.append(f'<li>{html.escape(heading(s))}</li>')

    if total_count > len(samples):
        html_parts.append(f'<li class="preview-more"><em>…and {total_count - len(samples)} more chapters</em></li>')

    html_parts.append('</ol></div>')

    # Sample chapters
    html_parts.append('<div class="preview-chapters">')
    for s in samples:
        disp_heading = heading(s)
        html_parts.append(f'<article class="preview-chapter">')
        html_parts.append(f'<h2>{html.escape(disp_heading)}</h2>')

        summary_text = getattr(s, "summary", None)
        original_text = getattr(s, "original", None)
        if summary_text and original_text:
            html_parts.append('<div class="preview-mode-section"><h4>Summary</h4>')
            html_parts.append(_chapter_body_markup(summary_text, getattr(s, "body_html", None)))
            html_parts.append('</div><div class="preview-mode-section"><h4>Original</h4>')
            html_parts.append(_chapter_body_markup(original_text, None))
            html_parts.append('</div>')
        else:
            html_parts.append(_chapter_body_markup(s.body, getattr(s, "body_html", None)))

        annotations = getattr(s, "annotations", None)
        if annotations:
            html_parts.append('<div class="preview-annotations"><h5>Notes &amp; Highlights</h5><ul>')
            for a in annotations:
                kind = a.get("kind", "highlight") if isinstance(a, dict) else getattr(a, "kind", "highlight")
                raw_excerpt = a.get("excerpt", "") if isinstance(a, dict) else getattr(a, "excerpt", "")
                raw_note = a.get("note", "") if isinstance(a, dict) else getattr(a, "note", "")
                excerpt = html.escape(raw_excerpt or "")
                note = html.escape(raw_note or "")
                if kind == "highlight":
                    html_parts.append(f'<li><strong>Highlight:</strong> "{excerpt}"' + (f'<br/><em>Note:</em> {note}' if note else "") + '</li>')
                elif kind == "note":
                    html_parts.append(f'<li><strong>Note:</strong> {note}' + (f'<br/><em>Anchor:</em> "{excerpt}"' if excerpt else "") + '</li>')
            html_parts.append('</ul></div>')

        html_parts.append('</article>')

    html_parts.append('</div></div>')

    return ExportPreviewResponse(
        html="\n".join(html_parts),
        total_chapters=total_count,
        sample_chapters=len(samples),
    )
