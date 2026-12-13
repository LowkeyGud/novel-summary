"""Frozen data contracts for the NovelSummary Python sidecar (Pydantic v2).

Single source of truth for every model that crosses the HTTP boundary
between the Tauri frontend and the Python sidecar. Field names and enum
values mirror ``contracts/entities.ts`` and ``contracts/schema.sql``
byte-for-byte.

Rules for Phase 1 agents:
  * NEVER rename or remove a field or enum value — contracts are frozen.
  * Additive changes (new optional fields, new models) are allowed but must
    be applied to entities.ts, entities.py and api-v1.yaml together, in the
    same change.
"""

from __future__ import annotations

from enum import Enum
from typing import Any, Dict, List, Literal, Optional

import json
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

# ---------------------------------------------------------------------------
# Enums — values are wire format; keep identical to entities.ts unions
# ---------------------------------------------------------------------------


class ScrapeStatus(str, Enum):
    PENDING = "PENDING"
    SCRAPED = "SCRAPED"
    FAILED = "FAILED"
    SKIPPED = "SKIPPED"


class SummaryStatus(str, Enum):
    PENDING = "PENDING"
    SUMMARIZED = "SUMMARIZED"
    FAILED = "FAILED"
    SKIPPED = "SKIPPED"


class JobStatus(str, Enum):
    QUEUED = "QUEUED"
    SCRAPING = "SCRAPING"
    SUMMARIZING = "SUMMARIZING"
    EXPORTING = "EXPORTING"
    DONE = "DONE"
    PAUSED = "PAUSED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"
    #: Durable engine (additive, Phase 3): the sidecar stopped while the job
    #: was mid-run (crash, kill or graceful app exit). Non-terminal and
    #: resumable EXACTLY like PAUSED — resume re-enters ``current_phase`` at
    #: ``current_chapter_index``. See contracts/durable-jobs-amendment.md.
    INTERRUPTED = "INTERRUPTED"
    #: Job engine v2 (additive): job needs human intervention (login, captcha,
    #: selector break, browser closed). Releases its lanes/pool slot immediately
    #: while keeping its preserved tab open. Old clients see PAUSED.
    NEEDS_ATTENTION = "NEEDS_ATTENTION"


class JobWorkUnitState(str, Enum):
    """Per-chapter work-unit state machine (durable engine, additive).

    Legal forward path for a chapter that needs both phases:

        pending -> claimed -> scraping -> scraped -> summarizing -> done

    with ``failed`` reachable from any working state and ``skipped`` used
    for chapters that need no work (summary SKIPPED, ORIGINAL mode, …).
    ``done``/``skipped`` are terminal: a unit can never leave them.
    """

    PENDING = "pending"
    CLAIMED = "claimed"
    SCRAPING = "scraping"
    SCRAPED = "scraped"
    SUMMARIZING = "summarizing"
    DONE = "done"
    FAILED = "failed"
    SKIPPED = "skipped"


class OutputMode(str, Enum):
    SUMMARY = "SUMMARY"
    ORIGINAL = "ORIGINAL"
    BOTH = "BOTH"


class ExportFormat(str, Enum):
    EPUB = "EPUB"
    PDF = "PDF"
    TXT = "TXT"
    MARKDOWN = "MARKDOWN"
    HTML = "HTML"


class ContentMode(str, Enum):
    SUMMARY = "SUMMARY"
    ORIGINAL = "ORIGINAL"
    BOTH = "BOTH"


class JobLogLevel(str, Enum):
    INFO = "info"
    WARN = "warn"
    ERROR = "error"


# ---------------------------------------------------------------------------
# Row models — mirror the SQLite tables 1:1
# ---------------------------------------------------------------------------


class Novel(BaseModel):
    id: int
    title: str
    author: Optional[str] = None
    source_url: str
    cover_path: Optional[str] = None
    language: str = "en"
    created_at: str
    updated_at: str
    story_so_far: Optional[str] = None
    default_preset_id: Optional[str] = None
    default_language: Optional[str] = None
    default_lanes: Optional[int] = None
    last_read_chapter_id: Optional[int] = None


class Chapter(BaseModel):
    id: int
    novel_id: int
    chapter_index: int
    title: Optional[str] = None
    source_url: Optional[str] = None
    raw_html_path: Optional[str] = None
    cleaned_text: Optional[str] = None
    word_count: Optional[int] = None
    scrape_status: ScrapeStatus = ScrapeStatus.PENDING
    summary_status: SummaryStatus = SummaryStatus.PENDING
    summary_text: Optional[str] = None
    # Additive (schema v2): sanitized rich HTML of the AI response — captured
    # verbatim from the chat site's rendered DOM so exports and the reader
    # replicate the formatting. NULL for plain-text-only chapters.
    summary_html: Optional[str] = None
    summarized_at: Optional[str] = None
    error_code: Optional[str] = None
    error_message: Optional[str] = None
    # Scraper v2 (additive, schema v6): volume grouping, TOC diff flag,
    # and chapter quality flag (EMPTY | TOO_SHORT | TEASER_LOCKED | DUPLICATE).
    volume: Optional[str] = None
    toc_changed: bool = False
    quality_flag: Optional[str] = None
    # Phase 6 (additive, schema v10): read marker
    is_read: bool = False
    # Additive (schema v62): timestamp when chapter was marked read
    read_at: Optional[str] = None
    is_starred: bool = False
    notes: Optional[str] = None


class Job(BaseModel):
    id: int
    novel_id: int
    start_chapter_index: int
    end_chapter_index: int
    output_mode: OutputMode
    status: JobStatus = JobStatus.QUEUED
    current_chapter_index: Optional[int] = None
    current_phase: Optional[str] = None
    error_message: Optional[str] = None
    created_at: str
    updated_at: str
    #: Reader v4 (additive): where the job came from. "job" = the normal
    #: Create-Job flow, "reader" = a one-chapter re-summarize started from
    #: the reader (the runner skips EXPORTING for those). Old rows and old
    #: clients see None, which behaves exactly like "job".
    origin: Optional[str] = None
    #: Durable engine (additive, schema v8): queue priority. Higher runs
    #: first; ties break on the lowest job id (FIFO). Reordering the queue
    #: rewrites this column.
    priority: int = 0
    #: Durable engine (additive, schema v8): "run when I'm away" mode. While
    #: true the job pauses on human-input needs (login, captcha) and waits for
    #: the user (desktop notification + resume) instead of failing.
    run_when_away: bool = False
    #: Phase 4 (additive, schema v9): one-off preset for this job. NULL means
    #: "use the novel's preset / the summarizer.prompt_template setting".
    prompt_preset: Optional[str] = None
    #: Durable engine (additive, schema v8): UTC timestamp before which the
    #: auto-resume scheduler must NOT resume this paused job (quota cooldown /
    #: rate-limit window). None = no scheduled auto-resume.
    resume_after: Optional[str] = None
    #: Job engine v2 (additive): immutable per-job config snapshot resolved at
    #: creation time so mid-job global setting edits never race.
    config_snapshot: Optional["JobConfigSnapshot"] = None


