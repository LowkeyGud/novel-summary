import { useEffect, useRef, useState, type ReactNode } from 'react';
import type { NovelWithProgress, SearchResult } from '../../../contracts/entities';
import * as dataService from '../lib/dataService';
import { apiErrorMessage } from '../lib/api';
import { Dialog } from './Dialog';
import { Input } from './Input';
import { Select } from './Select';
import { Checkbox } from './Checkbox';
import { LoadingSkeleton } from './LoadingSkeleton';
import { EmptyState } from './EmptyState';
import { ErrorState } from './ErrorState';

export interface GlobalSearchModalProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onOpenResult: (novelId: number, chapterIndex: number) => void;
}

const SEARCH_DEBOUNCE_MS = 250;
const MIN_QUERY_LENGTH = 2;
const ALL_NOVELS = 'all';

interface SnippetSegment {
  text: string;
  marked: boolean;
}

const MARK_OPEN = '<mark>';
const MARK_CLOSE = '</mark>';

function parseMarkedSnippet(snippet: string): SnippetSegment[] | null {
  if (!snippet.includes(MARK_OPEN)) {
    return snippet.includes(MARK_CLOSE) ? null : [{ text: snippet, marked: false }];
  }
  const parts = snippet.split(MARK_OPEN);
  const segments: SnippetSegment[] = [{ text: parts[0], marked: false }];
  for (let i = 1; i < parts.length; i++) {
    const closeAt = parts[i].indexOf(MARK_CLOSE);
    if (closeAt === -1) return null;
    segments.push({ text: parts[i].slice(0, closeAt), marked: true });
    const rest = parts[i].slice(closeAt + MARK_CLOSE.length);
    if (rest.includes(MARK_CLOSE)) return null;
    segments.push({ text: rest, marked: false });
  }
  return segments;
}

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

function novelTitleOf(novels: NovelWithProgress[] | null, novelId: number): string {
  const found = novels?.find((n) => n.id === novelId);
  return found ? found.title : `Novel #${novelId}`;
}

