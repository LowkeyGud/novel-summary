import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import type { Chapter, NovelWithProgress, SummaryResponse } from '../../../contracts/entities';
import * as dataService from '../lib/dataService';
import { ApiError, apiErrorMessage } from '../lib/api';
import { useReaderShortcuts } from '../lib/shortcuts';
import { EmptyState } from '../components/EmptyState';
import { ErrorState } from '../components/ErrorState';
import { LoadingSkeleton } from '../components/LoadingSkeleton';
import { SummaryReader } from '../components/SummaryReader';
import { Tooltip } from '../components/Tooltip';
import {
  ChevronLeftIcon,
  ChevronRightIcon,
  MaximizeIcon,
  MinimizeIcon,
  XIcon,
} from '../components/icons';

export interface SummaryReaderPanelProps {
  novel: NovelWithProgress;
  chapters: Chapter[];
  /** Currently selected chapter index (may or may not have a summary). */
  chapterIndex: number;
  /** Enter the summary-only fullscreen right on mount (library Continue). */
  startFullscreen?: boolean;
  onClose: () => void;
  onNavigateChapter: (chapterIndex: number) => void;
}

type ReaderStatus = 'loading' | 'error' | 'empty' | 'ready';

const EMPTY_TITLE = 'No summaries yet — this chapter has not been summarized.';
const EMPTY_HINT =
  'A summarizing job must run first. Once a job covers this chapter, its summary appears here.';

/** Panel width persistence + drag-resize bounds (item 4). */
const READER_WIDTH_KEY = 'ns.reader.panel-width';
const READER_WIDTH_MIN = 300;
const READER_WIDTH_MAX = 1100;
const READER_WIDTH_DEFAULT = 380;

function loadReaderWidth(): number {
  try {
    const raw = window.localStorage.getItem(READER_WIDTH_KEY);
    if (raw === null) return READER_WIDTH_DEFAULT;
    const parsed = Number.parseInt(raw, 10);
    if (Number.isNaN(parsed)) return READER_WIDTH_DEFAULT;
    return Math.min(READER_WIDTH_MAX, Math.max(READER_WIDTH_MIN, parsed));
  } catch {
    return READER_WIDTH_DEFAULT;
  }
}

/**
 * Right collapsible panel hosting the SummaryReader.
 *
 * Fetches the summary for the current chapter (loading skeleton → ready /
 * empty "not summarized yet" → error with retry) and exposes prev/next
 * chapter navigation via buttons and ArrowLeft/ArrowRight (Esc closes).
 * The key handling is window-level (useReaderShortcuts) so it works no
 * matter which element holds focus, and it stays Esc-safe: while a dialog
 * is open the shortcut hook stands down and lets the dialog close first.
 *
 * The panel width is drag-resizable via the handle on its left edge
 * (persisted to localStorage; double-click resets) and the whole panel can
 * go summary-only fullscreen (header button, or automatically when opened
 * through the library Continue flow).
 */
