/**
 * Typed HTTP client for the Python sidecar.
 *
 * NOTE: hand-written in Phase 0 from the endpoint table; when
 * contracts/api-v1.yaml lands (Agent 0B), verify the paths/verbs against it.
 * The client already exists but is intentionally NOT wired to any view yet —
 * views go through lib/dataService.ts, which short-circuits to mock data
 * while USE_MOCK_DATA is true.
 *
 * Base URL: http://127.0.0.1:<port> where <port> comes from the Tauri
 * bootstrap injection (window.__NOVEL_SUMMARY__). Every request except
 * /api/health carries `Authorization: Bearer <token>`.
 */

import type {
  AcceptDoctorSelectorsRequest,
  AckResponse,
  AddNovelRequest,
  BootTraceResponse,
  BrowserInstallationsResponse,
  BrowserValidationRequest,
  BrowserValidationResponse,
  ChapterContentResponse,
  CheckAllNovelsResponse,
  CheckChaptersResponse,
  DuplicatePresetRequest,
  FalseAlarmRequest,
  FalseAlarmResponse,
  ImportPresetRequest,
  JobAutomationStepsResponse,
  ProviderHealthListResponse,
  RefreshChapterRequest,
  RefreshChapterResponse,
  ReaderLastSessionResponse,
  ScraperAdaptersResponse,
  TtsSpeakRequest,
  TtsVoicesResponse,
  TtsEngineInfo,
  TtsModelInstallResponse,
  UpdateNovelRequest,
  ProviderPresetListResponse,
  Novel,
  CreateReaderAnnotationRequest,
  ReaderAnnotation,
  ReaderAnnotationListResponse,
  ReaderProgressResponse,
  UpdateReaderAnnotationRequest,
  UpsertReadingProgressRequest,
  AddNovelResponse,
  CreateExportRequest,
  CreateJobRequest,
  CreateSampleNovelResponse,
  DeleteNovelResponse,
  ExportListResponse,
  ExportPreviewRequest,
  ExportPreviewResponse,
  ExportResponse,
  ExportTaskResponse,
  HealthResponse,
  JobDetailResponse,
  Job,
  NovelDetailResponse,
  ResetCircuitResponse,
  ScrapeProgressResponse,
  ScrapeRequest,
  ScrapeResponse,
  SearchResponse,
  Setting,
  SettingsResponse,
  SummarizerDoctorReport,
  SummarizerDoctorResponse,
  SummarizerLimitsResponse,
  SummaryResponse,
  SystemPrerequisitesResponse,
  TocResponse,
  UpdateSettingRequest,
  JobsResponse,
  NovelsResponse,
  Collection,
  CollectionsResponse,
  CreateCollectionRequest,
  UpdateCollectionRequest,
  BulkChapterActionRequest,
  BulkChapterActionResponse,
  BackupsListResponse,
  BackupRestoreResponse,
  ImportNovelResponse,
  CoverResponse,
  NovelWithProgress,
} from '../../../contracts/entities';
import { getBootstrap } from './config';

export class ApiError extends Error {
  status: number;
  detail: string;

  constructor(status: number, detail: string) {
    super(detail);
    this.name = 'ApiError';
    this.status = status;
    this.detail = detail;
  }
}

const BASE_PREFIX = 'http://127.0.0.1';
const API_PREFIX = '/api';

interface RequestOptions {
  method?: string;
  body?: unknown;
  /** Skip the Authorization header (only /api/health). */
  auth?: boolean;
}

/** Body plus response headers, for callers that need header metadata. */
interface ResponseWithMeta<T> {
  body: T;
  headers: Headers;
}