export function GlobalSearchModal({ open, onOpenChange, onOpenResult }: GlobalSearchModalProps) {
  const [novels, setNovels] = useState<NovelWithProgress[] | null>(null);
  const [query, setQuery] = useState('');
  const [novelFilter, setNovelFilter] = useState(ALL_NOVELS);
  const [startChapter, setStartChapter] = useState('');
  const [endChapter, setEndChapter] = useState('');
  const [summaryOnly, setSummaryOnly] = useState(false);
  const [includeAnnotations, setIncludeAnnotations] = useState(true);
  const [showFilters, setShowFilters] = useState(false);

  const [results, setResults] = useState<SearchResult[] | null>(null);
  const [searching, setSearching] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [selectedIndex, setSelectedIndex] = useState<number>(0);

  const requestSeqRef = useRef(0);
  const searchInputRef = useRef<HTMLInputElement>(null);

  // Load novels when modal opens
  useEffect(() => {
    if (!open) return;
    let cancelled = false;
    dataService
      .listNovels()
      .then((res) => {
        if (!cancelled) setNovels(res.novels);
      })
      .catch(() => {
        // ignore
      });
    return () => {
      cancelled = true;
    };
  }, [open]);

  // Focus input when opened
  useEffect(() => {
    if (open) {
      setTimeout(() => {
        searchInputRef.current?.focus();
      }, 50);
    } else {
      setQuery('');
      setResults(null);
      setError(null);
      setSelectedIndex(0);
    }
  }, [open]);

  // Debounced search query
  useEffect(() => {
    if (!open) return;
    const trimmed = query.trim();
    if (trimmed.length < MIN_QUERY_LENGTH) {
      setSearching(false);
      setResults(null);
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
          limit: 30,
        })
        .then((res) => {
          if (requestSeqRef.current !== requestId) return;
          setResults(res.results);
          setSelectedIndex(0);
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
  }, [open, query, novelFilter, startChapter, endChapter, summaryOnly, includeAnnotations]);

  // Keyboard navigation
  const handleKeyDown = (e: React.KeyboardEvent) => {
    if (!results || results.length === 0) return;

    if (e.key === 'ArrowDown') {
      e.preventDefault();
      setSelectedIndex((prev) => (prev + 1) % results.length);
    } else if (e.key === 'ArrowUp') {
      e.preventDefault();
      setSelectedIndex((prev) => (prev - 1 + results.length) % results.length);
    } else if (e.key === 'Enter') {
      e.preventDefault();
      const selected = results[selectedIndex];
      if (selected) {
        onOpenResult(selected.novel_id, selected.chapter_index);
        onOpenChange(false);
      }
    }
  };

  const novelOptions = [
    { value: ALL_NOVELS, label: 'All novels' },
    ...(novels ?? []).map((n) => ({ value: String(n.id), label: n.title })),
  ];

  let body: ReactNode;
  if (searching) {
    body = <LoadingSkeleton variant="table" lines={5} />;
  } else if (error !== null) {
    body = <ErrorState message={error} />;
  } else if (query.trim().length < MIN_QUERY_LENGTH) {
    body = (
      <EmptyState
        title="Search your library"
        hint="Type at least 2 characters to search across summaries, original text, notes and highlights."
        helpLink={{
          label: 'User Guide: Search tips & MATCH queries',
          href: '#',
          onClick: () => {
            alert('Search tips: Use quotes for "exact phrases", prefix matching like cultivation*, and filters above to scope by novel or chapter range.');
          },
        }}
      />
    );
  } else if (results === null) {
    body = null;
  } else if (results.length === 0) {
    body = (
      <EmptyState
        title={`No matches for "${query.trim()}"`}
        hint="Try different keywords or adjust chapter range / filters."
      />
    );
  } else {
    body = (
      <ul className="search-results" style={{ maxHeight: '420px', overflowY: 'auto' }}>
        {results.map((hit, idx) => {
          const isSelected = idx === selectedIndex;
          const matchLabel =
            hit.match_type === 'summary'
              ? 'Summary'
              : hit.match_type === 'annotation'
              ? 'Note / Highlight'
              : 'Original Text';

          return (
            <li
              key={`${hit.novel_id}-${hit.chapter_index}-${idx}`}
              className={`search-result ${isSelected ? 'search-result--active' : ''}`}
              style={{
                borderRadius: '6px',
                border: isSelected ? '1px solid var(--accent)' : '1px solid transparent',
                marginBottom: '0.5rem',
              }}
            >
              <button
                type="button"
                className="search-result__open"
                onClick={() => {
                  onOpenResult(hit.novel_id, hit.chapter_index);
                  onOpenChange(false);
                }}
                onMouseEnter={() => setSelectedIndex(idx)}
                style={{ width: '100%', textAlign: 'left', padding: '0.75rem' }}
              >
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '0.35rem' }}>
                  <span className="search-result__meta" style={{ display: 'flex', gap: '0.5rem', alignItems: 'center' }}>
                    <span className="search-result__novel" style={{ fontWeight: 600 }}>
                      {novelTitleOf(novels, hit.novel_id)}
                    </span>
                    <span className="search-result__chapter" style={{ color: 'var(--color-text-muted)' }}>
                      Chapter {hit.chapter_index}
                      {hit.chapter_title ? ` · ${hit.chapter_title}` : ''}
                    </span>
                  </span>
                  <span
                    style={{
                      fontSize: '0.75rem',
                      padding: '0.15rem 0.5rem',
                      borderRadius: '4px',
                      background:
                        hit.match_type === 'summary'
                          ? 'color-mix(in srgb, var(--accent) 15%, transparent)'
                          : 'color-mix(in srgb, var(--success-fg) 15%, transparent)',
                      color: hit.match_type === 'summary' ? 'var(--accent)' : 'var(--success-fg)',
                      fontWeight: 500,
                    }}
                  >
                    {matchLabel}
                  </span>
                </div>
                <div className="search-result__snippet" style={{ fontSize: '0.9rem', lineHeight: '1.4' }}>
                  <MarkedSnippet snippet={hit.snippet} />
                </div>
              </button>
            </li>
          );
        })}
      </ul>
    );
  }

  return (
    <Dialog
      open={open}
      onOpenChange={onOpenChange}
      title="Global Search"
      description="Quickly search across novels, summaries, text, notes and highlights"
      className="global-search-dialog"
    >
      <div onKeyDown={handleKeyDown}>
        <div style={{ marginBottom: '1rem' }}>
          <Input
            ref={searchInputRef}
            label="Search"
            type="search"
            placeholder="Search library (Ctrl+K)..."
            value={query}
            onChange={(e) => setQuery(e.target.value)}
          />
        </div>

        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '0.75rem' }}>
          <button
            type="button"
            onClick={() => setShowFilters(!showFilters)}
            style={{
              background: 'none',
              border: 'none',
              color: 'var(--accent)',
              cursor: 'pointer',
              fontSize: '0.85rem',
              padding: 0,
            }}
          >
            {showFilters ? 'Hide filters ▲' : 'Show filters ▼'}
          </button>
          {results && results.length > 0 && (
            <span style={{ fontSize: '0.8rem', color: 'var(--color-text-muted)' }}>
              {results.length} results · Use ↑↓ and Enter to open
            </span>
          )}
        </div>

        {showFilters && (
          <div
            style={{
              padding: '0.75rem',
              borderRadius: '6px',
              background: 'var(--surface-2)',
              marginBottom: '1rem',
              display: 'flex',
              flexDirection: 'column',
              gap: '0.75rem',
            }}
          >
            <div style={{ display: 'grid', gridTemplateColumns: '2fr 1fr 1fr', gap: '0.5rem' }}>
              <Select
                label="Novel"
                value={novelFilter}
                onValueChange={setNovelFilter}
                options={novelOptions}
              />
              <Input
                label="Start Ch."
                type="number"
                placeholder="1"
                value={startChapter}
                onChange={(e) => setStartChapter(e.target.value)}
              />
              <Input
                label="End Ch."
                type="number"
                placeholder="100"
                value={endChapter}
                onChange={(e) => setEndChapter(e.target.value)}
              />
            </div>
            <div style={{ display: 'flex', gap: '1.5rem' }}>
              <Checkbox
                label="Summary only"
                checked={summaryOnly}
                onCheckedChange={setSummaryOnly}
                description="Search only AI-generated summaries"
              />
              <Checkbox
                label="Include notes & highlights"
                checked={includeAnnotations}
                onCheckedChange={setIncludeAnnotations}
                description="Search bookmarks, highlights and notes"
              />
            </div>
          </div>
        )}

        {body}
      </div>
    </Dialog>
  );
}