class ProviderLaneAllocation(BaseModel):
    """Per-provider slice of a multi-provider job's lanes (additive).

    ``lanes`` is this provider's share of the job's total concurrent tabs.
    ``preset_id``/``custom_prompt`` carry this provider's resolved prompt
    template so the snapshot stays immutable after Settings edits.
    """

    provider_id: str
    lanes: int = Field(ge=1, le=50)
    browser_id: Optional[str] = None
    preset_id: Optional[str] = None
    custom_prompt: Optional[str] = None
    resolved_prompt_hash: Optional[str] = None
    profile_hash: Optional[str] = None


class JobConfigSnapshot(BaseModel):
    """Immutable per-job configuration snapshot resolved at job creation."""

    schema_version: int = 1
    preset_id: str = "detailed_prose"
    custom_prompt: Optional[str] = None
    provider_id: str = "deepseek"
    provider_profile_version: Optional[str] = None
    provider_profile_hash: Optional[str] = None
    language: str = "en"
    length_target: Optional[str] = None
    lanes: int = 1
    batching: bool = False
    split_long_chapters: bool = True
    glossary_enabled: bool = True
    export_format: str = "EPUB"
    resolved_prompt_hash: Optional[str] = None
    browser_id: Optional[str] = None
    browser_mode: Optional[str] = None
    app_build_id: Optional[str] = None
    backfilled: bool = False
    #: Optional explicit chapter subset (for non-contiguous bulk actions).
    chapter_indices: Optional[List[int]] = None
    #: Multi-provider mode (additive): every provider selected for this
    #: job, in selection order. ``provider_id`` above remains the first
    #: entry for legacy readers.
    provider_ids: Optional[List[str]] = None
    #: Per-provider lane allocation; None on legacy snapshots (runner
    #: backfills a single allocation from ``provider_id``/``lanes``).
    provider_allocation: Optional[List[ProviderLaneAllocation]] = None


class SummaryAttempt(BaseModel):
    """Per-chapter summarization attempt observability record."""

    id: int
    job_id: int
    chapter_id: int
    lane: Optional[int] = None
    provider: str
    profile_hash: Optional[str] = None
    prompt_hash: Optional[str] = None
    response_length: int = 0
    validator_verdict: Optional[str] = None
    error_code: Optional[str] = None
    duration_ms: int = 0
    retry_index: int = 0
    browser_trace_pointer: Optional[str] = None
    created_at: str


class SummaryAttemptListResponse(BaseModel):
    items: List[SummaryAttempt]
    total: int
    limit: int
    offset: int


class Export(BaseModel):
    id: int
    job_id: int
    format: ExportFormat
    content_mode: ContentMode
    file_path: str
    created_at: str


class GlossaryTerm(BaseModel):
    id: int
    novel_id: int
    term: str
    definition: Optional[str] = None
    term_type: Optional[str] = None  # character | place | item | concept (free text)
    first_seen_chapter: Optional[int] = None
    updated_at: str
    # Phase 4 (additive): written by the user in the static glossary instead
    # of auto-extracted from a summary. User terms win on injection order.
    user_defined: bool = False


class JobLog(BaseModel):
    id: int
    job_id: int
    level: JobLogLevel
    message: str
    chapter_index: Optional[int] = None
    created_at: str


class JobWorkUnit(BaseModel):
    """One persisted per-chapter work unit of a job (durable engine).

    Rows live in the additive ``job_chapters`` table and are written BEFORE
    and AFTER every step of the chapter pipeline, so a killed sidecar can
    resume at the exact chapter without duplicate work.
    """

    job_id: int
    novel_id: int
    chapter_index: int
    state: JobWorkUnitState = JobWorkUnitState.PENDING
    attempts: int = 0
    error_code: Optional[str] = None
    error_message: Optional[str] = None
    started_at: Optional[str] = None
    finished_at: Optional[str] = None
    updated_at: str


class Setting(BaseModel):
    key: str
    value: str  # JSON-encoded string


class ReadingProgress(BaseModel):
    id: int
    novel_id: int
    chapter_index: int
    position: float = 0.0
    # v3 (additive): which reader pane the position belongs to — the summary
    # and the original pane keep independent positions for one chapter.
    reading_mode: str = "summary"
    updated_at: str


# ---------------------------------------------------------------------------
# Reader (v3, additive) — bookmarks, highlights and notes
# ---------------------------------------------------------------------------

#: Which reader pane an annotation anchors into. Frozen vocabulary; the
#: reader only offers summary/original panes today.
ReaderAnnotationMode = Literal["summary", "original"]

#: Annotation kinds. Frozen vocabulary:
#: * ``bookmark`` — a saved position (whole-chapter or position snapshot);
#: * ``highlight`` — an anchored passage with a color;
#: * ``note`` — an anchored (or chapter-level, unanchored) personal note.
ReaderAnnotationKind = Literal["bookmark", "highlight", "note"]

#: Highlight color keys (the reader renders these as its palette).
ReaderHighlightColor = Literal["yellow", "green", "blue", "pink", "purple"]


class ReaderAnnotation(BaseModel):
    """One saved bookmark / highlight / note row.

    ``start_offset``/``end_offset`` anchor a highlight or note into the
    pane's PLAIN text (character offsets — chapter text and summaries are
    immutable once written); ``excerpt`` carries the anchored passage
    verbatim for display and integrity checks. ``position`` is the scroll
    fraction snapshot a bookmark (or unanchored note) restores to.
    """

    id: int
    novel_id: int
    chapter_index: int
    kind: ReaderAnnotationKind
    mode: ReaderAnnotationMode = "summary"
    color: Optional[ReaderHighlightColor] = None
    start_offset: Optional[int] = None
    end_offset: Optional[int] = None
    excerpt: Optional[str] = None
    note: Optional[str] = None
    position: float = 0.0
    created_at: str
    updated_at: str


class CreateReaderAnnotationRequest(BaseModel):
    novel_id: int
    chapter_index: int
    kind: ReaderAnnotationKind
    mode: ReaderAnnotationMode = "summary"
    color: Optional[ReaderHighlightColor] = None
    start_offset: Optional[int] = None
    end_offset: Optional[int] = None
    excerpt: Optional[str] = None
    note: Optional[str] = None
    position: float = 0.0


class UpdateReaderAnnotationRequest(BaseModel):
    """Partial annotation update — omitted fields keep their stored value."""

    color: Optional[ReaderHighlightColor] = None
    note: Optional[str] = None


class ReaderAnnotationListResponse(BaseModel):
    annotations: List[ReaderAnnotation]


class UpsertReadingProgressRequest(BaseModel):
    chapter_index: int
    position: float = 0.0
    reading_mode: str = "summary"


class ReaderProgressResponse(BaseModel):
    """All stored reading positions of one novel + the most recent one."""

    positions: List[ReadingProgress]
    last: Optional[ReadingProgress] = None


class ChapterContentResponse(BaseModel):
    """Original scraped chapter text for the reader's Original pane."""

    novel_id: int
    chapter_index: int
    title: Optional[str] = None
    text: str
    word_count: int = 0


# ---------------------------------------------------------------------------
# Composite / view models
# ---------------------------------------------------------------------------