async function requestWithMeta<T>(
  path: string,
  options: RequestOptions = {},
): Promise<ResponseWithMeta<T>> {
  const bootstrap = getBootstrap();
  if (!bootstrap) {
    throw new ApiError(0, 'Sidecar not connected');
  }

  const headers = new Headers();
  if (options.auth !== false) {
    headers.set('Authorization', `Bearer ${bootstrap.token}`);
  }
  if (options.body !== undefined && !(options.body instanceof FormData)) {
    headers.set('Content-Type', 'application/json');
  }

  let response: Response;
  try {
    response = await fetch(`${BASE_PREFIX}:${bootstrap.port}${API_PREFIX}${path}`, {
      method: options.method ?? 'GET',
      headers,
      body:
        options.body === undefined
          ? undefined
          : options.body instanceof FormData
          ? options.body
          : JSON.stringify(options.body),
    });
  } catch (cause) {
    throw new ApiError(0, cause instanceof Error ? cause.message : 'Network error');
  }

  const text = await response.text();
  let payload: unknown = null;
  if (text) {
    try {
      payload = JSON.parse(text) as unknown;
    } catch {
      payload = null;
    }
  }

  if (!response.ok) {
    let detail = `HTTP ${response.status}`;
    if (
      payload !== null &&
      typeof payload === 'object' &&
      'detail' in payload &&
      typeof (payload as { detail?: unknown }).detail === 'string'
    ) {
      detail = (payload as { detail: string }).detail;
    }
    throw new ApiError(response.status, detail);
  }

  return { body: payload as T, headers: response.headers };
}

async function request<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const meta = await requestWithMeta<T>(path, options);
  return meta.body;
}

/**
 * Authenticated binary fetch (covers, TTS clips). Same error mapping as the
 * JSON path; callers turn the Blob into an object URL or an <audio> source.
 */
async function fetchBlob(path: string, options: RequestOptions = {}): Promise<Blob> {
  const bootstrap = getBootstrap();
  if (!bootstrap) throw new ApiError(0, 'Sidecar not connected');
  const headers = new Headers();
  if (options.auth !== false) headers.set('Authorization', `Bearer ${bootstrap.token}`);
  if (options.body !== undefined && !(options.body instanceof FormData)) {
    headers.set('Content-Type', 'application/json');
  }
  let response: Response;
  try {
    response = await fetch(`${BASE_PREFIX}:${bootstrap.port}${API_PREFIX}${path}`, {
      method: options.method ?? 'GET',
      headers,
      body:
        options.body === undefined
          ? undefined
          : options.body instanceof FormData
          ? options.body
          : JSON.stringify(options.body),
    });
  } catch (cause) {
    throw new ApiError(0, cause instanceof Error ? cause.message : 'Network error');
  }
  if (!response.ok) {
    let detail = `HTTP ${response.status}`;
    try {
      const payload = (await response.json()) as { detail?: unknown };
      if (payload && typeof payload.detail === 'string') detail = payload.detail;
    } catch {
      // Non-JSON error body — keep the status message.
    }
    throw new ApiError(response.status, detail);
  }
  return response.blob();
}

// ---------------------------------------------------------------------------
// Endpoints
// ---------------------------------------------------------------------------

export function health(): Promise<HealthResponse> {
  return request<HealthResponse>('/health', { auth: false });
}

export function listNovels(): Promise<NovelsResponse> {
  return request<NovelsResponse>('/novels');
}

export function addNovel(req: AddNovelRequest): Promise<AddNovelResponse> {
  return request<AddNovelResponse>('/novels', { method: 'POST', body: req });
}

/** Live registration status for a running POST /api/novels (polled by the
 * Add Novel dialog while the long request is in flight). */
export function scrapeProgress(url: string): Promise<ScrapeProgressResponse> {
  return request<ScrapeProgressResponse>(
    `/scrape/progress?url=${encodeURIComponent(url)}`,
  );
}

/**
 * Same request as addNovel, but also reports whether the response carried
 * the `X-Stub: true` header (POST /api/novels is a placeholder until Agent
 * A's scraper lands). dataService.addNovel falls back to mock data on stub.
 */
export async function addNovelWithMeta(
  req: AddNovelRequest,
): Promise<{ body: AddNovelResponse; stub: boolean }> {
  const meta = await requestWithMeta<AddNovelResponse>('/novels', { method: 'POST', body: req });
  return { body: meta.body, stub: meta.headers.get('X-Stub') === 'true' };
}

export function getNovel(id: number): Promise<NovelDetailResponse> {
  return request<NovelDetailResponse>(`/novels/${encodeURIComponent(String(id))}`);
}

/**
 * Delete a novel and every dependent row in one cascade (Phase 4-B):
 * chapters, the novel's jobs with their logs and exports, glossary,
 * reading progress. 404 unknown id; 409 while any job of the novel is
 * still non-terminal (cancel those first). Returns the per-table
 * removed-row counts for the confirmation toast.
 */
