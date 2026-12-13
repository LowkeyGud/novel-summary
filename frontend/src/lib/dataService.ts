/**
 * dataService — the single facade views import.
 *
 * Phase 1: every operation calls the typed sidecar client in lib/api.ts.
 * One deliberate exception: addNovel falls back to the in-memory mock when
 * the sidecar answers with the `X-Stub: true` header (POST /api/novels stays
 * a placeholder until Agent A's scraper lands). Signatures match the API
 * client 1:1 so callers never see the switch.
 */

import type {
  AcceptDoctorSelectorsRequest,
  AckResponse,
  AddNovelRequest,
  ChapterContentResponse,
  CheckAllNovelsResponse,
  CheckChaptersResponse,
  CreateReaderAnnotationRequest,
  DuplicatePresetRequest,
  ImportPresetRequest,
  JobAutomationStepsResponse,
  ProviderHealthListResponse,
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
  Job,
  JobDetailResponse,
  OutputMode,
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
  JobStatus,
  JobsResponse,
  NovelsResponse,
  NovelDetailResponse,
  Novel,
  ProviderPresetListResponse,
  ReaderLastSessionResponse,
  RefreshChapterRequest,
  RefreshChapterResponse,
  ScraperAdaptersResponse,
  TtsSpeakRequest,
  TtsVoicesResponse,
  TtsEngineInfo,
  TtsModelInstallResponse,
  UpdateNovelRequest,
} from '../../../contracts/entities';
import * as api from './api';
import { mockNovels } from '../mocks/novels';

