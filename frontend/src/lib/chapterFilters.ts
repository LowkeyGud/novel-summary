import type { Chapter } from '../../../contracts/entities';

export type TriState = 'any' | 'include' | 'exclude';

export type ChapterSortKey =
  | 'index_asc'
  | 'index_desc'
  | 'recently_read'
  | 'recently_summarized';

export interface ChapterFilterState {
  reading: {
    read: TriState;
    unread: TriState;
  };
  scrape: {
    scraped: TriState;
    unscraped: TriState;
    failed: TriState;
  };
  summary: {
    summarized: TriState;
    pending: TriState;
    failed: TriState;
    qualityFlagged: TriState;
  };
  search: string;
  sort: ChapterSortKey;
}

export const DEFAULT_CHAPTER_FILTERS: ChapterFilterState = {
  reading: { read: 'any', unread: 'any' },
  scrape: { scraped: 'any', unscraped: 'any', failed: 'any' },
  summary: { summarized: 'any', pending: 'any', failed: 'any', qualityFlagged: 'any' },
  search: '',
  sort: 'index_asc',
};

export type FilterAction =
  | { type: 'set_reading'; key: keyof ChapterFilterState['reading']; value: TriState }
  | { type: 'set_scrape'; key: keyof ChapterFilterState['scrape']; value: TriState }
  | { type: 'set_summary'; key: keyof ChapterFilterState['summary']; value: TriState }
  | { type: 'set_search'; value: string }
  | { type: 'set_sort'; value: ChapterSortKey }
  | { type: 'clear_all' }
  | { type: 'hydrate'; state: ChapterFilterState };

export function chapterFilterReducer(
  state: ChapterFilterState,
  action: FilterAction,
): ChapterFilterState {
  switch (action.type) {
    case 'set_reading':
      return { ...state, reading: { ...state.reading, [action.key]: action.value } };
    case 'set_scrape':
      return { ...state, scrape: { ...state.scrape, [action.key]: action.value } };
    case 'set_summary':
      return { ...state, summary: { ...state.summary, [action.key]: action.value } };
    case 'set_search':
      return { ...state, search: action.value };
    case 'set_sort':
      return { ...state, sort: action.value };
    case 'clear_all':
      return { ...DEFAULT_CHAPTER_FILTERS, sort: state.sort };
    case 'hydrate':
      return action.state;
  }
}

export function nextTriState(current: TriState): TriState {
  if (current === 'any') return 'include';
  if (current === 'include') return 'exclude';
  return 'any';
}

function matchesTri(predicate: boolean, rule: TriState): boolean {
  if (rule === 'any') return true;
  return rule === 'include' ? predicate : !predicate;
}

interface ParsedSearch {
  kind: 'empty' | 'range' | 'number' | 'text';
  lo?: number;
  hi?: number;
  num?: number;
  text?: string;
}

export function parseChapterSearch(raw: string): ParsedSearch {
  const trimmed = raw.trim().toLowerCase();
  if (!trimmed) return { kind: 'empty' };

  const rangeMatch = /^(\d+)\s*-\s*(\d+)$/.exec(trimmed);
  if (rangeMatch) {
    const a = Number.parseInt(rangeMatch[1], 10);
    const b = Number.parseInt(rangeMatch[2], 10);
    return { kind: 'range', lo: Math.min(a, b), hi: Math.max(a, b) };
  }

  const numMatch = /^(?:ch(?:apter)?\s*)?#?(\d+)$/.exec(trimmed);
  if (numMatch) {
    return {
      kind: 'number',
      num: Number.parseInt(numMatch[1], 10),
      text: trimmed,
    };
  }

  return { kind: 'text', text: trimmed };
}