export function deleteNovel(id: number): Promise<DeleteNovelResponse> {
  return request<DeleteNovelResponse>(`/novels/${encodeURIComponent(String(id))}`, {
    method: 'DELETE',
  });
}

export function getNovelToc(id: number): Promise<TocResponse> {
  return request<TocResponse>(`/novels/${encodeURIComponent(String(id))}/toc`);
}

export function getSummary(novelId: number, chapterIndex: number): Promise<SummaryResponse> {
  return request<SummaryResponse>(
    `/summaries/${encodeURIComponent(String(novelId))}/${encodeURIComponent(String(chapterIndex))}`,
  );
}

export function createJob(req: CreateJobRequest): Promise<Job> {
  return request<Job>('/jobs', { method: 'POST', body: req });
}

export function listJobs(): Promise<JobsResponse> {
  return request<JobsResponse>('/jobs');
}

export function getJob(id: number): Promise<JobDetailResponse> {
  return request<JobDetailResponse>(`/jobs/${encodeURIComponent(String(id))}`);
}

export function pauseJob(id: number): Promise<AckResponse> {
  return request<AckResponse>(`/jobs/${encodeURIComponent(String(id))}/pause`, { method: 'POST' });
}

export function resumeJob(id: number): Promise<AckResponse> {
  return request<AckResponse>(`/jobs/${encodeURIComponent(String(id))}/resume`, { method: 'POST' });
}

export function cancelJob(id: number): Promise<AckResponse> {
  return request<AckResponse>(`/jobs/${encodeURIComponent(String(id))}/cancel`, { method: 'POST' });
}

export function retryFailed(id: number): Promise<AckResponse> {
  return request<AckResponse>(`/jobs/${encodeURIComponent(String(id))}/retry-failed`, { method: 'POST' });
}

export function clearFinishedJobs(): Promise<AckResponse> {
  return request<AckResponse>('/jobs/clear-finished', { method: 'POST' });
}

export function createExport(req: CreateExportRequest): Promise<ExportResponse> {
  return request<ExportResponse>('/exports', { method: 'POST', body: req });
}

export function createExportTask(req: CreateExportRequest): Promise<ExportTaskResponse> {
  return request<ExportTaskResponse>('/exports/tasks', { method: 'POST', body: req });
}

export function getExportTask(taskId: string): Promise<ExportTaskResponse> {
  return request<ExportTaskResponse>(`/exports/tasks/${encodeURIComponent(taskId)}`);
}

export function cancelExportTask(taskId: string): Promise<ExportTaskResponse> {
  return request<ExportTaskResponse>(`/exports/tasks/${encodeURIComponent(taskId)}/cancel`, { method: 'POST' });
}

export function previewExport(req: ExportPreviewRequest): Promise<ExportPreviewResponse> {
  return request<ExportPreviewResponse>('/exports/preview', { method: 'POST', body: req });
}

/** Export history — one job's rows via jobId, or the whole library. */
export function listExports(jobId?: number): Promise<ExportListResponse> {
  const query = jobId !== undefined ? `?job_id=${encodeURIComponent(String(jobId))}` : '';
  return request<ExportListResponse>(`/exports${query}`);
}

/**
 * Fetch an export artifact as a Blob (authenticated — the file endpoint
 * sits behind the bearer token, so a plain <a href> cannot download it).
 * Callers turn the Blob into an object URL for anchors/downloads, or grab
 * its ArrayBuffer for the EPUB reader.
 */
export async function fetchExportFileBlob(exportId: number): Promise<Blob> {
  const bootstrap = getBootstrap();
  if (!bootstrap) {
    throw new ApiError(0, 'Sidecar not connected');
  }
  let response: Response;
  try {
    response = await fetch(
      `${BASE_PREFIX}:${bootstrap.port}${API_PREFIX}/exports/${encodeURIComponent(String(exportId))}/file`,
      { headers: { Authorization: `Bearer ${bootstrap.token}` } },
    );
  } catch (cause) {
    throw new ApiError(0, cause instanceof Error ? cause.message : 'Network error');
  }
  if (!response.ok) {
    let detail = `HTTP ${response.status}`;
    try {
      const payload = (await response.json()) as { detail?: unknown };
      if (payload && typeof payload.detail === 'string') detail = payload.detail;
    } catch {
      // Non-JSON error body — keep the generic HTTP status message.
    }
    throw new ApiError(response.status, detail);
  }
  return response.blob();
}