class NovelWithProgress(Novel):
    total_chapters: int = 0
    summarized_chapters: int = 0
    failed_chapters: int = 0
    # Scraper v2 (additive, schema v6): new chapters found by TOC check.
    new_chapters_count: int = 0
    last_checked_at: Optional[str] = None
    # Phase 6 (additive, schema v10): library organization and reading state
    status: str = "reading"  # reading | on_hold | completed
    sort_order: int = 0
    tags: List[str] = Field(default_factory=list)
    collections: List[int] = Field(default_factory=list)
    last_read_chapter_index: Optional[int] = None
    last_read_at: Optional[str] = None

    @field_validator("tags", mode="before")
    @classmethod
    def _parse_tags(cls, v: Any) -> List[str]:
        if isinstance(v, str):
            try:
                parsed = json.loads(v)
                if isinstance(parsed, list):
                    return [str(item) for item in parsed]
            except Exception:
                return [t.strip() for t in v.split(",") if t.strip()]
        if isinstance(v, list):
            return [str(item) for item in v]
        return []

    @field_validator("collections", mode="before")
    @classmethod
    def _parse_collections(cls, v: Any) -> List[int]:
        if isinstance(v, str):
            try:
                parsed = json.loads(v)
                if isinstance(parsed, list):
                    return [int(item) for item in parsed]
            except Exception:
                return []
        if isinstance(v, list):
            return [int(item) for item in v]
        return []


class JobWithProgress(Job):
    novel_title: Optional[str] = None
    chapters_total: int = 0
    chapters_done: int = 0  # chapters with summary_status == SUMMARIZED
    #: Durable engine (additive): work-unit counters straight from the
    #: ``job_chapters`` table — the queue's progress bar prefers these because
    #: they include scraped-only and skipped units, not just summaries.
    units_done: int = 0
    units_total: int = 0


class TocEntry(BaseModel):
    chapter_index: int
    title: Optional[str] = None
    scrape_status: ScrapeStatus = ScrapeStatus.PENDING
    summary_status: SummaryStatus = SummaryStatus.PENDING
    volume: Optional[str] = None


class SearchHit(BaseModel):
    """Legacy Phase 0 search row.

    SUPERSEDED by :class:`SearchResult` in Phase 2 (adds ``score`` ranking
    and renames ``title`` -> ``chapter_title``). Kept so the additive-contract
    rule (never remove a model) holds; nothing serializes it anymore.
    """

    chapter_id: int
    novel_id: int
    chapter_index: int
    title: Optional[str] = None
    snippet: str


class SearchResult(BaseModel):
    """One full-text search hit (Phase 2 Agent B — additive change).

    ``score`` is the negated FTS5 ``bm25()`` rank, so HIGHER is a BETTER
    match (bm25() itself returns lower-is-better values). Results are
    ordered by score (best first), ties broken by novel then chapter index.
    """

    chapter_id: int
    novel_id: int
    chapter_index: int
    chapter_title: Optional[str] = None
    snippet: str
    score: float
    # Phase 6 (additive): hit metadata and annotation anchoring
    match_type: Optional[str] = "chapter"  # chapter | summary | original | note | highlight
    novel_title: Optional[str] = None
    annotation_id: Optional[int] = None


# ---------------------------------------------------------------------------
# Request bodies
# ---------------------------------------------------------------------------


class AddNovelRequest(BaseModel):
    source_url: str
    title: Optional[str] = None
    author: Optional[str] = None


class CreateJobRequest(BaseModel):
    novel_id: int
    start_chapter_index: int = Field(ge=1)
    end_chapter_index: int = Field(ge=1)
    output_mode: OutputMode = OutputMode.SUMMARY
    preset_id: Optional[str] = None
    custom_prompt: Optional[str] = None
    provider_id: Optional[str] = None
    #: Multi-provider mode (additive): providers to split this job's
    #: lanes across, in selection order. When present it takes
    #: precedence over ``provider_id``; ``lanes`` is the TOTAL tab count.
    provider_ids: Optional[List[str]] = Field(default=None, max_length=5)
    language: Optional[str] = None
    length_target: Optional[str] = None
    lanes: Optional[int] = Field(default=None, ge=1, le=50)
    batching: Optional[bool] = None
    split_long_chapters: Optional[bool] = None
    glossary_enabled: Optional[bool] = None

    @model_validator(mode="after")
    def _check_range(self) -> "CreateJobRequest":
        if self.end_chapter_index < self.start_chapter_index:
            raise ValueError("end_chapter_index must be >= start_chapter_index")
        return self


class CreateExportRequest(BaseModel):
    job_id: int
    format: ExportFormat
    content_mode: ContentMode
    start_chapter_index: Optional[int] = None
    end_chapter_index: Optional[int] = None
    include_highlights: Optional[bool] = False
    include_notes: Optional[bool] = False
    one_chapter_per_page: Optional[bool] = True
    template_choice: Optional[str] = None


class UpdateSettingRequest(BaseModel):
    key: str
    value: str  # JSON-encoded


# ---------------------------------------------------------------------------
# Response bodies — every /api route returns one of these (or an HTTP error)
# ---------------------------------------------------------------------------


class HealthResponse(BaseModel):
    status: Literal["ok"]
    version: str


class NovelsResponse(BaseModel):
    novels: List[NovelWithProgress]


class AddNovelResponse(BaseModel):
    novel: Novel
    toc: List[TocEntry]


class NovelDetailResponse(BaseModel):
    novel: NovelWithProgress
    chapters: List[Chapter]


class TocResponse(BaseModel):
    novel_id: int
    chapters: List[TocEntry]


class JobsResponse(BaseModel):
    jobs: List[JobWithProgress]


class JobDetailResponse(BaseModel):
    job: Job
    logs: List[JobLog]
    #: Durable engine (additive): persisted per-chapter work units. Older
    #: callers that ignore the field still get a valid payload.
    units: List[JobWorkUnit] = Field(default_factory=list)


class AckResponse(BaseModel):
    ok: bool = True
    detail: str = "accepted"


class ResetCircuitResponse(BaseModel):
    """Body of POST /api/summarizer/reset-circuit (Phase 3, additive).

    ``reset`` is True when the current guard's circuit breaker was reset;
    False (with a ``reason``) when there was no guard to reset. The
    endpoint always answers 200 — never a 4xx — so the RateLimitPanel's
    "endpoint unavailable" fallback only fires while the endpoint is
    genuinely absent.
    """

    reset: bool
    reason: Optional[str] = None


class FalseAlarmRequest(BaseModel):
    """Body of POST /api/summarizer/false-alarm (Round 1, additive).

    One-click "this was a false alarm, resume and ignore this pattern"
    after a limit-banner pause: ``pattern`` is the matched marker (or any
    word-bounded regex) to add to the provider's
    ``quota_detect.ignore_patterns``; ``job_id`` optionally resumes the
    paused job in the same call.
    """

    pattern: str = Field(min_length=1)
    job_id: Optional[int] = None


