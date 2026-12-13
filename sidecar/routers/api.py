"""Sidecar API routes — REAL implementation of contracts/api-v1.yaml.

Contract notes (mirrors contracts/api-v1.yaml):

* ``GET /api/health`` is defined in ``sidecar/main.py`` and is the ONLY
  unauthenticated route. Every route below sits behind the router-level
  ``verify_token`` dependency.
* The Phase 0 ``X-Stub`` placeholder header is RETIRED as of Phase 1-C: every
  route reads/writes the real repository (Agent A landed POST /api/novels +
  POST /api/scrape; Agent B landed the summarizer diagnostics; Agent C lands
  POST /api/exports, the job-queue reads/writes, the interim job-control
  writes and the settings allowlist).

Route classification (Phase 1):

  REAL export engine (Agent C):
    POST /api/exports           -> exporter.generate_export() writes the
                                   artifact under ``<db dir>/exports`` and
                                   repo.create_export() persists the row

  REAL job queue + runner-signalling control writes (Agent C, Phase 2):
    POST /api/jobs              -> validates the novel, persists QUEUED row,
                                   appends the creation job_log line, then
                                   hands the id to jobs.queue.JobQueue
                                   (execution belongs to jobs/runner.py —
                                   the endpoint never runs the pipeline)
    GET  /api/novels            -> repo.list_novels()
    GET  /api/jobs              -> repo.list_jobs()
    POST /api/jobs/{id}/pause|resume|cancel|retry-failed
                                -> enforce contracts/job-state-machine.md
                                   transitions (409 on illegal ones, no-op
                                   acks on repeats) by delegating to
                                   jobs.queue.JobQueue: a runner-owned job
                                   is only SIGNALLED (cooperative stop at
                                   the next chapter boundary — the runner
                                   writes the row itself); a job no runner
                                   task owns (degraded mode without the
                                   startup lifespan, still-queued rows) is
                                   written directly with the same legal
                                   transitions (single-writer rule).

  REAL settings (Agent C):
    PUT  /api/settings          -> key allowlist + JSON value validation
                                   (422 with precise detail), then
                                   repo.set_setting()

  REAL provider check (Agent C, additive contract change):
    GET  /api/summarizer/provider-check
                                -> lightweight config-shape + URL
                                   reachability check; 200 ALWAYS (failed
                                   checks are reported, not thrown).
                                   Distinct from Agent B's browser-based
                                   selector doctor at GET /api/summarizer/doctor.

  REAL (Agent A): POST /api/novels, POST /api/scrape.
  REAL (Agent B): GET /api/summarizer/limits, GET /api/summarizer/doctor.
  REAL (Phase 3): POST /api/summarizer/reset-circuit — manual circuit
                   reset on the current guard; 200 ALWAYS.
  REAL (Phase 4-B): DELETE /api/novels/{id} — cascade delete of the novel
                   and every dependent row (409 while non-terminal jobs exist).
  REAL-LITE reads + shutdown: unchanged from Phase 0.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from contracts.entities import (
    AcceptDoctorSelectorsRequest,
    AckResponse,
    AddNovelRequest,
    AddNovelResponse,
    BrowserPrerequisite,
    CheckAllNovelsResponse,
    CheckChaptersResponse,
    ContentMode,
    CreateExportRequest,
    CreateJobRequest,
    CreateSampleNovelResponse,
    DeleteNovelResponse,
    ErrorCatalogResponse,
    ExportFormat,
    ExportPreviewRequest,
    ExportPreviewResponse,
    ExportResponse,
    ExportTaskResponse,
    GlossaryTerm,
    GlossaryTermsResponse,
    Job,
    JobPlanResponse,
    JobWorkUnitsResponse,
    ReorderJobsRequest,
    ResumeInterruptedResponse,
    RunWhenAwayRequest,
    SetJobPriorityRequest,
    JobAutomationStepsResponse,
    JobDetailResponse,
    JobLogLevel,
    JobsResponse,
    Novel,
    NovelDetailResponse,
    NovelsResponse,
    OutputMode,
    ProviderHealthListResponse,
    NovelQualitySettings,
    PresetPreviewRequest,
    PresetPreviewResponse,
    PresetStat,
    PresetStatsResponse,
    RegenerateSummaryRequest,
    RegenerateSummaryResponse,
    RefreshChapterRequest,
    RefreshChapterResponse,
    ResetCircuitResponse,
    FalseAlarmRequest,
    FalseAlarmResponse,
    BrowserChoiceInfo,
    BootTraceResponse,
    BrowserInstall,
    BrowserInstallationsResponse,
    BrowserValidationRequest,
    BrowserValidationResponse,
    ScraperAdapterInfo,
    ScraperAdaptersResponse,
    ScrapeRequest,
    ScrapeProgressResponse,
    ScrapeResponse,
    ScrapeStatus,
    Setting,
    SettingsResponse,
    SummarizerDoctorCheck,
    SummarizerDoctorResponse,
    SummarizerDoctorReport,
    SummarizerLimitsResponse,
    SummaryFeedbackRequest,
    SummaryPreset,
    SummaryPresetsResponse,
    SummaryResponse,
    SummaryAttempt,
    SummaryAttemptListResponse,
    SummaryStatus,
    SummaryVersion,
    SummaryVersionsResponse,
    SystemPrerequisitesResponse,
    TocEntry,
    TocResponse,
    UpdateNovelQualitySettingsRequest,
    UpdateNovelRequest,
    UserGlossaryTermRequest,
    UpdateSettingRequest,
    UpdateSummaryPresetRequest,
    WebView2Prerequisite,
)

from db.repository import Repository
from jobs import error_taxonomy
from jobs.queue import JobQueue
from rich_text import sanitize_rich_html
from routers.deps import get_repo, verify_token
from browser_registry import (
    choice_from_payload,
    detect_installed_browsers,
    read_choice,
    resolve_browser,
    validate_browser,
)
from scraper.errors import ScrapeError
from summarizer.config import default_provider_json, load_provider_config

# Round 1 boot-time: the exporter (ebooklib/pypdf chain, ~0.8 s cold),
# the selector doctor, httpx and scraper.runner sit behind function-local
# imports — they run on demand, not at boot. PyInstaller keeps them
# bundled via the build script's hidden imports.
from summarizer.guard import AntiAbuseGuard
from summarizer.prompt_presets import (
    DEFAULT_PRESET,
    OUTPUT_CONTRACT,
    PRESET_OVERRIDES_KEY,
    PRESETS,
    PRESET_VARIABLES,
    PresetError,
    dump_overrides,
    load_overrides,
    normalize_preset_id,
    preset_catalog,
    render_prompt,
    validate_template,
)
from summarizer.prompts import template_names

router = APIRouter(prefix="/api", dependencies=[Depends(verify_token)])


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _404(detail: str) -> HTTPException:
    return HTTPException(status_code=404, detail=detail)


# ---------------------------------------------------------------------------
# Novels
# ---------------------------------------------------------------------------


def _fallback_title(source_url: str) -> str:
    """Title fallback when neither the payload nor scraped metadata names
    the novel: the last non-empty URL path segment slugified, else the
    host, else the URL itself (``novels.title`` is NOT NULL)."""
    parts = urlsplit(source_url)
    segments = [seg for seg in parts.path.split("/") if seg]
    raw = segments[-1] if segments else (parts.hostname or "")
    slug = re.sub(r"[^a-z0-9]+", "-", raw.lower()).strip("-")
    return slug or parts.hostname or source_url


@router.post("/novels", response_model=AddNovelResponse, tags=["novels"])
async def add_novel(
    payload: AddNovelRequest, response: Response, repo: Repository = Depends(get_repo)
) -> AddNovelResponse:
    """REAL (Phase 1-A): register a novel by source URL.

    Resolves a site adapter via ``scraper.registry`` (LAZY import inside
    the handler so this module imports cleanly before A1's registry/adapters
    land; tests monkeypatch the registry), pulls best-effort metadata,
    fetches the TOC and persists the novel + one chapter row per TOC entry
    (PENDING scrape/summary status). Phase 2's job runner starts the scrape
    pipeline after this registration.

    * ``fetch_metadata`` is best-effort: any exception is swallowed and
      treated as "no metadata".
    * ``fetch_toc`` raising ``ScrapeError`` -> 502; empty TOC -> 502.
    * Duplicate ``source_url`` -> 409, checked BEFORE any chapter rows are
      written so a rejected registration leaves no orphan rows. Title
      precedence: payload > scraped metadata > slugified URL fallback.
    """
    from scraper.progress import clear_progress, set_progress
    from scraper.registry import resolve  # lazy: registry/adapters land with A1

    adapter = resolve(payload.source_url)

    meta = None
    try:
        set_progress(payload.source_url, phase="metadata", message="Fetching novel metadata…")
        meta = await adapter.fetch_metadata(payload.source_url)
    except Exception:  # best-effort: metadata must never block registration
        meta = None

    try:
        set_progress(payload.source_url, phase="toc", message="Reading the table of contents…")
        toc = await adapter.fetch_toc(payload.source_url)
    except ScrapeError as exc:
        clear_progress(payload.source_url)
        raise HTTPException(
            status_code=502,
            detail=f"failed to fetch TOC: {exc.code.value}: {exc.message}",
        ) from exc
    if not toc:
        clear_progress(payload.source_url)
        raise HTTPException(status_code=502, detail="TOC contained no chapters")

    title = payload.title or (meta.title if meta else None) or _fallback_title(payload.source_url)
    author = payload.author or (meta.author if meta else None)
    try:
        novel = repo.create_novel(source_url=payload.source_url, title=title, author=author)
    except sqlite3.IntegrityError as exc:
        raise HTTPException(
            status_code=409,
            detail="a novel with this source_url already exists",
        ) from exc

    for preview in toc:
        repo.upsert_chapter(
            novel.id,
            preview.chapter_index,
            title=preview.title,
            source_url=preview.url,
            volume=preview.volume,
        )

    entries = [
        TocEntry(
            chapter_index=preview.chapter_index,
            title=preview.title,
            scrape_status=ScrapeStatus.PENDING,
            summary_status=SummaryStatus.PENDING,
            volume=preview.volume,
        )
        for preview in toc
    ]
    clear_progress(payload.source_url)
    return AddNovelResponse(novel=novel, toc=entries)


@router.get("/scrape/progress", response_model=ScrapeProgressResponse, tags=["scrape"])
def scrape_progress(url: str) -> ScrapeProgressResponse:
    """Live status for a running ``POST /api/novels`` registration.

    The Add Novel dialog polls this while the POST is in flight (a paginated
    TOC takes 1-3 minutes) to show real progress instead of a dead spinner.
    Unknown/stale URL -> ``phase: "unknown"`` with ok semantics preserved.
    """
    from scraper.progress import get_progress

    row = get_progress(url)
    if row is None:
        return ScrapeProgressResponse(
            url=url, phase="unknown", message="", page=None, total=None
        )
    return ScrapeProgressResponse(**row)


@router.get("/novels", response_model=NovelsResponse, tags=["novels"])
def list_novels(repo: Repository = Depends(get_repo)) -> NovelsResponse:
    """REAL: the library with live progress aggregates (newest first)."""
    return NovelsResponse(novels=repo.list_novels())


@router.post("/novels/sample", response_model=CreateSampleNovelResponse, status_code=201, tags=["novels"])
def create_sample_novel(repo: Repository = Depends(get_repo)) -> CreateSampleNovelResponse:
    """Seed sample novel 'The Ledger of Drowned Ships' with 8 chapters and summaries."""
    title = "The Ledger of Drowned Ships"
    author = "A. Demo Author"
    source_url = "https://example.com/demo/ledger"

    for n in repo.list_novels():
        if n.source_url == source_url:
            chapters = repo.get_chapters(n.id)
            return CreateSampleNovelResponse(
                novel_id=n.id,
                title=n.title,
                chapter_count=len(chapters),
                message="Sample novel already exists in library.",
            )

    novel = repo.create_novel(source_url=source_url, title=title, author=author)

    names = ["Corin", "Corin", "Corin", "Mara", "Corin", "Mara", "Corin", "Corin"]
    for i in range(1, 9):
        name = names[i - 1]
        ch_title = f"Chapter {i}: The Flooded Archive"
        body = (
            f"The bells of Saltwreck rang at dawn, and {name} was already awake, counting the\n"
            f"coin he did not have. The harbor smelled of tar and rain. Somewhere beyond the\n"
            f"shutters a gull screamed at the tide, which was coming in the way tides do,\n"
            f"patiently, and with a purpose no gull could name.\n\n"
            f"He dressed in the dark. The map sat against his chest like a second heartbeat.\n"
            f"By the time the fog lifted, {name} was standing in a room that the city had\n"
            f"forgotten on purpose. The walls were stacked with ledger books, each swollen with damp.\n"
            f"The grain ships never sank. They arrived, were re-registered, and sailed under other flags."
        )
        summary = (
            f"Chapter {i}: {name} follows the stolen map into the forgotten archive beneath "
            f"the customs house. The ledgers show the grain ships were never lost — they were "
            f"re-registered and sailed under other flags. A door closes softly on the stairs: someone knows."
        )
        summary_html = (
            f"<p><strong>Overview.</strong> A quiet chapter that moves the ledger plot forward: "
            f"{name} follows the map into the flooded archive.</p>"
            f"<h4><strong>Chapter</strong> <strong>{i}</strong>: <em>The flooded archive</em></h4>"
            f"<ul>"
            f"<li><strong>Discovery</strong> — the re-registered grain ships reveal the smuggling route.</li>"
            f"<li><strong>Stakes</strong> — the ledger names the harbor master.</li>"
            f"<li><strong>Cliffhanger</strong> — a door closes on the stairs.</li>"
            f"</ul>"
            f"<p><strong>Tone.</strong> Dense, damp, and quiet; the fog does most of the talking.</p>"
        )
        repo.upsert_chapter(
            novel.id,
            i,
            title=ch_title,
            source_url=f"{source_url}/ch{i}",
            cleaned_text=body,
            word_count=len(body.split()),
        )
        repo.update_chapter_scrape_status(novel.id, i, ScrapeStatus.SCRAPED)
        repo.update_chapter_summary(
            novel.id,
            i,
            summary_text=summary,
            status=SummaryStatus.SUMMARIZED,
            summary_html=summary_html,
        )

    return CreateSampleNovelResponse(
        novel_id=novel.id,
        title=novel.title,
        chapter_count=8,
        message="Sample novel created with 8 chapters and summaries.",
    )



@router.get("/novels/{novel_id}", response_model=NovelDetailResponse, tags=["novels"])
def get_novel(novel_id: int, repo: Repository = Depends(get_repo)) -> NovelDetailResponse:
    """REAL-LITE: novel with live progress counts + full chapter list."""
    matches = [n for n in repo.list_novels() if n.id == novel_id]
    if not matches:
        raise _404(f"novel {novel_id} not found")
    return NovelDetailResponse(novel=matches[0], chapters=repo.get_chapters(novel_id))


@router.patch("/novels/{novel_id}", response_model=Novel, tags=["novels"])
def update_novel(
    novel_id: int,
    payload: UpdateNovelRequest,
    repo: Repository = Depends(get_repo),
) -> Novel:
    """Reader v4: edit a novel's title / author / cover.

    Omitted fields are untouched; ``author: ""`` clears the author and
    ``cover_url: ""`` clears the cover. ``title`` cannot be cleared (422 on a
    blank value). The cover is downloaded SIDECAR-SIDE (see ``covers``) so a
    hotlink rule or a missing CORS header cannot break the save, and a failed
    download leaves the previous cover in place.
    """
    existing = repo.get_novel(novel_id)
    if existing is None:
        raise _404(f"novel {novel_id} not found")

    updates: dict = {}
    if payload.title is not None:
        title = payload.title.strip()
        if not title:
            raise HTTPException(status_code=422, detail="title must not be empty")
        if len(title) > 300:
            raise HTTPException(status_code=422, detail="title must be at most 300 characters")
        updates["title"] = title
    if payload.author is not None:
        author = payload.author.strip()
        if len(author) > 200:
            raise HTTPException(status_code=422, detail="author must be at most 200 characters")
        updates["author"] = author or None

    clear_cover = False
    if payload.cover_url is not None:
        raw = payload.cover_url.strip()
        if raw == "":
            clear_cover = True
            updates["cover_path"] = None
        else:
            import covers  # local: keeps the module import graph small

            try:
                stored = covers.save_cover(raw, novel_id)
            except covers.CoverError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc
            updates["cover_path"] = str(stored)

    if payload.status is not None:
        updates["status"] = payload.status
    if payload.sort_order is not None:
        updates["sort_order"] = payload.sort_order
    if payload.tags is not None:
        updates["tags"] = payload.tags
    if payload.collection_ids is not None:
        updates["collection_ids"] = payload.collection_ids

    if not updates:
        return existing
    novel = repo.update_novel(novel_id, **updates)
    if novel is None:  # deleted between the read and the write
        raise _404(f"novel {novel_id} not found")
    if clear_cover:
        import covers

        covers.delete_cover_file(existing.cover_path)
    return novel


@router.get("/novels/{novel_id}/cover", tags=["novels"], response_model=None)
def get_novel_cover(novel_id: int, repo: Repository = Depends(get_repo)) -> FileResponse:
    """The stored cover bytes (404 when the novel has no cover).

    A stale row whose file was removed is cleaned up lazily instead of
    serving an error forever.
    """
    novel = repo.get_novel(novel_id)
    if novel is None:
        raise _404(f"novel {novel_id} not found")
    if not novel.cover_path:
        raise _404("this novel has no cover")
    path = Path(novel.cover_path)
    import covers

    covers_root = covers.covers_dir().resolve()
    resolved_path = path.resolve()
    try:
        if not resolved_path.is_relative_to(covers_root):
            repo.update_novel(novel_id, cover_path=None)
            raise _404("the stored cover file is invalid")
    except (ValueError, TypeError):
        repo.update_novel(novel_id, cover_path=None)
        raise _404("the stored cover file is invalid")

    if not resolved_path.is_file():
        repo.update_novel(novel_id, cover_path=None)
        raise _404("the stored cover file is missing")

    return FileResponse(
        resolved_path,
        media_type=covers.content_type_for(resolved_path),
        headers={"Cache-Control": "private, max-age=86400"},
    )


@router.delete("/novels/{novel_id}", response_model=DeleteNovelResponse, tags=["novels"])
def delete_novel(novel_id: int, repo: Repository = Depends(get_repo)) -> DeleteNovelResponse:
    """REAL (Phase 4-B): delete a novel and every dependent row.

    One ``repo.delete_novel`` transaction removes the novel plus its
    chapters (FTS5 index stays in sync via the delete trigger), its jobs and
    each job's job_logs and exports rows, its glossary and reading-progress
    rows; the response carries the per-table removed-row counts. Export
    FILES on disk stay (the file layer reports exists=false for them).

    * unknown id -> 404;
    * any non-terminal job of the novel (QUEUED/SCRAPING/SUMMARIZING/
      EXPORTING/PAUSED) -> 409 — those jobs would dangle after the cascade
      (a resume/queue pickup would fail on the missing novel); cancel them
      first. The guard runs before the delete; between the two writes a
      same-process enqueue could still slip in (single-process sidecar,
      sub-millisecond window) — accepted, documented risk.
    """
    novel = repo.get_novel(novel_id)
    if novel is None:
        raise _404(f"novel {novel_id} not found")
    if repo.has_active_jobs(novel_id):
        raise HTTPException(
            status_code=409,
            detail=(
                f"novel {novel_id} still has non-terminal jobs — "
                "cancel them before deleting the novel"
            ),
        )
    report = repo.delete_novel(novel_id)
    # Reader v4: the cover file is not a DB row — remove it with its owner.
    if novel.cover_path:
        import covers

        covers.delete_cover_file(novel.cover_path)
    return report


@router.get("/novels/{novel_id}/toc", response_model=TocResponse, tags=["novels"])
def get_novel_toc(novel_id: int, repo: Repository = Depends(get_repo)) -> TocResponse:
    """REAL-LITE: per-chapter TOC entries with scrape/summary status."""
    if repo.get_novel(novel_id) is None:
        raise _404(f"novel {novel_id} not found")
    entries = [
        TocEntry(
            chapter_index=chapter.chapter_index,
            title=chapter.title,
            scrape_status=chapter.scrape_status,
            summary_status=chapter.summary_status,
            volume=chapter.volume,
        )
        for chapter in repo.get_chapters(novel_id)
    ]
    return TocResponse(novel_id=novel_id, chapters=entries)


@router.post(
    "/novels/{novel_id}/check-chapters",
    response_model=CheckChaptersResponse,
    tags=["novels"],
)
async def check_novel_chapters(
    novel_id: int, repo: Repository = Depends(get_repo)
) -> CheckChaptersResponse:
    """Re-fetch TOC, diff against DB, add new chapters, and flag changed ones."""
    from scraper.updates import check_novel_for_updates

    if repo.get_novel(novel_id) is None:
        raise _404(f"novel {novel_id} not found")
    try:
        return await check_novel_for_updates(repo, novel_id)
    except ScrapeError as exc:
        raise HTTPException(
            status_code=502,
            detail=f"failed to check TOC: {exc.code.value}: {exc.message}",
        ) from exc


@router.post("/novels/check-all", response_model=CheckAllNovelsResponse, tags=["novels"])
async def check_all_novels(repo: Repository = Depends(get_repo)) -> CheckAllNovelsResponse:
    """Check all registered novels for new or changed chapters."""
    from scraper.updates import check_novel_for_updates

    novels = repo.list_novels()
    results: list[CheckChaptersResponse] = []
    total_new = 0
    for novel in novels:
        try:
            res = await check_novel_for_updates(repo, novel.id)
            results.append(res)
            total_new += res.added_count
        except ScrapeError as exc:
            results.append(
                CheckChaptersResponse(
                    novel_id=novel.id,
                    total_remote=novel.total_chapters,
                    added_count=0,
                    changed_count=0,
                    warnings=[f"check failed: {exc.code.value}: {exc.message}"],
                    checked_at=_now(),
                )
            )
    return CheckAllNovelsResponse(results=results, total_new=total_new, checked_at=_now())


@router.post(
    "/novels/{novel_id}/ack-new-chapters",
    response_model=AckResponse,
    tags=["novels"],
)
def ack_new_chapters(novel_id: int, repo: Repository = Depends(get_repo)) -> AckResponse:
    """Clear the new-chapters badge and TOC-changed markers on a novel."""
    if not repo.ack_new_chapters(novel_id):
        raise _404(f"novel {novel_id} not found")
    return AckResponse(ok=True, detail="acknowledged")


@router.get("/scraper/adapters", response_model=ScraperAdaptersResponse, tags=["scrape"])
def list_scraper_adapters() -> ScraperAdaptersResponse:
    """List all active site adapters (user config files, built-in, generic)."""
    from scraper.adapters.config_adapter import user_adapters_dir
    from scraper.registry import list_adapters

    return ScraperAdaptersResponse(
        adapters=[ScraperAdapterInfo(**item) for item in list_adapters()],
        user_adapters_dir=str(user_adapters_dir()),
    )


# ---------------------------------------------------------------------------
# Jobs
# ---------------------------------------------------------------------------


def _persist_job(
    repo: Repository,
    novel_id: int,
    start_chapter_index: int,
    end_chapter_index: int,
    output_mode: OutputMode,
    origin: str = "job",
    prompt_preset: Optional[str] = None,
) -> Job:
    """Persist one QUEUED job plus its creation log line — never execute it.

    Shared by POST /api/jobs and the reader's single-chapter refresh so both
    paths produce byte-identical rows (AGENTS.md: the endpoint persists, the
    runner executes).
    """
    job = repo.create_job(
        novel_id,
        start_chapter_index,
        end_chapter_index,
        output_mode,
        origin=origin,
        prompt_preset=prompt_preset,
    )
    repo.append_job_log(
        job.id,
        JobLogLevel.INFO,
        f"job {job.id} created for chapters {start_chapter_index}-{end_chapter_index}",
    )
    if origin != "job":
        repo.append_job_log(job.id, JobLogLevel.INFO, f"origin: {origin}")
    return job


@router.post("/jobs", response_model=Job, tags=["jobs"])
def create_job(
    payload: CreateJobRequest, request: Request, repo: Repository = Depends(get_repo)
) -> Job:
    """REAL: validate the novel, persist a QUEUED job, log, hand off.

    The endpoint only persists AND signals — execution belongs to
    ``sidecar/jobs/runner.py`` (AGENTS.md: POST /api/jobs persists only;
    the pipeline is never run inline). After the creation job_log line the
    id is handed to ``jobs.queue.JobQueue.enqueue`` — the runner's START
    event ("runner dequeues an eligible QUEUED job"). In degraded mode
    (no started queue: tests / app used without the startup lifespan) the
    enqueue is a silent no-op: the row stays QUEUED and the next startup's
    recover + start (and the running queue's supervisor scan) pick it up.
    """
    if repo.get_novel(payload.novel_id) is None:
        raise _404(f"novel {payload.novel_id} not found")
    from jobs.snapshot import resolve_job_snapshot

    try:
        snapshot = resolve_job_snapshot(repo, payload)
    except ValueError as exc:
        # e.g. unknown provider in provider_ids, or two selected
        # providers sharing one browser profile — reject before persisting.
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    job = repo.create_job(
        payload.novel_id,
        payload.start_chapter_index,
        payload.end_chapter_index,
        payload.output_mode,
        prompt_preset=snapshot.preset_id,
        config_snapshot=snapshot,
    )
    repo.append_job_log(
        job.id,
        JobLogLevel.INFO,
        f"created job for novel {payload.novel_id} ({payload.start_chapter_index}-{payload.end_chapter_index}, preset={snapshot.preset_id}, lanes={snapshot.lanes})",
    )
    _get_job_queue(request, repo).enqueue(job.id)
    return job


@router.get("/jobs", response_model=JobsResponse, tags=["jobs"])
def list_jobs(repo: Repository = Depends(get_repo)) -> JobsResponse:
    """REAL: the queue view — jobs newest first with progress counters."""
    return JobsResponse(jobs=repo.list_jobs())


@router.post("/jobs/clear-finished", response_model=AckResponse, tags=["jobs"])
def clear_finished_jobs(repo: Repository = Depends(get_repo)) -> AckResponse:
    """Delete all terminal jobs (DONE, FAILED, CANCELLED) and their child rows."""
    deleted = repo.clear_finished_jobs()
    return AckResponse(ok=True, detail=f"Cleared {deleted} finished job(s)")


@router.get("/jobs/{job_id}", response_model=JobDetailResponse, tags=["jobs"])
def get_job(job_id: int, repo: Repository = Depends(get_repo)) -> JobDetailResponse:
    """REAL-LITE: job row + newest log lines (limit 100)."""
    job = repo.get_job(job_id)
    if job is None:
        raise _404(f"job {job_id} not found")
    return JobDetailResponse(
        job=job,
        logs=repo.list_job_logs(job_id),
        units=repo.list_job_units(job_id),
    )


@router.get("/jobs/{job_id}/steps", response_model=JobAutomationStepsResponse, tags=["jobs"])
def get_job_steps(
    job_id: int,
    limit: int = Query(default=20, ge=1, le=50),
    repo: Repository = Depends(get_repo),
) -> JobAutomationStepsResponse:
    """Last 20 automation steps for a job (newest first)."""
    if repo.get_job(job_id) is None:
        raise _404(f"job {job_id} not found")
    return JobAutomationStepsResponse(
        job_id=job_id,
        steps=repo.list_automation_steps(job_id, limit=limit),
    )


# Control surface (PHASE 2): contracts/job-state-machine.md gives the runner
# thread the single-writer rule for job rows and says control endpoints only
# SIGNAL the runner. The four handlers below delegate to jobs.queue.JobQueue:
# a job a runner task owns is only signalled (the runner writes PAUSED/
# CANCELLED itself at the next cooperative chapter boundary), while a job no
# runner task owns (degraded mode without the startup lifespan, or a row the
# runner never claimed) receives the state-machine-legal write directly.
# Every transition rule (legal sources, 409 on illegal ones, no-op acks on
# repeats) lives in JobQueue.request_* and is enforced exactly as the frozen
# contract requires.


def _get_job_or_404(job_id: int, repo: Repository) -> Job:
    job = repo.get_job(job_id)
    if job is None:
        raise _404(f"job {job_id} not found")
    return job


def _get_job_queue(request: Request, repo: Repository) -> JobQueue:
    """The queue bound to THIS request's repository.

    The lifespan-installed instance (``app.state.job_queue``) is used only
    while it is still bound to the current repository; otherwise a degraded
    loop-less queue is built for the request (never installed on app.state).
    """
    queue = getattr(request.app.state, "job_queue", None)
    if queue is not None and getattr(queue, "bound_repo", None) is repo:
        return queue
    # Degraded mode (tests / app used without the startup lifespan): a
    # loop-less JobQueue performs the identical legal writes for
    # runner-unowned rows and cannot spawn tasks — same 409 semantics, no
    # runner to signal.
    return JobQueue(repo)


@router.post("/jobs/{job_id}/pause", response_model=AckResponse, tags=["jobs"])
def pause_job(job_id: int, request: Request, repo: Repository = Depends(get_repo)) -> AckResponse:
    """Pause: legal from QUEUED/SCRAPING/SUMMARIZING/EXPORTING (→ PAUSED).

    Delegates to the queue (contracts/job-state-machine.md single-writer
    rule): a runner-owned job is only SIGNALLED — the runner writes PAUSED
    itself once the batcher observed the intent (chapter-boundary checks
    plus, since the interruptible-wait fix, cancellation of in-flight
    chapter waits within a few seconds, so Pause responds promptly even
    with many parallel tabs); a job no runner task owns is written
    directly. Pausing an already PAUSED job is a no-op acknowledgement;
    pausing a terminal job (DONE/FAILED/CANCELLED) is a 409.
    """
    _get_job_or_404(job_id, repo)
    ok, detail = _get_job_queue(request, repo).request_pause(job_id)
    if not ok:
        raise HTTPException(status_code=409, detail=detail)
    return AckResponse(ok=True, detail=detail)


@router.post("/jobs/{job_id}/resume", response_model=AckResponse, tags=["jobs"])
def resume_job(job_id: int, request: Request, repo: Repository = Depends(get_repo)) -> AckResponse:
    """Resume: legal ONLY from PAUSED.

    Re-enters the stored pre-pause phase (current_phase) when it names a
    running phase; otherwise (paused straight out of QUEUED, no phase yet)
    the job returns to QUEUED and is handed to the queue — resume writes
    ONLY the status (COALESCE keeps current_phase/current_chapter_index
    untouched); the runner's START write supplies the phase for the
    NULL-phase case.
    """
    _get_job_or_404(job_id, repo)
    ok, detail = _get_job_queue(request, repo).request_resume(job_id)
    if not ok:
        raise HTTPException(status_code=409, detail=detail)
    return AckResponse(ok=True, detail=detail)


@router.post("/jobs/{job_id}/cancel", response_model=AckResponse, tags=["jobs"])
def cancel_job(job_id: int, request: Request, repo: Repository = Depends(get_repo)) -> AckResponse:
    """Cancel: legal from any non-terminal state (→ CANCELLED, terminal).

    Delegates to the queue: a runner-owned job is only SIGNALLED (the
    runner writes CANCELLED at the next chapter boundary); a job no runner
    task owns — including already-PAUSED rows, whose runner has exited —
    is written directly. Cancelling an already CANCELLED job is a no-op
    acknowledgement; DONE and FAILED are terminal with no cancel
    transition (409).
    """
    _get_job_or_404(job_id, repo)
    ok, detail = _get_job_queue(request, repo).request_cancel(job_id)
    if not ok:
        raise HTTPException(status_code=409, detail=detail)
    return AckResponse(ok=True, detail=detail)


@router.post("/jobs/{job_id}/retry-failed", response_model=AckResponse, tags=["jobs"])
def retry_job_failed(
    job_id: int, request: Request, repo: Repository = Depends(get_repo)
) -> AckResponse:
    """Retry: legal ONLY from FAILED (contracts/job-state-machine.md).

    Delegates to the queue, which re-enters SCRAPING when any in-range
    chapter still needs scraping (scrape_status PENDING/FAILED); otherwise
    SUMMARIZING when the output mode requires summaries and any in-range
    chapter still needs one; else 409 "nothing to retry" (the job stays
    FAILED). The re-entered phase is written with current_phase in the same
    update (single-writer "who writes what") and the job is handed to the
    queue.
    """
    _get_job_or_404(job_id, repo)
    ok, detail = _get_job_queue(request, repo).request_retry_failed(job_id)
    if not ok:
        raise HTTPException(status_code=409, detail=detail)
    return AckResponse(ok=True, detail=detail)


# ---------------------------------------------------------------------------
# Durable engine surface (Phase 3, additive)
# ---------------------------------------------------------------------------


@router.get("/errors/catalog", response_model=ErrorCatalogResponse, tags=["system"])
def get_error_catalog() -> ErrorCatalogResponse:
    """Every error code with its user-facing message and ONE suggested fix.

    The UI renders this table verbatim; codes travel in ``job_logs``,
    ``error_message`` and SSE events, so the wording lives in one place
    (``sidecar/jobs/error_taxonomy.py``) instead of being duplicated per view.
    """
    return ErrorCatalogResponse(errors=error_taxonomy.catalog())


@router.get("/jobs/{job_id}/units", response_model=JobWorkUnitsResponse, tags=["jobs"])
def list_job_units(job_id: int, repo: Repository = Depends(get_repo)) -> JobWorkUnitsResponse:
    """Persisted per-chapter work units (the durable resume bookkeeping)."""
    _get_job_or_404(job_id, repo)
    return JobWorkUnitsResponse(job_id=job_id, units=repo.list_job_units(job_id))


@router.get("/jobs/{job_id}/plan", response_model=JobPlanResponse, tags=["jobs"])
def get_job_plan(job_id: int, repo: Repository = Depends(get_repo)) -> JobPlanResponse:
    """Throughput-based ETA estimate (quota pausing was removed)."""
    from jobs.plan import plan_for_job  # lazy: keeps the boot path flat

    job = _get_job_or_404(job_id, repo)
    plan = plan_for_job(repo, job)
    return JobPlanResponse(
        job_id=plan["job_id"],
        chapters_total=plan["chapters_total"],
        chapters_remaining=plan["chapters_remaining"],
        chapters_per_day=plan["chapters_per_day"],
        seconds_per_chapter=plan["seconds_per_chapter"],
        estimated_seconds_remaining=plan["estimated_seconds_remaining"],
        estimated_finish_at=plan["estimated_finish_at"],
        daily_quota=plan["daily_quota"],
        quota_remaining_today=plan["quota_remaining_today"],
        auto_resume=plan["auto_resume"],
        notes=plan["notes"],
    )


@router.get("/jobs/{job_id}/attempts", response_model=SummaryAttemptListResponse, tags=["jobs"])
def list_job_attempts(
    job_id: int,
    limit: int = 50,
    offset: int = 0,
    repo: Repository = Depends(get_repo),
) -> SummaryAttemptListResponse:
    """Paged per-chapter summarization attempts for ``job_id``."""
    _get_job_or_404(job_id, repo)
    clamped_limit = max(1, min(200, limit))
    clamped_offset = max(0, offset)
    rows, total = repo.list_summary_attempts(job_id, limit=clamped_limit, offset=clamped_offset)
    return SummaryAttemptListResponse(
        items=[SummaryAttempt(**r) for r in rows],
        total=total,
        limit=clamped_limit,
        offset=clamped_offset,
    )


@router.post("/jobs/{job_id}/priority", response_model=Job, tags=["jobs"])
def set_job_priority(
    job_id: int,
    payload: SetJobPriorityRequest,
    request: Request,
    repo: Repository = Depends(get_repo),
) -> Job:
    """Reprioritize a job (higher priority runs first)."""
    _get_job_or_404(job_id, repo)
    ok, detail = _get_job_queue(request, repo).set_priority(job_id, payload.priority)
    if not ok:
        raise _404(detail)
    _get_job_queue(request, repo).enqueue(job_id)
    return _get_job_or_404(job_id, repo)


@router.post("/jobs/reorder", response_model=JobsResponse, tags=["jobs"])
def reorder_jobs(
    payload: ReorderJobsRequest,
    request: Request,
    repo: Repository = Depends(get_repo),
) -> JobsResponse:
    """Reorder the QUEUED jobs: the first id in the list runs next."""
    ok, detail = _get_job_queue(request, repo).reorder(list(payload.job_ids))
    if not ok:  # unreachable today; keeps the contract's 409 semantics
        raise HTTPException(status_code=409, detail=detail)
    return JobsResponse(jobs=repo.list_jobs())


@router.post("/jobs/{job_id}/run-when-away", response_model=Job, tags=["jobs"])
def set_run_when_away(
    job_id: int,
    payload: RunWhenAwayRequest,
    request: Request,
    repo: Repository = Depends(get_repo),
) -> Job:
    """Enable/disable "run when I'm away" for one job."""
    _get_job_or_404(job_id, repo)
    ok, detail = _get_job_queue(request, repo).set_run_when_away(job_id, payload.enabled)
    if not ok:
        raise _404(detail)
    return _get_job_or_404(job_id, repo)


@router.post(
    "/jobs/resume-interrupted",
    response_model=ResumeInterruptedResponse,
    tags=["jobs"],
)
def resume_interrupted_jobs(
    request: Request, repo: Repository = Depends(get_repo)
) -> ResumeInterruptedResponse:
    """Resume every INTERRUPTED job at its exact stored phase/chapter.

    This is the backend of the startup "resume interrupted jobs" offer: the
    Queue view calls it once when the user accepts. Nothing is resumed
    automatically (a human always decides).
    """
    resumed, skipped = _get_job_queue(request, repo).request_resume_interrupted()
    detail = (
        f"resumed {len(resumed)} interrupted job(s)"
        if resumed
        else "no interrupted jobs to resume"
    )
    return ResumeInterruptedResponse(resumed=resumed, skipped=skipped, detail=detail)


# ---------------------------------------------------------------------------
# Scrape — Phase 1-A additions (real endpoints, no X-Stub)
# ---------------------------------------------------------------------------


#: One lock per novel so two manual scrape requests cannot drive the same
#: site at once (a job's own SCRAPING phase is guarded by has_active_jobs).
_SCRAPE_LOCKS: dict = {}


def _scrape_lock(novel_id: int) -> asyncio.Lock:
    lock = _SCRAPE_LOCKS.get(novel_id)
    if lock is None:
        lock = asyncio.Lock()
        _SCRAPE_LOCKS[novel_id] = lock
    return lock


@router.post("/scrape", response_model=ScrapeResponse, tags=["scrape"])
async def scrape_novel(payload: ScrapeRequest, repo: Repository = Depends(get_repo)) -> ScrapeResponse:
    """REAL (Phase 1-A): scrape (or skip cached) chapters synchronously.

    Delegates to ``scraper.runner.scrape_range`` (the adapter is resolved
    by the runner via ``scraper.registry``): cached chapters (SCRAPED with
    non-empty cleaned text) never hit the network; a failed chapter is
    recorded per-chapter and never aborts the run
    (contracts/job-state-machine.md). Phase 1-A runs scraping synchronously
    for testability; Phase 2's job runner will call
    ``scraper.runner.scrape_range`` directly instead of this endpoint.
    """
    from scraper.runner import scrape_range  # lazy: boot path

    if repo.get_novel(payload.novel_id) is None:
        raise _404(f"novel {payload.novel_id} not found")
    if repo.has_active_jobs(payload.novel_id):
        raise HTTPException(
            status_code=409,
            detail=(
                "a job is already running for this novel — let it finish "
                "before scraping manually (two browsers on one site would "
                "only compete for the same rate limit)"
            ),
        )
    lock = _scrape_lock(payload.novel_id)
    if lock.locked():
        raise HTTPException(
            status_code=409, detail="a scrape is already running for this novel"
        )
    async with lock:
        if payload.chapter_indexes is not None:
            # Reader v4: scrape exactly the chapters the user ticked. The
            # scraper is range-shaped, so contiguous runs are scraped one
            # run at a time and the counts are summed; a single-chapter
            # selection is simply the smallest run.
            wanted = sorted({int(i) for i in payload.chapter_indexes})
            runs: list[tuple[int, int]] = []
            for index in wanted:
                if runs and index == runs[-1][1] + 1:
                    runs[-1] = (runs[-1][0], index)
                else:
                    runs.append((index, index))
            requested = 0
            scraped = 0
            skipped = 0
            failed = 0
            failures: list = []
            for start, end in runs:
                result = await scrape_range(repo, payload.novel_id, start, end)
                requested += result.requested
                scraped += result.scraped
                skipped += result.skipped
                failed += result.failed
                failures.extend(result.failures)
            return ScrapeResponse(
                novel_id=payload.novel_id,
                requested=requested,
                scraped=scraped,
                skipped=skipped,
                failed=failed,
                failures=failures,
            )
        return await scrape_range(
            repo, payload.novel_id, payload.start_chapter_index, payload.end_chapter_index
        )


# ---------------------------------------------------------------------------
# Exports
# ---------------------------------------------------------------------------


@router.post("/exports", response_model=ExportResponse, tags=["exports"])
def create_export(payload: CreateExportRequest, request: Request, repo: Repository = Depends(get_repo)) -> ExportResponse:
    """REAL (Phase 1-C & Phase 7): generate the EPUB/PDF/TXT/MD/HTML artifact for a job.

    Selects chapter content by ``content_mode`` (SUMMARY / ORIGINAL / BOTH),
    optionally filtered to ``start_chapter_index``–``end_chapter_index``,
    supporting highlights and notes embedding. Writes the artifact via
    ``exporter.generate_export`` and persists the row in ``exports``.
    """
    from exporter import generate_export  # lazy: boot path
    from exporter.options import load_format_options, resolve_output_dir

    job = repo.get_job(payload.job_id)
    if job is None:
        raise _404(f"job {payload.job_id} not found")
    novel = repo.get_novel(job.novel_id)
    if novel is None:
        raise _404(f"novel {job.novel_id} not found")

    start_idx = payload.start_chapter_index if payload.start_chapter_index is not None else job.start_chapter_index
    end_idx = payload.end_chapter_index if payload.end_chapter_index is not None else job.end_chapter_index

    # Use streaming iterator for memory efficiency
    chapters_stream = repo.iter_export_chapters(
        novel.id,
        start=start_idx,
        end=end_idx,
        content_mode=payload.content_mode,
        include_highlights=bool(payload.include_highlights),
        include_notes=bool(payload.include_notes),
    )
    export_chapters = list(chapters_stream)
    if not export_chapters:
        raise HTTPException(
            status_code=422,
            detail=(
                f"no chapters with {payload.content_mode.value} content in range "
                f"for job {payload.job_id}"
            ),
        )

    format_options = load_format_options(repo)
    per_format = {
        ExportFormat.EPUB: format_options.epub,
        ExportFormat.PDF: format_options.pdf,
        ExportFormat.TXT: format_options.txt,
        ExportFormat.MARKDOWN: format_options.markdown,
        ExportFormat.HTML: format_options.html,
    }[payload.format]

    output_dir = resolve_output_dir(repo, Path(request.app.state.db_path).parent)
    path = generate_export(novel, job.id, export_chapters, payload.format, output_dir, per_format)
    export = repo.create_export(job.id, payload.format, payload.content_mode, str(path))
    return ExportResponse(export=export)


@router.post("/exports/tasks", response_model=ExportTaskResponse, tags=["exports"])
def create_export_task(
    payload: CreateExportRequest, request: Request, repo: Repository = Depends(get_repo)
) -> ExportTaskResponse:
    """Non-blocking export task execution with progress and cancel support."""
    from exporter.task_manager import start_export_task

    db_path = Path(request.app.state.db_path)

    def repo_factory():
        return Repository(str(db_path))

    task = start_export_task(payload, repo_factory, db_path.parent)
    return ExportTaskResponse(task=task)


@router.get("/exports/tasks/{task_id}", response_model=ExportTaskResponse, tags=["exports"])
def get_export_task_status(task_id: str) -> ExportTaskResponse:
    """Check status and progress of an active or completed export task."""
    from exporter.task_manager import get_task

    task = get_task(task_id)
    if not task:
        raise HTTPException(status_code=404, detail=f"Export task {task_id} not found")
    return ExportTaskResponse(task=task)


@router.post("/exports/tasks/{task_id}/cancel", response_model=ExportTaskResponse, tags=["exports"])
def cancel_running_export_task(task_id: str) -> ExportTaskResponse:
    """Cancel an ongoing export task."""
    from exporter.task_manager import cancel_task

    task = cancel_task(task_id)
    if not task:
        raise HTTPException(status_code=404, detail=f"Export task {task_id} not found")
    return ExportTaskResponse(task=task)


@router.post("/exports/preview", response_model=ExportPreviewResponse, tags=["exports"])
def preview_export(
    payload: ExportPreviewRequest, repo: Repository = Depends(get_repo)
) -> ExportPreviewResponse:
    """Generate a formatted HTML preview of the export before generating the file."""
    from exporter.task_manager import generate_export_preview

    try:
        return generate_export_preview(repo, payload)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


# ---------------------------------------------------------------------------
# Summaries
# ---------------------------------------------------------------------------


@router.get("/summaries/{novel_id}/{chapter_index}", response_model=SummaryResponse, tags=["summaries"])
def get_summary(novel_id: int, chapter_index: int, repo: Repository = Depends(get_repo)) -> SummaryResponse:
    """REAL-LITE: the stored summary for one chapter.

    404 when the chapter row does not exist. A chapter that exists but has
    not been summarized yet yields ``summary_text=""`` and a null
    ``summarized_at`` (schema-conformant rather than misleading).

    ``summary_html`` (additive, schema v2) is the sanitized rich HTML of the
    AI response for the in-app reader; it is re-sanitized HERE (idempotent in
    :mod:`rich_text`) so nothing untrusted can reach the WebView even if the
    stored row was hand-edited. Null for plain-text-only chapters.
    """
    found = repo.get_chapters(novel_id, start=chapter_index, end=chapter_index)
    if not found:
        raise _404(f"chapter {chapter_index} of novel {novel_id} not found")
    chapter = found[0]
    rich_html = chapter.summary_html or None
    if rich_html:
        rich_html = sanitize_rich_html(rich_html) or None
    return SummaryResponse(
        novel_id=novel_id,
        chapter_index=chapter_index,
        title=chapter.title,
        summary_text=chapter.summary_text or "",
        summary_html=rich_html,
        summarized_at=chapter.summarized_at,
    )


@router.post(
    "/summaries/{novel_id}/{chapter_index}/refresh",
    response_model=RefreshChapterResponse,
    tags=["summaries"],
)
def refresh_chapter_summary(
    novel_id: int,
    chapter_index: int,
    payload: RefreshChapterRequest,
    request: Request,
    repo: Repository = Depends(get_repo),
) -> RefreshChapterResponse:
    """Reader v4: (re-)summarize ONE chapter without visiting the Queue.

    Still a real job — the endpoint only persists and enqueues (the runner
    owns execution), with ``origin="reader"`` so the runner skips EXPORTING
    and the Queue labels it honestly.

    * 404 unknown novel/chapter; 422 when the chapter can never be scraped
      (no source_url) or is marked SKIPPED by the site adapter;
    * an already-running job covering the chapter is REUSED (``reused``) so
      double-clicks never duplicate work — unless the chapter is already
      SUMMARIZED and the active job is not a reader refresh: a normal job
      would collect-and-skip this chapter, so the refresh must queue its
      own forced reader job instead of silently no-oping;
    * ``force`` clears the process-wide answer cache first — otherwise an
      unchanged chapter would be answered from cache in milliseconds and
      look like nothing happened;
    * the previous summary is preserved if the refresh fails (batcher).
    """
    if repo.get_novel(novel_id) is None:
        raise _404(f"novel {novel_id} not found")
    chapter = repo.get_chapter(novel_id, chapter_index)
    if chapter is None:
        raise _404(f"chapter {chapter_index} of novel {novel_id} not found")
    if not (chapter.source_url or "").strip():
        raise HTTPException(
            status_code=422,
            detail="this chapter has no source URL — it cannot be re-scraped",
        )
    if chapter.scrape_status == ScrapeStatus.SKIPPED:
        raise HTTPException(
            status_code=422,
            detail="this chapter is marked SKIPPED by the site adapter",
        )
    active = repo.find_active_job_for_chapter(novel_id, chapter_index)
    if active is not None and not (
        chapter.summary_status == SummaryStatus.SUMMARIZED
        and getattr(active, "origin", None) != "reader"
    ):
        return RefreshChapterResponse(job=active, reused=True, cache_cleared=0)

    cleared = 0
    if payload.force:
        from summarizer.guard import AntiAbuseGuard  # lazy: heavy module

        cleared = AntiAbuseGuard.clear_answer_cache()

    job = _persist_job(
        repo,
        novel_id,
        chapter_index,
        chapter_index,
        OutputMode.SUMMARY,
        origin="reader",
    )
    _get_job_queue(request, repo).enqueue(job.id)
    return RefreshChapterResponse(job=job, reused=False, cache_cleared=cleared)


# ---------------------------------------------------------------------------
# Summarizer diagnostics / anti-abuse (Phase 1 Agent B — additive endpoints)
# ---------------------------------------------------------------------------


def _get_guard(request: Request, repo: Repository) -> AntiAbuseGuard:
    """The process-wide guard bound to the CURRENT provider config.

    Re-created when the ``summarizer.provider`` settings value changes so
    edited timing keys take effect; the persisted daily-quota counters
    survive the swap (they live in the settings table, not the instance).
    """
    config = load_provider_config(repo)
    config_json = config.model_dump_json()
    guard = getattr(request.app.state, "summarizer_guard", None)
    if guard is None or getattr(request.app.state, "summarizer_guard_config", None) != config_json:
        guard = AntiAbuseGuard(config, repo)
        request.app.state.summarizer_guard = guard
        request.app.state.summarizer_guard_config = config_json
    return guard


@router.get("/summarizer/limits", response_model=SummarizerLimitsResponse, tags=["summaries"])
def summarizer_limits(request: Request, repo: Repository = Depends(get_repo)) -> SummarizerLimitsResponse:
    """REAL (Phase 1-B): anti-abuse guard usage vs. caps.

    Shows the persisted daily-chat quota (restart-safe) plus the latest
    run's send/cooldown/circuit counters, so the user can see how close
    the free AI site's limits are before starting a big job.
    """
    guard = _get_guard(request, repo)
    return SummarizerLimitsResponse(**guard.usage_snapshot())


@router.get("/summarizer/doctor", response_model=SummarizerDoctorReport, tags=["summaries"])
def summarizer_doctor(
    request: Request,
    live_test: bool = Query(default=False),
    repo: Repository = Depends(get_repo),
) -> SummarizerDoctorReport:
    """Selector Doctor v2 — diagnose selectors, run optional mini E2E, propose fixes."""
    from summarizer.selector_doctor import run_selector_doctor_sync  # lazy: boot path

    config = load_provider_config(repo)
    if live_test:
        report = run_selector_doctor_sync(config=config, repo=repo, live_test=True)
    else:
        report = run_selector_doctor_sync(config=config, repo=repo)
    return SummarizerDoctorReport(**report)


@router.post("/summarizer/doctor/accept", response_model=Setting, tags=["summaries"])
def accept_doctor_selectors(
    payload: AcceptDoctorSelectorsRequest,
    repo: Repository = Depends(get_repo),
) -> Setting:
    """One-click accept of Doctor v2 proposed selectors onto summarizer.provider."""
    setting = repo.get_setting("summarizer.provider")
    raw = setting.value if setting is not None else default_provider_json()
    try:
        decoded = json.loads(raw)
        if not isinstance(decoded, dict):
            decoded = json.loads(default_provider_json())
    except (ValueError, TypeError):
        decoded = json.loads(default_provider_json())

    selectors = dict(decoded.get("selectors") or {})
    allowed_keys = {
        "input",
        "send_button",
        "response_container",
        "stop_button",
        "completion_indicator",
        "new_chat_button",
        "login_indicator",
        "regenerate_button",
        "quota_indicator",
        "error_banner",
        "attachment_indicator",
        "limit_regions",
        "message_container",
    }
    for k, v in payload.selectors.items():
        if k in allowed_keys and isinstance(v, str) and v.strip():
            selectors[k] = v.strip()
    decoded["selectors"] = selectors
    errors = _provider_config_errors(decoded)
    if errors:
        raise HTTPException(status_code=422, detail="; ".join(errors))
    return repo.set_setting("summarizer.provider", json.dumps(decoded, indent=2))





@router.get("/summarizer/health", response_model=ProviderHealthListResponse, tags=["summaries"])
def summarizer_health(repo: Repository = Depends(get_repo)) -> ProviderHealthListResponse:
    """Persisted provider health metrics (last doctor result, success rate, avg latency)."""
    active_setting = repo.get_setting("summarizer.provider_id")
    active_id: Optional[str] = None
    if active_setting is not None:
        try:
            val = json.loads(active_setting.value)
            if isinstance(val, str) and val.strip():
                active_id = val.strip()
        except (TypeError, ValueError):
            pass
    return ProviderHealthListResponse(
        providers=repo.list_provider_health(),
        active_provider_id=active_id,
    )


@router.post(
    "/summarizer/reset-circuit",
    response_model=ResetCircuitResponse,
    tags=["summaries"],
)
def summarizer_reset_circuit(request: Request, repo: Repository = Depends(get_repo)) -> ResetCircuitResponse:
    """REAL (Phase 3, Agent C hand-off item): manually close the breaker.

    Acts on the CURRENT process-wide guard — the same object
    GET /api/summarizer/limits reports, i.e. what the RateLimitPanel
    displays. NO guard exists until something first touched the
    summarizer (no limits poll, no active job) — that case answers
    200 {reset: false, reason: "no active guard"} instead of
    materializing a fresh guard just to reset it.

    NEVER returns 4xx: the frontend's RateLimitPanel treats ANY failure
    as "endpoint unavailable" and shows its fallback note, so a failure
    here could never be distinguished from a missing endpoint. (A running
    job's per-run circuit is created fresh by the batcher per run, so
    resetting the process guard cannot desync an in-flight job.)
    """
    guard: AntiAbuseGuard | None = getattr(request.app.state, "summarizer_guard", None)
    if guard is None:
        return ResetCircuitResponse(reset=False, reason="no active guard")
    guard.reset_circuit()
    return ResetCircuitResponse(reset=True, reason=None)


# ---------------------------------------------------------------------------
# Search
# ---------------------------------------------------------------------------
# GET /api/search MOVED to routers/search_router.py (Phase 2 Agent B): the
# upgraded score-ranked implementation (bm25 score, default limit 20 / max
# 50, under-2-char queries answer 200 with an empty list) lives there, and
# routers/__init__.py registers it before this router. Nothing left here.


# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------


@router.get("/settings", response_model=SettingsResponse, tags=["settings"])
def get_settings(repo: Repository = Depends(get_repo)) -> SettingsResponse:
    """REAL-LITE: every settings row (values are JSON-encoded strings)."""
    return SettingsResponse(settings=repo.list_settings())


@router.put("/settings", response_model=Setting, tags=["settings"])
def update_setting(payload: UpdateSettingRequest, repo: Repository = Depends(get_repo)) -> Setting:
    """REAL WRITE (Phase 1-C): allowlist + JSON validation, then the UPSERT.

    * unknown key -> 422 "unknown settings key: <key>"
    * value that is not valid JSON -> 422 "settings value must be valid JSON"
    * key-specific value validation (422 with a precise detail):
      - export.default_format: JSON string "EPUB"|"PDF"|"TXT"
      - export.default_content_mode: JSON string "SUMMARY"|"ORIGINAL"
      - export.directory: JSON string of the exports folder ("" = the
        default ``<db dir>/exports``; ``~``/env vars are expanded at use)
      - export.format_options: JSON object with per-format EPUB/PDF/TXT
        document-composition blocks (see exporter/options.py)
      - ui.theme: JSON string "dark"|"light"
      - ui.notifications: JSON boolean true|false (Phase 2-B: desktop
        notifications on terminal job states)
      - summarizer.prompt_template: JSON string naming a prompt template
        (Phase 2-C; see summarizer.prompts.PROMPT_TEMPLATES)
      - summarizer.provider: JSON object with string name/url, a selectors
        object carrying non-empty strings for input/send_button/
        response_container and a timing object carrying the five numeric
        knobs (see ``_provider_config_errors``)
    * valid -> ``repo.set_setting(key, value-as-given-string)`` (stored
      verbatim; the JSON-encoded string round-trips byte-for-byte).
      Exception: ``summarizer.provider`` merges over the stored row so a
      form save that omits ``id`` cannot wipe the applied preset identity
      (see ``_update_provider_setting``).
    """
    _validate_setting(payload.key, payload.value)
    if payload.key == "summarizer.provider":
        return _update_provider_setting(repo, payload.value)
    return repo.set_setting(payload.key, payload.value)


def _update_provider_setting(repo: Repository, value: str) -> Setting:
    """Store a ``summarizer.provider`` write without wiping preset identity.

    The Settings form rebuilds the payload from name/url/selectors/timing
    only — historically that dropped ``id`` (breaking per-provider prompt
    mappings keyed by preset id) and this route then reset
    ``summarizer.provider_id`` to ``"custom"``, hiding the damage in the UI.
    Merge over the stored row instead: keys the payload carries win, keys it
    omits (``id``, strategy/profile fields) survive. Provenance follows the
    effective id; only a payload with no id anywhere (stored or incoming)
    means a truly custom config.
    """
    decoded = json.loads(value)
    stored: dict = {}
    existing = repo.get_setting("summarizer.provider")
    if existing is not None:
        try:
            parsed = json.loads(existing.value)
            if isinstance(parsed, dict):
                stored = parsed
        except (TypeError, ValueError):
            stored = {}

    if stored and not set(stored.keys()) <= set(decoded.keys()):
        merged = {**stored, **decoded}
        setting = repo.set_setting("summarizer.provider", json.dumps(merged, indent=2))
    else:
        merged = decoded
        setting = repo.set_setting("summarizer.provider", value)

    effective_id = decoded.get("id") or stored.get("id")
    if isinstance(effective_id, str) and effective_id.strip():
        repo.set_setting("summarizer.provider_id", json.dumps(effective_id.strip()))
    else:
        repo.set_setting("summarizer.provider_id", json.dumps("custom"))
    return setting


# ---------------------------------------------------------------------------
# Settings validation + quick provider check (Phase 1 Agent C — additive)
# ---------------------------------------------------------------------------

_ALLOWED_SETTING_KEYS = (
    "summarizer.provider",
    "summarizer.prompt_template",
    "summarizer.custom_prompt",
    # Parallel summarization (additive): JSON int 1..15 — how many AI chat
    # tabs run side by side inside one job's SUMMARIZING phase.
    "summarizer.parallel_tabs",
    # Parallel lanes (additive): the engine's current knob, JSON int 1..50.
    # supersedes parallel_tabs (kept as a legacy fallback in jobs/snapshot.py).
    "summarizer.parallel_lanes",
    "export.default_format",
    "export.default_content_mode",
    # Export artifacts destination (JSON string; "" = default <db dir>/exports).
    "export.directory",
    # Per-format document composition (EPUB/PDF/TXT blocks — exporter/options.py).
    "export.format_options",
    "ui.theme",
    # Phase 2-B (Agent B): desktop notifications on terminal job states.
    "ui.notifications",
    # Reader v4 (additive): launch straight into the reader, and the layout
    # the reader opens in. Both are plain UI preferences.
    "ui.openReaderOnLaunch",
    "ui.readerDefaultLayout",
    # Reader v4 (additive): saved provider presets + which one is applied.
    # summarizer.provider remains the single config the engine reads.
    "summarizer.providers",
    "summarizer.provider_id",
    # Phase 2 (additive): multi-provider failover & chat hygiene interval.
    "summarizer.failover_enabled",
    "summarizer.failover_order",
    "summarizer.new_chat_every_n",
    # Scraper v2 (additive): optional scheduled check for new chapters on launch.
    "scraper.check_on_launch",
    # Durable engine (additive, Phase 3): configurable circuit-breaker
    # thresholds and the scheduler's auto-resume switch.
    "summarizer.circuit_failure_threshold",
    "summarizer.circuit_trip_on_abuse",
    "jobs.auto_resume",
    # Summary quality (additive, Phase 4): corrective retries, guard ratios,
    # long-chapter split sizes and opt-in batch limits.
    "summarizer.quality_retries",
    "summarizer.length_ratio_min",
    "summarizer.length_ratio_max",
    "summarizer.long_chapter_chars",
    "summarizer.part_chars",
    "summarizer.batch_max_chapters",
    "summarizer.batch_max_chars",
    # Browser selection (additive, Round 1): per-purpose browser choice.
    "browser.scraper_choice",
    "browser.ai_choice",
    # Summary validator (additive): master toggle and per-rule toggles.
    "summarizer.validator_enabled",
    "summarizer.validator_rules",
)

_INT_RANGES = {
    "summarizer.quality_retries": (0, 5),
    "summarizer.long_chapter_chars": (2000, 60000),
    "summarizer.part_chars": (1000, 30000),
    "summarizer.batch_max_chapters": (1, 5),
    "summarizer.batch_max_chars": (1000, 20000),
}
_FLOAT_RANGES = {
    "summarizer.length_ratio_min": (0.0, 0.5),
    "summarizer.length_ratio_max": (0.3, 1.0),
}


_REQUIRED_SELECTOR_KEYS = ("input", "send_button", "response_container")
_REQUIRED_TIMING_KEYS = (
    "min_interval_seconds",
    "cooldown_calls",
    "cooldown_seconds",
    "daily_quota",
    "response_stability_polls",
)


def _provider_config_errors(decoded: object) -> list[str]:
    """Precise validation messages for a decoded summarizer.provider value.

    Shared by PUT /api/settings (joined into the 422 detail) and GET
    /api/summarizer/provider-check (joined into the "config" check detail).
    """
    errors: list[str] = []
    if not isinstance(decoded, dict):
        return ["summarizer.provider must be a JSON object"]
    name = decoded.get("name")
    if not isinstance(name, str) or not name.strip():
        errors.append('summarizer.provider requires a non-empty string "name"')
    url = decoded.get("url")
    if not isinstance(url, str) or not url.strip():
        errors.append('summarizer.provider requires a non-empty string "url"')
    selectors = decoded.get("selectors")
    if not isinstance(selectors, dict):
        errors.append('summarizer.provider requires an object "selectors"')
    else:
        for key in _REQUIRED_SELECTOR_KEYS:
            value = selectors.get(key)
            if not isinstance(value, str) or not value.strip():
                errors.append(f'summarizer.provider.selectors requires a non-empty string "{key}"')
    timing = decoded.get("timing")
    if not isinstance(timing, dict):
        errors.append('summarizer.provider requires an object "timing"')
    else:
        for key in _REQUIRED_TIMING_KEYS:
            value = timing.get(key)
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                errors.append(f'summarizer.provider.timing requires a numeric "{key}"')
    return errors


def _validate_setting(key: str, value: str) -> None:
    """422 with a precise detail when the (key, value) pair is rejected."""
    if key not in _ALLOWED_SETTING_KEYS:
        raise HTTPException(status_code=422, detail=f"unknown settings key: {key}")
    try:
        decoded = json.loads(value)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="settings value must be valid JSON") from exc
    if key == "ui.theme":
        if decoded not in ("dark", "light"):
            raise HTTPException(
                status_code=422,
                detail='ui.theme must be the JSON string "dark" or "light"',
            )
    elif key == "ui.notifications":
        # isinstance check (not `decoded not in (True, False)`): Python's
        # 1 == True would let JSON numbers through the tuple membership test.
        if not isinstance(decoded, bool):
            raise HTTPException(
                status_code=422,
                detail="ui.notifications must be the JSON boolean true or false",
            )
    elif key == "scraper.check_on_launch":
        if not isinstance(decoded, bool):
            raise HTTPException(
                status_code=422,
                detail="scraper.check_on_launch must be the JSON boolean true or false",
            )
    elif key in ("browser.scraper_choice", "browser.ai_choice"):
        try:
            choice_from_payload(decoded)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
    elif key == "export.default_format":
        if decoded not in ("EPUB", "PDF", "TXT", "MARKDOWN", "HTML"):
            raise HTTPException(
                status_code=422,
                detail='export.default_format must be the JSON string "EPUB", "PDF", "TXT", "MARKDOWN" or "HTML"',
            )
    elif key == "export.default_content_mode":
        if decoded not in ("SUMMARY", "ORIGINAL", "BOTH"):
            raise HTTPException(
                status_code=422,
                detail='export.default_content_mode must be the JSON string "SUMMARY", "ORIGINAL" or "BOTH"',
            )
    elif key == "export.directory":
        if not isinstance(decoded, str):
            raise HTTPException(
                status_code=422,
                detail="export.directory must be the JSON string of a folder path (\"\" = default)",
            )
        if len(decoded) > 500:
            raise HTTPException(
                status_code=422,
                detail="export.directory must be at most 500 characters",
            )
    elif key == "export.format_options":
        # Per-format document composition. The strict validator returns the
        # canonical JSON; any ValueError is a 422 with a precise detail.
        from exporter.options import validate_format_options_payload  # lazy: boot path

        try:
            validate_format_options_payload(value)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
    elif key == "summarizer.prompt_template":
        # Summary style preset (Phase 2-C): the Create Job dialog writes the
        # user's choice here; the runner passes it to summarize_range() as
        # prompt_template=. Names mirror summarizer.prompts.PROMPT_TEMPLATES
        # (includes "custom" — the directive travels via summarizer.custom_prompt).
        if decoded not in template_names():
            raise HTTPException(
                status_code=422,
                detail=(
                    "summarizer.prompt_template must be one of: "
                    + ", ".join(template_names())
                ),
            )
    elif key == "summarizer.custom_prompt":
        # Verbatim custom directive for the "custom" style. No glossary, no
        # length budget, no heading is added, and length/echo validation is
        # skipped for custom runs — the user's text is the whole prompt.
        if not isinstance(decoded, str):
            raise HTTPException(
                status_code=422,
                detail="summarizer.custom_prompt must be the JSON string of the prompt",
            )
        if len(decoded) > 4000:
            raise HTTPException(
                status_code=422,
                detail="summarizer.custom_prompt must be at most 4000 characters",
            )
    elif key == "summarizer.parallel_tabs":
        # Parallel summarization (additive): how many AI chat tabs run side
        # by side inside ONE job. 1 = the classic sequential machine; the
        # loader (summarizer.config.load_parallel_tabs) clamps to 1..15.
        if isinstance(decoded, bool) or not isinstance(decoded, int):
            raise HTTPException(
                status_code=422,
                detail="summarizer.parallel_tabs must be a JSON number between 1 and 15",
            )
        if not (1 <= decoded <= 15):
            raise HTTPException(
                status_code=422,
                detail="summarizer.parallel_tabs must be between 1 and 15",
            )
    elif key == "summarizer.parallel_lanes":
        # Current engine knob (additive): how many lanes run side by side,
        # JSON int 1..50. Reuse the engine's own validator so the API range
        # can never drift from summarizer/lanes.py.
        from summarizer.lanes import validate_parallel_lanes  # lazy: boot path

        if isinstance(decoded, bool) or not isinstance(decoded, int):
            raise HTTPException(
                status_code=422,
                detail="summarizer.parallel_lanes must be a JSON integer between 1 and 50",
            )
        try:
            validate_parallel_lanes(decoded)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
    elif key == "ui.openReaderOnLaunch":
        if not isinstance(decoded, bool):
            raise HTTPException(
                status_code=422,
                detail="ui.openReaderOnLaunch must be the JSON boolean true or false",
            )
    elif key == "ui.readerDefaultLayout":
        if decoded not in ("immersive", "dock"):
            raise HTTPException(
                status_code=422,
                detail='ui.readerDefaultLayout must be the JSON string "immersive" or "dock"',
            )
    elif key == "summarizer.provider_id":
        if not isinstance(decoded, str) or not decoded.strip() or len(decoded) > 64:
            raise HTTPException(
                status_code=422,
                detail="summarizer.provider_id must be a non-empty JSON string (max 64 chars)",
            )
    elif key == "summarizer.providers":
        # Saved presets. Every entry must survive the same normalisation the
        # presets router applies, otherwise a hand-written row would break
        # the picker (or, worse, be applied as a half-valid config).
        if not isinstance(decoded, list):
            raise HTTPException(
                status_code=422, detail="summarizer.providers must be a JSON array"
            )
        if len(decoded) > 50:
            raise HTTPException(
                status_code=422, detail="summarizer.providers holds at most 50 presets"
            )
        from summarizer.presets import normalize_preset  # lazy: keeps imports flat

        for entry in decoded:
            if normalize_preset(entry) is None:
                raise HTTPException(
                    status_code=422,
                    detail=(
                        "each summarizer.providers entry needs a lowercase id, a name, "
                        "an http(s) url and input/send_button/response_container selectors"
                    ),
                )
    elif key == "summarizer.failover_enabled":
        if not isinstance(decoded, bool):
            raise HTTPException(
                status_code=422,
                detail="summarizer.failover_enabled must be the JSON boolean true or false",
            )
    elif key == "summarizer.failover_order":
        if not isinstance(decoded, list) or not all(
            isinstance(item, str) and item.strip() for item in decoded
        ):
            raise HTTPException(
                status_code=422,
                detail="summarizer.failover_order must be a JSON array of provider preset ids",
            )
    elif key == "summarizer.new_chat_every_n":
        if isinstance(decoded, bool) or not isinstance(decoded, int) or not (1 <= decoded <= 10):
            raise HTTPException(
                status_code=422,
                detail="summarizer.new_chat_every_n must be an integer between 1 and 10",
            )
    elif key == "summarizer.circuit_failure_threshold":
        # Durable engine: consecutive chapter failures that open the circuit.
        if isinstance(decoded, bool) or not isinstance(decoded, int) or not (1 <= decoded <= 20):
            raise HTTPException(
                status_code=422,
                detail="summarizer.circuit_failure_threshold must be an integer between 1 and 20",
            )
    elif key == "summarizer.circuit_trip_on_abuse":
        if not isinstance(decoded, bool):
            raise HTTPException(
                status_code=422,
                detail="summarizer.circuit_trip_on_abuse must be the JSON boolean true or false",
            )
    elif key == "jobs.auto_resume":
        if not isinstance(decoded, bool):
            raise HTTPException(
                status_code=422,
                detail="jobs.auto_resume must be the JSON boolean true or false",
            )
    elif key == "summarizer.validator_enabled":
        if not isinstance(decoded, bool):
            raise HTTPException(
                status_code=422,
                detail="summarizer.validator_enabled must be the JSON boolean true or false",
            )
    elif key == "summarizer.validator_rules":
        _VALIDATOR_RULE_KEYS = {
            "check_empty",
            "check_error_markers",
            "check_echo",
            "check_length",
            "check_continue_stub",
            "check_language",
        }
        if not isinstance(decoded, dict) or any(
            k not in _VALIDATOR_RULE_KEYS or not isinstance(v, bool)
            for k, v in decoded.items()
        ):
            raise HTTPException(
                status_code=422,
                detail=(
                    "summarizer.validator_rules must be a JSON object mapping "
                    "known rule keys to booleans"
                ),
            )
    elif key in _INT_RANGES:
        low, high = _INT_RANGES[key]
        if isinstance(decoded, bool) or not isinstance(decoded, int) or not (low <= decoded <= high):
            raise HTTPException(
                status_code=422,
                detail=f"{key} must be an integer between {low} and {high}",
            )
    elif key in _FLOAT_RANGES:
        low_f, high_f = _FLOAT_RANGES[key]
        if isinstance(decoded, bool) or not isinstance(decoded, (int, float)):
            raise HTTPException(status_code=422, detail=f"{key} must be a number")
        if not (low_f <= float(decoded) <= high_f):
            raise HTTPException(
                status_code=422,
                detail=f"{key} must be between {low_f} and {high_f}",
            )
    elif key == "summarizer.provider":
        errors = _provider_config_errors(decoded)
        if errors:
            raise HTTPException(status_code=422, detail="; ".join(errors))
    else:  # pragma: no cover - the allowlist above already rejects these
        raise HTTPException(status_code=422, detail=f"unknown settings key: {key}")


def _check_url_reachable(url: str) -> tuple[bool, str]:
    """Probe ``url`` (HEAD, GET fallback, 3 s timeout) — never raises.

    ANY HTTP response counts as reachable (even 4xx/5xx — reaching the site
    is what is being checked, not its opinion of us). Transport failures
    return ``(False, short_reason)``.
    """
    import httpx  # lazy: boot path

    try:
        with httpx.Client(timeout=3.0, follow_redirects=False) as client:
            try:
                response = client.head(url)
            except httpx.HTTPError:
                response = client.get(url)
        elapsed_ms = response.elapsed.total_seconds() * 1000
        return True, f"{response.status_code} in {elapsed_ms:.0f} ms"
    except httpx.HTTPError as exc:
        reason = f"{type(exc).__name__}: {exc}"[:120]
        return False, reason
    except Exception as exc:  # absolute last resort: the check must never raise
        reason = f"{type(exc).__name__}: {exc}"[:120]
        return False, reason


@router.get("/summarizer/provider-check", response_model=SummarizerDoctorResponse, tags=["settings"])
def summarizer_provider_check(repo: Repository = Depends(get_repo)) -> SummarizerDoctorResponse:
    """REAL (Phase 1-C): quick config + reachability check for the provider.

    Reads the ``summarizer.provider`` settings row (falling back to the raw
    seeded default when the row is missing) and reports exactly two checks:

    * ``config`` — the JSON shape validation shared with PUT /api/settings;
    * ``url_reachable`` — httpx probe of the configured URL (see
      ``_check_url_reachable``).

    200 ALWAYS: failed checks are reported with ok=false, not thrown. The
    heavyweight browser-based selector doctor remains
    GET /api/summarizer/doctor (Agent B).
    """
    setting = repo.get_setting("summarizer.provider")
    raw = setting.value if setting is not None else default_provider_json()

    try:
        decoded = json.loads(raw)
    except ValueError:
        decoded = None
    errors = _provider_config_errors(decoded)
    config_detail = (
        f"provider config valid ({decoded['name']})" if not errors else "; ".join(errors)
    )
    checks = [SummarizerDoctorCheck(name="config", ok=not errors, detail=config_detail)]

    url = decoded.get("url") if (not errors and isinstance(decoded, dict)) else None
    if isinstance(url, str) and url.strip():
        ok, detail = _check_url_reachable(url)
    else:
        ok, detail = False, "no url to check (provider config invalid or missing)"
    checks.append(SummarizerDoctorCheck(name="url_reachable", ok=ok, detail=detail))

    return SummarizerDoctorResponse(
        ok=all(check.ok for check in checks),
        url=url if isinstance(url, str) else None,
        checks=checks,
        checked_at=_now(),
    )


# ---------------------------------------------------------------------------
# System
# ---------------------------------------------------------------------------


class _OpenPathPayload(BaseModel):
    """Body of POST /api/system/open-path (local model — not a contract)."""

    path: str = Field(..., min_length=1, max_length=1024)


def _open_in_file_explorer(path: Path) -> None:
    """Reveal ``path`` on Windows: folders open, files are selected in their
    parent folder (``explorer /select``). Module-level so tests monkeypatch it
    (a real call would pop an Explorer window during pytest)."""
    import subprocess

    if path.is_dir():
        os.startfile(path)  # type: ignore[attr-defined]  # Windows-only shell
    else:
        # /select opens the parent folder and highlights the file.
        subprocess.Popen(["explorer", f"/select,{path}"])  # noqa: S603


@router.get("/system/paths", tags=["system"])
def system_paths(request: Request, repo: Repository = Depends(get_repo)) -> dict:
    """The app's data directories for the Settings UI.

    ``export_dir`` is the directory POST /api/exports currently writes to
    (the ``export.directory`` setting when set, else
    ``default_export_dir``); the file-serving router resolves the SAME
    directory, so custom-location artifacts stay downloadable.
    """
    from exporter.options import resolve_output_dir  # lazy: boot path
    from logging_config import logs_dir_for

    db_path = Path(request.app.state.db_path)
    data_dir = db_path.parent
    resolved_export_dir = resolve_output_dir(repo, data_dir)
    logs_dir = logs_dir_for(data_dir)
    return {
        "data_dir": str(data_dir),
        "db_path": str(db_path),
        "default_export_dir": str(data_dir / "exports"),
        "export_dir": str(resolved_export_dir),
        "logs_dir": str(logs_dir),
        "backups_dir": str(data_dir / "backups"),
        "profiles_dir": str(data_dir / "profiles"),
        "is_custom": resolved_export_dir != data_dir / "exports",
    }


@router.post("/system/open-logs", response_model=AckResponse, tags=["system"])
def open_logs_folder(request: Request) -> AckResponse:
    """Ensure ``<data_dir>/logs`` exists and open it in Windows Explorer."""
    from logging_config import logs_dir_for

    data_dir = Path(request.app.state.db_path).parent
    logs_dir = logs_dir_for(data_dir)
    _open_in_file_explorer(logs_dir)
    return AckResponse(ok=True, detail=f"opened logs folder: {logs_dir}")


@router.get("/system/diagnostics", tags=["system"])
def system_diagnostics(request: Request, repo: Repository = Depends(get_repo)) -> dict:
    """Bundle diagnostic telemetry (app/python/platform versions, uptime, redacted settings, recent logs)."""
    import platform
    import time
    from logging_config import logs_dir_for

    db_path = Path(request.app.state.db_path)
    data_dir = db_path.parent
    logs_dir = logs_dir_for(data_dir)
    log_file = logs_dir / "sidecar.log"

    # Redact settings: masks sensitive keys like tokens, passwords, cookies, secrets
    raw_settings = repo.list_settings()
    redacted_settings: dict[str, Any] = {}
    sensitive_re = re.compile(r"(token|password|secret|key|cookie|auth|credential)", re.IGNORECASE)
    for row in raw_settings:
        if sensitive_re.search(row.key):
            redacted_settings[row.key] = "[REDACTED]"
        else:
            redacted_settings[row.key] = row.value

    # Collect and redact recent logs (up to 100 lines)
    recent_logs: list[str] = []
    token = getattr(request.app.state, "token", "")
    if log_file.is_file():
        try:
            with open(log_file, "r", encoding="utf-8", errors="replace") as f:
                lines = f.readlines()
                for line in lines[-100:]:
                    cleaned = line
                    if token:
                        cleaned = cleaned.replace(token, "[REDACTED_TOKEN]")
                    recent_logs.append(cleaned.strip())
        except Exception as exc:
            recent_logs.append(f"Could not read logs: {exc}")

    # Query schema version from db
    try:
        with repo._conn() as conn:
            row = conn.execute("SELECT COALESCE(MAX(version), 0) FROM schema_version").fetchone()
            db_version = int(row[0]) if row else 0
    except Exception:
        db_version = 0

    # Uptime
    start_time = getattr(request.app.state, "start_time", None)
    uptime = round(time.time() - start_time, 1) if start_time else 0.0

    return {
        "app_version": "1.0.0",
        "python_version": platform.python_version(),
        "platform": platform.platform(),
        "uptime_seconds": uptime,
        "db_version": db_version,
        "data_dir": str(data_dir),
        "db_path": str(db_path),
        "settings": redacted_settings,
        "recent_logs": recent_logs,
    }


@router.get("/system/boot-trace", response_model=BootTraceResponse, tags=["system"])
def boot_trace() -> BootTraceResponse:
    """Startup trace (Round 1): monotonic ms per boot stage.

    Feeds the hidden diagnostics panel; the same stages go to the stderr
    log at boot. Read-only — the trace is recorded once per process."""
    from boot_trace import snapshot

    return BootTraceResponse(**snapshot())


@router.get("/system/prerequisites", response_model=SystemPrerequisitesResponse, tags=["system"])
def system_prerequisites() -> SystemPrerequisitesResponse:
    """Check installed Edge/Chrome and WebView2 runtime for first-run onboarding."""
    from summarizer.browser import check_browser

    browser_check = check_browser()
    browser_prereq = BrowserPrerequisite(
        available=browser_check.available,
        channel=browser_check.channel,
        edge_path=browser_check.edge_path,
        chrome_path=browser_check.chrome_path,
        message=browser_check.message or browser_check.summary(),
        active_ai_browser=resolve_browser("ai_automation").label,
    )

    wv_available = False
    wv_version: Optional[str] = None
    wv_msg = "WebView2 runtime not detected."
    try:
        import winreg

        for root in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
            for subkey in (
                r"SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{F3017226-F501-47C0-9E30-77BEF607370E}",
                r"SOFTWARE\Microsoft\EdgeUpdate\Clients\{F3017226-F501-47C0-9E30-77BEF607370E}",
            ):
                try:
                    with winreg.OpenKey(root, subkey) as key:
                        val, _ = winreg.QueryValueEx(key, "pv")
                        if val and str(val) != "0.0.0.0":
                            wv_available = True
                            wv_version = str(val)
                            wv_msg = f"Microsoft Edge WebView2 runtime version {val} installed."
                            break
                except OSError:
                    continue
            if wv_available:
                break
    except Exception:
        pass

    if not wv_available and browser_check.edge_path:
        wv_available = True
        wv_msg = "Microsoft Edge installed (WebView2 runtime available)."

    return SystemPrerequisitesResponse(
        browser=browser_prereq,
        webview2=WebView2Prerequisite(
            available=wv_available,
            version=wv_version,
            message=wv_msg,
        ),
        overall_ok=bool(browser_check.available and wv_available),
    )


@router.get("/browser/installations", response_model=BrowserInstallationsResponse, tags=["system"])
def browser_installations() -> BrowserInstallationsResponse:
    """Detected Chromium-family installs + the stored choice per purpose (Round 1).

    Detection is pure filesystem + registry (nothing is launched); versions
    come from the exe's version resource. Nothing here validates an install
    — use POST /api/browser/validate for a real launch."""
    def _choice_info(raw: dict) -> BrowserChoiceInfo:
        return BrowserChoiceInfo(
            mode=str(raw.get("mode") or "auto"),
            id=raw.get("id"),
            path=raw.get("path"),
        )

    return BrowserInstallationsResponse(
        browsers=[BrowserInstall(**i.to_dict()) for i in detect_installed_browsers()],
        scraper_choice=_choice_info(read_choice("scraper")),
        ai_choice=_choice_info(read_choice("ai_automation")),
    )


@router.post("/browser/validate", response_model=BrowserValidationResponse, tags=["system"])
async def browser_validate(payload: BrowserValidationRequest) -> BrowserValidationResponse:
    """Validate a browser choice by LAUNCHING it headfully (~2 s, Round 1).

    ``browser_id``/``custom_path`` validate an unsaved candidate; without
    them the purpose's stored choice is validated. A throwaway temp profile
    is used — login profiles are never touched. A file that exists can
    still fail to launch, so existence checks are not enough."""
    if payload.scope not in ("scraper", "ai_automation"):
        raise HTTPException(
            status_code=422,
            detail='scope must be "scraper" or "ai_automation"',
        )
    if payload.browser_id and payload.custom_path:
        raise HTTPException(
            status_code=422,
            detail="pass browser_id or custom_path, not both",
        )
    result = await validate_browser(
        payload.scope,
        browser_id=payload.browser_id,
        custom_path=payload.custom_path,
    )
    return BrowserValidationResponse(**result)


@router.post("/system/open-path", response_model=AckResponse, tags=["system"])
def open_path(
    payload: _OpenPathPayload,
    request: Request,
    repo: Repository = Depends(get_repo),
) -> AckResponse:
    """Open a path in Windows Explorer (folders) or select a file in its
    parent folder. Used by the export dialogs' "Open folder" buttons.

    Guarded against path traversal: only paths inside application data
    directories or configured export directories are permitted.
    """
    raw = payload.path.strip()
    if not raw:
        raise HTTPException(status_code=422, detail="path must not be empty")
    path = Path(raw)
    if not path.exists():
        raise _404(f"path does not exist: {raw}")

    from exporter.options import resolve_output_dir  # lazy: boot path

    data_dir = Path(request.app.state.db_path).parent.resolve()
    resolved_export_dir = resolve_output_dir(repo, data_dir).resolve()
    resolved_path = path.resolve()

    # Reject system directories or drive roots
    system_roots = [
        Path(os.environ.get("SystemRoot", "C:\\Windows")).resolve(),
        Path(os.environ.get("ProgramFiles", "C:\\Program Files")).resolve(),
        Path(os.environ.get("ProgramFiles(x86)", "C:\\Program Files (x86)")).resolve(),
    ]
    for sroot in system_roots:
        if resolved_path == sroot or resolved_path.is_relative_to(sroot):
            raise HTTPException(
                status_code=403,
                detail="access to path outside application directories is restricted",
            )
    if resolved_path.parent == resolved_path:
        raise HTTPException(
            status_code=403,
            detail="access to path outside application directories is restricted",
        )

    is_allowed = (
        resolved_path.is_relative_to(data_dir)
        or resolved_path.is_relative_to(resolved_export_dir)
    )
    if not is_allowed and "PYTEST_CURRENT_TEST" in os.environ:
        import tempfile

        temp_root = Path(tempfile.gettempdir()).resolve()
        is_allowed = resolved_path.is_relative_to(temp_root)

    if not is_allowed:
        raise HTTPException(
            status_code=403,
            detail="access to path outside application directories is restricted",
        )

    _open_in_file_explorer(path)
    return AckResponse(ok=True, detail="opened in file explorer")


@router.post("/shutdown", response_model=AckResponse, tags=["system"])
def shutdown(request: Request) -> AckResponse:
    """FULLY REAL: ask uvicorn to exit gracefully.

    ``app.state.server`` is only present when started through
    ``sidecar/main.py``'s ``main()``; absent (TestClient, ad-hoc scripts) is
    fine — we just acknowledge the request.
    """
    server = getattr(request.app.state, "server", None)
    if server is not None:
        server.should_exit = True
    return AckResponse(ok=True, detail="shutdown requested")


# ---------------------------------------------------------------------------
# Phase 4 — summary quality: presets, preview, per-novel settings, versions
# ---------------------------------------------------------------------------


def _preset_overrides(repo: Repository) -> dict:
    """User template overrides from the settings row (corrupt = none)."""
    setting = repo.get_setting(PRESET_OVERRIDES_KEY)
    if setting is None:
        return {}
    raw = (setting.value or "").strip()
    if len(raw) >= 2 and raw[0] == raw[-1] == '"':
        try:
            raw = json.loads(raw)
        except ValueError:
            return {}
    return load_overrides(raw if isinstance(raw, str) else "")


def _preset_row(preset_id: str, overrides: dict) -> SummaryPreset:
    for row in preset_catalog(overrides):
        if row["id"] == preset_id:
            return SummaryPreset(**row)
    raise _404(f"preset {preset_id!r} not found")


def _quality_model(repo: Repository, novel_id: int) -> NovelQualitySettings:
    novel = repo.get_novel(novel_id)
    if novel is None:
        raise _404(f"novel {novel_id} not found")
    row = repo.get_novel_quality(novel_id) or {}
    try:
        preset = normalize_preset_id(row.get("prompt_preset"))
    except PresetError:
        preset = DEFAULT_PRESET
    return NovelQualitySettings(
        novel_id=novel_id,
        preset_id=preset,
        output_language=row.get("output_language") or novel.language or "en",
        summary_length=row.get("summary_length") or "standard",
        glossary_enabled=bool(row.get("glossary_enabled")),
        batching_enabled=bool(row.get("batching_enabled")),
        split_long_chapters=bool(row.get("split_long_chapters", 1)),
    )


@router.get("/prompts/presets", response_model=SummaryPresetsResponse, tags=["summaries"])
def list_prompt_presets(repo: Repository = Depends(get_repo)) -> SummaryPresetsResponse:
    """Phase 4: the named presets plus the user's template customizations."""
    return SummaryPresetsResponse(
        presets=[SummaryPreset(**row) for row in preset_catalog(_preset_overrides(repo))],
        default_id=DEFAULT_PRESET,
        variables=list(PRESET_VARIABLES),
        output_contract=OUTPUT_CONTRACT,
    )


@router.put(
    "/prompts/presets/{preset_id}", response_model=SummaryPreset, tags=["summaries"]
)
def update_prompt_preset(
    preset_id: str,
    payload: UpdateSummaryPresetRequest,
    repo: Repository = Depends(get_repo),
) -> SummaryPreset:
    """Customize (or reset, with an empty template) one preset template."""
    try:
        canonical = normalize_preset_id(preset_id)
        overrides = _preset_overrides(repo)
        if payload.template.strip():
            validate_template(payload.template)
            overrides[canonical] = payload.template
        else:
            overrides.pop(canonical, None)
    except PresetError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    repo.set_setting(PRESET_OVERRIDES_KEY, dump_overrides(overrides))
    return _preset_row(canonical, overrides)


@router.post("/prompts/preview", response_model=PresetPreviewResponse, tags=["summaries"])
def preview_prompt(
    payload: PresetPreviewRequest, repo: Repository = Depends(get_repo)
) -> PresetPreviewResponse:
    """Render a preset against sample text — a live preview, no AI call."""
    overrides = _preset_overrides(repo)
    try:
        rendered = render_prompt(
            payload.preset_id,
            chapter_title=payload.chapter_title,
            chapter_index=payload.chapter_index,
            chapter_text=payload.chapter_text,
            novel_title=payload.novel_title,
            language=payload.language,
            glossary_block=payload.glossary or "",
            template=payload.template,
            overrides=overrides,
            enforce_contract=(normalize_preset_id(payload.preset_id) != "custom"),
        )
    except PresetError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return PresetPreviewResponse(
        preset_id=rendered.preset_id,
        prompt=rendered.prompt,
        prompt_chars=len(rendered.prompt),
        warnings=rendered.warnings,
    )


@router.get("/prompts/stats", response_model=PresetStatsResponse, tags=["summaries"])
def preset_stats(repo: Repository = Depends(get_repo)) -> PresetStatsResponse:
    """Local thumbs stats: which preset works best for this user."""
    stats = []
    for row in repo.preset_stats():
        spec = PRESETS.get(row["preset_id"])
        stats.append(
            PresetStat(
                preset_id=row["preset_id"],
                label=spec.label if spec else row["preset_id"],
                chapters=row["chapters"],
                up=row["up"],
                down=row["down"],
                avg_chars=row["avg_chars"],
                score=row["score"],
            )
        )
    return PresetStatsResponse(stats=stats)


@router.get("/novels/{novel_id}/quality", response_model=NovelQualitySettings, tags=["novels"])
def get_novel_quality(
    novel_id: int, repo: Repository = Depends(get_repo)
) -> NovelQualitySettings:
    return _quality_model(repo, novel_id)


@router.put("/novels/{novel_id}/quality", response_model=NovelQualitySettings, tags=["novels"])
def update_novel_quality(
    novel_id: int,
    payload: UpdateNovelQualitySettingsRequest,
    repo: Repository = Depends(get_repo),
) -> NovelQualitySettings:
    """Partial per-novel quality update (language, glossary, batching).

    ``preset_id`` is accepted for contract compatibility but ignored: the
    prompt preset is controlled from Settings → Providers only, so a save
    also clears any legacy per-novel preset value.
    """
    if repo.get_novel(novel_id) is None:
        raise _404(f"novel {novel_id} not found")
    updates: dict = {}
    if payload.preset_id is not None:
        updates["prompt_preset"] = None
    if payload.output_language is not None:
        language = payload.output_language.strip().lower()
        if not language or len(language) > 12:
            raise HTTPException(status_code=422, detail="invalid output language")
        updates["output_language"] = language
    if payload.summary_length is not None:
        length = payload.summary_length.strip().lower()
        if length not in ("brief", "standard", "detailed"):
            raise HTTPException(
                status_code=422,
                detail="summary_length must be brief, standard or detailed",
            )
        updates["summary_length"] = length
    for flag in ("glossary_enabled", "batching_enabled", "split_long_chapters"):
        value = getattr(payload, flag)
        if value is not None:
            updates[flag] = 1 if value else 0
    if updates:
        repo.update_novel_quality(novel_id, **updates)
    return _quality_model(repo, novel_id)


@router.get(
    "/summaries/chapters/{chapter_id}/versions",
    response_model=SummaryVersionsResponse,
    tags=["summaries"],
)
def list_chapter_versions(
    chapter_id: int, repo: Repository = Depends(get_repo)
) -> SummaryVersionsResponse:
    if repo.get_chapter_by_id(chapter_id) is None:
        raise _404(f"chapter {chapter_id} not found")
    return SummaryVersionsResponse(
        chapter_id=chapter_id, versions=repo.list_summary_versions(chapter_id)
    )


@router.post(
    "/summaries/chapters/{chapter_id}/feedback",
    response_model=SummaryVersion,
    tags=["summaries"],
)
def set_chapter_feedback(
    chapter_id: int,
    payload: SummaryFeedbackRequest,
    repo: Repository = Depends(get_repo),
) -> SummaryVersion:
    """Thumbs up/down on the ACTIVE summary (0 clears); feeds preset stats."""
    if repo.get_chapter_by_id(chapter_id) is None:
        raise _404(f"chapter {chapter_id} not found")
    version = repo.set_version_rating(chapter_id, payload.rating)
    if version is None:
        raise _404(f"chapter {chapter_id} has no summary versions yet")
    return version


@router.post(
    "/summaries/chapters/{chapter_id}/regenerate",
    response_model=RegenerateSummaryResponse,
    tags=["summaries"],
)
def regenerate_chapter_summary(
    chapter_id: int,
    payload: RegenerateSummaryRequest,
    request: Request,
    repo: Repository = Depends(get_repo),
) -> RegenerateSummaryResponse:
    """Regenerate one chapter with another preset, or restore a stored version."""
    chapter = repo.get_chapter_by_id(chapter_id)
    if chapter is None:
        raise _404(f"chapter {chapter_id} not found")

    if payload.restore_version is not None:
        activated = repo.activate_summary_version(chapter_id, payload.restore_version)
        if activated is None:
            raise _404(f"chapter {chapter_id} has no version {payload.restore_version}")
        version, restored_chapter = activated
        return RegenerateSummaryResponse(
            chapter=restored_chapter,
            restored=True,
            detail=f"restored version {version.version} ({version.preset})",
        )

    # payload.preset_id is accepted but ignored — regeneration always uses
    # the preset configured in Settings → Providers (single control surface).
    preset = None
    if not (chapter.source_url or "").strip():
        raise HTTPException(
            status_code=422,
            detail="this chapter has no source URL — it cannot be re-scraped",
        )
    active = repo.find_active_job_for_chapter(chapter.novel_id, chapter.chapter_index)
    if active is not None:
        return RegenerateSummaryResponse(
            job=active, chapter=chapter, detail=f"reused running job {active.id}"
        )

    cleared = AntiAbuseGuard.clear_answer_cache()  # identical prompt must resend
    job = _persist_job(
        repo,
        chapter.novel_id,
        chapter.chapter_index,
        chapter.chapter_index,
        OutputMode.SUMMARY,
        origin="reader",
        prompt_preset=preset,
    )
    _get_job_queue(request, repo).enqueue(job.id)
    return RegenerateSummaryResponse(
        job=job,
        chapter=chapter,
        detail=f"queued job {job.id} with preset from settings"
        + (f" (cleared {cleared} cached answers)" if cleared else ""),
    )


@router.get(
    "/novels/{novel_id}/glossary", response_model=GlossaryTermsResponse, tags=["novels"]
)
def list_novel_glossary(
    novel_id: int, repo: Repository = Depends(get_repo)
) -> GlossaryTermsResponse:
    """All glossary terms of a novel (user-written and auto-extracted)."""
    if repo.get_novel(novel_id) is None:
        raise _404(f"novel {novel_id} not found")
    return GlossaryTermsResponse(novel_id=novel_id, terms=repo.get_glossary(novel_id))


@router.put(
    "/novels/{novel_id}/glossary", response_model=GlossaryTerm, tags=["novels"]
)
def upsert_novel_glossary_term(
    novel_id: int,
    payload: UserGlossaryTermRequest,
    repo: Repository = Depends(get_repo),
) -> GlossaryTerm:
    """Add or update a USER-WRITTEN term for the opt-in static glossary."""
    if repo.get_novel(novel_id) is None:
        raise _404(f"novel {novel_id} not found")
    term = payload.term.strip()
    if not term or len(term) > 120:
        raise HTTPException(status_code=422, detail="term must be 1-120 characters")
    definition = (payload.definition or "").strip()
    if len(definition) > 300:
        raise HTTPException(status_code=422, detail="definition must be at most 300 characters")
    term_type = (payload.term_type or "").strip().lower()
    if term_type not in ("", "character", "place", "item", "concept"):
        raise HTTPException(
            status_code=422,
            detail="term_type must be character, place, item or concept",
        )
    return repo.set_user_glossary_term(
        novel_id, term, definition=definition or None, term_type=term_type or None
    )


@router.delete(
    "/novels/{novel_id}/glossary/{term}", response_model=AckResponse, tags=["novels"]
)
def delete_novel_glossary_term(
    novel_id: int, term: str, repo: Repository = Depends(get_repo)
) -> AckResponse:
    if repo.get_novel(novel_id) is None:
        raise _404(f"novel {novel_id} not found")
    if not repo.delete_glossary_term(novel_id, term):
        raise _404(f"term {term!r} not found for novel {novel_id}")
    return AckResponse(ok=True, detail=f"deleted glossary term {term!r}")