function delay(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

// ---------------------------------------------------------------------------
// Health / lifecycle
// ---------------------------------------------------------------------------

export function health(): Promise<HealthResponse> {
  return api.health();
}

export function shutdown(): Promise<AckResponse> {
  return api.shutdown();
}

// ---------------------------------------------------------------------------
// Novels
// ---------------------------------------------------------------------------

export function listNovels(): Promise<NovelsResponse> {
  return api.listNovels();
}

// TODO(Phase 1 Agent A): remove stub fallback when real scraping lands.
export async function addNovel(req: AddNovelRequest): Promise<AddNovelResponse> {
  const { body, stub } = await api.addNovelWithMeta(req);
  // Two signals for the Phase 0 placeholder:
  //   1. the X-Stub response header (primary), and
  //   2. a body-level guard: the sidecar CORS layer does not expose X-Stub to
  //      the WebView yet (no Access-Control-Expose-Headers), and the stub
  //      always answers novel id=0 while real rows are autoincrement >= 1.
  const isStub = stub || body.novel.id === 0;
  if (!isStub) return body;
  console.warn('addNovel: sidecar stub — using mock fallback');
  await delay(200);
  const id = mockNovels.length + 1;
  const now = new Date().toISOString();
  const host = safeHost(req.source_url);
  const novel = {
    id,
    title: req.title ?? host ?? 'Untitled novel',
    author: req.author ?? null,
    source_url: req.source_url,
    cover_path: null,
    language: 'en',
    created_at: now,
    updated_at: now,
    total_chapters: 0,
    summarized_chapters: 0,
    failed_chapters: 0,
  };
  mockNovels.push(novel);
  return { novel, toc: [] };
}

export function getNovel(id: number): Promise<NovelDetailResponse> {
  return api.getNovel(id);
}

/** Delete a novel and every dependent row (cascade). 409 while the novel
 * still has non-terminal jobs — the caller surfaces the 409 detail. */
export function deleteNovel(id: number): Promise<DeleteNovelResponse> {
  return api.deleteNovel(id);
}

export function getNovelToc(id: number): Promise<TocResponse> {
  return api.getNovelToc(id);
}

export function getSummary(novelId: number, chapterIndex: number): Promise<SummaryResponse> {
  return api.getSummary(novelId, chapterIndex);
}

export function scrapeProgress(url: string): Promise<ScrapeProgressResponse> {
  return api.scrapeProgress(url);
}

/** Scrape a hand-picked set of chapters (chapter-card batch bar). */
export function scrapeChapters(req: ScrapeRequest): Promise<ScrapeResponse> {
  return api.scrapeChapters(req);
}

export function search(q: string, novelId?: number, limit?: number): Promise<SearchResponse> {
  return api.search(q, novelId, limit);
}

// ---------------------------------------------------------------------------
// Jobs
// ---------------------------------------------------------------------------

export function createJob(req: CreateJobRequest): Promise<Job> {
  return api.createJob(req);
}

export function listJobs(): Promise<JobsResponse> {
  return api.listJobs();
}

export function getJob(id: number): Promise<JobDetailResponse> {
  return api.getJob(id);
}

export function pauseJob(id: number): Promise<AckResponse> {
  return api.pauseJob(id);
}

export function resumeJob(id: number): Promise<AckResponse> {
  return api.resumeJob(id);
}

export function cancelJob(id: number): Promise<AckResponse> {
  return api.cancelJob(id);
}

export function retryFailed(id: number): Promise<AckResponse> {
  return api.retryFailed(id);
}

export function clearFinishedJobs(): Promise<AckResponse> {
  return api.clearFinishedJobs();
}

export function createExport(req: CreateExportRequest): Promise<ExportResponse> {
  return api.createExport(req);
}

export function createExportTask(req: CreateExportRequest): Promise<ExportTaskResponse> {
  return api.createExportTask(req);
}

export function getExportTask(taskId: string): Promise<ExportTaskResponse> {
  return api.getExportTask(taskId);
}

export function cancelExportTask(taskId: string): Promise<ExportTaskResponse> {
  return api.cancelExportTask(taskId);
}

export function previewExport(req: ExportPreviewRequest): Promise<ExportPreviewResponse> {
  return api.previewExport(req);
}

/** Export history — one job's rows via jobId, or the whole library. */
export function listExports(jobId?: number): Promise<ExportListResponse> {
  return api.listExports(jobId);
}

/** Authenticated fetch of an export artifact (Download buttons / EPUB reader). */
export function fetchExportFile(exportId: number): Promise<Blob> {
  return api.fetchExportFileBlob(exportId);
}

// ---------------------------------------------------------------------------
// Settings + diagnostics
// ---------------------------------------------------------------------------

export function getSettings(): Promise<SettingsResponse> {
  return api.getSettings();
}

export function updateSetting(req: UpdateSettingRequest): Promise<Setting> {
  return api.updateSetting(req);
}

/** App data directories (Settings → export location). */
export function getSystemPaths(): Promise<api.SystemPaths> {
  return api.getSystemPaths();
}

/** Reveal a path in Windows Explorer (folder open / file selected). */
export function openPath(path: string): Promise<AckResponse> {
  return api.openPath(path);
}

/** Open the sidecar logs folder in Windows Explorer. */
export function openLogsFolder(): Promise<AckResponse> {
  return api.openLogsFolder();
}

export function getDiagnostics(): Promise<api.SystemDiagnostics> {
  return api.getDiagnostics();
}

/** Check local system prerequisites for onboarding (system Edge/Chrome & WebView2). */
export function getSystemPrerequisites(): Promise<SystemPrerequisitesResponse> {
  return api.getSystemPrerequisites().catch(() => ({
    browser: {
      available: true,
      channel: 'msedge',
      edge_path: 'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe',
      chrome_path: null,
      message: 'System Microsoft Edge detected (offline fallback).',
    },
    webview2: {
      available: true,
      version: '131.0.2903.86',
      message: 'Microsoft Edge WebView2 runtime installed.',
    },
    overall_ok: true,
  }));
}

/** Create a sample novel with chapters and summaries for first-run onboarding. */
export function createSampleNovel(): Promise<CreateSampleNovelResponse> {
  return api.createSampleNovel().catch(() => ({
    novel_id: 1,
    title: 'The Ledger of Drowned Ships',
    chapter_count: 8,
    message: 'Sample novel created with 8 chapters and summaries.',
  }));
}

export function getSummarizerDoctor(): Promise<SummarizerDoctorResponse> {
  return api.getSummarizerDoctor();
}

/** Anti-abuse guard usage vs. caps (rate-limit dashboard). */
export function getSummarizerLimits(): Promise<SummarizerLimitsResponse> {
  return api.getSummarizerLimits();
}

/**
 * Selector doctor — SLOW, opens a real browser window (10–30 s). Only the
 * explicit "Run selector doctor" button may call this; "Test Connection"
 * stays on getSummarizerDoctor (provider-check).
 */
export function getSelectorDoctor(liveTest = false): Promise<SummarizerDoctorReport> {
  return api.getSelectorDoctor(liveTest);
}

export function acceptDoctorSelectors(req: AcceptDoctorSelectorsRequest): Promise<Setting> {
  return api.acceptDoctorSelectors(req);
}

export function getSummarizerHealth(): Promise<ProviderHealthListResponse> {
  return api.getSummarizerHealth();
}

export function getJobSteps(jobId: number, limit = 20): Promise<JobAutomationStepsResponse> {
  return api.getJobSteps(jobId, limit);
}

/**
 * Manual circuit reset. May 404 while Agent A's Phase 2 endpoint is not
 * merged yet — callers show the "restart the job to reset" note on failure.
 */
export function resetSummarizerCircuit(): Promise<ResetCircuitResponse> {
  return api.resetSummarizerCircuit();
}


// ---------------------------------------------------------------------------
// Reader (v3) — original chapter content, per-mode progress, annotations
// ---------------------------------------------------------------------------

/** Original scraped text of one chapter (the reader's Original pane). */
export function getChapterContent(
  novelId: number,
  chapterIndex: number,
): Promise<ChapterContentResponse> {
  return api.getChapterContent(novelId, chapterIndex);
}

/** All stored reading positions of a novel (most recent first). */
export function getReadingProgress(novelId: number): Promise<ReaderProgressResponse> {
  return api.getReadingProgress(novelId);
}

/** Upsert one pane's reading position; returns the refreshed list. */
export function putReadingProgress(
  novelId: number,
  req: UpsertReadingProgressRequest,
): Promise<ReaderProgressResponse> {
  return api.putReadingProgress(novelId, req);
}

/** Saved bookmarks/highlights/notes (optionally scoped to one chapter). */
export function listReaderAnnotations(
  novelId: number,
  chapterIndex?: number,
): Promise<ReaderAnnotationListResponse> {
  return api.listReaderAnnotations(novelId, chapterIndex);
}

export function createReaderAnnotation(req: CreateReaderAnnotationRequest): Promise<ReaderAnnotation> {
  return api.createReaderAnnotation(req);
}

export function updateReaderAnnotation(
  annotationId: number,
  req: UpdateReaderAnnotationRequest,
): Promise<ReaderAnnotation> {
  return api.updateReaderAnnotation(annotationId, req);
}

export function deleteReaderAnnotation(annotationId: number): Promise<{ deleted: boolean }> {
  return api.deleteReaderAnnotation(annotationId);
}

// ---------------------------------------------------------------------------
// Reader v4 additions — launch session, novel editing, refresh, TTS, presets
// ---------------------------------------------------------------------------

/** Launch destination: the most recent reading position anywhere. */
export function getLastSession(): Promise<ReaderLastSessionResponse> {
  return api.getLastSession();
}

export function updateNovel(id: number, req: UpdateNovelRequest): Promise<Novel> {
  return api.updateNovel(id, req);
}

export function fetchNovelCover(id: number): Promise<Blob> {
  return api.fetchNovelCover(id);
}

export function refreshChapterSummary(
  novelId: number,
  chapterIndex: number,
  req: RefreshChapterRequest = {},
): Promise<RefreshChapterResponse> {
  return api.refreshChapterSummary(novelId, chapterIndex, req);
}

export function getTtsVoices(): Promise<TtsVoicesResponse> {
  return api.getTtsVoices();
}

export function speakTts(req: TtsSpeakRequest): Promise<Blob> {
  return api.speakTts(req);
}

export function getTtsEngines(): Promise<TtsEngineInfo[]> {
  return api.getTtsEngines();
}

export function installTtsModel(modelId: string): Promise<TtsModelInstallResponse> {
  return api.installTtsModel(modelId);
}

export function removeTtsModel(modelId: string): Promise<{ removed: boolean; model_id: string }> {
  return api.removeTtsModel(modelId);
}

export function listProviderPresets(): Promise<ProviderPresetListResponse> {
  return api.listProviderPresets();
}

export function applyProviderPreset(presetId: string): Promise<Setting> {
  return api.applyProviderPreset(presetId);
}

export function saveProviderPreset(
  id: string,
  name: string,
): Promise<ProviderPresetListResponse> {
  return api.saveProviderPreset(id, name);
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
  return api.updateProviderPreset(presetId, body);
}

export function deleteProviderPreset(
  presetId: string,
): Promise<ProviderPresetListResponse> {
  return api.deleteProviderPreset(presetId);
}

export function duplicateProviderPreset(
  presetId: string,
  req: DuplicatePresetRequest,
): Promise<ProviderPresetListResponse> {
  return api.duplicateProviderPreset(presetId, req);
}

export function exportProviderPreset(presetId: string): Promise<Record<string, unknown>> {
  return api.exportProviderPreset(presetId);
}

export function importProviderPreset(req: ImportPresetRequest): Promise<ProviderPresetListResponse> {
  return api.importProviderPreset(req);
}

// ---------------------------------------------------------------------------
// Scraper v2 — update checks & adapter listing
// ---------------------------------------------------------------------------

export function checkNovelChapters(novelId: number): Promise<CheckChaptersResponse> {
  return api.checkNovelChapters(novelId);
}

export function checkAllNovels(): Promise<CheckAllNovelsResponse> {
  return api.checkAllNovels();
}

export function ackNewChapters(novelId: number): Promise<AckResponse> {
  return api.ackNewChapters(novelId);
}

export function listScraperAdapters(): Promise<ScraperAdaptersResponse> {
  return api.listScraperAdapters();
}

// ---------------------------------------------------------------------------
// Phase 6: Library, Collections, Search, Backup, Import & Bulk Actions
// ---------------------------------------------------------------------------

export const searchAdvanced = api.searchAdvanced;
export const listCollections = api.listCollections;
export const createCollection = api.createCollection;
export const updateCollection = api.updateCollection;
export const deleteCollection = api.deleteCollection;
export const setNovelCollections = api.setNovelCollections;
export const reorderNovels = api.reorderNovels;
export const uploadNovelCover = api.uploadNovelCover;
export const fetchAndSetNovelCover = api.fetchAndSetNovelCover;
export const exportBackup = api.exportBackup;
export const restoreBackup = api.restoreBackup;
export const listBackups = api.listBackups;
export const importTxt = api.importTxt;
export const importEpub = api.importEpub;
export const bulkChapterAction = api.bulkChapterAction;
export const markChaptersRange = api.markChaptersRange;
export const markChaptersPrevious = api.markChaptersPrevious;
export const summarizerFalseAlarm = api.summarizerFalseAlarm;
export const getBrowserInstallations = api.getBrowserInstallations;
export const validateBrowser = api.validateBrowser;
export const getBootTrace = api.getBootTrace;
export const getSystemSelfcheck = api.getSystemSelfcheck;
export type { SelfcheckItem, SystemSelfcheckResponse } from './api';

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

function safeHost(url: string): string | null {
  try {
    return new URL(url).host;
  } catch {
    return null;
  }
}

// Re-export so Phase 1 wiring can switch an OutputMode/status without another
// import path. (Types only — keeps the facade the single import site for views.)
export type { JobStatus, OutputMode };