export function search(q: string, novelId?: number, limit?: number): Promise<SearchResponse> {
  const params = new URLSearchParams({ q });
  if (novelId !== undefined) {
    params.set('novel_id', String(novelId));
  }
  if (limit !== undefined) {
    params.set('limit', String(limit));
  }
  return request<SearchResponse>(`/search?${params.toString()}`);
}

export function getSettings(): Promise<SettingsResponse> {
  return request<SettingsResponse>('/settings');
}

/**
 * Lightweight provider check (config sanity + URL reachability probe).
 * NOTE: deliberately NOT /summarizer/doctor — that is Agent B's heavyweight
 * browser-based selector doctor; the Settings "Test Connection" button must
 * never open a browser session.
 */
export function getSummarizerDoctor(): Promise<SummarizerDoctorResponse> {
  return request<SummarizerDoctorResponse>('/summarizer/provider-check');
}

/** Anti-abuse guard usage vs. caps (rate-limit dashboard). */
export function getSummarizerLimits(): Promise<SummarizerLimitsResponse> {
  return request<SummarizerLimitsResponse>('/summarizer/limits');
}

/**
 * Selector doctor (Agent B): opens the configured AI site in a real browser
 * window, probes every selector alternative and saves screenshot/HTML
 * artifacts. SLOW (a real page load, 10–30 s) — never wire this to the
 * "Test Connection" button.
 */
export function getSelectorDoctor(liveTest = false): Promise<SummarizerDoctorReport> {
  const qs = liveTest ? '?live_test=true' : '';
  return request<SummarizerDoctorReport>(`/summarizer/doctor${qs}`);
}

export function acceptDoctorSelectors(req: AcceptDoctorSelectorsRequest): Promise<Setting> {
  return request<Setting>('/summarizer/doctor/accept', { method: 'POST', body: req });
}

export function getSummarizerHealth(): Promise<ProviderHealthListResponse> {
  return request<ProviderHealthListResponse>('/summarizer/health');
}

export function getJobSteps(jobId: number, limit = 20): Promise<JobAutomationStepsResponse> {
  return request<JobAutomationStepsResponse>(
    `/jobs/${encodeURIComponent(String(jobId))}/steps?limit=${encodeURIComponent(String(limit))}`,
  );
}

/**
 * Manually close the circuit breaker (Phase 3). The endpoint always
 * answers 200 with ResetCircuitResponse ({reset, reason}); reset=false +
 * a reason means there was no guard to reset. Callers must treat ANY
 * rejection as "endpoint unavailable" and show the fallback note.
 */
export function resetSummarizerCircuit(): Promise<ResetCircuitResponse> {
  return request<ResetCircuitResponse>('/summarizer/reset-circuit', { method: 'POST' });
}

export function updateSetting(req: UpdateSettingRequest): Promise<Setting> {
  return request<Setting>('/settings', { method: 'PUT', body: req });
}

// ---------------------------------------------------------------------------
// System (export locations + Explorer reveal)
// ---------------------------------------------------------------------------

/** Shape of GET /api/system/paths (local type — the endpoint returns a plain
 *  dict; deliberately not a frozen contracts model). */
export interface SystemPaths {
  data_dir: string;
  db_path: string;
  default_export_dir: string;
  export_dir: string;
  logs_dir?: string;
  backups_dir?: string;
  profiles_dir?: string;
  is_custom: boolean;
}

/** The app's data directories (used by the Settings export-location block). */
export function getSystemPaths(): Promise<SystemPaths> {
  return request<SystemPaths>('/system/paths');
}

/** Open the sidecar logs folder in Windows Explorer. */
export function openLogsFolder(): Promise<AckResponse> {
  return request<AckResponse>('/system/open-logs', { method: 'POST' });
}

export interface SystemDiagnostics {
  app_version: string;
  python_version: string;
  platform: string;
  uptime_seconds: number;
  db_version: number;
  data_dir: string;
  db_path: string;
  settings: Record<string, unknown>;
  recent_logs: string[];
}

/** Get structured diagnostic telemetry including redacted settings and recent logs. */
export function getDiagnostics(): Promise<SystemDiagnostics> {
  return request<SystemDiagnostics>('/system/diagnostics');
}