class FalseAlarmResponse(BaseModel):
    """Outcome of POST /api/summarizer/false-alarm (Round 1, additive)."""

    ignored_pattern: str
    ignore_patterns: List[str] = Field(default_factory=list)
    resumed: bool = False
    detail: str = ""


class ExportResponse(BaseModel):
    export: Export


class ExportFile(BaseModel):
    """One export row enriched with file-serving metadata (Phase 2 Agent B).

    Extends the stored :class:`Export` row with everything the frontend needs
    to download/read the artifact without touching the filesystem itself:
    ``file_name`` (basename of ``file_path``), ``size_bytes`` (None when the
    file is missing on disk), ``content_type`` (the media type the
    file endpoint serves) and ``exists`` (False when the artifact has been
    deleted from the exports directory).
    """

    id: int
    job_id: int
    format: ExportFormat
    content_mode: ContentMode
    file_path: str
    file_name: str
    size_bytes: Optional[int] = None
    content_type: str
    exists: bool = True
    created_at: str


class ExportListResponse(BaseModel):
    """Response of GET /api/exports (Phase 2 Agent B — additive change).

    ``job_id`` filters to one job's export history; omit it to list every
    export in the library (newest first). ``total`` mirrors
    ``len(exports)``.
    """

    exports: List[ExportFile]
    total: int


class ExportTask(BaseModel):
    id: str
    job_id: int
    format: ExportFormat
    content_mode: ContentMode
    status: Literal["pending", "processing", "completed", "failed", "cancelled"]
    progress: float = 0.0
    current_chapter: Optional[int] = None
    total_chapters: Optional[int] = None
    message: Optional[str] = None
    export: Optional[Export] = None
    error: Optional[str] = None
    created_at: str
    updated_at: str


class ExportTaskResponse(BaseModel):
    task: ExportTask


class ExportPreviewRequest(BaseModel):
    job_id: int
    format: ExportFormat
    content_mode: ContentMode
    start_chapter_index: Optional[int] = None
    end_chapter_index: Optional[int] = None
    include_highlights: Optional[bool] = False
    include_notes: Optional[bool] = False
    one_chapter_per_page: Optional[bool] = True
    template_choice: Optional[str] = None
    sample_chapters: Optional[int] = 3


class ExportPreviewResponse(BaseModel):
    html: str
    total_chapters: int
    sample_chapters: int


class SummaryResponse(BaseModel):
    novel_id: int
    chapter_index: int
    title: Optional[str] = None
    summary_text: str
    # Additive: sanitized rich HTML when the chapter was summarized with rich
    # capture (NULL for older chapters — render summary_text instead).
    summary_html: Optional[str] = None
    summarized_at: Optional[str] = None


class SearchResponse(BaseModel):
    query: str
    novel_id: Optional[int] = None
    # Phase 2-B: SearchResult items (score-ranked, best first); SearchHit
    # above is the legacy Phase 0 row, kept so nothing was removed.
    results: List[SearchResult]


class SettingsResponse(BaseModel):
    settings: List[Setting]


# ---------------------------------------------------------------------------
# Phase 1-A additions (scrape endpoint) — additive; mirrors entities.ts
# ---------------------------------------------------------------------------


class ScrapeRequest(BaseModel):
    """Request body for POST /api/scrape.

    Both index bounds are optional; when both are set,
    ``end_chapter_index`` must be >= ``start_chapter_index`` (422 otherwise).
    """

    novel_id: int
    start_chapter_index: Optional[int] = None
    end_chapter_index: Optional[int] = None
    # Reader v4 (additive): scrape exactly these chapters, whatever the range.
    # Used by the chapter card's batch bar; when set, the two bounds above are
    # ignored. Indexes are de-duplicated and processed in ascending order.
    chapter_indexes: Optional[List[int]] = None

    @model_validator(mode="after")
    def _check_range(self) -> "ScrapeRequest":
        if (
            self.start_chapter_index is not None
            and self.end_chapter_index is not None
            and self.end_chapter_index < self.start_chapter_index
        ):
            raise ValueError("end_chapter_index must be >= start_chapter_index")
        if self.chapter_indexes is not None:
            if len(self.chapter_indexes) == 0:
                raise ValueError("chapter_indexes must not be empty")
            if any(index < 0 for index in self.chapter_indexes):
                raise ValueError("chapter_indexes must be non-negative")
        return self


class ScrapeFailure(BaseModel):
    """One chapter-level failure inside a ScrapeResponse (a failed chapter
    never aborts the run — see contracts/job-state-machine.md)."""

    chapter_index: int
    error_code: str
    error_message: Optional[str] = None


class ScrapeResponse(BaseModel):
    """Result of a scrape run over a requested chapter range."""

    novel_id: int
    requested: int = Field(ge=0, description="Chapter rows found in the requested range")
    scraped: int = Field(ge=0)
    skipped: int = Field(ge=0, description="Chapters already cached (never re-fetched)")
    failed: int = Field(ge=0)
    failures: List[ScrapeFailure] = Field(default_factory=list)


class ScrapeProgressResponse(BaseModel):
    """Live registration status polled by the Add Novel dialog while the
    POST /api/novels request is in flight (phase + optional page/total)."""

    url: str
    phase: str
    message: str = ""
    page: Optional[int] = None
    total: Optional[int] = None


# ---------------------------------------------------------------------------
# Phase 1 Agent B additions — summarizer diagnostics & limits (additive
# change)
# ---------------------------------------------------------------------------


class SelectorAlternative(BaseModel):
    """One CSS selector alternative and how many elements it matched."""

    selector: str
    match_count: int = 0


class SelectorCheckResult(BaseModel):
    """Probe result for one selector key of the provider config.

    ``selector`` is the raw configured value (comma-separated alternatives);
    ``alternatives`` carries the per-alternative match counts;
    ``matched_selector`` is the first alternative that matched anything.
    """

    key: str
    selector: str
    alternatives: List[SelectorAlternative] = []
    matched_selector: Optional[str] = None
    match_count: int = 0
    visible: bool = False

    @property
    def ok(self) -> bool:
        """True when at least one alternative matched."""
        return self.matched_selector is not None


class SelectorCandidate(BaseModel):
    """Proposed replacement selector generated by the live DOM candidate finder."""

    key: str
    selector: str
    strategy: str = "css"
    score: float = 0.0
    reason: str = ""
    match_count: int = 0
    visible: bool = True


class DoctorStageResult(BaseModel):
    """Outcome of a single stage in the Doctor v2 end-to-end diagnostic run."""

    name: str
    status: Literal["pass", "fail", "warn", "skipped"]
    detail: str = ""
    suggested_fix: Optional[str] = None
    duration_ms: Optional[int] = None


class SummarizerDoctorReport(BaseModel):
    """Result of GET /api/summarizer/doctor (and the health probe shape).

    ``status`` ∈ ready | login_required | selectors_stale | unreachable |
    error. ``screenshot_path`` / ``html_path`` point at captured evidence
    artifacts (may be null).
    """

    url: str
    provider_name: str
    status: str
    message: str = ""
    logged_in: Optional[bool] = None
    checks: List[SelectorCheckResult] = []
    screenshot_path: Optional[str] = None
    html_path: Optional[str] = None
    stages: List[DoctorStageResult] = Field(default_factory=list)
    proposed_selectors: Dict[str, List[SelectorCandidate]] = Field(default_factory=dict)
    response_ms: Optional[int] = None
    mini_reply: Optional[str] = None


