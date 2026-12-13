import { useEffect, useRef, useState } from 'react';
import type { ReactNode } from 'react';
import type { NovelWithProgress, SearchResult } from '../../../contracts/entities';
import { apiErrorMessage } from '../lib/api';
import * as dataService from '../lib/dataService';
import { EmptyState } from '../components/EmptyState';
import { ErrorState } from '../components/ErrorState';
import { Input } from '../components/Input';
import { LoadingSkeleton } from '../components/LoadingSkeleton';
import { PageHeader } from '../components/PageHeader';
import { Select } from '../components/Select';
import { Checkbox } from '../components/Checkbox';
import { useToast } from '../components/Toast';

export interface SearchViewProps {
  onOpenResult: (novelId: number, chapterIndex: number) => void;
}

/** Debounce window before a keystroke turns into a GET /api/search call. */
const SEARCH_DEBOUNCE_MS = 300;
/** Below this the request is skipped entirely (mirrors the sidecar guard). */
const MIN_QUERY_LENGTH = 2;

const ALL_NOVELS = 'all';

interface SnippetSegment {
  text: string;
  marked: boolean;
}

const MARK_OPEN = '<mark>';
const MARK_CLOSE = '</mark>';

/**
 * Split an FTS5 snippet into plain/marked segments WITHOUT HTML parsing —
 * the snippet embeds arbitrary chapter text, so it must never be rendered
 * via dangerouslySetInnerHTML. Returns null when the <mark> tags are
 * unbalanced (stray open, stray close or nesting); the caller then falls
 * back to rendering the raw snippet as plain text.
 */
function parseMarkedSnippet(snippet: string): SnippetSegment[] | null {
  if (!snippet.includes(MARK_OPEN)) {
    // No open tag: plain text, unless a stray close tag would leak through.
    return snippet.includes(MARK_CLOSE) ? null : [{ text: snippet, marked: false }];
  }
  const parts = snippet.split(MARK_OPEN);
  const segments: SnippetSegment[] = [{ text: parts[0], marked: false }];
  for (let i = 1; i < parts.length; i++) {
    const closeAt = parts[i].indexOf(MARK_CLOSE);
    if (closeAt === -1) return null; // opened but never closed
    segments.push({ text: parts[i].slice(0, closeAt), marked: true });
    const rest = parts[i].slice(closeAt + MARK_CLOSE.length);
    if (rest.includes(MARK_CLOSE)) return null; // stray close tag
    segments.push({ text: rest, marked: false });
  }
  return segments;
}

/** Plain-text/marked mixed rendering of one snippet — React text nodes only. */
function MarkedSnippet({ snippet }: { snippet: string }) {
  const segments = parseMarkedSnippet(snippet);
  if (segments === null) {
    return <>{snippet}</>;
  }
  return (
    <>
      {segments.map((segment, index) =>
        segment.marked ? <mark key={index}>{segment.text}</mark> : segment.text,
      )}
    </>
  );
}

/** Library title for a hit's novel, falling back to its raw id. */
function novelTitleOf(novels: NovelWithProgress[] | null, novelId: number): string {
  const found = novels?.find((novel) => novel.id === novelId);
  return found ? found.title : `Novel #${novelId}`;
}

/** "Chapter N" plus the stored title when the chapter has one. */
function chapterLabel(hit: SearchResult): string {
  const base = `Chapter ${hit.chapter_index}`;
  return hit.chapter_title !== null && hit.chapter_title !== '' ? `${base} · ${hit.chapter_title}` : base;
}

/** Full-text search over the library: debounced query, novel filter, chapter range,
 * summary-only filter, and score-ranked hits from GET /api/search. */