export function SummaryReaderPanel({
  novel,
  chapters,
  chapterIndex,
  startFullscreen = false,
  onClose,
  onNavigateChapter,
}: SummaryReaderPanelProps) {
  const [collapsed, setCollapsed] = useState(false);
  const [summary, setSummary] = useState<SummaryResponse | null>(null);
  const [status, setStatus] = useState<ReaderStatus>('loading');
  const [errorMessage, setErrorMessage] = useState('');
  const [retryNonce, setRetryNonce] = useState(0);
  const [scrollProgress, setScrollProgress] = useState(0);
  /** Summary-only fullscreen: the panel element itself goes fullscreen so
   * nothing but the chapter text fills the screen. */
  const [fullscreen, setFullscreen] = useState(false);
  /** Draggable panel width in px (left-edge handle, item 4). */
  const [width, setWidth] = useState<number>(loadReaderWidth);
  /** True while the user is actively dragging the resize handle. */
  const [resizing, setResizing] = useState(false);

  const rootRef = useRef<HTMLDivElement>(null);
  const contentRef = useRef<HTMLDivElement>(null);
  const rafRef = useRef<number | null>(null);
  /** Guards the one-shot fullscreen request for the Continue flow. */
  const startFullscreenConsumed = useRef(!startFullscreen);

  // Sorted unique chapter indexes — navigation bounds (min/max of the list).
  const chapterIndexes = useMemo(
    () => Array.from(new Set(chapters.map((c) => c.chapter_index))).sort((a, b) => a - b),
    [chapters],
  );

  const prevIndex = useMemo(() => {
    const smaller = chapterIndexes.filter((index) => index < chapterIndex);
    return smaller.length > 0 ? smaller[smaller.length - 1] : null;
  }, [chapterIndexes, chapterIndex]);

  const nextIndex = useMemo(() => {
    const larger = chapterIndexes.find((index) => index > chapterIndex);
    return larger === undefined ? null : larger;
  }, [chapterIndexes, chapterIndex]);

  const chapterEntry = useMemo(
    () => chapters.find((c) => c.chapter_index === chapterIndex) ?? null,
    [chapters, chapterIndex],
  );

  const goToPrev = useCallback(() => {
    if (prevIndex !== null) onNavigateChapter(prevIndex);
  }, [prevIndex, onNavigateChapter]);

  const goToNext = useCallback(() => {
    if (nextIndex !== null) onNavigateChapter(nextIndex);
  }, [nextIndex, onNavigateChapter]);

  // Window-level keyboard navigation: ←/→ chapters, Esc closes. Guards
  // against text-entry targets and open dialogs live in the hook itself.
  useReaderShortcuts({
    onClose,
    onPrevChapter: goToPrev,
    onNextChapter: goToNext,
  });

  // Focus the panel when it opens or the chapter changes (screen-reader
  // announcement + visible focus start).
  useEffect(() => {
    rootRef.current?.focus();
  }, [chapterIndex, collapsed]);

  // Track browser fullscreen so the chrome can slim down (Esc exits too).
  useEffect(() => {
    function onFullscreenChange() {
      setFullscreen(document.fullscreenElement === rootRef.current);
    }
    document.addEventListener('fullscreenchange', onFullscreenChange);
    return () => document.removeEventListener('fullscreenchange', onFullscreenChange);
  }, []);

  async function toggleFullscreen() {
    try {
      if (document.fullscreenElement) {
        await document.exitFullscreen();
      } else {
        await rootRef.current?.requestFullscreen();
      }
    } catch {
      // Fullscreen unavailable (blocked/unsupported) — the panel still works.
    }
  }

  // Library "Continue" flow: enter the summary-only fullscreen right on
  // mount. The click's transient user activation usually still covers this
  // (the detail fetch resolves in milliseconds); when the browser refuses,
  // the panel simply opens docked instead.
  useEffect(() => {
    if (startFullscreenConsumed.current) return;
    startFullscreenConsumed.current = true;
    void rootRef.current?.requestFullscreen().catch(() => undefined);
  }, []);

  // Persist the panel width whenever the user finishes a drag.
  useEffect(() => {
    try {
      window.localStorage.setItem(READER_WIDTH_KEY, String(width));
    } catch {
      // Best-effort persistence; the session width still applies.
    }
  }, [width]);

  /** Drag-resize: track the pointer while the handle is held (item 4). */
  const onResizeStart = useCallback(
    (event: React.PointerEvent<HTMLDivElement>) => {
      if (event.button !== 0) return;
      event.preventDefault();
      const startX = event.clientX;
      const startWidth = width;
      const target = event.currentTarget;
      target.setPointerCapture(event.pointerId);
      setResizing(true);
      const onMove = (moveEvent: PointerEvent) => {
        // Dragging LEFT grows the panel (the handle sits on its left edge).
        const next = startWidth + (startX - moveEvent.clientX);
        setWidth(Math.min(READER_WIDTH_MAX, Math.max(READER_WIDTH_MIN, next)));
      };
      const onUp = () => {
        setResizing(false);
        target.removeEventListener('pointermove', onMove);
        target.removeEventListener('pointerup', onUp);
        target.removeEventListener('pointercancel', onUp);
      };
      target.addEventListener('pointermove', onMove);
      target.addEventListener('pointerup', onUp);
      target.addEventListener('pointercancel', onUp);
    },
    [width],
  );

  // Start each chapter at the top of the reader body (and reflect it in the
  // progress bar) — the scroll container would otherwise keep its scrollTop.
  useEffect(() => {
    const el = contentRef.current;
    if (el) el.scrollTop = 0;
    setScrollProgress(0);
  }, [chapterIndex, collapsed]);

  // rAF-throttled scroll-progress measurement of the reader body.
  const measure = useCallback(() => {
    const el = contentRef.current;
    if (!el) return;
    const max = el.scrollHeight - el.clientHeight;
    const percent = max > 0 ? (el.scrollTop / max) * 100 : 100;
    setScrollProgress(Math.min(100, Math.max(0, percent)));
  }, []);

  const scheduleMeasure = useCallback(() => {
    if (rafRef.current !== null) return;
    rafRef.current = window.requestAnimationFrame(() => {
      rafRef.current = null;
      measure();
    });
  }, [measure]);

  useEffect(() => {
    const el = contentRef.current;
    if (!el) return;
    el.addEventListener('scroll', scheduleMeasure, { passive: true });
    window.addEventListener('resize', scheduleMeasure);
    measure();
    return () => {
      el.removeEventListener('scroll', scheduleMeasure);
      window.removeEventListener('resize', scheduleMeasure);
      if (rafRef.current !== null) {
        window.cancelAnimationFrame(rafRef.current);
        rafRef.current = null;
      }
    };
  }, [scheduleMeasure, measure, chapterIndex, status, collapsed]);

  // Fetch the summary for the current chapter (re-runs on retry).
  useEffect(() => {
    let cancelled = false;
    setStatus('loading');
    setSummary(null);
    setScrollProgress(0);
    dataService
      .getSummary(novel.id, chapterIndex)
      .then((res) => {
        if (cancelled) return;
        setSummary(res);
        // Live API: an existing-but-unsummarized chapter returns 200 with "".
        setStatus(res.summary_text.trim().length === 0 ? 'empty' : 'ready');
      })
      .catch((err: unknown) => {
        if (cancelled) return;
        setSummary(null);
        // The contract only 404s unknown chapters. A 404 for a chapter that IS
        // in our list means "not summarized yet" (the mock service models it
        // this way) — treat it as the friendly empty state, not an error.
        if (err instanceof ApiError && err.status === 404 && chapterEntry !== null) {
          setStatus('empty');
          return;
        }
        setErrorMessage(apiErrorMessage(err));
        setStatus('error');
      });
    return () => {
      cancelled = true;
    };
  }, [novel.id, chapterIndex, chapterEntry, retryNonce]);

  const headerTitle = summary?.title ?? chapterEntry?.title ?? `Chapter ${chapterIndex}`;

  if (collapsed) {
    return (
      <div
        ref={rootRef}
        tabIndex={-1}
        className="app__reader app__reader--collapsed"
        aria-label="Summary reader panel (collapsed)"
      >
        <div
          className="reader-resize-handle"
          role="separator"
          aria-orientation="vertical"
          aria-label="Resize summary reader panel"
          onPointerDown={onResizeStart}
          onDoubleClick={() => setWidth(READER_WIDTH_DEFAULT)}
        />
        <div className="reader-spine">
          <Tooltip label="Expand reader" side="left">
            <button
              type="button"
              className="reader-spine__expand"
              onClick={() => setCollapsed(false)}
              aria-label="Expand summary reader"
            >
              <ChevronLeftIcon size={16} />
            </button>
          </Tooltip>
          <span className="reader-spine__label">Summary reader — {novel.title}</span>
        </div>
      </div>
    );
  }

  return (
    <div
      ref={rootRef}
      tabIndex={-1}
      className={`app__reader${fullscreen ? ' app__reader--fullscreen' : ''}${
        resizing ? ' app__reader--resizing' : ''
      }`}
      style={fullscreen ? undefined : { flexBasis: `${width}px` }}
      aria-label="Summary reader panel"
    >
      {!fullscreen && (
        <div
          className="reader-resize-handle"
          role="separator"
          aria-orientation="vertical"
          aria-label="Resize summary reader panel"
          title="Drag to resize — double-click to reset"
          onPointerDown={onResizeStart}
          onDoubleClick={() => setWidth(READER_WIDTH_DEFAULT)}
        />
      )}
      {status === 'ready' && (
        <div
          className="reader-progress"
          role="progressbar"
          aria-label="Reading progress"
          aria-valuemin={0}
          aria-valuemax={100}
          aria-valuenow={Math.round(scrollProgress)}
        >
          <div className="reader-progress__fill" style={{ width: `${scrollProgress}%` }} />
        </div>
      )}

      <header className="reader__header">
        <div className="reader__heading">
          <span className="reader__novel muted">
            {novel.title} · Chapter {chapterIndex}
          </span>
          <h2 className="reader__chapter" title={headerTitle}>
            {headerTitle}
          </h2>
        </div>
        <div className="reader__header-actions">
          {!fullscreen && (
            <Tooltip label="Collapse panel" side="left">
              <button
                type="button"
                onClick={() => setCollapsed(true)}
                aria-label="Collapse panel"
              >
                <ChevronRightIcon size={15} />
              </button>
            </Tooltip>
          )}
          <Tooltip label={fullscreen ? 'Exit full screen' : 'Full screen — summary only'} side="left">
            <button
              type="button"
              onClick={() => void toggleFullscreen()}
              aria-label={fullscreen ? 'Exit full screen' : 'Enter full screen'}
            >
              {fullscreen ? <MinimizeIcon size={15} /> : <MaximizeIcon size={15} />}
            </button>
          </Tooltip>
          <Tooltip label="Close reader" side="left">
            <button type="button" onClick={onClose} aria-label="Close panel">
              <XIcon size={15} />
            </button>
          </Tooltip>
        </div>
      </header>

      <div ref={contentRef} className="reader__content">
        {status === 'loading' && <LoadingSkeleton variant="reader" lines={8} />}
        {status === 'error' && (
          <ErrorState
            message={errorMessage || 'Could not load this summary.'}
            onRetry={() => setRetryNonce((n) => n + 1)}
          />
        )}
        {status === 'empty' && <EmptyState title={EMPTY_TITLE} hint={EMPTY_HINT} />}
        {status === 'ready' && summary && (
          <SummaryReader
            novelTitle={novel.title}
            chapterTitle={summary.title ?? chapterEntry?.title ?? `Chapter ${chapterIndex}`}
            chapterIndex={chapterIndex}
            summaryText={summary.summary_text}
            summaryHtml={summary.summary_html}
            summarizedAt={summary.summarized_at}
            hasPrev={prevIndex !== null}
            hasNext={nextIndex !== null}
            onPrev={goToPrev}
            onNext={goToNext}
          />
        )}
      </div>
    </div>
  );
}
