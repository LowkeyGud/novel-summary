/**
 * Mock chapters — generated programmatically (never hand-written per row).
 * Distribution matches the counts promised in mocks/novels.ts:
 *
 *   novel 1: 120 chapters — 42 summarized, 1 failed (ch 17), 1 skipped (ch 31)
 *   novel 2:  85 chapters — all pending (nothing scraped yet)
 *   novel 3: 240 chapters — 231 summarized, 2 failed (ch 118, 173),
 *                          1 skipped (ch 45), pending tail (ch 235–240)
 */

import type { Chapter, Novel } from '../../../contracts/entities';
import { mockNovels } from './novels';

interface NovelChapterConfig {
  total: number;
  failedAt: number[];
  skippedAt: number[];
  /** First chapter index that has not been scraped yet (null = none pending). */
  pendingFrom: number | null;
  /** Hours between summarized_at stamps when spreading summaries over time. */
  summarySpreadHours: number;
}

const CONFIG: Record<number, NovelChapterConfig> = {
  1: { total: 120, failedAt: [17], skippedAt: [31], pendingFrom: 45, summarySpreadHours: 23 },
  2: { total: 85, failedAt: [], skippedAt: [], pendingFrom: 1, summarySpreadHours: 4.6 },
  3: { total: 240, failedAt: [118, 173], skippedAt: [45], pendingFrom: 235, summarySpreadHours: 4.6 },
};

const TITLE_ADJECTIVES = [
  'Broken',
  'Hidden',
  'Crimson',
  'Silent',
  'Golden',
  'Forsaken',
  'Eternal',
  'Shattered',
  'Veiled',
  'Burning',
  'Frozen',
  'Wandering',
  'Azure',
  'Iron',
  'Sacred',
];

const TITLE_NOUNS = [
  'Sword',
  'Seal',
  'Pagoda',
  'Contract',
  'Cauldron',
  'Gate',
  'Crown',
  'Beast',
  'Temple',
  'Rift',
  'Legacy',
  'Mountain',
  'River',
  'Sigil',
  'Mirror',
];

/** Deterministic PRNG (mulberry32) so the mock set is stable across reloads. */
function seeded(seed: number): () => number {
  let s = seed >>> 0;
  return () => {
    s = (s + 0x6d2b79f5) >>> 0;
    let t = s;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

function chapterTitle(index: number): string {
  const adjective = TITLE_ADJECTIVES[(index * 7 + 2) % TITLE_ADJECTIVES.length];
  const noun = TITLE_NOUNS[(index * 5 + 1) % TITLE_NOUNS.length];
  return `The ${adjective} ${noun}`;
}

function summarizedAtFor(novelId: number, position: number): string {
  const config = CONFIG[novelId];
  const base = Date.UTC(2026, 9, 5, 12, 0, 0); // 2026-10-05T12:00:00Z
  const offsetMs = Math.round(position * config.summarySpreadHours * 3600 * 1000);
  return new Date(base + offsetMs).toISOString();
}

function buildChapters(novel: Novel, config: NovelChapterConfig): Chapter[] {
  const chapters: Chapter[] = [];
  const summarizedSoFar: Record<number, number> = { 1: 0, 2: 0, 3: 0 };

  for (let index = 1; index <= config.total; index += 1) {
    const rand = seeded(novel.id * 1000 + index);
    const isFailed = config.failedAt.includes(index);
    const isSkipped = config.skippedAt.includes(index);
    const isPending =
      config.pendingFrom !== null && index >= config.pendingFrom && !isFailed && !isSkipped;

    const wordCount = Math.round((2200 + rand() * 3400) / 5) * 5;

    if (isFailed) {
      chapters.push({
        id: novel.id * 10000 + index,
        novel_id: novel.id,
        chapter_index: index,
        title: chapterTitle(index),
        source_url: `${novel.source_url}/chapter-${index}`,
        raw_html_path: null,
        cleaned_text: null,
        word_count: null,
        scrape_status: 'FAILED',
        summary_status: 'PENDING',
        summary_text: null,
      summary_html: null,
        summarized_at: null,
        error_code: 'HTTP_403',
        error_message: 'Source returned 403 Forbidden after 3 retries.',
      });
      continue;
    }

    if (isSkipped) {
      chapters.push({
        id: novel.id * 10000 + index,
        novel_id: novel.id,
        chapter_index: index,
        title: chapterTitle(index),
        source_url: `${novel.source_url}/chapter-${index}`,
        raw_html_path: null,
        cleaned_text: null,
        word_count: null,
        scrape_status: 'SKIPPED',
        summary_status: 'SKIPPED',
        summary_text: null,
      summary_html: null,
        summarized_at: null,
        error_code: 'PAYWALL_DETECTED',
        error_message: 'Chapter is behind a paywall; skipped per user setting.',
      });
      continue;
    }

    if (isPending) {
      chapters.push({
        id: novel.id * 10000 + index,
        novel_id: novel.id,
        chapter_index: index,
        title: chapterTitle(index),
        source_url: `${novel.source_url}/chapter-${index}`,
        raw_html_path: null,
        cleaned_text: null,
        word_count: null,
        scrape_status: 'PENDING',
        summary_status: 'PENDING',
        summary_text: null,
      summary_html: null,
        summarized_at: null,
        error_code: null,
        error_message: null,
      });
      continue;
    }

    // SCRAPED + SUMMARIZED
    summarizedSoFar[novel.id] += 1;
    chapters.push({
      id: novel.id * 10000 + index,
      novel_id: novel.id,
      chapter_index: index,
      title: chapterTitle(index),
      source_url: `${novel.source_url}/chapter-${index}`,
      raw_html_path: `data/novels/${novel.id}/chapters/${String(index).padStart(4, '0')}.html`,
      cleaned_text: null,
      word_count: wordCount,
      scrape_status: 'SCRAPED',
      summary_status: 'SUMMARIZED',
      summary_text: null,
      summary_html: null,
      summarized_at: summarizedAtFor(novel.id, summarizedSoFar[novel.id]),
      error_code: null,
      error_message: null,
    });
  }

  return chapters;
}

const cache = new Map<number, Chapter[]>();

/** Full mock chapter list for a novel (built once, cached per novel id). */
export function getMockChapters(novelId: number): Chapter[] {
  const cached = cache.get(novelId);
  if (cached) return cached;

  const novel = mockNovels.find((n) => n.id === novelId);
  const config = CONFIG[novelId];
  if (!novel || !config) return [];

  const built = buildChapters(novel, config);
  cache.set(novelId, built);
  return built;
}

export function findMockChapter(novelId: number, chapterIndex: number): Chapter | undefined {
  return getMockChapters(novelId).find((c) => c.chapter_index === chapterIndex);
}
