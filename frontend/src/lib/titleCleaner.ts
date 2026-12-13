/**
 * Display-only title cleaner for scraped chapter titles.
 * Strips common aggregator prefixes/suffixes and duplicate "Chapter N" prefixes
 * without mutating the underlying database title.
 */

const SITE_SUFFIX_RE =
  /\s*(?:-|\||–|—|::)\s*(?:Read\s+Online|NovelFull|ReadNovelFull|NovelBin|LightNovelPub|WuxiaWorld|BoxNovel|WebNovel|FreeWebNovel|NovelUpdates|AllNovel|Ranobes|MTLNovel|ReadLightNovel).*$/i;

const READ_ONLINE_FREE_RE = /^Read\s+(.+?)\s+Online\s+Free(?:\s*[-:|–—]\s*(.+))?$/i;

const DUPLICATE_CHAPTER_PREFIX_RE =
  /^(?:Chapter|Ch\.?)\s+(\d+(?:\.\d+)?)\s*[:\-–—]?\s*(?:Chapter|Ch\.?)\s+\1\b\s*[:\-–—]?\s*/i;

export function cleanDisplayTitle(
  rawTitle: string | null | undefined,
  chapterIndex: number,
): string {
  const fallback = `Chapter ${chapterIndex}`;
  if (!rawTitle) return fallback;
  let title = rawTitle.trim();
  if (!title) return fallback;

  // Strip "Read <Novel Name> Online Free - Chapter N: ..."
  const readOnlineMatch = title.match(READ_ONLINE_FREE_RE);
  if (readOnlineMatch) {
    const rest = readOnlineMatch[2]?.trim();
    if (rest) {
      title = rest;
    } else {
      return fallback;
    }
  }

  // Strip trailing site name suffixes
  title = title.replace(SITE_SUFFIX_RE, '').trim();

  // Collapse duplicate "Chapter N - Chapter N: ..."
  title = title.replace(DUPLICATE_CHAPTER_PREFIX_RE, 'Chapter $1: ').trim();

  // Clean trailing/leading separators left over
  title = title.replace(/^[-:|–—\s]+|[-:|–—\s]+$/g, '').trim();

  return title || fallback;
}

const TITLE_NUMBER_RE = /\b(?:Chapter|Ch\.?|Ep\.?|Episode)\s+(\d+)\b/i;

/**
 * Parse a chapter number from the title when present (e.g. "Chapter 2023"),
 * falling back to null if none is found.
 */
export function parseTitleChapterNumber(rawTitle: string | null | undefined): number | null {
  if (!rawTitle) return null;
  const match = rawTitle.match(TITLE_NUMBER_RE);
  if (!match) return null;
  const n = Number.parseInt(match[1], 10);
  return Number.isFinite(n) && n > 0 ? n : null;
}