class SummarizerLimitsResponse(BaseModel):
    """GET /api/summarizer/limits — anti-abuse usage vs. caps."""

    provider_name: str
    url: str
    guard_active: bool = False
    quota_date: str = ""
    min_interval_seconds: int = 20
    cooldown_calls: int = 8
    cooldown_seconds: int = 180
    daily_quota: int = 40
    chats_created_today: int = 0
    quota_remaining: int = 0
    sends_made: int = 0
    chats_since_cooldown: int = 0
    cooldowns_applied: int = 0
    circuit_open: bool = False
    circuit_reason: Optional[str] = None
    consecutive_failures: int = 0
    total_failures: int = 0
    cache_entries: int = 0
    cache_hits: int = 0


# ---------------------------------------------------------------------------
# Phase 1 Agent C additions — quick provider check + export engine support
# (additive change, applied to entities.ts + entities.py + api-v1.yaml
# together)
# ---------------------------------------------------------------------------


class SummarizerDoctorCheck(BaseModel):
    """One lightweight provider check (name ``config`` | ``url_reachable``).

    ``config`` validates the ``summarizer.provider`` JSON shape (same rules
    as PUT /api/settings); ``url_reachable`` probes the configured URL with
    httpx (HEAD, falling back to GET, 3 s timeout) — ANY HTTP response counts
    as reachable. ``detail`` is a human-readable one-line result.
    """

    model_config = ConfigDict(frozen=True)

    name: Literal["config", "url_reachable"]
    ok: bool
    detail: str


class SummarizerDoctorResponse(BaseModel):
    """Result of GET /api/summarizer/provider-check (Phase 1-C).

    The quick settings-level doctor: always 200, failing checks are reported
    (not thrown); ``ok`` is true only when every check passed. Distinct from
    the heavyweight browser-based selector doctor at GET /api/summarizer/doctor
    (whose richer report is :class:`SummarizerDoctorReport`).
    """

    model_config = ConfigDict(frozen=True)

    ok: bool  # all checks ok
    url: Optional[str] = None  # configured provider url (None when config invalid)
    checks: List[SummarizerDoctorCheck]
    checked_at: str  # UTC isoformat seconds (mirrors routers/api.py _now())


# ---------------------------------------------------------------------------
# Phase 4 Agent B additions — novel deletion (additive change, applied to
# entities.ts + entities.py + api-v1.yaml together)
# ---------------------------------------------------------------------------


class DeleteNovelResponse(BaseModel):
    """Body of DELETE /api/novels/{id} — the cascade report (Phase 4-B).

    Each count is the number of dependent rows the cascade removed for this
    novel (0 when the table had nothing to remove): its chapters, its jobs
    (plus their job_logs and exports), its glossary terms and
    reading-progress rows — then the novel row itself. 404 for unknown ids;
    409 when any job of the novel is still non-terminal
    (QUEUED/SCRAPING/SUMMARIZING/EXPORTING/PAUSED) — cancel those first.
    """

    novel_id: int
    chapters: int = 0
    jobs: int = 0
    job_logs: int = 0
    exports: int = 0
    glossary_terms: int = 0
    reading_progress: int = 0
    # v3 (additive): the novel's saved reader annotations (bookmarks,
    # highlights, notes) removed by the cascade.
    reader_annotations: int = 0


# ---------------------------------------------------------------------------
# Reader v4 additions (additive) — launch session, neural TTS, chapter refresh
# ---------------------------------------------------------------------------


class ReaderLastSession(BaseModel):
    """The most recently updated reading position across all novels.

    Body of ``GET /api/reader/last`` (wrapped in
    :class:`ReaderLastSessionResponse`). ``session`` is null on a fresh
    install (no reading progress yet) — the shell then falls back to its
    local hint and finally to the Library.
    """

    model_config = ConfigDict(frozen=True)

    novel_id: int
    novel_title: str
    chapter_index: int
    reading_mode: Literal["summary", "original"] = "summary"
    updated_at: str


class ReaderLastSessionResponse(BaseModel):
    """Wrapper so the "no session yet" case is a 200, never a 404."""

    model_config = ConfigDict(frozen=True)

    session: Optional[ReaderLastSession] = None


class TtsVoiceInfo(BaseModel):
    """One selectable text-to-speech voice.

    ``id`` is engine-specific: an Edge neural short-name
    (``en-US-AriaNeural``) or a Web Speech ``voiceURI`` (system engine).
    """

    model_config = ConfigDict(frozen=True)

    id: str
    name: str
    locale: str
    gender: Optional[str] = None


class TtsVoicesResponse(BaseModel):
    """Body of ``GET /api/tts/voices``.

    ``online`` reports whether the neural engine could be enumerated this
    session; ``engine`` is ``edge`` when the sidecar can synthesize and
    ``unavailable`` when the package/dependency is missing. The frontend
    always keeps the system voices as a fallback, so an offline sidecar is
    not an error.
    """

    model_config = ConfigDict(frozen=True)

    voices: List[TtsVoiceInfo]
    engine: Literal["edge", "unavailable"] = "edge"
    online: bool = True


class TtsSpeakRequest(BaseModel):
    """Body of ``POST /api/tts/speak`` (returns audio/mpeg bytes).

    ``rate`` is a multiplier (1.0 = normal), mapped by the sidecar onto the
    service's percentage rate. ``voice`` null/empty uses the engine default.
    """

    text: str
    voice: Optional[str] = None
    rate: float = 1.0


class TtsEngineInfo(BaseModel):
    """One TTS engine entry returned by ``GET /api/tts/engines``."""

    model_config = ConfigDict(frozen=True)

    id: str
    kind: Literal["system", "local-neural"]
    installed: bool
    size_mb: float
    license: str
    #: Human-readable display name (additive, optional for older clients).
    name: Optional[str] = None


class TtsVoiceEntry(BaseModel):
    """One selectable voice returned by ``GET /api/tts/voices``."""

    model_config = ConfigDict(frozen=True)

    id: str
    engine: str
    name: str
    lang: str
    gender: str = "neutral"
    quality: str = "high"
    sample_rate: int = 24000


class TtsModelInstallRequest(BaseModel):
    """Body of ``POST /api/tts/models/install``."""

    model_id: str


class TtsModelInstallResponse(BaseModel):
    """Response of ``POST /api/tts/models/install``."""

    model_config = ConfigDict(frozen=True)

    job_id: str
    model_id: str


class TtsModelRemoveRequest(BaseModel):
    """Body of ``POST /api/tts/models/remove``."""

    model_id: str


class TtsSynthesizeRequest(BaseModel):
    """Body of ``POST /api/tts/synthesize`` (returns ``audio/wav``)."""

    text: str
    voice_id: str
    speed: float = 1.0
    pitch: Optional[float] = None


