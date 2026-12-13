import { describe, expect, it } from 'vitest';
import type { Chapter } from '../../../../contracts/entities';
import {
  chapterFilterReducer,
  DEFAULT_CHAPTER_FILTERS,
  filterAndSortChapters,
  type ChapterFilterState,
  type TriState,
} from '../chapterFilters';

function makeChapter(overrides: Partial<Chapter> & { id: number; chapter_index: number }): Chapter {
  return {
    novel_id: 1,
    source_url: `https://example.com/ch/${overrides.chapter_index}`,
    title: `Chapter ${overrides.chapter_index}`,
    raw_html_path: null,
    cleaned_text: null,
    word_count: null,
    scrape_status: 'SCRAPED',
    summary_status: 'SUMMARIZED',
    summary_text: 'Summary',
    summary_html: null,
    summarized_at: '2026-12-01T10:00:00Z',
    error_code: null,
    error_message: null,
    quality_flag: null,
    is_read: false,
    read_at: null,
    ...overrides,
  };
}

describe('chapterFilterReducer & filterAndSortChapters', () => {
  const sample: Chapter[] = [
    makeChapter({ id: 1, chapter_index: 1, is_read: true, read_at: '2026-12-01T12:00:00Z' }),
    makeChapter({ id: 2, chapter_index: 2, is_read: false, summary_status: 'PENDING', summarized_at: null }),
    makeChapter({ id: 3, chapter_index: 3, scrape_status: 'PENDING', summary_status: 'PENDING', summarized_at: null }),
    makeChapter({ id: 4, chapter_index: 4, scrape_status: 'FAILED', summary_status: 'PENDING', summarized_at: null }),
    makeChapter({ id: 5, chapter_index: 5, summary_status: 'FAILED', summarized_at: null }),
    makeChapter({ id: 6, chapter_index: 6, quality_flag: 'TOO_SHORT', is_read: true, read_at: '2026-12-01T13:00:00Z' }),
  ];

  const cases: Array<{
    name: string;
    mutate: (s: ChapterFilterState) => ChapterFilterState;
    expectedIds: number[];
  }> = [
    {
      name: 'default (all any)',
      mutate: (s) => s,
      expectedIds: [1, 2, 3, 4, 5, 6],
    },
    {
      name: 'reading.read = include',
      mutate: (s) => chapterFilterReducer(s, { type: 'set_reading', key: 'read', value: 'include' }),
      expectedIds: [1, 6],
    },
    {
      name: 'reading.read = exclude',
      mutate: (s) => chapterFilterReducer(s, { type: 'set_reading', key: 'read', value: 'exclude' }),
      expectedIds: [2, 3, 4, 5],
    },
    {
      name: 'reading.unread = include (works for non-summarized chapters too)',
      mutate: (s) => chapterFilterReducer(s, { type: 'set_reading', key: 'unread', value: 'include' }),
      expectedIds: [2, 3, 4, 5],
    },
    {
      name: 'scrape.unscraped = include',
      mutate: (s) => chapterFilterReducer(s, { type: 'set_scrape', key: 'unscraped', value: 'include' }),
      expectedIds: [3],
    },
    {
      name: 'scrape.failed = include',
      mutate: (s) => chapterFilterReducer(s, { type: 'set_scrape', key: 'failed', value: 'include' }),
      expectedIds: [4],
    },
    {
      name: 'scrape.scraped = exclude',
      mutate: (s) => chapterFilterReducer(s, { type: 'set_scrape', key: 'scraped', value: 'exclude' }),
      expectedIds: [3, 4],
    },
    {
      name: 'summary.pending = include AND scrape.scraped = include',
      mutate: (s) => {
        let next = chapterFilterReducer(s, { type: 'set_summary', key: 'pending', value: 'include' });
        next = chapterFilterReducer(next, { type: 'set_scrape', key: 'scraped', value: 'include' });
        return next;
      },
      expectedIds: [2],
    },
    {
      name: 'summary.failed = include',
      mutate: (s) => chapterFilterReducer(s, { type: 'set_summary', key: 'failed', value: 'include' }),
      expectedIds: [5],
    },
    {
      name: 'summary.qualityFlagged = include',
      mutate: (s) => chapterFilterReducer(s, { type: 'set_summary', key: 'qualityFlagged', value: 'include' }),
      expectedIds: [6],
    },
    {
      name: 'search range 2-4',
      mutate: (s) => chapterFilterReducer(s, { type: 'set_search', value: '2-4' }),
      expectedIds: [2, 3, 4],
    },
    {
      name: 'search "ch 5"',
      mutate: (s) => chapterFilterReducer(s, { type: 'set_search', value: 'ch 5' }),
      expectedIds: [5],
    },
    {
      name: 'sort recently_read',
      mutate: (s) => {
        let next = chapterFilterReducer(s, { type: 'set_reading', key: 'read', value: 'include' });
        next = chapterFilterReducer(next, { type: 'set_sort', value: 'recently_read' });
        return next;
      },
      expectedIds: [6, 1],
    },
  ];

  for (const tc of cases) {
    it(tc.name, () => {
      const state = tc.mutate(DEFAULT_CHAPTER_FILTERS);
      const { items, byId } = filterAndSortChapters(sample, state);
      expect(items.map((c) => c.id)).toEqual(tc.expectedIds);
      expect(byId.size).toBe(tc.expectedIds.length);
    });
  }

  it('filters and sorts 5,000 chapters in under 50 ms', () => {
    const big: Chapter[] = Array.from({ length: 5000 }, (_, i) =>
      makeChapter({
        id: i + 1,
        chapter_index: i + 1,
        is_read: i % 3 === 0,
        scrape_status: i % 5 === 0 ? 'PENDING' : 'SCRAPED',
        summary_status: i % 2 === 0 ? 'SUMMARIZED' : 'PENDING',
      }),
    );
    let state = chapterFilterReducer(DEFAULT_CHAPTER_FILTERS, {
      type: 'set_reading',
      key: 'unread',
      value: 'include' as TriState,
    });
    state = chapterFilterReducer(state, { type: 'set_scrape', key: 'scraped', value: 'include' });

    const t0 = performance.now();
    const { items } = filterAndSortChapters(big, state);
    const elapsed = performance.now() - t0;

    expect(items.length).toBeGreaterThan(0);
    expect(elapsed).toBeLessThan(50);
  });
});
