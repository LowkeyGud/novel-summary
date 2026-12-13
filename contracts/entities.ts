/**
 * Frozen data contracts for the NovelSummary frontend (TypeScript).
 *
 * Single source of truth for every type that crosses the HTTP boundary
 * between the Tauri WebView and the Python sidecar. Field names and enum
 * values mirror `contracts/entities.py` and `contracts/schema.sql`
 * byte-for-byte.
 *
 * Rules for Phase 1 agents:
 *   * NEVER rename or remove a field or union member — contracts are frozen.
 *   * Additive changes (new optional fields, new types) are allowed but must
 *     be applied to entities.ts, entities.py and api-v1.yaml together, in
 *     the same change.
 */

// ---------------------------------------------------------------------------
// Enums — string unions; keep identical to entities.py values
// ---------------------------------------------------------------------------

export type ScrapeStatus = 'PENDING' | 'SCRAPED' | 'FAILED' | 'SKIPPED';
export type SummaryStatus = 'PENDING' | 'SUMMARIZED' | 'FAILED' | 'SKIPPED';
export type JobStatus =
  | 'QUEUED'
  | 'SCRAPING'
  | 'SUMMARIZING'
  | 'EXPORTING'
  | 'DONE'
  | 'PAUSED'
  | 'FAILED'
  | 'CANCELLED'
  /** Durable engine (additive, Phase 3): the sidecar stopped mid-run.
   *  Non-terminal and resumable exactly like PAUSED. */
  | 'INTERRUPTED'
  | 'NEEDS_ATTENTION';

/** Per-chapter work-unit state (durable engine, additive).
 *  pending -> claimed -> scraping -> scraped -> summarizing -> done, with failed and
 *  skipped as the other terminal outcomes. */
export type JobWorkUnitState =
  | 'pending'
  | 'claimed'
  | 'scraping'
  | 'scraped'
  | 'summarizing'
  | 'done'
  | 'failed'
  | 'skipped';
export type OutputMode = 'SUMMARY' | 'ORIGINAL' | 'BOTH';
export type ExportFormat = 'EPUB' | 'PDF' | 'TXT' | 'MARKDOWN' | 'HTML';
export type ContentMode = 'SUMMARY' | 'ORIGINAL' | 'BOTH';
export type JobLogLevel = 'info' | 'warn' | 'error';

// ---------------------------------------------------------------------------
// Row models — mirror the SQLite tables 1:1
// ---------------------------------------------------------------------------

export interface Novel {
  id: number;
  title: string;
  author: string | null;
  source_url: string;
  cover_path: string | null;
  language: string;
  created_at: string;
  updated_at: string;
  story_so_far?: string | null;
  default_preset_id?: string | null;
  default_language?: string | null;
  default_lanes?: number | null;
  last_read_chapter_id?: number | null;
}

export interface Chapter {
  id: number;
  novel_id: number;
  chapter_index: number;
  title: string | null;
  source_url: string | null;
  raw_html_path: string | null;
  cleaned_text: string | null;
  word_count: number | null;
  scrape_status: ScrapeStatus;
  summary_status: SummaryStatus;
  summary_text: string | null;
  /** Additive (schema v2): sanitized rich HTML of the AI response (null for
   *  chapters summarized before rich capture existed). */
  summary_html: string | null;
  summarized_at: string | null;
  error_code: string | null;
  error_message: string | null;
  /** Scraper v2 (additive, schema v6): volume grouping, TOC diff flag, quality flag. */
  volume?: string | null;
  toc_changed?: boolean;
  quality_flag?: string | null;
  /** Phase 6 (additive, schema v10): read status marker */
  is_read?: boolean;
  /** Additive (schema v62): timestamp when chapter was marked read */
  read_at?: string | null;
  is_starred?: boolean;
  notes?: string | null;
}

export interface Job {
  id: number;
  novel_id: number;
  start_chapter_index: number;
  end_chapter_index: number;
  output_mode: OutputMode;
  status: JobStatus;
  current_chapter_index: number | null;
  current_phase: string | null;
  error_message: string | null;
  created_at: string;
  updated_at: string;
  /** Reader v4 (additive): "job" (Create-Job flow) or "reader" (a single-
   *  chapter re-summarize started from the reader — no export phase).
   *  Absent on rows written before the column existed. */
  origin?: 'job' | 'reader' | null;
  /** Durable engine (additive, schema v8): queue priority, higher first. */
  priority?: number;
  /** Durable engine (additive): pause on human-input needs and wait. */
  run_when_away?: boolean;
  /** Phase 4 (additive): one-off preset for this job (null = novel default). */
  prompt_preset?: string | null;
  /** Durable engine (additive): UTC timestamp before which auto-resume must
   *  not wake this paused job (quota cooldown / rate-limit window). */
  resume_after?: string | null;
  /** Job engine v2 (additive): immutable per-job config snapshot. */
  config_snapshot?: JobConfigSnapshot | null;
}