class SelfCheckItem(BaseModel):
    """One diagnostic check returned by ``GET /api/system/selfcheck``."""

    model_config = ConfigDict(frozen=True)

    id: str
    status: Literal["ok", "info", "warn", "error"]
    detail: str
    fix: Optional[str] = None
    fix_action: Optional[str] = None


class SelfCheckResponse(BaseModel):
    """Response of ``GET /api/system/selfcheck``."""

    model_config = ConfigDict(frozen=True)

    checks: List[SelfCheckItem]


class RefreshChapterRequest(BaseModel):
    """Body of ``POST /api/summaries/{novel_id}/{chapter_index}/refresh``.

    ``force`` re-sends an already-SUMMARIZED chapter: the answer cache is
    cleared first and the previous summary is kept on a failed refresh.
    """

    force: bool = True


class RefreshChapterResponse(BaseModel):
    """Result of a reader-initiated re-summarize (a real, queued job)."""

    job: Job
    reused: bool = False
    cache_cleared: int = 0


class UpdateNovelRequest(BaseModel):
    """Body of ``PATCH /api/novels/{novel_id}`` — partial, all fields optional.

    ``cover_url`` empty string clears the cover; an http(s) URL downloads the
    image sidecar-side and stores it next to the database. Omitted fields are
    left untouched (use null explicitly to clear ``author``).
    """

    title: Optional[str] = None
    author: Optional[str] = None
    cover_url: Optional[str] = None
    # Phase 6 (additive): library status, sort order, tags, and collections
    status: Optional[str] = None
    sort_order: Optional[int] = None
    tags: Optional[List[str]] = None
    collection_ids: Optional[List[int]] = None


class ProviderPreset(BaseModel):
    """One saved summarizer provider configuration.

    Built-ins ship with the app (``builtin`` true, delete rejected);
    user presets live in the ``summarizer.providers`` settings row. The
    APPLIED preset is merged into ``summarizer.provider`` so every existing
    consumer keeps reading a single settings row.
    """

    model_config = ConfigDict(frozen=True)

    id: str
    name: str
    url: str
    selectors: Dict[str, str]
    timing: Dict[str, float]
    builtin: bool = False
    applied: bool = False
    verified: bool = True
    note: Optional[str] = None
    profile_dir: Optional[str] = None
    strategies: Dict[str, Any] = Field(default_factory=dict)


class ProviderPresetListResponse(BaseModel):
    """Body of ``GET /api/summarizer/presets``."""

    model_config = ConfigDict(frozen=True)

    presets: List[ProviderPreset]
    applied_id: Optional[str] = None


# ---------------------------------------------------------------------------
# Phase 1: Scraper v2 additions (additive) — check for new chapters & adapters
# ---------------------------------------------------------------------------


class ChangedChapterInfo(BaseModel):
    """One existing chapter whose TOC entry changed during an update check."""

    chapter_index: int
    old_title: Optional[str] = None
    new_title: Optional[str] = None
    old_url: Optional[str] = None
    new_url: Optional[str] = None
    reason: str


class CheckChaptersResponse(BaseModel):
    """Result of ``POST /api/novels/{novel_id}/check-chapters``."""

    novel_id: int
    total_remote: int = 0
    added_count: int = 0
    changed_count: int = 0
    new_chapters: List[TocEntry] = Field(default_factory=list)
    changed_chapters: List[ChangedChapterInfo] = Field(default_factory=list)
    warnings: List[str] = Field(default_factory=list)
    checked_at: str


class CheckAllNovelsResponse(BaseModel):
    """Result of ``POST /api/novels/check-all``."""

    results: List[CheckChaptersResponse] = Field(default_factory=list)
    total_new: int = 0
    checked_at: str


class ScraperAdapterInfo(BaseModel):
    """One registered site adapter (built-in Python or config-file)."""

    name: str
    kind: Literal["builtin", "config", "generic"]
    domains: List[str] = Field(default_factory=list)
    source_path: Optional[str] = None


class ScraperAdaptersResponse(BaseModel):
    """Result of ``GET /api/scraper/adapters``."""

    adapters: List[ScraperAdapterInfo] = Field(default_factory=list)
    user_adapters_dir: str


# ---------------------------------------------------------------------------
# Phase 2: AI-site automation v2 additions (additive)
# ---------------------------------------------------------------------------


class AutomationStep(BaseModel):
    """One recorded automation step in a job's execution timeline."""

    id: int
    job_id: int
    chapter_index: Optional[int] = None
    provider_id: Optional[str] = None
    step: str
    status: str = "info"
    detail: str = ""
    duration_ms: Optional[int] = None
    screenshot_path: Optional[str] = None
    created_at: str


class JobAutomationStepsResponse(BaseModel):
    """Result of ``GET /api/jobs/{id}/steps``."""

    job_id: int
    steps: List[AutomationStep] = Field(default_factory=list)


class ProviderHealthRecord(BaseModel):
    """Persisted health & reliability metrics for one AI provider profile."""

    provider_id: str
    provider_name: str
    url: str
    last_doctor_status: Optional[str] = None
    last_doctor_at: Optional[str] = None
    last_doctor_message: Optional[str] = None
    total_attempts: int = 0
    success_count: int = 0
    failure_count: int = 0
    success_rate: Optional[float] = None
    avg_response_ms: Optional[int] = None
    last_error: Optional[str] = None
    updated_at: Optional[str] = None


class ProviderHealthListResponse(BaseModel):
    """Result of ``GET /api/summarizer/health``."""

    providers: List[ProviderHealthRecord] = Field(default_factory=list)
    active_provider_id: Optional[str] = None


class AcceptDoctorSelectorsRequest(BaseModel):
    """Body of ``POST /api/summarizer/doctor/accept``."""

    selectors: Dict[str, str]
    mark_verified: bool = True


class DuplicatePresetRequest(BaseModel):
    """Body of ``POST /api/summarizer/presets/{preset_id}/duplicate``."""

    id: str
    name: Optional[str] = None


class ImportPresetRequest(BaseModel):
    """Body of ``POST /api/summarizer/presets/import``."""

    profile: Dict[str, Any]
    overwrite: bool = False


# ---------------------------------------------------------------------------
# Phase 3 durable job engine additions (additive)
# ---------------------------------------------------------------------------


class JobWorkUnitsResponse(BaseModel):
    """Result of ``GET /api/jobs/{id}/units`` — the persisted work units."""

    job_id: int
    units: List[JobWorkUnit] = Field(default_factory=list)


class JobPlanResponse(BaseModel):
    """Result of ``GET /api/jobs/{id}/plan`` — the quota planner estimate."""

    job_id: int
    chapters_total: int = 0
    chapters_remaining: int = 0
    chapters_per_day: int = 0
    seconds_per_chapter: int = 0
    estimated_seconds_remaining: Optional[int] = None
    estimated_finish_at: Optional[str] = None
    daily_quota: int = 0
    quota_remaining_today: int = 0
    auto_resume: bool = True
    notes: List[str] = Field(default_factory=list)


class ErrorInfo(BaseModel):
    """One row of the typed error taxonomy (``sidecar/jobs/error_taxonomy.py``).

    Every code the engine can surface maps to exactly one user-facing
    message and ONE suggested fix.
    """

    code: str
    title: str
    message: str
    suggested_fix: str
    human_action_required: bool = False
    level: JobLogLevel = JobLogLevel.ERROR