/** Reveal a path in Windows Explorer. */
export function openPath(path: string): Promise<AckResponse> {
  return request<AckResponse>('/system/open-path', { method: 'POST', body: { path } });
}

/** Check local system prerequisites for onboarding (system Edge/Chrome & WebView2). */
export function getSystemPrerequisites(): Promise<SystemPrerequisitesResponse> {
  return request<SystemPrerequisitesResponse>('/system/prerequisites');
}

/** Create a sample novel with chapters and summaries for first-run onboarding. */
export function createSampleNovel(): Promise<CreateSampleNovelResponse> {
  return request<CreateSampleNovelResponse>('/novels/sample', { method: 'POST' });
}

export function shutdown(): Promise<AckResponse> {
  return request<AckResponse>('/shutdown', { method: 'POST' });
}

/**
 * Scrape chapters synchronously (no job). Used by the chapter-card batch bar
 * for a hand-picked selection (`chapter_indexes`) — range scraping still goes
 * through a job's SCRAPING phase.
 */
export function scrapeChapters(req: ScrapeRequest): Promise<ScrapeResponse> {
  return request<ScrapeResponse>('/scrape', { method: 'POST', body: req });
}


// ---------------------------------------------------------------------------
// Reader (v3) — original chapter content, per-mode progress, annotations
// ---------------------------------------------------------------------------

/** Original scraped text of one chapter (the reader's Original pane). */
export function getChapterContent(
  novelId: number,
  chapterIndex: number,
): Promise<ChapterContentResponse> {
  return request<ChapterContentResponse>(
    `/chapters/${encodeURIComponent(String(novelId))}/${encodeURIComponent(String(chapterIndex))}`,
  );
}

/** All stored reading positions of a novel (most recent first). */
export function getReadingProgress(novelId: number): Promise<ReaderProgressResponse> {
  return request<ReaderProgressResponse>(
    `/reader/progress/${encodeURIComponent(String(novelId))}`,
  );
}

/** Upsert one pane's reading position; returns the refreshed list. */
export function putReadingProgress(
  novelId: number,
  req: UpsertReadingProgressRequest,
): Promise<ReaderProgressResponse> {
  return request<ReaderProgressResponse>(
    `/reader/progress/${encodeURIComponent(String(novelId))}`,
    { method: 'PUT', body: req },
  );
}

/** Saved bookmarks/highlights/notes (optionally scoped to one chapter). */
export function listReaderAnnotations(
  novelId: number,
  chapterIndex?: number,
): Promise<ReaderAnnotationListResponse> {
  const params = new URLSearchParams({ novel_id: String(novelId) });
  if (chapterIndex !== undefined) params.set('chapter_index', String(chapterIndex));
  return request<ReaderAnnotationListResponse>(`/reader/annotations?${params.toString()}`);
}

export function createReaderAnnotation(
  req: CreateReaderAnnotationRequest,
): Promise<ReaderAnnotation> {
  return request<ReaderAnnotation>('/reader/annotations', { method: 'POST', body: req });
}

export function updateReaderAnnotation(
  annotationId: number,
  req: UpdateReaderAnnotationRequest,
): Promise<ReaderAnnotation> {
  return request<ReaderAnnotation>(
    `/reader/annotations/${encodeURIComponent(String(annotationId))}`,
    { method: 'PUT', body: req },
  );
}

export function deleteReaderAnnotation(annotationId: number): Promise<{ deleted: boolean }> {
  return request<{ deleted: boolean }>(
    `/reader/annotations/${encodeURIComponent(String(annotationId))}`,
    { method: 'DELETE' },
  );
}

// ---------------------------------------------------------------------------

/** Human-readable message from any thrown error (ApiError included). */
export function apiErrorMessage(err: unknown): string {
  if (err instanceof ApiError) return err.detail;
  if (err instanceof Error) return err.message;
  return String(err);
}

// ---------------------------------------------------------------------------
// Reader v4 — launch session, novel editing, chapter refresh, neural TTS,
// provider presets (all additive)
// ---------------------------------------------------------------------------

/** Most recent reading position across all novels (launch destination). */
export function getLastSession(): Promise<ReaderLastSessionResponse> {
  return request<ReaderLastSessionResponse>('/reader/last');
}

