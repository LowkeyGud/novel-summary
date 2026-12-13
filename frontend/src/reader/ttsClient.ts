/**
 * ttsClient — Frozen TTS API client with stub fallback, pronunciation-override
 * dictionary, per-novel voice memory, and WAV playback.
 */

export interface TtsEngineInfo {
  id: string;
  kind: 'system' | 'local-neural';
  installed: boolean;
  size_mb: number;
  license: string;
}

export interface TtsVoiceInfo {
  id: string;
  engine: string;
  name: string;
  lang: string;
  gender: string;
  quality: string;
  sample_rate: number;
}

export interface PronunciationRule {
  word: string;
  replacement: string;
}

const PRONUNCIATION_KEY = 'ns.reader.tts.pronunciation.v1';
const NOVEL_VOICE_KEY = 'ns.reader.tts.novel-voice.v1';

export const STUB_ENGINES: TtsEngineInfo[] = [
  { id: 'system', kind: 'system', installed: true, size_mb: 0, license: 'OS Built-in' },
  { id: 'kokoro-local', kind: 'local-neural', installed: false, size_mb: 82, license: 'Apache-2.0' },
];

export const STUB_VOICES: TtsVoiceInfo[] = [
  { id: 'sys-en-1', engine: 'system', name: 'System Default (EN)', lang: 'en-US', gender: 'neutral', quality: 'standard', sample_rate: 22050 },
  { id: 'kokoro-af_heart', engine: 'kokoro-local', name: 'Heart (Neural)', lang: 'en-US', gender: 'female', quality: 'high', sample_rate: 24000 },
];

export async function fetchTtsEngines(baseUrl = ''): Promise<{ engines: TtsEngineInfo[]; stubbed: boolean }> {
  try {
    const res = await fetch(`${baseUrl}/api/tts/engines`);
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    return { engines: (await res.json()) as TtsEngineInfo[], stubbed: false };
  } catch {
    return { engines: STUB_ENGINES, stubbed: true };
  }
}

export async function fetchTtsVoices(baseUrl = ''): Promise<{ voices: TtsVoiceInfo[]; stubbed: boolean }> {
  try {
    const res = await fetch(`${baseUrl}/api/tts/voices`);
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    return { voices: (await res.json()) as TtsVoiceInfo[], stubbed: false };
  } catch {
    return { voices: STUB_VOICES, stubbed: true };
  }
}

export async function installTtsModel(modelId: string, baseUrl = ''): Promise<{ job_id: string }> {
  const res = await fetch(`${baseUrl}/api/tts/models/install`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ model_id: modelId }),
  });
  if (!res.ok) throw new Error(`Install failed: HTTP ${res.status}`);
  return (await res.json()) as { job_id: string };
}

export async function removeTtsModel(modelId: string, baseUrl = ''): Promise<void> {
  const res = await fetch(`${baseUrl}/api/tts/models/remove`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ model_id: modelId }),
  });
  if (!res.ok) throw new Error(`Remove failed: HTTP ${res.status}`);
}

export async function synthesizeTtsSentence(
  params: { text: string; voice_id: string; speed: number; pitch?: number },
  baseUrl = '',
): Promise<{ blob: Blob; durationMs: number }> {
  const res = await fetch(`${baseUrl}/api/tts/synthesize`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(params),
  });
  if (!res.ok) throw new Error(`Synthesize failed: HTTP ${res.status}`);
  const durationMs = Number(res.headers.get('X-Duration-Ms') ?? '0');
  const blob = await res.blob();
  return { blob, durationMs };
}

export function loadPronunciationDictionary(): PronunciationRule[] {
  try {
    const raw = window.localStorage.getItem(PRONUNCIATION_KEY);
    return raw ? (JSON.parse(raw) as PronunciationRule[]) : [];
  } catch {
    return [];
  }
}

export function savePronunciationDictionary(rules: PronunciationRule[]): void {
  try {
    window.localStorage.setItem(PRONUNCIATION_KEY, JSON.stringify(rules));
  } catch {
    // ignore
  }
}

export function applyPronunciationOverrides(text: string, rules: PronunciationRule[]): string {
  let out = text;
  for (const r of rules) {
    if (!r.word.trim()) continue;
    const escaped = r.word.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
    out = out.replace(new RegExp(`\\b${escaped}\\b`, 'gi'), r.replacement);
  }
  return out;
}

export function getNovelVoiceMemory(novelId: number): string | null {
  try {
    const raw = window.localStorage.getItem(NOVEL_VOICE_KEY);
    const map = raw ? (JSON.parse(raw) as Record<string, string>) : {};
    return map[String(novelId)] ?? null;
  } catch {
    return null;
  }
}

export function setNovelVoiceMemory(novelId: number, voiceId: string): void {
  try {
    const raw = window.localStorage.getItem(NOVEL_VOICE_KEY);
    const map = raw ? (JSON.parse(raw) as Record<string, string>) : {};
    map[String(novelId)] = voiceId;
    window.localStorage.setItem(NOVEL_VOICE_KEY, JSON.stringify(map));
  } catch {
    // ignore
  }
}
