/**
 * Typed client for the Phase 4 summary-quality endpoints.
 *
 * Same conventions as `lib/api.ts` (bearer token from the shell bootstrap,
 * `detail` text surfaced as the error message), kept in its own module
 * because these endpoints are additive and the main client is already large.
 */

import type {
  AckResponse,
  GlossaryTerm,
  GlossaryTermsResponse,
  NovelQualitySettings,
  PresetPreviewRequest,
  PresetPreviewResponse,
  PresetStatsResponse,
  RegenerateSummaryRequest,
  RegenerateSummaryResponse,
  SummaryFeedbackRequest,
  SummaryPreset,
  SummaryPresetsResponse,
  SummaryVersion,
  SummaryVersionsResponse,
  UpdateNovelQualitySettingsRequest,
  UserGlossaryTermRequest,
} from '../../../contracts/entities';
import { getBootstrap } from './config';

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const bootstrap = getBootstrap();
  if (bootstrap === null) throw new Error('Sidecar not connected');
  const headers = new Headers(init.headers);
  headers.set('Authorization', `Bearer ${bootstrap.token}`);
  if (init.body !== undefined) headers.set('Content-Type', 'application/json');

  let response: Response;
  try {
    response = await fetch(`http://127.0.0.1:${bootstrap.port}/api${path}`, {
      ...init,
      headers,
    });
  } catch (cause) {
    throw new Error(cause instanceof Error ? cause.message : 'Network error', { cause });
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
    const detail =
      payload !== null &&
      typeof payload === 'object' &&
      'detail' in payload &&
      typeof (payload as { detail?: unknown }).detail === 'string'
        ? (payload as { detail: string }).detail
        : `HTTP ${response.status}`;
    throw new Error(detail);
  }
  return payload as T;
}

// --- presets ---------------------------------------------------------------

export function listPresets(): Promise<SummaryPresetsResponse> {
  return request<SummaryPresetsResponse>('/prompts/presets');
}

/** Empty template resets the preset to its built-in text. */
export function savePresetTemplate(id: string, template: string): Promise<SummaryPreset> {
  return request<SummaryPreset>(`/prompts/presets/${encodeURIComponent(id)}`, {
    method: 'PUT',
    body: JSON.stringify({ template }),
  });
}

export function previewPrompt(body: PresetPreviewRequest): Promise<PresetPreviewResponse> {
  return request<PresetPreviewResponse>('/prompts/preview', {
    method: 'POST',
    body: JSON.stringify(body),
  });
}

export function presetStats(): Promise<PresetStatsResponse> {
  return request<PresetStatsResponse>('/prompts/stats');
}

// --- per-novel settings ----------------------------------------------------

export function getNovelQuality(novelId: number): Promise<NovelQualitySettings> {
  return request<NovelQualitySettings>(`/novels/${encodeURIComponent(String(novelId))}/quality`);
}

export function updateNovelQuality(
  novelId: number,
  body: UpdateNovelQualitySettingsRequest,
): Promise<NovelQualitySettings> {
  return request<NovelQualitySettings>(`/novels/${encodeURIComponent(String(novelId))}/quality`, {
    method: 'PUT',
    body: JSON.stringify(body),
  });
}

// --- versions & feedback ---------------------------------------------------

export function listVersions(chapterId: number): Promise<SummaryVersionsResponse> {
  return request<SummaryVersionsResponse>(
    `/summaries/chapters/${encodeURIComponent(String(chapterId))}/versions`,
  );
}

export function regenerateChapter(
  chapterId: number,
  body: RegenerateSummaryRequest,
): Promise<RegenerateSummaryResponse> {
  return request<RegenerateSummaryResponse>(
    `/summaries/chapters/${encodeURIComponent(String(chapterId))}/regenerate`,
    { method: 'POST', body: JSON.stringify(body) },
  );
}

export function sendFeedback(chapterId: number, rating: number): Promise<SummaryVersion> {
  const body: SummaryFeedbackRequest = { rating };
  return request<SummaryVersion>(
    `/summaries/chapters/${encodeURIComponent(String(chapterId))}/feedback`,
    { method: 'POST', body: JSON.stringify(body) },
  );
}

// --- glossary --------------------------------------------------------------

export function listGlossary(novelId: number): Promise<GlossaryTermsResponse> {
  return request<GlossaryTermsResponse>(
    `/novels/${encodeURIComponent(String(novelId))}/glossary`,
  );
}

export function upsertGlossaryTerm(
  novelId: number,
  body: UserGlossaryTermRequest,
): Promise<GlossaryTerm> {
  return request<GlossaryTerm>(`/novels/${encodeURIComponent(String(novelId))}/glossary`, {
    method: 'PUT',
    body: JSON.stringify(body),
  });
}

// --- 2-field custom presets & per-provider mapping -------------------------

export interface CustomPreset {
  id: string;
  name: string;
  description: string;
  template: string;
  output_contract: string;
  default_language: string;
  default_length: string;
  sort_order: number;
  is_builtin: boolean;
}

export interface ProviderPresetMapping {
  provider_id: string;
  preset_id: string | null;
  response_parser_json: string;
}

export function listCustomPresets(): Promise<CustomPreset[]> {
  return request<CustomPreset[]>('/prompts/custom-presets');
}

export function createCustomPreset(body: { name: string; template: string }): Promise<CustomPreset> {
  return request<CustomPreset>('/prompts/custom-presets', {
    method: 'POST',
    body: JSON.stringify(body),
  });
}

export function updateCustomPreset(
  id: string,
  body: { name: string; template: string },
): Promise<CustomPreset> {
  return request<CustomPreset>(`/prompts/custom-presets/${encodeURIComponent(id)}`, {
    method: 'PUT',
    body: JSON.stringify(body),
  });
}

export function deleteCustomPreset(id: string): Promise<{ deleted: boolean }> {
  return request<{ deleted: boolean }>(`/prompts/custom-presets/${encodeURIComponent(id)}`, {
    method: 'DELETE',
  });
}

export interface ResolvedPromptPreset {
  preset_id: string;
  source: string;
  preset_name: string | null;
}

/** Effective prompt preset for a provider (Settings is the only control). */
export async function resolveEffectivePrompt(providerId?: string): Promise<ResolvedPromptPreset> {
  const qs = providerId ? `?provider_id=${encodeURIComponent(providerId)}` : '';
  const raw = await request<{
    preset_id: string;
    source: string;
    preset: { name: string } | null;
  }>(`/prompts/resolve${qs}`);
  return { preset_id: raw.preset_id, source: raw.source, preset_name: raw.preset?.name ?? null };
}

export function getProviderPreset(providerId: string): Promise<ProviderPresetMapping> {
  return request<ProviderPresetMapping>(`/prompts/provider-preset/${encodeURIComponent(providerId)}`);
}

export function setProviderPreset(
  providerId: string,
  presetId: string | null,
): Promise<ProviderPresetMapping> {
  return request<ProviderPresetMapping>(`/prompts/provider-preset/${encodeURIComponent(providerId)}`, {
    method: 'PUT',
    body: JSON.stringify({ preset_id: presetId }),
  });
}

export function deleteGlossaryTerm(novelId: number, term: string): Promise<AckResponse> {
  return request<AckResponse>(
    `/novels/${encodeURIComponent(String(novelId))}/glossary/${encodeURIComponent(term)}`,
    { method: 'DELETE' },
  );
}
