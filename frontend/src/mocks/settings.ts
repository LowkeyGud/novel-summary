/**
 * Mock settings.
 *
 * The 'summarizer.provider' value is the EXACT JSON string of
 * contracts/summarizer-config.json (kept byte-for-byte in sync with that
 * frozen file; it mirrors the shape the SettingsView binds to).
 */

import type { Setting } from '../../../contracts/entities';

const PROVIDER_JSON = `{
  "name": "user-custom-chat",
  "url": "https://user-ai-site.example.com",
  "selectors": {
    "input": "textarea, [contenteditable='true']",
    "send_button": "button[type='submit'], button[aria-label*='Send']",
    "response_container": "[data-message-author-role='assistant'], .assistant-message",
    "stop_button": "button[aria-label*='Stop']",
    "new_chat_button": "a[href='/new'], button[aria-label*='New chat']",
    "login_indicator": ".user-avatar, [data-testid='profile']"
  },
  "timing": {
    "min_interval_seconds": 20,
    "cooldown_calls": 8,
    "cooldown_seconds": 180,
    "daily_quota": 40,
    "response_stability_polls": 3
  }
}
`;

export const mockSettings: Setting[] = [
  { key: 'summarizer.provider', value: PROVIDER_JSON },
  { key: 'export.default_format', value: '"EPUB"' },
  { key: 'export.default_content_mode', value: '"SUMMARY"' },
  { key: 'scraper.strip_footnotes', value: 'true' },
  { key: 'scraper.max_retries', value: '3' },
];

/** Shape of the summarizer.provider JSON value (mirrors summarizer-config.json). */
export interface SummarizerTiming {
  min_interval_seconds: number;
  cooldown_calls: number;
  cooldown_seconds: number;
  daily_quota: number;
  response_stability_polls: number;
}

export interface SummarizerProviderConfig {
  /** Applied provider-preset id (written by Apply; must survive form saves). */
  id?: string;
  name: string;
  url: string;
  selectors: Record<string, string>;
  timing: SummarizerTiming;
}

/** Parse the provider setting value; null when missing/malformed. */
export function parseProviderConfig(value: string): SummarizerProviderConfig | null {
  try {
    const parsed = JSON.parse(value) as SummarizerProviderConfig;
    if (
      typeof parsed?.url === 'string' &&
      parsed.selectors &&
      typeof parsed.selectors === 'object' &&
      parsed.timing &&
      typeof parsed.timing === 'object'
    ) {
      return parsed;
    }
    return null;
  } catch {
    return null;
  }
}

/** In-memory mock write (used by dataService.updateSetting in mock mode). */
export function setMockSetting(key: string, value: string): void {
  const existing = mockSettings.find((s) => s.key === key);
  if (existing) {
    existing.value = value;
  } else {
    mockSettings.push({ key, value });
  }
}