/** Per-provider slice of a multi-provider job's lanes (additive). */
export interface ProviderLaneAllocation {
  provider_id: string;
  lanes: number;
  browser_id?: string | null;
  preset_id?: string | null;
  custom_prompt?: string | null;
  resolved_prompt_hash?: string | null;
  profile_hash?: string | null;
}

export interface JobConfigSnapshot {
  schema_version: number;
  preset_id: string;
  custom_prompt?: string | null;
  provider_id: string;
  provider_profile_version?: string | null;
  provider_profile_hash?: string | null;
  language: string;
  length_target?: string | null;
  lanes: number;
  batching: boolean;
  split_long_chapters: boolean;
  glossary_enabled: boolean;
  export_format: string;
  resolved_prompt_hash?: string | null;
  browser_id?: string | null;
  browser_mode?: string | null;
  app_build_id?: string | null;
  backfilled?: boolean;
  /** Optional explicit chapter subset (for non-contiguous bulk actions). */
  chapter_indices?: number[] | null;
  /** Multi-provider mode (additive): providers selected for this job. */
  provider_ids?: string[] | null;
  /** Per-provider lane allocation; absent on legacy snapshots. */
  provider_allocation?: ProviderLaneAllocation[] | null;
}

export interface SummaryAttempt {
  id: number;
  job_id: number;
  chapter_id: number;
  lane?: number | null;
  provider: string;
  profile_hash?: string | null;
  prompt_hash?: string | null;
  response_length: number;
  validator_verdict?: string | null;
  error_code?: string | null;
  duration_ms: number;
  retry_index: number;
  browser_trace_pointer?: string | null;
  created_at: string;
}

export interface SummaryAttemptListResponse {
  items: SummaryAttempt[];
  total: number;
  limit: number;
  offset: number;
}

export interface Export {
  id: number;
  job_id: number;
  format: ExportFormat;
  content_mode: ContentMode;
  file_path: string;
  created_at: string;
}

export interface GlossaryTerm {
  id: number;
  novel_id: number;
  term: string;
  definition: string | null;
  term_type: string | null; // character | place | item | concept (free text)
  first_seen_chapter: number | null;
  updated_at: string;
  /** Phase 4 (additive): user-written static glossary term. */
  user_defined?: boolean;
}

export interface JobLog {
  id: number;
  job_id: number;
  level: JobLogLevel;
  message: string;
  chapter_index: number | null;
  created_at: string;
}

/** Durable engine (additive): one persisted per-chapter work unit.
 *  Written before AND after every pipeline step so a killed sidecar can
 *  resume at the exact chapter with no duplicate work. */
export interface JobWorkUnit {
  job_id: number;
  novel_id: number;
  chapter_index: number;
  state: JobWorkUnitState;
  attempts: number;
  error_code: string | null;
  error_message: string | null;
  started_at: string | null;
  finished_at: string | null;
  updated_at: string;
}

export interface Setting {
  key: string;
  value: string; // JSON-encoded string
}

export interface ReadingProgress {
  id: number;
  novel_id: number;
  chapter_index: number;
  position: number;
  /** v3 (additive): which reader pane the position belongs to — the summary
   * and the original pane keep independent positions for one chapter. */
  reading_mode: 'summary' | 'original';
  updated_at: string;
}

// ---------------------------------------------------------------------------
// Composite / view models
// ---------------------------------------------------------------------------

export interface NovelWithProgress extends Novel {
  total_chapters: number;
  summarized_chapters: number;
  failed_chapters: number;
  /** Scraper v2 (additive, schema v6): newly discovered chapters from TOC check. */
  new_chapters_count?: number;
  last_checked_at?: string | null;
  /** Phase 6 (additive, schema v10): library status, order, tags, shelves */
  status?: 'reading' | 'on_hold' | 'completed';
  sort_order?: number;
  tags?: string[];
  collections?: number[];
  last_read_chapter_index?: number | null;
  last_read_at?: string | null;
}

export interface JobWithProgress extends Job {
  novel_title: string | null;
  chapters_total: number;
  chapters_done: number; // chapters with summary_status === 'SUMMARIZED'
  /** Durable engine (additive): work-unit counters from job_chapters. */
  units_done?: number;
  units_total?: number;
}

export interface TocEntry {
  chapter_index: number;
  title: string | null;
  scrape_status: ScrapeStatus;
  summary_status: SummaryStatus;
  volume?: string | null;
}

export interface SearchHit {
  /** Legacy Phase 0 row — superseded by SearchResult in Phase 2 (kept so
   *  the additive-contract rule holds; nothing serializes it anymore). */
  chapter_id: number;
  novel_id: number;
  chapter_index: number;
  title: string | null;
  snippet: string;
}