class ErrorCatalogResponse(BaseModel):
    """Result of ``GET /api/errors/catalog``."""

    errors: List[ErrorInfo] = Field(default_factory=list)


class SetJobPriorityRequest(BaseModel):
    """Body of ``POST /api/jobs/{id}/priority``.

    Higher leaves the queue sooner; the range keeps hand-edited values sane.
    """

    priority: int = Field(default=0, ge=-1000, le=1000)


class ReorderJobsRequest(BaseModel):
    """Body of ``POST /api/jobs/reorder`` — queue order, first = next."""

    job_ids: List[int] = Field(default_factory=list)


class RunWhenAwayRequest(BaseModel):
    """Body of ``POST /api/jobs/{id}/run-when-away``."""

    enabled: bool = True


class ResumeInterruptedResponse(BaseModel):
    """Result of ``POST /api/jobs/resume-interrupted``."""

    resumed: List[int] = Field(default_factory=list)
    skipped: List[int] = Field(default_factory=list)
    detail: str = ""


# ---------------------------------------------------------------------------
# Phase 4 — summary quality & prompt engineering (additive)
#
# Prompt presets, the strict delimited output contract, per-chapter version
# history, thumbs feedback and per-novel quality settings. Everything here is
# additive: existing chapter fields and the frozen validation vocabulary are
# untouched, and old setting values keep working through the preset alias map
# in ``sidecar/summarizer/prompt_presets.py``.
# ---------------------------------------------------------------------------


class SummarySections(BaseModel):
    """Optional extra sections of the strict output contract.

    ``summary`` itself lives in ``summary_text`` (frozen chapter field); these
    are the companion blocks the AI may return. Missing blocks are empty.
    """

    key_events: List[str] = Field(default_factory=list)
    characters: List[str] = Field(default_factory=list)
    cliffhanger: Optional[str] = None


class SummaryPreset(BaseModel):
    """One named prompt preset.

    ``template`` is the user-editable directive. ``{{title}}``, ``{{index}}``
    and ``{{text}}`` are always available (plus ``{{novel}}``, ``{{language}}``,
    ``{{length_target}}``); with no explicit ``{{text}}`` the renderer appends
    the chapter body itself. Built-ins cannot be deleted, but their template
    can be customized and reset.
    """

    id: str
    label: str
    description: str = ""
    template: str
    length_target: str = ""
    builtin: bool = True
    customized: bool = False


class SummaryPresetsResponse(BaseModel):
    """Result of ``GET /api/prompts/presets``."""

    presets: List[SummaryPreset] = Field(default_factory=list)
    default_id: str
    variables: List[str] = Field(default_factory=list)
    output_contract: str = ""


class UpdateSummaryPresetRequest(BaseModel):
    """Body of ``PUT /api/prompts/presets/{preset_id}``."""

    template: str


class PresetPreviewRequest(BaseModel):
    """Body of ``POST /api/prompts/preview`` — render a preset without running it."""

    preset_id: str
    template: Optional[str] = None
    chapter_title: Optional[str] = "Chapter 1: The Sample Chapter"
    chapter_index: int = 1
    chapter_text: str
    novel_title: str = "Sample Novel"
    language: str = "en"
    length_target: Optional[str] = None
    glossary: Optional[str] = None


class PresetPreviewResponse(BaseModel):
    """Rendered prompt + the length the AI will actually receive."""

    preset_id: str
    prompt: str
    prompt_chars: int
    warnings: List[str] = Field(default_factory=list)


class SummaryVersion(BaseModel):
    """One stored version of a chapter summary.

    The chapter row keeps the ACTIVE summary (``chapters.summary_text``); this
    table is append-only history, one row per generation, so regenerating or
    comparing never destroys an earlier answer.
    """

    id: int
    chapter_id: int
    novel_id: int
    chapter_index: int
    preset: str
    version: int
    summary_text: str
    summary_html: Optional[str] = None
    sections: SummarySections = Field(default_factory=SummarySections)
    source: str = "job"
    rating: Optional[int] = None
    created_at: str


class SummaryVersionsResponse(BaseModel):
    """Result of ``GET /api/chapters/{chapter_id}/versions`` (newest first)."""

    chapter_id: int
    versions: List[SummaryVersion] = Field(default_factory=list)


class RegenerateSummaryRequest(BaseModel):
    """Body of ``POST /api/chapters/{chapter_id}/regenerate``."""

    preset_id: Optional[str] = None
    restore_version: Optional[int] = None
    instructions: Optional[str] = None


class SummaryFeedbackRequest(BaseModel):
    """Body of ``POST /api/chapters/{chapter_id}/feedback`` (0 clears)."""

    rating: int


class PresetStat(BaseModel):
    """Local "which preset works best" aggregate (thumbs only, no telemetry)."""

    preset_id: str
    label: str
    chapters: int = 0
    up: int = 0
    down: int = 0
    avg_chars: float = 0.0
    score: float = 0.5


class PresetStatsResponse(BaseModel):
    """Result of ``GET /api/prompts/stats``."""

    stats: List[PresetStat] = Field(default_factory=list)


class NovelQualitySettings(BaseModel):
    """Per-novel summary-quality settings (``GET/PUT /api/novels/{id}/quality``)."""

    novel_id: int
    preset_id: str
    output_language: str = "en"
    summary_length: str = "standard"
    glossary_enabled: bool = False
    batching_enabled: bool = False
    split_long_chapters: bool = True


class UpdateNovelQualitySettingsRequest(BaseModel):
    """Partial update; omitted fields are left untouched."""

    preset_id: Optional[str] = None
    output_language: Optional[str] = None
    summary_length: Optional[str] = None
    glossary_enabled: Optional[bool] = None
    batching_enabled: Optional[bool] = None
    split_long_chapters: Optional[bool] = None


class RegenerateSummaryResponse(BaseModel):
    """Result of ``POST /api/chapters/{chapter_id}/regenerate``.

    Either a reader-origin job was queued (``job`` set) or a stored version was
    restored immediately (``restored`` true, ``chapter`` set, no AI call).
    """

    job: Optional[Job] = None
    chapter: Optional[Chapter] = None
    restored: bool = False
    detail: str = ""


class UserGlossaryTermRequest(BaseModel):
    """Body of ``PUT /api/novels/{novel_id}/glossary`` (a user-written term)."""

    term: str
    definition: Optional[str] = None
    term_type: Optional[str] = "character"


class GlossaryTermsResponse(BaseModel):
    """Result of ``GET /api/novels/{novel_id}/glossary``."""

    novel_id: int
    terms: List[GlossaryTerm] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Phase 6 additions (Library, Search, Backup, Import, Bulk Actions) — additive
# ---------------------------------------------------------------------------


class Collection(BaseModel):
    id: int
    name: str
    description: Optional[str] = None
    sort_order: int = 0
    created_at: str
    novel_count: int = 0


class CreateCollectionRequest(BaseModel):
    name: str
    description: Optional[str] = None


