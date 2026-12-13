import { describe, expect, it } from 'vitest';
import type { Chapter } from '../../../../contracts/entities';
import { computeNovelDetailStats, formatDurationHm } from '../novelStats';

function makeChapter(idx: number, overrides: Partial<Chapter> = {}): Chapter {
  return {
    id: idx,
    novel_id: 1,
    chapter_index: idx,
    title: `Chapter ${idx}`,
    scrape_status: 'PENDING',
    summary_status: 'PENDING',
    word_count: null,
    is_read: false,
    read_at: null,
    ...overrides,
  } as Chapter;
}

describe('computeNovelDetailStats', () => {
  it('estimates read time left from avg words x unread chapters even when unscraped', () => {
    const chapters = [
      makeChapter(1, { is_read: true, scrape_status: 'SCRAPED', word_count: 2200, read_at: '2026-11-30T10:00:00Z' }),
      makeChapter(2, { is_read: false, scrape_status: 'PENDING', word_count: null }),
      makeChapter(3, { is_read: false, scrape_status: 'PENDING', word_count: null }),
    ];
    const stats = computeNovelDetailStats(chapters, new Set([1]), 3, Date.parse('2026-12-01T10:00:00Z'));
    expect(stats.readCount).toBe(1);
    expect(stats.unreadCount).toBe(2);
    expect(stats.readPercent).toBe(33);
    expect(stats.estimatedReadTimeLeftMinutes).toBe(20); // 2 * 2200 / 220 = 20m
    expect(stats.readTimeLeftLabel).toBe('~20m');
    expect(stats.lastReadLabel).toBe('Chapter 1 · 1d ago');
  });

  it('formats durations as Xh Ym', () => {
    expect(formatDurationHm(552)).toBe('9h 12m');
    expect(formatDurationHm(45)).toBe('45m');
    expect(formatDurationHm(120)).toBe('2h');
  });
});