// ---------------------------------------------------------------------------
// Phase 2 Agent B additions (scored search + export file serving) — additive;
// mirrors entities.py
// ---------------------------------------------------------------------------

export interface SearchResult {
  chapter_id: number;
  novel_id: number;
  chapter_index: number;
  chapter_title: string | null;
  /** FTS5 snippet of the matching column with <mark> hits. */
  snippet: string;
  /** Negated FTS5 bm25() rank — HIGHER is a BETTER match. */
  score: number;
  /** Phase 6 (additive): hit metadata and annotation anchoring */
  match_type?: string | null;
  novel_title?: string | null;
  annotation_id?: number | null;
}

// ---------------------------------------------------------------------------
// Request bodies
// ---------------------------------------------------------------------------

export interface AddNovelRequest {
  source_url: string;
  title?: string | null;
  author?: string | null;
}

export interface CreateJobRequest {
  novel_id: number;
  start_chapter_index: number;
  end_chapter_index: number;
  output_mode: OutputMode;
  preset_id?: string | null;
  custom_prompt?: string | null;
  provider_id?: string | null;
  /** Multi-provider mode (additive): split `lanes` total across these. */
  provider_ids?: string[] | null;
  language?: string | null;
  length_target?: string | null;
  lanes?: number | null;
  batching?: boolean | null;
  split_long_chapters?: boolean | null;
  glossary_enabled?: boolean | null;
}

export interface CreateExportRequest {
  job_id: number;
  format: ExportFormat;
  content_mode: ContentMode;
  start_chapter_index?: number | null;
  end_chapter_index?: number | null;
  include_highlights?: boolean | null;
  include_notes?: boolean | null;
  one_chapter_per_page?: boolean | null;
  template_choice?: string | null;
}

export interface UpdateSettingRequest {
  key: string;
  value: string; // JSON-encoded
}

// ---------------------------------------------------------------------------
// Response bodies — every /api route returns one of these (or an HTTP error)
// ---------------------------------------------------------------------------

export interface HealthResponse {
  status: 'ok';
  version: string;
}

export interface NovelsResponse {
  novels: NovelWithProgress[];
}

export interface AddNovelResponse {
  novel: Novel;
  toc: TocEntry[];
}

export interface NovelDetailResponse {
  novel: NovelWithProgress;
  chapters: Chapter[];
}

export interface TocResponse {
  novel_id: number;
  chapters: TocEntry[];
}

export interface JobsResponse {
  jobs: JobWithProgress[];
}

export interface JobDetailResponse {
  job: Job;
  logs: JobLog[];
  /** Durable engine (additive): persisted per-chapter work units. */
  units?: JobWorkUnit[];
}

// ---------------------------------------------------------------------------
// Durable job engine (Phase 3, additive) — see contracts/durable-jobs-amendment.md
// ---------------------------------------------------------------------------

export interface JobWorkUnitsResponse {
  job_id: number;
  units: JobWorkUnit[];
}

/** Quota-planner estimate for one job (GET /api/jobs/{id}/plan). */
export interface JobPlanResponse {
  job_id: number;
  chapters_total: number;
  chapters_remaining: number;
  chapters_per_day: number;
  seconds_per_chapter: number;
  estimated_seconds_remaining: number | null;
  estimated_finish_at: string | null;
  daily_quota: number;
  quota_remaining_today: number;
  auto_resume: boolean;
  notes: string[];
}

/** One row of the typed error taxonomy (GET /api/errors/catalog). */
export interface ErrorInfo {
  code: string;
  title: string;
  message: string;
  suggested_fix: string;
  human_action_required: boolean;
  level: JobLogLevel;
}

export interface ErrorCatalogResponse {
  errors: ErrorInfo[];
}

export interface SetJobPriorityRequest {
  priority: number;
}

export interface ReorderJobsRequest {
  job_ids: number[];
}

export interface RunWhenAwayRequest {
  enabled: boolean;
}

export interface ResumeInterruptedResponse {
  resumed: number[];
  skipped: number[];
  detail: string;
}

export interface AckResponse {
  ok: boolean;
  detail: string;
}

/**
 * Body of POST /api/summarizer/reset-circuit (Phase 3, additive).
 * `reset` is true when the current guard's circuit breaker was reset;
 * false (with a `reason`) when there was no guard to reset. The endpoint
 * always answers 200 — never a 4xx — so the RateLimitPanel's "endpoint
 * unavailable" fallback only fires while the endpoint is genuinely absent.
 */
export interface ResetCircuitResponse {
  reset: boolean;
  reason: string | null;
}

/**
 * Body of POST /api/summarizer/false-alarm (Round 1, additive).
 * One-click "this was a false alarm, resume and ignore this pattern" after
 * a limit-banner pause: `pattern` is the matched marker (or any word-bounded
 * regex) added to the provider's quota_detect.ignore_patterns; `job_id`
 * optionally resumes the paused job in the same call.
 */