export function matchesChapterFilters(
  chapter: Chapter,
  filters: ChapterFilterState,
  parsedSearch?: ParsedSearch,
): boolean {
  const isRead = Boolean(chapter.is_read);
  if (!matchesTri(isRead, filters.reading.read)) return false;
  if (!matchesTri(!isRead, filters.reading.unread)) return false;

  const isScraped = chapter.scrape_status === 'SCRAPED';
  const isScrapeFailed = chapter.scrape_status === 'FAILED';
  const isUnscraped = !isScraped && !isScrapeFailed;
  if (!matchesTri(isScraped, filters.scrape.scraped)) return false;
  if (!matchesTri(isUnscraped, filters.scrape.unscraped)) return false;
  if (!matchesTri(isScrapeFailed, filters.scrape.failed)) return false;

  const isSummarized = chapter.summary_status === 'SUMMARIZED';
  const isSummaryFailed = chapter.summary_status === 'FAILED';
  const isSummaryPending = !isSummarized && !isSummaryFailed;
  const isQualityFlagged = Boolean(chapter.quality_flag);
  if (!matchesTri(isSummarized, filters.summary.summarized)) return false;
  if (!matchesTri(isSummaryPending, filters.summary.pending)) return false;
  if (!matchesTri(isSummaryFailed, filters.summary.failed)) return false;
  if (!matchesTri(isQualityFlagged, filters.summary.qualityFlagged)) return false;

  const q = parsedSearch ?? parseChapterSearch(filters.search);
  if (q.kind === 'range') {
    return chapter.chapter_index >= (q.lo ?? 0) && chapter.chapter_index <= (q.hi ?? 0);
  }
  if (q.kind === 'number') {
    return (
      chapter.chapter_index === q.num ||
      (chapter.title ?? '').toLowerCase().includes(String(q.num))
    );
  }
  if (q.kind === 'text' && q.text) {
    return (
      (chapter.title ?? '').toLowerCase().includes(q.text) ||
      String(chapter.chapter_index).includes(q.text)
    );
  }

  return true;
}

/**
 * Filter and sort chapters in O(n log n) without O(n^2) lookups.
 * Returns both the ordered array and a Map by chapter.id for O(1) lookup.
 */
export function filterAndSortChapters(
  chapters: readonly Chapter[],
  filters: ChapterFilterState,
): { items: Chapter[]; byId: Map<number, Chapter> } {
  const parsed = parseChapterSearch(filters.search);
  const items: Chapter[] = [];
  const byId = new Map<number, Chapter>();

  for (let i = 0; i < chapters.length; i += 1) {
    const ch = chapters[i];
    if (matchesChapterFilters(ch, filters, parsed)) {
      items.push(ch);
      byId.set(ch.id, ch);
    }
  }

  switch (filters.sort) {
    case 'index_asc':
      items.sort((a, b) => a.chapter_index - b.chapter_index);
      break;
    case 'index_desc':
      items.sort((a, b) => b.chapter_index - a.chapter_index);
      break;
    case 'recently_read':
      items.sort((a, b) => {
        const ta = a.read_at ?? '';
        const tb = b.read_at ?? '';
        if (ta !== tb) return tb.localeCompare(ta);
        return a.chapter_index - b.chapter_index;
      });
      break;
    case 'recently_summarized':
      items.sort((a, b) => {
        const ta = a.summarized_at ?? '';
        const tb = b.summarized_at ?? '';
        if (ta !== tb) return tb.localeCompare(ta);
        return a.chapter_index - b.chapter_index;
      });
      break;
  }

  return { items, byId };
}

export function loadPersistedChapterFilters(novelId: number): ChapterFilterState {
  try {
    const raw = window.localStorage.getItem(`ns.novel.filters.${novelId}`);
    if (!raw) return DEFAULT_CHAPTER_FILTERS;
    const parsed = JSON.parse(raw) as Partial<ChapterFilterState>;
    return {
      reading: { ...DEFAULT_CHAPTER_FILTERS.reading, ...parsed.reading },
      scrape: { ...DEFAULT_CHAPTER_FILTERS.scrape, ...parsed.scrape },
      summary: { ...DEFAULT_CHAPTER_FILTERS.summary, ...parsed.summary },
      search: typeof parsed.search === 'string' ? parsed.search : '',
      sort: parsed.sort ?? 'index_asc',
    };
  } catch {
    return DEFAULT_CHAPTER_FILTERS;
  }
}

export function savePersistedChapterFilters(novelId: number, state: ChapterFilterState): void {
  try {
    window.localStorage.setItem(`ns.novel.filters.${novelId}`, JSON.stringify(state));
  } catch {
    // ignore storage errors
  }
}