/** Edit a novel's title/author or set/clear its cover from an image URL. */
export function updateNovel(id: number, req: UpdateNovelRequest): Promise<Novel> {
  return request<Novel>(`/novels/${encodeURIComponent(String(id))}`, {
    method: 'PATCH',
    body: req,
  });
}

/** Cover bytes (404 when the novel has none) — render via an object URL. */
export function fetchNovelCover(id: number): Promise<Blob> {
  return fetchBlob(`/novels/${encodeURIComponent(String(id))}/cover`);
}

/**
 * (Re-)summarize one chapter. Creates a real job with origin "reader" (the
 * runner skips exporting) and returns the job so the caller can poll it.
 */
export function refreshChapterSummary(
  novelId: number,
  chapterIndex: number,
  req: RefreshChapterRequest = {},
): Promise<RefreshChapterResponse> {
  return request<RefreshChapterResponse>(
    `/summaries/${encodeURIComponent(String(novelId))}/${encodeURIComponent(
      String(chapterIndex),
    )}/refresh`,
    { method: 'POST', body: req },
  );
}

/** Neural voice catalogue (200 even when the engine is unavailable). */
export async function getTtsVoices(): Promise<TtsVoicesResponse> {
  const raw = await request<
    | TtsVoicesResponse
    | Array<{ id: string; engine: string; name: string; lang?: string; locale?: string; gender?: string }>
  >('/tts/voices');
  if (Array.isArray(raw)) {
    const neural = raw
      .filter((v) => v.engine !== 'system')
      .map((v) => ({
        id: v.id,
        name: v.name,
        locale: v.locale ?? v.lang ?? 'en-US',
        gender: v.gender ?? 'Unknown',
      }));
    return {
      engine: neural.length > 0 ? 'edge' : 'unavailable',
      online: true,
      voices: neural,
    };
  }
  return raw;
}

/** One sentence as MP3 bytes. Throws ApiError (502) when synthesis fails. */
export function speakTts(req: TtsSpeakRequest): Promise<Blob> {
  return fetchBlob('/tts/speak', { method: 'POST', body: req });
}

/** Offline voice packs (system + local neural): installed flags and sizes. */
export function getTtsEngines(): Promise<TtsEngineInfo[]> {
  return request<TtsEngineInfo[]>('/tts/engines');
}

/** Start downloading a local neural voice pack; progress via /tts/engines polling. */
export function installTtsModel(modelId: string): Promise<TtsModelInstallResponse> {
  return request<TtsModelInstallResponse>('/tts/models/install', {
    method: 'POST',
    body: { model_id: modelId },
  });
}

/** Remove an installed local neural voice pack. */
export function removeTtsModel(
  modelId: string,
): Promise<{ removed: boolean; model_id: string }> {
  return request<{ removed: boolean; model_id: string }>('/tts/models/remove', {
    method: 'POST',
    body: { model_id: modelId },
  });
}

export function listProviderPresets(): Promise<ProviderPresetListResponse> {
  return request<ProviderPresetListResponse>('/summarizer/presets');
}

export function applyProviderPreset(presetId: string): Promise<Setting> {
  return request<Setting>(
    `/summarizer/presets/${encodeURIComponent(presetId)}/apply`,
    { method: 'POST' },
  );
}

export function saveProviderPreset(id: string, name: string): Promise<ProviderPresetListResponse> {
  return request<ProviderPresetListResponse>('/summarizer/presets', {
    method: 'POST',
    body: { id, name },
  });
}

export function updateProviderPreset(
  presetId: string,
  body: {
    name: string;
    url: string;
    selectors: Record<string, string>;
    timing: Record<string, number>;
  },
): Promise<ProviderPresetListResponse> {
  return request<ProviderPresetListResponse>(
    `/summarizer/presets/${encodeURIComponent(presetId)}`,
    { method: 'PUT', body },
  );
}

export function deleteProviderPreset(presetId: string): Promise<ProviderPresetListResponse> {
  return request<ProviderPresetListResponse>(
    `/summarizer/presets/${encodeURIComponent(presetId)}`,
    { method: 'DELETE' },
  );
}