export interface FalseAlarmRequest {
  pattern: string;
  job_id?: number | null;
}

/** Outcome of POST /api/summarizer/false-alarm (Round 1, additive). */
export interface FalseAlarmResponse {
  ignored_pattern: string;
  ignore_patterns: string[];
  resumed: boolean;
  detail: string;
}

export interface ExportResponse {
  export: Export;
}

export interface ExportFile {
  id: number;
  job_id: number;
  format: ExportFormat;
  content_mode: ContentMode;
  /** Stored path (as in the exports table). */
  file_path: string;
  /** Basename of file_path — used for Content-Disposition downloads. */
  file_name: string;
  /** File size in bytes; null when the file is missing on disk. */
  size_bytes: number | null;
  /** Media type served by GET /api/exports/{id}/file. */
  content_type: string;
  /** False when the artifact has been deleted from the exports directory. */
  exists: boolean;
  created_at: string;
}

export interface ExportListResponse {
  exports: ExportFile[];
  total: number;
}

export type ExportTaskStatus = 'pending' | 'processing' | 'completed' | 'failed' | 'cancelled';

export interface ExportTask {
  id: string;
  job_id: number;
  format: ExportFormat;
  content_mode: ContentMode;
  status: ExportTaskStatus;
  progress: number;
  current_chapter?: number | null;
  total_chapters?: number | null;
  message?: string | null;
  export?: Export | null;
  error?: string | null;
  created_at: string;
  updated_at: string;
}

export interface ExportTaskResponse {
  task: ExportTask;
}

export interface ExportPreviewRequest {
  job_id: number;
  format: ExportFormat;
  content_mode: ContentMode;
  start_chapter_index?: number | null;
  end_chapter_index?: number | null;
  include_highlights?: boolean | null;
  include_notes?: boolean | null;
  one_chapter_per_page?: boolean | null;
  template_choice?: string | null;
  sample_chapters?: number | null;
}

export interface ExportPreviewResponse {
  html: string;
  total_chapters: number;
  sample_chapters: number;
}

export interface SummaryResponse {
  novel_id: number;
  chapter_index: number;
  title: string | null;
  summary_text: string;
  /** Additive: sanitized rich HTML (null for plain-text-only chapters). */
  summary_html: string | null;
  summarized_at: string | null;
}

export interface SearchResponse {
  query: string;
  novel_id: number | null;
  /** Phase 2: SearchResult items (score-ranked). */
  results: SearchResult[];
}

export interface SettingsResponse {
  settings: Setting[];
}

// ---------------------------------------------------------------------------
// Phase 1-A additions (scrape endpoint) — additive; mirrors entities.py
// ---------------------------------------------------------------------------

export interface ScrapeRequest {
  novel_id: number;
  start_chapter_index?: number | null;
  end_chapter_index?: number | null;
  /** Reader v4: scrape exactly these chapters (the bounds above are ignored). */
  chapter_indexes?: number[] | null;
}

export interface ScrapeFailure {
  chapter_index: number;
  error_code: string;
  error_message?: string | null;
}

export interface ScrapeResponse {
  novel_id: number;
  /** Chapter rows found in the requested range. */
  requested: number;
  scraped: number;
  /** Chapters already cached (never re-fetched). */
  skipped: number;
  failed: number;
  failures: ScrapeFailure[];
}

export interface ScrapeProgressResponse {
  /** Live registration status polled by the Add Novel dialog while the
   * POST /api/novels request is in flight. */
  url: string;
  phase: string;
  message: string;
  page: number | null;
  total: number | null;
}

// ---------------------------------------------------------------------------
// Phase 1-B additions (summarizer diagnostics & limits) — additive;
// mirrors entities.py
// ---------------------------------------------------------------------------

export interface SelectorAlternative {
  selector: string;
  match_count: number;
}

export interface SelectorCheckResult {
  /** Selector key from the provider config (input, send_button, ...). */
  key: string;
  /** Raw configured value (comma-separated alternatives). */
  selector: string;
  alternatives: SelectorAlternative[];
  matched_selector: string | null;
  match_count: number;
  visible: boolean;
}

export interface SelectorCandidate {
  key: string;
  selector: string;
  strategy: string;
  score: number;
  reason: string;
  match_count: number;
  visible: boolean;
}

export interface DoctorStageResult {
  name: string;
  status: 'pass' | 'fail' | 'warn' | 'skipped';
  detail: string;
  suggested_fix: string | null;
  duration_ms: number | null;
}

export interface SummarizerDoctorReport {
  url: string;
  provider_name: string;
  /** ready | login_required | selectors_stale | unreachable | error */
  status: string;
  message: string;
  logged_in: boolean | null;
  checks: SelectorCheckResult[];
  screenshot_path: string | null;
  html_path: string | null;
  stages?: DoctorStageResult[];
  proposed_selectors?: Record<string, SelectorCandidate[]>;
  response_ms?: number | null;
  mini_reply?: string | null;
}