class UpdateCollectionRequest(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None
    sort_order: Optional[int] = None


class CollectionsResponse(BaseModel):
    collections: List[Collection]


class SetNovelCollectionsRequest(BaseModel):
    collection_ids: List[int]


class ReorderNovelsRequest(BaseModel):
    novel_ids: List[int]


class BulkChapterActionType(str, Enum):
    RESCRAPE = "rescrape"
    RESUMMARIZE = "resummarize"
    DELETE = "delete"
    MARK_READ = "mark_read"
    MARK_UNREAD = "mark_unread"


class BulkChapterActionRequest(BaseModel):
    chapter_indices: List[int]
    action: BulkChapterActionType


class BulkChapterActionResponse(BaseModel):
    novel_id: int
    action: BulkChapterActionType
    affected_count: int
    job_id: Optional[int] = None
    #: Indices skipped without action (e.g. already SUMMARIZED chapters
    #: on resummarize, or indices with no chapter row). Additive.
    skipped_count: int = 0


class BackupInfo(BaseModel):
    file_path: str
    filename: str
    size_bytes: int
    created_at: str
    version: int


class BackupExportResponse(BaseModel):
    backup: BackupInfo


class BackupsListResponse(BaseModel):
    backups: List[BackupInfo]
    last_weekly_backup_at: Optional[str] = None


class BackupRestoreResponse(BaseModel):
    success: bool
    message: str
    restored_version: int


class ImportNovelResponse(BaseModel):
    novel_id: int
    title: str
    author: Optional[str] = None
    chapter_count: int
    total_words: int


class SetCoverUrlRequest(BaseModel):
    url: str


class CoverResponse(BaseModel):
    novel_id: int
    cover_path: str


class BrowserPrerequisite(BaseModel):
    available: bool
    channel: Optional[str] = None
    edge_path: Optional[str] = None
    chrome_path: Optional[str] = None
    message: str
    #: Round 1 (additive): the ACTIVE AI-automation browser label resolved
    #: from ``browser.ai_choice`` (e.g. "Microsoft Edge (stable)"). Shown in
    #: the Doctor/onboarding output.
    active_ai_browser: Optional[str] = None


class BrowserInstall(BaseModel):
    """One detected Chromium-family browser (Round 1, additive)."""

    id: str            # "msedge-stable", "chrome-beta", "brave-stable"
    browser: str       # "msedge" | "chrome" | "brave"
    channel: str       # "stable" | "beta" | "dev" | "canary"
    path: str
    version: Optional[str] = None
    label: str = ""


class BrowserChoiceInfo(BaseModel):
    """The stored browser choice for one purpose (Round 1, additive)."""

    mode: str          # "auto" | "browser" | "custom"
    id: Optional[str] = None
    path: Optional[str] = None


class BrowserInstallationsResponse(BaseModel):
    """Body of GET /api/browser/installations (Round 1, additive)."""

    browsers: List[BrowserInstall] = Field(default_factory=list)
    scraper_choice: BrowserChoiceInfo
    ai_choice: BrowserChoiceInfo


class BrowserValidationRequest(BaseModel):
    """Body of POST /api/browser/validate (Round 1, additive).

    Validates by LAUNCHING the browser headfully (~2 s) with a throwaway
    profile. ``browser_id``/``custom_path`` validate an unsaved candidate;
    without them the purpose's stored choice is validated.
    """

    scope: str         # "scraper" | "ai_automation"
    browser_id: Optional[str] = None
    custom_path: Optional[str] = None


class BrowserValidationResponse(BaseModel):
    """Outcome of POST /api/browser/validate (Round 1, additive)."""

    ok: bool
    version: Optional[str] = None
    label: str = ""
    message: str = ""


class BootTraceStage(BaseModel):
    """One recorded startup stage (Round 1, additive)."""

    stage: str
    ms_since_start: float
    detail: str = ""


class BootTraceResponse(BaseModel):
    """Body of GET /api/system/boot-trace (Round 1, additive).

    Monotonic ms per boot stage from the boot_trace module's import point
    (interpreter start as Python sees it). The shell separately measures
    the OS process spawn. Serves the hidden diagnostics panel; the same
    stages are logged to stderr at boot.
    """

    process_start_epoch: float
    total_ms: float = 0.0
    stages: List[BootTraceStage] = Field(default_factory=list)


class WebView2Prerequisite(BaseModel):
    available: bool
    version: Optional[str] = None
    message: str


class SystemPrerequisitesResponse(BaseModel):
    browser: BrowserPrerequisite
    webview2: WebView2Prerequisite
    overall_ok: bool


class CreateSampleNovelResponse(BaseModel):
    novel_id: int
    title: str
    chapter_count: int
    message: str



class MarkRangeRequest(BaseModel):
    """Request to mark an inclusive range of chapter_index values as read/unread."""
    from_index: int = Field(..., ge=1)
    to_index: int = Field(..., ge=1)
    read: bool = True


class MarkPreviousRequest(BaseModel):
    """Request to mark all chapters with chapter_index <= index as read/unread."""
    index: int = Field(..., ge=1)
    read: bool = True


class MarkChaptersReadResponse(BaseModel):
    """Response for mark-range and mark-previous endpoints."""
    novel_id: int
    affected_count: int
    read: bool


class ChapterStarRequest(BaseModel):
    is_starred: bool


class ChapterNotesRequest(BaseModel):
    notes: Optional[str] = None


class NovelScratchpadRequest(BaseModel):
    story_so_far: Optional[str] = None


class NovelDefaultsRequest(BaseModel):
    default_preset_id: Optional[str] = None
    default_language: Optional[str] = None
    default_lanes: Optional[int] = None


class ReadingSessionCreateRequest(BaseModel):
    chapter_id: int
    duration_seconds: int = 0
    words_read: int = 0


class ReadingSession(BaseModel):
    id: str
    novel_id: int
    chapter_id: int
    started_at: str
    duration_seconds: int
    words_read: int


class NovelHealthIssue(BaseModel):
    chapter_id: int
    chapter_index: int
    title: Optional[str] = None
    reason: str


class NovelHealthReport(BaseModel):
    novel_id: int
    missing_numbers: List[int] = []
    duplicate_titles: List[NovelHealthIssue] = []
    short_chapters: List[NovelHealthIssue] = []
    quality_flagged: List[NovelHealthIssue] = []


class NovelReadingStateChapter(BaseModel):
    chapter_index: int
    is_read: bool = False
    read_at: Optional[str] = None
    is_starred: bool = False
    notes: Optional[str] = None


class NovelReadingStateExport(BaseModel):
    version: int = 1
    novel_id: int
    novel_title: str
    exported_at: str
    story_so_far: Optional[str] = None
    last_read_chapter_id: Optional[int] = None
    chapters: List[NovelReadingStateChapter] = []


class NovelReadingStateImportResponse(BaseModel):
    novel_id: int
    updated_chapters: int
    story_so_far_updated: bool


class LibraryUpdateEntry(BaseModel):
    novel_id: int
    title: str
    total_chapters: int
    unread_chapters: int
    unsummarized_chapters: int
    updated_at: str