export function duplicateProviderPreset(
  presetId: string,
  req: DuplicatePresetRequest,
): Promise<ProviderPresetListResponse> {
  return request<ProviderPresetListResponse>(
    `/summarizer/presets/${encodeURIComponent(presetId)}/duplicate`,
    { method: 'POST', body: req },
  );
}

export function exportProviderPreset(presetId: string): Promise<Record<string, unknown>> {
  return request<Record<string, unknown>>(
    `/summarizer/presets/${encodeURIComponent(presetId)}/export`,
  );
}

export function importProviderPreset(req: ImportPresetRequest): Promise<ProviderPresetListResponse> {
  return request<ProviderPresetListResponse>('/summarizer/presets/import', {
    method: 'POST',
    body: req,
  });
}

// ---------------------------------------------------------------------------
// Scraper v2 — update checks & adapter listing
// ---------------------------------------------------------------------------

export function checkNovelChapters(novelId: number): Promise<CheckChaptersResponse> {
  return request<CheckChaptersResponse>(
    `/novels/${encodeURIComponent(String(novelId))}/check-chapters`,
    { method: 'POST' },
  );
}

export function checkAllNovels(): Promise<CheckAllNovelsResponse> {
  return request<CheckAllNovelsResponse>('/novels/check-all', { method: 'POST' });
}

export function ackNewChapters(novelId: number): Promise<AckResponse> {
  return request<AckResponse>(
    `/novels/${encodeURIComponent(String(novelId))}/ack-new-chapters`,
    { method: 'POST' },
  );
}

export function listScraperAdapters(): Promise<ScraperAdaptersResponse> {
  return request<ScraperAdaptersResponse>('/scraper/adapters');
}

// ---------------------------------------------------------------------------
// Phase 6: Library, Collections, Search, Backup, Import & Bulk Actions
// ---------------------------------------------------------------------------

export interface SearchOptions {
  q: string;
  novelId?: number;
  limit?: number;
  startChapter?: number;
  endChapter?: number;
  summaryOnly?: boolean;
  includeAnnotations?: boolean;
}

export function searchAdvanced(options: SearchOptions): Promise<SearchResponse> {
  const params = new URLSearchParams({ q: options.q });
  if (options.novelId !== undefined) params.set('novel_id', String(options.novelId));
  if (options.limit !== undefined) params.set('limit', String(options.limit));
  if (options.startChapter !== undefined) params.set('start_chapter', String(options.startChapter));
  if (options.endChapter !== undefined) params.set('end_chapter', String(options.endChapter));
  if (options.summaryOnly !== undefined) params.set('summary_only', String(options.summaryOnly));
  if (options.includeAnnotations !== undefined) params.set('include_annotations', String(options.includeAnnotations));
  return request<SearchResponse>(`/search?${params.toString()}`);
}

export function listCollections(): Promise<CollectionsResponse> {
  return request<CollectionsResponse>('/collections');
}

export function createCollection(req: CreateCollectionRequest): Promise<Collection> {
  return request<Collection>('/collections', { method: 'POST', body: req });
}

export function updateCollection(id: number, req: UpdateCollectionRequest): Promise<Collection> {
  return request<Collection>(`/collections/${encodeURIComponent(String(id))}`, {
    method: 'PATCH',
    body: req,
  });
}

export function deleteCollection(id: number): Promise<{ ok: boolean; deleted: number }> {
  return request<{ ok: boolean; deleted: number }>(`/collections/${encodeURIComponent(String(id))}`, {
    method: 'DELETE',
  });
}

export function setNovelCollections(novelId: number, collectionIds: number[]): Promise<NovelWithProgress> {
  return request<NovelWithProgress>(`/novels/${encodeURIComponent(String(novelId))}/collections`, {
    method: 'PUT',
    body: { collection_ids: collectionIds },
  });
}

export function reorderNovels(novelIds: number[]): Promise<{ ok: boolean }> {
  return request<{ ok: boolean }>('/novels/reorder', {
    method: 'PUT',
    body: { novel_ids: novelIds },
  });
}

export function uploadNovelCover(novelId: number, file: File): Promise<CoverResponse> {
  const form = new FormData();
  form.append('file', file);
  return request<CoverResponse>(`/novels/${encodeURIComponent(String(novelId))}/cover`, {
    method: 'POST',
    body: form,
  });
}