export interface SummarizerLimitsResponse {
  provider_name: string;
  url: string;
  guard_active: boolean;
  quota_date: string;
  min_interval_seconds: number;
  cooldown_calls: number;
  cooldown_seconds: number;
  daily_quota: number;
  chats_created_today: number;
  quota_remaining: number;
  sends_made: number;
  chats_since_cooldown: number;
  cooldowns_applied: number;
  circuit_open: boolean;
  circuit_reason: string | null;
  consecutive_failures: number;
  total_failures: number;
  cache_entries: number;
  cache_hits: number;
}

// Mirror of the Python `ok` helper property on SelectorCheckResult
// (computed, not serialized — helpers don't cross the wire).

// ---------------------------------------------------------------------------
// Phase 1-C additions (settings-side provider connectivity doctor) — additive;
// mirrors entities.py. NOTE: distinct from SummarizerDoctorReport above (the
// selector-level browser probe); this is the lightweight config/reachability
// check rendered by the Settings "Test Connection" panel.
// ---------------------------------------------------------------------------

export interface SummarizerDoctorCheck {
  /** Which probe ran: provider config sanity vs. URL reachability. */
  name: 'config' | 'url_reachable';
  ok: boolean;
  detail: string;
}

export interface SummarizerDoctorResponse {
  ok: boolean;
  /** Configured provider URL; null when summarizer.provider is missing/malformed. */
  url: string | null;
  checks: SummarizerDoctorCheck[];
  checked_at: string;
}

// ---------------------------------------------------------------------------
// Reader (v3, additive) — bookmarks, highlights and notes
// ---------------------------------------------------------------------------

/** Which reader pane an annotation anchors into. */
export type ReaderAnnotationMode = 'summary' | 'original';

/** Annotation kinds: bookmark (saved position), highlight (colored anchored
 * passage), note (anchored or chapter-level personal note). */
export type ReaderAnnotationKind = 'bookmark' | 'highlight' | 'note';

/** Highlight palette keys rendered by the reader. */
export type ReaderHighlightColor = 'yellow' | 'green' | 'blue' | 'pink' | 'purple';

export interface ReaderAnnotation {
  id: number;
  novel_id: number;
  chapter_index: number;
  kind: ReaderAnnotationKind;
  mode: ReaderAnnotationMode;
  color: ReaderHighlightColor | null;
  /** Char offsets into the pane's PLAIN text (immutable once written). */
  start_offset: number | null;
  end_offset: number | null;
  /** The anchored passage verbatim (display + integrity). */
  excerpt: string | null;
  /** Note body (notes; optional caption on bookmarks). */
  note: string | null;
  /** Scroll-fraction snapshot a bookmark (or unanchored note) restores to. */
  position: number;
  created_at: string;
  updated_at: string;
}

export interface CreateReaderAnnotationRequest {
  novel_id: number;
  chapter_index: number;
  kind: ReaderAnnotationKind;
  mode?: ReaderAnnotationMode;
  color?: ReaderHighlightColor | null;
  start_offset?: number | null;
  end_offset?: number | null;
  excerpt?: string | null;
  note?: string | null;
  position?: number;
}

export interface UpdateReaderAnnotationRequest {
  color?: ReaderHighlightColor;
  note?: string;
}

export interface ReaderAnnotationListResponse {
  annotations: ReaderAnnotation[];
}

export interface UpsertReadingProgressRequest {
  chapter_index: number;
  position?: number;
  reading_mode?: 'summary' | 'original';
}

export interface ReaderProgressResponse {
  positions: ReadingProgress[];
  last: ReadingProgress | null;
}

export interface ChapterContentResponse {
  novel_id: number;
  chapter_index: number;
  title: string | null;
  text: string;
  word_count: number;
}

// ---------------------------------------------------------------------------
// Phase 4 Agent B additions (novel deletion) — additive; mirrors entities.py.
// ---------------------------------------------------------------------------

/** Body of DELETE /api/novels/{id} — the cascade report. Each count is the
 * number of dependent rows the cascade removed for the novel (0 when none
 * existed). 404 unknown id; 409 while any job of the novel is still
 * non-terminal (cancel those first). */
export interface DeleteNovelResponse {
  novel_id: number;
  chapters: number;
  jobs: number;
  job_logs: number;
  exports: number;
  glossary_terms: number;
  reading_progress: number;
  /** v3 (additive): saved reader annotations removed by the cascade. */
  reader_annotations: number;
}

// ---------------------------------------------------------------------------
// Reader v4 additions (additive) — launch session, neural TTS, chapter refresh
// ---------------------------------------------------------------------------

/** Most recent reading position across all novels (GET /api/reader/last). */
export interface ReaderLastSession {
  novel_id: number;
  novel_title: string;
  chapter_index: number;
  reading_mode: ReaderAnnotationMode;
  updated_at: string;
}