export function SearchView({ onOpenResult }: SearchViewProps) {
  const { toast } = useToast();
  const [novels, setNovels] = useState<NovelWithProgress[] | null>(null);
  const [query, setQuery] = useState('');
  const [novelFilter, setNovelFilter] = useState(ALL_NOVELS);
  const [startChapter, setStartChapter] = useState('');
  const [endChapter, setEndChapter] = useState('');
  const [summaryOnly, setSummaryOnly] = useState(false);
  const [includeAnnotations, setIncludeAnnotations] = useState(true);
  const [sortBy, setSortBy] = useState<'relevance' | 'chapter_asc' | 'chapter_desc'>('relevance');
  const [results, setResults] = useState<SearchResult[] | null>(null);
  const [searchedQuery, setSearchedQuery] = useState<string | null>(null);
  const [searching, setSearching] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [reloadNonce, setReloadNonce] = useState(0);

  // Monotonic id per fired request; late responses from an earlier request
  // are dropped instead of overwriting newer results (out-of-order guard).
  const requestSeqRef = useRef(0);

  // Novel filter options — fetched once (and again on retry).
  useEffect(() => {
    let cancelled = false;
    dataService
      .listNovels()
      .then((res) => {
        if (!cancelled) setNovels(res.novels);
      })
      .catch((err: unknown) => {
        if (cancelled) return;
        toast({
          variant: 'error',
          title: 'Could not load the novel list',
          description: apiErrorMessage(err),
        });
      });
    return () => {
      cancelled = true;
    };
  }, [reloadNonce, toast]);

  // Debounced search
  useEffect(() => {
    const trimmed = query.trim();
    if (trimmed.length < MIN_QUERY_LENGTH) {
      setSearching(false);
      setError(null);
      return;
    }
    const novelId = novelFilter === ALL_NOVELS ? undefined : Number.parseInt(novelFilter, 10);
    const startCh = startChapter.trim() !== '' ? Number.parseInt(startChapter, 10) : undefined;
    const endCh = endChapter.trim() !== '' ? Number.parseInt(endChapter, 10) : undefined;

    const timer = window.setTimeout(() => {
      const requestId = requestSeqRef.current + 1;
      requestSeqRef.current = requestId;
      setSearching(true);
      dataService
        .searchAdvanced({
          q: trimmed,
          novelId,
          startChapter: isNaN(startCh as number) ? undefined : startCh,
          endChapter: isNaN(endCh as number) ? undefined : endCh,
          summaryOnly,
          includeAnnotations,
        })
        .then((res) => {
          if (requestSeqRef.current !== requestId) return;
          setResults(res.results);
          setSearchedQuery(trimmed);
          setSearching(false);
          setError(null);
        })
        .catch((err: unknown) => {
          if (requestSeqRef.current !== requestId) return;
          setError(apiErrorMessage(err));
          setSearching(false);
        });
    }, SEARCH_DEBOUNCE_MS);
    return () => {
      window.clearTimeout(timer);
    };
  }, [query, novelFilter, startChapter, endChapter, summaryOnly, includeAnnotations, reloadNonce]);

  const novelOptions = [
    { value: ALL_NOVELS, label: 'All novels' },
    ...(novels ?? []).map((novel) => ({ value: String(novel.id), label: novel.title })),
  ];

  const trimmedQuery = query.trim();
  const showHint = trimmedQuery.length < MIN_QUERY_LENGTH;

  let body: ReactNode;
  if (searching) {
    body = <LoadingSkeleton variant="table" lines={6} />;
  } else if (error !== null) {
    body = <ErrorState message={error} onRetry={() => setReloadNonce((n) => n + 1)} />;
  } else if (showHint) {
    body = (
      <EmptyState
        title="Search your library"
        hint="Type at least 2 characters to search chapter titles, summaries, original text, notes and highlights."
      />
    );
  } else if (results === null) {
    body = null;
  } else if (results.length === 0) {
    body = (
      <EmptyState
        title={`No matches for '${searchedQuery ?? trimmedQuery}'`}
        hint="Try different keywords, or adjust your chapter range or novel filter."
      />
    );
  } else {
    const sorted = [...results].sort((a, b) => {
      if (sortBy === 'chapter_asc') return a.chapter_index - b.chapter_index;
      if (sortBy === 'chapter_desc') return b.chapter_index - a.chapter_index;
      return 0;
    });
    const groups = new Map<number, SearchResult[]>();
    for (const hit of sorted) {
      const list = groups.get(hit.novel_id);
      if (list) list.push(hit);
      else groups.set(hit.novel_id, [hit]);
    }

    body = (
      <div className="search-results-wrap">
        <div className="search-results__count" role="status">
          {results.length} {results.length === 1 ? 'result' : 'results'} across {groups.size}{' '}
          {groups.size === 1 ? 'novel' : 'novels'}
        </div>
        <div className="search-groups">
          {Array.from(groups.entries()).map(([novelId, hits]) => {
            return (
              <section key={novelId} className="search-group card">
                <header className="search-group__header">
                  <div className="search-group__cover" aria-hidden="true">
                    <span className="search-group__cover-fallback">
                      {novelTitleOf(novels, novelId).slice(0, 2).toUpperCase()}
                    </span>
                  </div>
                  <div>
                    <h2 className="search-group__title">{novelTitleOf(novels, novelId)}</h2>
                    <span className="search-group__meta">
                      {hits.length} {hits.length === 1 ? 'match' : 'matches'}
                    </span>
                  </div>
                </header>
                <ul className="search-results">
                  {hits.map((hit) => {
                    const matchLabel =
                      hit.match_type === 'summary'
                        ? 'Summary'
                        : hit.match_type === 'annotation'
                        ? 'Note / Highlight'
                        : 'Original Text';

                    return (
                      <li
                        key={`${hit.novel_id}-${hit.chapter_index}-${hit.chapter_id}`}
                        className="search-result"
                      >
                        <button
                          type="button"
                          className="search-result__open"
                          onClick={() => onOpenResult(hit.novel_id, hit.chapter_index)}
                          aria-label={`${novelTitleOf(novels, hit.novel_id)} — ${chapterLabel(hit)}`}
                        >
                          <span className="search-result__meta">
                            <span className="search-result__chapter">{chapterLabel(hit)}</span>
                            <span
                              className={`search-result__badge search-result__badge--${hit.match_type}`}
                            >
                              {matchLabel}
                            </span>
                          </span>
                          <span className="search-result__snippet">
                            <MarkedSnippet snippet={hit.snippet} />
                          </span>
                        </button>
                      </li>
                    );
                  })}
                </ul>
              </section>
            );
          })}
        </div>
      </div>
    );
  }

  return (
    <div className="page">
      <PageHeader
        title="Search"
        subtitle="Full-text search across chapter titles, summaries, original text, and notes."
      />
      <div className="search-filter-bar">
        <div className="search-filter-bar__query">
          <Input
            label="Query"
            type="search"
            placeholder="Search chapters, titles, summaries, and notes…"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
          />
        </div>
        <div className="search-filter-bar__novel">
          <Select
            label="Novel"
            value={novelFilter}
            onValueChange={setNovelFilter}
            options={novelOptions}
          />
        </div>
        <div className="search-filter-bar__range">
          <Input
            label="From"
            type="number"
            placeholder="1"
            value={startChapter}
            onChange={(e) => setStartChapter(e.target.value)}
          />
          <Input
            label="To"
            type="number"
            placeholder="100"
            value={endChapter}
            onChange={(e) => setEndChapter(e.target.value)}
          />
        </div>
        <div className="search-filter-bar__sort">
          <Select
            label="Sort"
            value={sortBy}
            onValueChange={(v) => setSortBy(v as 'relevance' | 'chapter_asc' | 'chapter_desc')}
            options={[
              { value: 'relevance', label: 'Relevance' },
              { value: 'chapter_asc', label: 'Chapter ↑' },
              { value: 'chapter_desc', label: 'Chapter ↓' },
            ]}
          />
        </div>
        <div className="search-filter-bar__toggles">
          <Checkbox
            label="Summary only"
            checked={summaryOnly}
            onCheckedChange={setSummaryOnly}
          />
          <Checkbox
            label="Include notes"
            checked={includeAnnotations}
            onCheckedChange={setIncludeAnnotations}
          />
        </div>
      </div>
      {body}
    </div>
  );
}