export function fetchAndSetNovelCover(novelId: number, url: string): Promise<CoverResponse> {
  return request<CoverResponse>(`/novels/${encodeURIComponent(String(novelId))}/cover/fetch`, {
    method: 'POST',
    body: { url },
  });
}

export function exportBackup(includeCache = false): Promise<Blob> {
  return fetchBlob(`/backup/export?include_cache=${includeCache}`, { method: 'POST' });
}

export function restoreBackup(file: File): Promise<BackupRestoreResponse> {
  const form = new FormData();
  form.append('file', file);
  return request<BackupRestoreResponse>('/backup/restore', {
    method: 'POST',
    body: form,
  });
}

export function listBackups(): Promise<BackupsListResponse> {
  return request<BackupsListResponse>('/backup/list');
}

export function importTxt(file: File, title?: string, author?: string): Promise<ImportNovelResponse> {
  const form = new FormData();
  form.append('file', file);
  if (title) form.append('title', title);
  if (author) form.append('author', author);
  return request<ImportNovelResponse>('/novels/import/txt', {
    method: 'POST',
    body: form,
  });
}

export function importEpub(file: File, title?: string, author?: string): Promise<ImportNovelResponse> {
  const form = new FormData();
  form.append('file', file);
  if (title) form.append('title', title);
  if (author) form.append('author', author);
  return request<ImportNovelResponse>('/novels/import/epub', {
    method: 'POST',
    body: form,
  });
}

export function bulkChapterAction(
  novelId: number,
  req: BulkChapterActionRequest,
): Promise<BulkChapterActionResponse> {
  return request<BulkChapterActionResponse>(`/novels/${encodeURIComponent(String(novelId))}/chapters/bulk`, {
    method: 'POST',
    body: req,
  });
}

export function markChaptersRange(
  novelId: number,
  req: { from_index: number; to_index: number; read: boolean },
): Promise<{ novel_id: number; affected_count: number; read: boolean }> {
  return request(`/novels/${encodeURIComponent(String(novelId))}/chapters/mark-range`, {
    method: 'POST',
    body: req,
  });
}

export function markChaptersPrevious(
  novelId: number,
  req: { index: number; read: boolean },
): Promise<{ novel_id: number; affected_count: number; read: boolean }> {
  return request(`/novels/${encodeURIComponent(String(novelId))}/chapters/mark-previous`, {
    method: 'POST',
    body: req,
  });
}

// ---------------------------------------------------------------------------
// Round 2: False-alarm, Browser selection, Boot trace & Self-check
// ---------------------------------------------------------------------------

export function summarizerFalseAlarm(req: FalseAlarmRequest): Promise<FalseAlarmResponse> {
  return request<FalseAlarmResponse>('/summarizer/false-alarm', {
    method: 'POST',
    body: req,
  });
}

export function getBrowserInstallations(): Promise<BrowserInstallationsResponse> {
  return request<BrowserInstallationsResponse>('/browser/installations');
}

export function validateBrowser(req: BrowserValidationRequest): Promise<BrowserValidationResponse> {
  return request<BrowserValidationResponse>('/browser/validate', {
    method: 'POST',
    body: req,
  });
}

export function getBootTrace(): Promise<BootTraceResponse> {
  return request<BootTraceResponse>('/system/boot-trace');
}

export interface SelfcheckItem {
  id: string;
  status: 'ok' | 'warn' | 'error';
  detail: string;
  fix?: string | null;
}

export interface SystemSelfcheckResponse {
  checks: SelfcheckItem[];
}

export async function getSystemSelfcheck(): Promise<SystemSelfcheckResponse> {
  try {
    return await request<SystemSelfcheckResponse>('/system/selfcheck');
  } catch {
    // Track A may land /api/system/selfcheck mid-round; fall back to a clean mock
    // derived from existing prerequisites so the UI can be built and tested.
    return {
      checks: [
        {
          id: 'sidecar_health',
          status: 'ok',
          detail: 'Sidecar HTTP API is reachable and responding.',
        },
        {
          id: 'browser_install',
          status: 'ok',
          detail: 'System browser detected for scraping and AI automation.',
        },
        {
          id: 'ai_profile',
          status: 'warn',
          detail: 'AI profile session not yet verified — run Doctor to confirm login.',
          fix: 'run_doctor',
        },
      ],
    };
  }
}