/** 200 with `session: null` on a fresh install — never a 404. */
export interface ReaderLastSessionResponse {
  session: ReaderLastSession | null;
}

/** One selectable text-to-speech voice (Edge short-name or Web Speech URI). */
export interface TtsVoiceInfo {
  id: string;
  name: string;
  locale: string;
  gender: string | null;
}

export interface TtsVoicesResponse {
  voices: TtsVoiceInfo[];
  /** `edge` when the sidecar can synthesize; `unavailable` when not. */
  engine: 'edge' | 'unavailable';
  online: boolean;
}

export interface TtsSpeakRequest {
  text: string;
  voice?: string | null;
  /** Multiplier, 1 = normal. */
  rate?: number;
}

export interface TtsEngineInfo {
  id: string;
  kind: 'system' | 'local-neural';
  installed: boolean;
  size_mb: number;
  license: string;
  /** Human-readable display name (additive, optional for older clients). */
  name?: string | null;
}

export interface TtsVoiceEntry {
  id: string;
  engine: string;
  name: string;
  lang: string;
  gender: string;
  quality: string;
  sample_rate: number;
}

export interface TtsModelInstallRequest {
  model_id: string;
}

export interface TtsModelInstallResponse {
  job_id: string;
  model_id: string;
}

export interface TtsModelRemoveRequest {
  model_id: string;
}

export interface TtsSynthesizeRequest {
  text: string;
  voice_id: string;
  speed: number;
  pitch?: number | null;
}

export interface SelfCheckItem {
  id: string;
  status: 'ok' | 'info' | 'warn' | 'error';
  detail: string;
  fix?: string | null;
  fix_action?: string | null;
}

export interface SelfCheckResponse {
  checks: SelfCheckItem[];
}

export interface RefreshChapterRequest {
  /** Re-send an already-summarized chapter (clears the answer cache). */
  force?: boolean;
}

export interface RefreshChapterResponse {
  job: Job;
  reused: boolean;
  cache_cleared: number;
}

/** Partial novel edit (PATCH /api/novels/{id}); '' clears the cover. */
export interface UpdateNovelRequest {
  title?: string | null;
  author?: string | null;
  cover_url?: string | null;
  /** Phase 6 (additive): library status, sort order, tags, and collections */
  status?: string | null;
  sort_order?: number | null;
  tags?: string[] | null;
  collection_ids?: number[] | null;
}

export interface ProviderPreset {
  id: string;
  name: string;
  url: string;
  selectors: Record<string, string>;
  timing: Record<string, number>;
  builtin: boolean;
  applied: boolean;
  /** False for presets whose selectors still need a live doctor pass. */
  verified: boolean;
  note?: string | null;
  profile_dir?: string | null;
  strategies?: Record<string, unknown>;
}

export interface ProviderPresetListResponse {
  presets: ProviderPreset[];
  applied_id: string | null;
}

// ---------------------------------------------------------------------------
// Phase 1: Scraper v2 additions (additive) — check for new chapters & adapters
// ---------------------------------------------------------------------------

export interface ChangedChapterInfo {
  chapter_index: number;
  old_title: string | null;
  new_title: string | null;
  old_url: string | null;
  new_url: string | null;
  reason: string;
}

export interface CheckChaptersResponse {
  novel_id: number;
  total_remote: number;
  added_count: number;
  changed_count: number;
  new_chapters: TocEntry[];
  changed_chapters: ChangedChapterInfo[];
  warnings: string[];
  checked_at: string;
}

export interface CheckAllNovelsResponse {
  results: CheckChaptersResponse[];
  total_new: number;
  checked_at: string;
}

export interface ScraperAdapterInfo {
  name: string;
  kind: 'builtin' | 'config' | 'generic';
  domains: string[];
  source_path: string | null;
}

export interface ScraperAdaptersResponse {
  adapters: ScraperAdapterInfo[];
  user_adapters_dir: string;
}

// ---------------------------------------------------------------------------
// Phase 2: AI-site automation v2 additions (additive)
// ---------------------------------------------------------------------------

export interface AutomationStep {
  id: number;
  job_id: number;
  chapter_index: number | null;
  provider_id: string | null;
  step: string;
  status: string;
  detail: string;
  duration_ms: number | null;
  screenshot_path: string | null;
  created_at: string;
}

export interface JobAutomationStepsResponse {
  job_id: number;
  steps: AutomationStep[];
}

export interface ProviderHealthRecord {
  provider_id: string;
  provider_name: string;
  url: string;
  last_doctor_status: string | null;
  last_doctor_at: string | null;
  last_doctor_message: string | null;
  total_attempts: number;
  success_count: number;
  failure_count: number;
  success_rate: number | null;
  avg_response_ms: number | null;
  last_error: string | null;
  updated_at: string | null;
}

