import type { Chapter } from '../../../contracts/entities';
import { cleanDisplayTitle } from './titleCleaner';

export interface NovelDetailStats {
  totalCount: number;
  readCount: number;
  unreadCount: number;
  readPercent: number;
  summarizedCount: number;
  scrapedCount: number;
  scrapedWords: number;
  avgWordsPerChapter: number;
  estimatedTotalWords: number;
  estimatedReadTimeLeftMinutes: number;
  readTimeLeftLabel: string;
  lastReadLabel: string;
  lastReadTooltip: string;
}

const DEFAULT_WORDS_PER_CHAPTER = 2000;
const WORDS_PER_MINUTE = 220;

export function formatDurationHm(totalMinutes: number): string {
  const mins = Math.max(0, Math.round(totalMinutes));
  if (mins < 60) return `${mins}m`;
  const h = Math.floor(mins / 60);
  const m = mins % 60;
  return m > 0 ? `${h}h ${m}m` : `${h}h`;
}

export function formatRelativeDate(iso: string | null | undefined, nowMs = Date.now()): string {
  if (!iso) return 'recently';
  const ts = Date.parse(iso);
  if (!Number.isFinite(ts)) return 'recently';
  const diffSec = Math.max(0, Math.floor((nowMs - ts) / 1000));
  if (diffSec < 60) return 'just now';
  const diffMin = Math.floor(diffSec / 60);
  if (diffMin < 60) return `${diffMin}m ago`;
  const diffHr = Math.floor(diffMin / 60);
  if (diffHr < 24) return `${diffHr}h ago`;
  const diffDay = Math.floor(diffHr / 24);
  if (diffDay < 30) return `${diffDay}d ago`;
  const diffMonth = Math.floor(diffDay / 30);
  return `${diffMonth}mo ago`;
}

export function computeNovelDetailStats(
  chapters: readonly Chapter[],
  readChapters: ReadonlySet<number>,
  totalFromNovel?: number,
  nowMs = Date.now(),
): NovelDetailStats {
  const totalCount = Math.max(chapters.length, totalFromNovel ?? 0);
  let readCount = 0;
  let summarizedCount = 0;
  let scrapedCount = 0;
  let scrapedWords = 0;
  let chaptersWithWords = 0;
  let lastReadChapter: Chapter | null = null;
  let lastReadTs = -1;

  for (const ch of chapters) {
    const isRead = ch.is_read || readChapters.has(ch.chapter_index);
    if (isRead) {
      readCount += 1;
      const ts = ch.read_at ? Date.parse(ch.read_at) : 0;
      if (ts > lastReadTs || (lastReadChapter === null && ts === 0)) {
        lastReadTs = Number.isFinite(ts) ? ts : 0;
        lastReadChapter = ch;
      }
    }
    if (ch.summary_status === 'SUMMARIZED') summarizedCount += 1;
    if (ch.scrape_status === 'SCRAPED') scrapedCount += 1;
    if (ch.word_count && ch.word_count > 0) {
      scrapedWords += ch.word_count;
      chaptersWithWords += 1;
    }
  }

  const unreadCount = Math.max(0, totalCount - readCount);
  const readPercent = totalCount > 0 ? Math.round((readCount / totalCount) * 100) : 0;

  const avgWordsPerChapter =
    chaptersWithWords > 0
      ? Math.round(scrapedWords / chaptersWithWords)
      : DEFAULT_WORDS_PER_CHAPTER;

  const estimatedTotalWords =
    chaptersWithWords > 0
      ? scrapedWords + Math.max(0, totalCount - chaptersWithWords) * avgWordsPerChapter
      : totalCount * DEFAULT_WORDS_PER_CHAPTER;

  const estimatedUnreadWords = unreadCount * avgWordsPerChapter;
  const estimatedReadTimeLeftMinutes =
    unreadCount > 0 ? Math.max(1, Math.round(estimatedUnreadWords / WORDS_PER_MINUTE)) : 0;

  const readTimeLeftLabel =
    unreadCount > 0 ? `~${formatDurationHm(estimatedReadTimeLeftMinutes)}` : '0m';

  let lastReadLabel = 'Not started';
  let lastReadTooltip = 'No chapters marked as read yet';
  if (lastReadChapter) {
    const title = cleanDisplayTitle(lastReadChapter.title, lastReadChapter.chapter_index);
    const rel = formatRelativeDate(lastReadChapter.read_at, nowMs);
    lastReadLabel = `${title} · ${rel}`;
    lastReadTooltip = `Last read: ${title} (${rel})`;
  }

  return {
    totalCount,
    readCount,
    unreadCount,
    readPercent,
    summarizedCount,
    scrapedCount,
    scrapedWords,
    avgWordsPerChapter,
    estimatedTotalWords,
    estimatedReadTimeLeftMinutes,
    readTimeLeftLabel,
    lastReadLabel,
    lastReadTooltip,
  };
}