export interface ProviderHealthListResponse {
  providers: ProviderHealthRecord[];
  active_provider_id: string | null;
}

export interface AcceptDoctorSelectorsRequest {
  selectors: Record<string, string>;
  mark_verified?: boolean;
}

export interface DuplicatePresetRequest {
  id: string;
  name?: string | null;
}

export interface ImportPresetRequest {
  profile: Record<string, unknown>;
  overwrite?: boolean;
}

// ---------------------------------------------------------------------------
// Phase 4 — summary quality & prompt engineering (additive)
// ---------------------------------------------------------------------------

export interface SummarySections {
  key_events: string[];
  characters: string[];
  cliffhanger: string | null;
}

export interface SummaryPreset {
  id: string;
  label: string;
  description: string;
  template: string;
  length_target: string;
  builtin: boolean;
  customized: boolean;
}

export interface SummaryPresetsResponse {
  presets: SummaryPreset[];
  default_id: string;
  variables: string[];
  output_contract: string;
}

export interface UpdateSummaryPresetRequest {
  template: string;
}

export interface PresetPreviewRequest {
  preset_id: string;
  template?: string | null;
  chapter_title?: string | null;
  chapter_index?: number;
  chapter_text: string;
  novel_title?: string;
  language?: string;
  length_target?: string | null;
  glossary?: string | null;
}

export interface PresetPreviewResponse {
  preset_id: string;
  prompt: string;
  prompt_chars: number;
  warnings: string[];
}

export interface SummaryVersion {
  id: number;
  chapter_id: number;
  novel_id: number;
  chapter_index: number;
  preset: string;
  version: number;
  summary_text: string;
  summary_html: string | null;
  sections: SummarySections;
  source: string;
  rating: number | null;
  created_at: string;
}

export interface SummaryVersionsResponse {
  chapter_id: number;
  versions: SummaryVersion[];
}

export interface RegenerateSummaryRequest {
  preset_id?: string | null;
  restore_version?: number | null;
  instructions?: string | null;
}

export interface RegenerateSummaryResponse {
  job?: Job | null;
  chapter?: Chapter | null;
  restored: boolean;
  detail: string;
}

export interface SummaryFeedbackRequest {
  rating: number;
}

export interface PresetStat {
  preset_id: string;
  label: string;
  chapters: number;
  up: number;
  down: number;
  avg_chars: number;
  score: number;
}

export interface PresetStatsResponse {
  stats: PresetStat[];
}

export interface NovelQualitySettings {
  novel_id: number;
  preset_id: string;
  output_language: string;
  summary_length: string;
  glossary_enabled: boolean;
  batching_enabled: boolean;
  split_long_chapters: boolean;
}

export interface UpdateNovelQualitySettingsRequest {
  preset_id?: string | null;
  output_language?: string | null;
  summary_length?: string | null;
  glossary_enabled?: boolean | null;
  batching_enabled?: boolean | null;
  split_long_chapters?: boolean | null;
}

export interface UserGlossaryTermRequest {
  term: string;
  definition?: string | null;
  term_type?: string | null;
}

export interface GlossaryTermsResponse {
  novel_id: number;
  terms: GlossaryTerm[];
}


// ---------------------------------------------------------------------------
// Phase 6 additions (Library, Search, Backup, Import, Bulk Actions) — additive
// ---------------------------------------------------------------------------

export interface Collection {
  id: number;
  name: string;
  description: string | null;
  sort_order: number;
  created_at: string;
  novel_count?: number;
}

export interface CreateCollectionRequest {
  name: string;
  description?: string | null;
}

export interface UpdateCollectionRequest {
  name?: string | null;
  description?: string | null;
  sort_order?: number | null;
}

export interface CollectionsResponse {
  collections: Collection[];
}

export interface SetNovelCollectionsRequest {
  collection_ids: number[];
}

export interface ReorderNovelsRequest {
  novel_ids: number[];
}

export type BulkChapterActionType =
  | 'rescrape'
  | 'resummarize'
  | 'delete'
  | 'mark_read'
  | 'mark_unread';

export interface BulkChapterActionRequest {
  chapter_indices: number[];
  action: BulkChapterActionType;
}

export interface BulkChapterActionResponse {
  novel_id: number;
  action: BulkChapterActionType;
  affected_count: number;
  job_id?: number | null;
  /** Indices skipped without action (additive). */
  skipped_count?: number;
}

export interface BackupInfo {
  file_path: string;
  filename: string;
  size_bytes: number;
  created_at: string;
  version: number;
}

export interface BackupExportResponse {
  backup: BackupInfo;
}

export interface BackupsListResponse {
  backups: BackupInfo[];
  last_weekly_backup_at?: string | null;
}

export interface BackupRestoreResponse {
  success: boolean;
  message: string;
  restored_version: number;
}

export interface ImportNovelResponse {
  novel_id: number;
  title: string;
  author: string | null;
  chapter_count: number;
  total_words: number;
}

export interface SetCoverUrlRequest {
  url: string;
}

export interface CoverResponse {
  novel_id: number;
  cover_path: string;
}

export interface BrowserPrerequisite {
  available: boolean;
  channel?: string | null;
  edge_path?: string | null;
  chrome_path?: string | null;
  message: string;
  /**
   * Round 1 (additive): the ACTIVE AI-automation browser label resolved
   * from `browser.ai_choice` (e.g. "Microsoft Edge (stable)"). Shown in
   * the Doctor/onboarding output.
   */
  active_ai_browser?: string | null;
}

/** One detected Chromium-family browser (Round 1, additive). */
export interface BrowserInstall {
  id: string;
  browser: string;
  channel: string;
  path: string;
  version?: string | null;
  label: string;
}

/** The stored browser choice for one purpose (Round 1, additive). */
export interface BrowserChoiceInfo {
  mode: string;
  id?: string | null;
  path?: string | null;
}

/** Body of GET /api/browser/installations (Round 1, additive). */
export interface BrowserInstallationsResponse {
  browsers: BrowserInstall[];
  scraper_choice: BrowserChoiceInfo;
  ai_choice: BrowserChoiceInfo;
}

/**
 * Body of POST /api/browser/validate (Round 1, additive). Validates by
 * LAUNCHING the browser headfully (~2 s) with a throwaway profile.
 * browser_id/custom_path validate an unsaved candidate; without them the
 * purpose's stored choice is validated.
 */
export interface BrowserValidationRequest {
  scope: string;
  browser_id?: string | null;
  custom_path?: string | null;
}

/** Outcome of POST /api/browser/validate (Round 1, additive). */
export interface BrowserValidationResponse {
  ok: boolean;
  version?: string | null;
  label: string;
  message: string;
}

/** One recorded startup stage (Round 1, additive). */
export interface BootTraceStage {
  stage: string;
  ms_since_start: number;
  detail: string;
}

/**
 * Body of GET /api/system/boot-trace (Round 1, additive). Monotonic ms per
 * boot stage from the boot_trace module's import point (interpreter start
 * as Python sees it); the shell separately measures the OS process spawn.
 * Serves the hidden diagnostics panel; the same stages are logged to
 * stderr at boot.
 */
export interface BootTraceResponse {
  process_start_epoch: number;
  total_ms: number;
  stages: BootTraceStage[];
}

export interface WebView2Prerequisite {
  available: boolean;
  version?: string | null;
  message: string;
}

export interface SystemPrerequisitesResponse {
  browser: BrowserPrerequisite;
  webview2: WebView2Prerequisite;
  overall_ok: boolean;
}

export interface CreateSampleNovelResponse {
  novel_id: number;
  title: string;
  chapter_count: number;
  message: string;
}



export interface MarkRangeRequest {
  from_index: number;
  to_index: number;
  read: boolean;
}

export interface MarkPreviousRequest {
  index: number;
  read: boolean;
}

export interface MarkChaptersReadResponse {
  novel_id: number;
  affected_count: number;
  read: boolean;
}


export interface ChapterStarRequest {
  is_starred: boolean;
}

export interface ChapterNotesRequest {
  notes: string | null;
}

export interface NovelScratchpadRequest {
  story_so_far: string | null;
}

export interface NovelDefaultsRequest {
  default_preset_id: string | null;
  default_language: string | null;
  default_lanes: number | null;
}

export interface ReadingSessionCreateRequest {
  chapter_id: number;
  duration_seconds: number;
  words_read: number;
}

export interface ReadingSession {
  id: string;
  novel_id: number;
  chapter_id: number;
  started_at: string;
  duration_seconds: number;
  words_read: number;
}

export interface NovelHealthIssue {
  chapter_id: number;
  chapter_index: number;
  title: string | null;
  reason: string;
}

export interface NovelHealthReport {
  novel_id: number;
  missing_numbers: number[];
  duplicate_titles: NovelHealthIssue[];
  short_chapters: NovelHealthIssue[];
  quality_flagged: NovelHealthIssue[];
}

export interface NovelReadingStateChapter {
  chapter_index: number;
  is_read: boolean;
  read_at: string | null;
  is_starred: boolean;
  notes: string | null;
}

export interface NovelReadingStateExport {
  version: number;
  novel_id: number;
  novel_title: string;
  exported_at: string;
  story_so_far: string | null;
  last_read_chapter_id: number | null;
  chapters: NovelReadingStateChapter[];
}

export interface NovelReadingStateImportResponse {
  novel_id: number;
  updated_chapters: number;
  story_so_far_updated: boolean;
}

export interface LibraryUpdateEntry {
  novel_id: number;
  title: string;
  total_chapters: number;
  unread_chapters: number;
  unsummarized_chapters: number;
  updated_at: string;
}
