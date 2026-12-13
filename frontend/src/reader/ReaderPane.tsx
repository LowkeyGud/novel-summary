/**
 * ReaderPane — one content pane of the reader (Summary or Original).
 *
 * Both render paths (rich sanitized summary HTML, plain scraped text) go
 * through ONE pipeline: the pane builds a pristine HTML snapshot with stable
 * paragraph anchors (data-p-idx), then the mark layer applies saved
 * highlights/notes + the TTS sentence onto it.
 *
 * Features:
 * - Stable position restore by paragraph anchor (survives font/theme/size changes)
 * - CSS multi-column paginated mode + continuous scroll mode
 * - Bionic reading mode (fixation point emphasis)
 * - Focus-line mode (gentle dimming of non-active paragraphs)
 * - Configurable e-reader tap zones (left 20% / right 20% / center 60%)
 * - Selection menu & Markdown-capable notes
 */

import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from 'react';
import type { ChapterContentResponse, ReaderAnnotation, SummaryResponse } from '../../../contracts/entities';
import { cx } from '../lib/cx';
import {
  applyInlineMarks,
  selectionOffsets,
  type InlineHighlight,
  type OffsetRange,
} from './highlightDom';
import { HIGHLIGHT_COLORS, type HighlightColorKey } from './readerSettings';
import { formatBionicHtml } from './bionicReading';
import { DictionaryPopover } from './DictionaryPopover';
import { consumeOverlayDismissTap, useOverlayManager } from './useOverlayManager';

export interface ReaderPaneProps {
  /** Chapter identity key — forces the mark layer to re-run per chapter. */
  chapterKey?: string;
  mode: 'summary' | 'original';
  active: boolean;
  loading: boolean;
  errorMessage: string | null;
  summary: SummaryResponse | null;
  content: ChapterContentResponse | null;
  /** Saved highlights + anchored notes for THIS pane/chapter. */
  annotations: ReaderAnnotation[];
  /** Sentence currently being read aloud (absolute char offsets). */
  ttsRange: OffsetRange | null;
  /** Typography (CSS custom properties computed by the shell). */
  paneStyle: React.CSSProperties;
  /** Continuous scrolling (default) or paginated columns. */
  readingMode: 'scroll' | 'paged';
  /** Whether a "next chapter" affordance is possible. */
  hasNext: boolean;
  /** Show the floating next-chapter button (one pane at a time). */
  showNextFloat: boolean;
  onProgress: (fraction: number) => void;
  onNextChapter: () => void;
  onHighlight: (start: number, end: number, color: HighlightColorKey, excerpt: string) => void;
  onAddNote: (start: number, end: number, excerpt: string) => void;
  onSaveNote: (annotation: ReaderAnnotation, note: string) => void;
  onListenFrom: (offset: number, mode: 'summary' | 'original') => void;
  /** Register this pane's scroll container (auto-scroll / restore targets). */
  registerScrollContainer: (el: HTMLElement | null) => void;
  /** Fraction to restore to once the content is laid out (null = don't). */
  restoreFraction: number | null;
  /** Optical zoom factor (1 = untouched) — mouse coords must be divided by it. */
  zoomScale?: number;
  /** Non-null while a reader-initiated re-summarize job is running. */
  refreshPhase?: string | null;
  /** Start (or retry) a single-chapter summarize from the empty state. */
  onRefreshSummary?: () => void;
  /** Bionic reading mode (bold fixation points). */
  bionicReading?: boolean;
  /** Focus line / paragraph mode (dim inactive text). */
  focusLine?: boolean;
  /** E-reader tap zones (left 20% / right 20% / center 60%). */
  tapZones?: boolean;
  /** Callback when center tap zone is triggered (toggle toolbar). */
  onToggleChrome?: () => void;
  novelId?: number;
  chapterIndex?: number;
}

interface SelectionMenuState {
  start: number;
  end: number;
  excerpt: string;
  /** Center of the selection, relative to `.reader-pane`. */
  x: number;
  /** Menu edge, relative to `.reader-pane`. */
  y: number;
  placement: 'above' | 'below';
}

/** Rough menu height, used to choose above/below before the first paint. */
const MENU_ESTIMATE_HEIGHT = 220;
const MENU_EDGE = 8;

/** Escape a plain-text run for safe embedding as HTML (no attributes here). */
function escapeHtml(text: string): string {
  return text
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');
}

/** Injects data-p-idx into HTML block tags. */
function addParagraphIndexes(html: string): string {
  let idx = 0;
  return html.replace(/<(p|h[1-6]|blockquote|li)(\s|>)/gi, (_match, tag, rest) => {
    const id = idx++;
    return `<${tag} data-p-idx="${id}" id="p-${id}"${rest === '>' ? '>' : ' '}`;
  });
}

/** Plain text → paragraph HTML with stable paragraph anchors and optional bionic reading. */
function plainTextToHtml(text: string, bionic = false): string {
  const normalized = text.replace(/\r\n?/g, '\n');
  const source = /\n\s*\n/.test(normalized)
    ? normalized
    : normalized.replace(/(^|[^\n])\n([^\n]|$)/g, '$1\n\n$2');

  let idx = 0;
  return source
    .split(/\n\s*\n/)
    .map((block) => block.replace(/\s+$/, '').trim())
    .filter((block) => block.length > 0)
    .map((block) => {
      const pId = idx++;
      const escaped = escapeHtml(block).replace(/\n/g, '<br />');
      const body = bionic ? formatBionicHtml(escaped) : escaped;
      return `<p data-p-idx="${pId}" id="p-${pId}">${body}</p>`;
    })
    .join('');
}

const PAGED_GAP = 48;

/** Live pane size for paged mode. */
function usePaneSize(
  scrollRef: React.RefObject<HTMLElement | null>,
  enabled: boolean,
): { width: number; height: number } {
  const [size, setSize] = useState({ width: 0, height: 0 });
  useEffect(() => {
    const el = scrollRef.current;
    if (el === null || !enabled) {
      setSize({ width: 0, height: 0 });
      return;
    }
    const update = () => setSize({ width: el.clientWidth, height: el.clientHeight });
    update();
    const observer = new ResizeObserver(update);
    observer.observe(el);
    return () => observer.disconnect();
  }, [scrollRef, enabled]);
  return size;
}

export function ReaderPane({
  chapterKey = '',
  mode,
  active,
  loading,
  errorMessage,
  summary,
  content,
  annotations,
  ttsRange,
  paneStyle,
  readingMode,
  hasNext,
  showNextFloat,
  onProgress,
  onNextChapter,
  onHighlight,
  onAddNote,
  onSaveNote,
  onListenFrom,
  registerScrollContainer,
  restoreFraction,
  refreshPhase = null,
  onRefreshSummary,
  bionicReading = false,
  focusLine = false,
  tapZones = true,
  onToggleChrome,
  novelId,
  chapterIndex,
}: ReaderPaneProps) {
  const overlayManager = useOverlayManager();
  const scrollRef = useRef<HTMLDivElement>(null);
  const contentRef = useRef<HTMLDivElement>(null);
  const menuRef = useRef<HTMLDivElement>(null);
  const rafRef = useRef<number | null>(null);
  const paneSize = usePaneSize(scrollRef, readingMode === 'paged');
  const restoreDoneRef = useRef(false);
  const [page, setPage] = useState(0);
  const [pageCount, setPageCount] = useState(1);
  const [menu, setMenu] = useState<SelectionMenuState | null>(null);
  const [noteEditorId, setNoteEditorId] = useState<number | null>(null);
  const [noteDraft, setNoteDraft] = useState('');
  const [dictionary, setDictionary] = useState<{
    word: string;
    anchor: { x: number; y: number };
  } | null>(null);

  // Active anchor paragraph index and ratio within that paragraph
  const activeAnchorRef = useRef<{ index: number; offset: number }>({ index: 0, offset: 0 });

  const plainText = useMemo(() => {
    if (mode === 'original') return content?.text ?? '';
    return summary?.summary_text ?? '';
  }, [mode, content, summary]);

  const richHtml = mode === 'summary' && summary?.summary_html?.trim() ? summary.summary_html : null;

  /** The pristine pane HTML with stable paragraph anchors. */
  const baseHtml = useMemo(() => {
    if (richHtml) {
      return addParagraphIndexes(richHtml);
    }
    return plainTextToHtml(plainText, bionicReading);
  }, [richHtml, plainText, bionicReading]);

  const empty = !loading && errorMessage === null && plainText.trim().length === 0;

  // --- marks (highlights + TTS sentence) -----------------------------------

  const inlineHighlights = useMemo<InlineHighlight[]>(
    () =>
      annotations
        .filter(
          (a) =>
            a.mode === mode &&
            (a.kind === 'highlight' || a.kind === 'note') &&
            a.start_offset !== null &&
            a.end_offset !== null,
        )
        .map((a) => ({
          id: a.id,
          kind: a.kind === 'note' ? 'note' : 'highlight',
          color: a.color ?? 'yellow',
          start: a.start_offset as number,
          end: a.end_offset as number,
        })),
    [annotations, mode],
  );

  useLayoutEffect(() => {
    const el = contentRef.current;
    if (el === null || loading || empty) return;
    applyInlineMarks(el, baseHtml, inlineHighlights, ttsRange);
  }, [baseHtml, inlineHighlights, ttsRange, loading, empty, mode, chapterKey]);

  // Scroll the TTS sentence into view when it changes (active pane only).
  useEffect(() => {
    if (!active || ttsRange === null) return;
    const el = contentRef.current;
    const scroller = scrollRef.current;
    if (el === null || scroller === null) return;
    const mark = el.querySelector('.tts-sentence');
    if (mark !== null) {
      const rect = mark.getBoundingClientRect();
      const viewRect = scroller.getBoundingClientRect();
      if (rect.top < viewRect.top + 48 || rect.bottom > viewRect.bottom - 48) {
        mark.scrollIntoView({ behavior: 'smooth', block: 'center' });
      }
    }
  }, [active, ttsRange]);

  // --- progress reporting & anchor tracking --------------------------------

  const measure = useCallback(() => {
    const el = scrollRef.current;
    const contentEl = contentRef.current;
    if (el === null || contentEl === null) return;

    // Track active paragraph anchor
    const paragraphs = contentEl.querySelectorAll<HTMLElement>('[data-p-idx]');
    if (paragraphs.length > 0) {
      const scrollerRect = el.getBoundingClientRect();
      for (let i = 0; i < paragraphs.length; i++) {
        const p = paragraphs[i];
        const rect = p.getBoundingClientRect();
        if (rect.bottom > scrollerRect.top + 10) {
          const idx = Number.parseInt(p.getAttribute('data-p-idx') ?? '0', 10);
          const scrolledPast = Math.max(0, scrollerRect.top - rect.top);
          const ratio = rect.height > 0 ? scrolledPast / rect.height : 0;
          activeAnchorRef.current = { index: idx, offset: ratio };

          // Persist anchor for rock-solid restore across sessions
          if (novelId !== undefined && chapterIndex !== undefined) {
            try {
              window.localStorage.setItem(
                `ns.reader.anchor.${novelId}.${chapterIndex}.${mode}`,
                JSON.stringify({ index: idx, offset: ratio }),
              );
            } catch {
              // best effort
            }
          }
          break;
        }
      }
    }

    if (readingMode === 'paged') {
      if (pageCount > 0) onProgress(Math.min(1, (page + 1) / pageCount));
      return;
    }
    const max = el.scrollHeight - el.clientHeight;
    const fraction = max > 0 ? el.scrollTop / max : 1;
    onProgress(Math.min(1, Math.max(0, fraction)));
  }, [onProgress, page, pageCount, readingMode, novelId, chapterIndex, mode]);

  const scheduleMeasure = useCallback(() => {
    if (rafRef.current !== null) return;
    rafRef.current = window.requestAnimationFrame(() => {
      rafRef.current = null;
      measure();
    });
  }, [measure]);

  useEffect(() => {
    const el = scrollRef.current;
    registerScrollContainer(el);
    return () => registerScrollContainer(null);
  }, [registerScrollContainer]);

  // Focus the pane that is being read
  useEffect(() => {
    if (!active) return;
    const el = scrollRef.current;
    if (el === null) return;
    if (document.activeElement !== el) {
      el.focus({ preventScroll: true });
    }
  }, [active, chapterKey]);

  useEffect(() => {
    const el = scrollRef.current;
    if (el === null) return;
    el.addEventListener('scroll', scheduleMeasure, { passive: true });
    window.addEventListener('resize', scheduleMeasure);
    return () => {
      el.removeEventListener('scroll', scheduleMeasure);
      window.removeEventListener('resize', scheduleMeasure);
      if (rafRef.current !== null) {
        window.cancelAnimationFrame(rafRef.current);
        rafRef.current = null;
      }
    };
  }, [scheduleMeasure]);

  // Report initial position once content is ready
  useEffect(() => {
    if (loading || empty) return;
    scheduleMeasure();
  }, [scheduleMeasure, loading, empty, baseHtml]);

  // Reset per-chapter state on chapter switch
  useEffect(() => {
    restoreDoneRef.current = false;
    setPage(0);
    setMenu(null);
    setNoteEditorId(null);
  }, [mode, summary?.summarized_at, content?.chapter_index]);

  // --- restore by paragraph anchor & position ------------------------------

  const restoreToParagraphAnchor = useCallback(
    (anchorIdx: number, anchorOffset: number) => {
      const el = scrollRef.current;
      const contentEl = contentRef.current;
      if (el === null || contentEl === null) return false;

      const target = contentEl.querySelector<HTMLElement>(`[data-p-idx="${anchorIdx}"]`);
      if (!target) return false;

      if (readingMode === 'paged') {
        const pageWidth = el.clientWidth + PAGED_GAP;
        const pageIndex = Math.max(0, Math.min(pageCount - 1, Math.floor(target.offsetLeft / pageWidth)));
        setPage(pageIndex);
        el.scrollTo({ left: pageIndex * pageWidth });
        return true;
      }

      el.scrollTop = target.offsetTop + anchorOffset * target.offsetHeight;
      return true;
    },
    [pageCount, readingMode],
  );

  const restoreToFraction = useCallback(
    (fraction: number) => {
      // First check stored paragraph anchor
      if (novelId !== undefined && chapterIndex !== undefined) {
        try {
          const raw = window.localStorage.getItem(`ns.reader.anchor.${novelId}.${chapterIndex}.${mode}`);
          if (raw) {
            const anchor = JSON.parse(raw);
            if (typeof anchor.index === 'number') {
              const ok = restoreToParagraphAnchor(anchor.index, anchor.offset ?? 0);
              if (ok) return;
            }
          }
        } catch {
          // fallback to fraction
        }
      }

      const el = scrollRef.current;
      if (el === null) return;
      if (readingMode === 'paged') {
        const target = Math.max(0, Math.min(pageCount - 1, Math.round(fraction * pageCount) - 1));
        setPage(target);
        el.scrollTo({ left: target * (el.clientWidth + PAGED_GAP) });
        return;
      }
      const max = el.scrollHeight - el.clientHeight;
      el.scrollTop = max > 0 ? fraction * max : 0;
    },
    [chapterIndex, mode, novelId, pageCount, readingMode, restoreToParagraphAnchor],
  );

  useEffect(() => {
    if (restoreDoneRef.current || loading || empty) return;
    if (restoreFraction === null) return;
    const timer = window.setTimeout(() => {
      restoreToFraction(restoreFraction);
      restoreDoneRef.current = true;
    }, 60);
    return () => window.clearTimeout(timer);
  }, [empty, loading, restoreFraction, restoreToFraction]);

  // STABLE POSITION PRESERVATION ON TYPOGRAPHY / THEME CHANGES:
  // When font size, font family, line height or margins change, re-align to the current paragraph anchor!
  useLayoutEffect(() => {
    if (!restoreDoneRef.current) return;
    const { index, offset } = activeAnchorRef.current;
    if (index > 0 || offset > 0) {
      restoreToParagraphAnchor(index, offset);
    }
  }, [paneStyle, restoreToParagraphAnchor]);

  // --- paged mode -----------------------------------------------------------

  const measurePages = useCallback(() => {
    if (readingMode !== 'paged') return;
    const el = contentRef.current;
    const scroller = scrollRef.current;
    if (el === null || scroller === null) return;
    const pageWidth = scroller.clientWidth + PAGED_GAP;
    const total = Math.max(1, Math.ceil((el.scrollWidth - PAGED_GAP) / pageWidth));
    setPageCount(total);
    setPage((prev) => Math.min(prev, total - 1));
  }, [readingMode]);

  useEffect(() => {
    measurePages();
  }, [measurePages, paneSize, baseHtml]);

  const goToPage = useCallback(
    (next: number) => {
      const clamped = Math.max(0, Math.min(pageCount - 1, next));
      setPage(clamped);
      const scroller = scrollRef.current;
      if (scroller === null) return;
      scroller.scrollTo({ left: clamped * (scroller.clientWidth + PAGED_GAP), behavior: 'smooth' });
      onProgress(Math.min(1, (clamped + 1) / pageCount));
    },
    [onProgress, pageCount],
  );

  // Keyboard page flips dispatched from the shell
  useEffect(() => {
    const scroller = scrollRef.current;
    if (scroller === null || readingMode !== 'paged') return;
    const onFlip = (event: CustomEvent<{ delta: number }>) => {
      goToPage(page + event.detail.delta);
    };
    scroller.addEventListener('reader:page-flip', onFlip as EventListener);
    return () => scroller.removeEventListener('reader:page-flip', onFlip as EventListener);
  }, [goToPage, page, readingMode]);

  // --- tap zones -----------------------------------------------------------

  const handlePointerDown = (event: React.PointerEvent<HTMLDivElement>) => {
    const scroller = event.currentTarget;
    if (document.activeElement !== scroller) scroller.focus({ preventScroll: true });
  };

  const handleScrollerClick = (event: React.MouseEvent<HTMLDivElement>) => {
    // A tap that just dismissed an overlay must not also flip the page.
    if (consumeOverlayDismissTap()) return;
    const selection = window.getSelection();
    if (selection && !selection.isCollapsed && selection.toString().trim().length > 0) return;
    const target = event.target as HTMLElement;
    if (
      target.closest(
        'button, a, mark.hl, .reader-note-editor, .reader-selection-menu, input, textarea',
      )
    ) {
      return;
    }
    if (!tapZones) return;

    const rect = event.currentTarget.getBoundingClientRect();
    const clickX = event.clientX - rect.left;
    const widthRatio = clickX / rect.width;

    if (widthRatio < 0.2) {
      // Left 20%: Page back or scroll up
      if (readingMode === 'paged') {
        goToPage(page - 1);
      } else {
        scrollRef.current?.scrollBy({ top: -scrollRef.current.clientHeight * 0.75, behavior: 'smooth' });
      }
    } else if (widthRatio > 0.8) {
      // Right 20%: Page forward or scroll down
      if (readingMode === 'paged') {
        goToPage(page + 1);
      } else {
        scrollRef.current?.scrollBy({ top: scrollRef.current.clientHeight * 0.75, behavior: 'smooth' });
      }
    } else {
      // Center 60%: Toggle chrome / toolbar
      onToggleChrome?.();
    }
  };

  // --- selection menu -------------------------------------------------------

  const handleSelectionEnd = useCallback(() => {
    const el = contentRef.current;
    if (el === null) return;
    const range = selectionOffsets(el);
    if (range === null) {
      setMenu(null);
      return;
    }
    const selection = window.getSelection();
    if (selection === null || selection.rangeCount === 0) return;
    const domRange = selection.getRangeAt(0);
    const rect = domRange.getBoundingClientRect();
    // The menu is a child of `.reader-pane`, measured against the PANE, so
    // the refresh banner / pager offsets are included automatically. The
    // rect is already in transformed space — an extra `/ zoomScale` pushed
    // the menu far from the selected text.
    const pane = el.closest<HTMLElement>('.reader-pane') ?? el;
    const paneRect = pane.getBoundingClientRect();
    const x = rect.left + rect.width / 2 - paneRect.left;
    const above = rect.top - paneRect.top - MENU_EDGE;
    const placement = above > MENU_ESTIMATE_HEIGHT ? 'above' : 'below';
    const y = placement === 'above' ? above : rect.bottom - paneRect.top + MENU_EDGE;
    setMenu({
      start: range.start,
      end: range.end,
      excerpt: selection.toString().trim(),
      x,
      y,
      placement,
    });
    overlayManager.openOverlay('highlight');
  }, [overlayManager]);

  /** Close the selection menu and its overlay slot together. */
  const closeMenu = useCallback(() => {
    setMenu(null);
    overlayManager.closeOverlay('highlight');
  }, [overlayManager]);

  /** Close the inline note editor and its overlay slot together. */
  const closeNoteEditor = useCallback(() => {
    setNoteEditorId(null);
    overlayManager.closeOverlay('note');
  }, [overlayManager]);

  /** Close the dictionary popover and its overlay slot together. */
  const closeDictionary = useCallback(() => {
    setDictionary(null);
    overlayManager.closeOverlay('dictionary');
  }, [overlayManager]);

  // Escape / outside-click close overlays inside the manager; mirror that
  // back into the local open state so the element unmounts.
  useEffect(() => {
    if (menu !== null && !overlayManager.isOpen('highlight')) setMenu(null);
    if (noteEditorId !== null && !overlayManager.isOpen('note')) setNoteEditorId(null);
    if (dictionary !== null && !overlayManager.isOpen('dictionary')) setDictionary(null);
  }, [menu, noteEditorId, dictionary, overlayManager.activeOverlay, overlayManager]);

  // Keep the menu fully inside the pane and never over the selected text.
  useLayoutEffect(() => {
    const el = menuRef.current;
    const pane = scrollRef.current?.closest<HTMLElement>('.reader-pane') ?? null;
    if (el === null || pane === null || menu === null) return;
    const half = el.offsetWidth / 2;
    const minX = half + MENU_EDGE;
    const maxX = Math.max(minX, pane.clientWidth - half - MENU_EDGE);
    const x = Math.min(Math.max(menu.x, minX), maxX);
    const maxY = Math.max(MENU_EDGE, pane.clientHeight - el.offsetHeight - MENU_EDGE);
    const y = menu.placement === 'below' ? Math.min(Math.max(menu.y, MENU_EDGE), maxY) : menu.y;
    if (x !== menu.x || y !== menu.y) setMenu({ ...menu, x, y });
  }, [menu]);

  // Click on anchored marks
  const handleContentClick = useCallback(
    (event: React.MouseEvent<HTMLDivElement>) => {
      const target = event.target as HTMLElement;
      // Marks carry `hl note`; `.reader-mark` never existed, so note clicks
      // were a silent no-op (annotations were unreachable).
      const mark = target.closest<HTMLElement>('mark.hl');
      if (mark === null) return;
      const rawId = mark.getAttribute('data-annotation-id');
      if (rawId === null) return;
      const id = Number.parseInt(rawId, 10);
      if (Number.isNaN(id)) return;
      const ann = annotations.find((a) => a.id === id);
      if (!ann) return;
      if (ann.kind === 'note') {
        setNoteEditorId(ann.id);
        setNoteDraft(ann.note ?? '');
        overlayManager.openOverlay('note');
      }
    },
    [annotations, overlayManager],
  );

  return (
    <div
      role="region"
      className={cx(
        'reader-pane',
        active && 'reader-pane--active',
        focusLine && 'reader-pane--focus-line',
      )}
      aria-label={mode === 'summary' ? 'Summary pane' : 'Original chapter pane'}
      style={paneStyle}
    >
      {refreshPhase !== null && (
        <div className="reader-pane__refresh" role="status" aria-live="polite">
          <span className="reader-pane__refresh-dot" aria-hidden />
          Re-summarizing — {refreshPhase}
        </div>
      )}
      <div
        ref={scrollRef}
        className={cx('reader-pane__scroller', readingMode === 'paged' && 'reader-pane__scroller--paged')}
        tabIndex={0}
        aria-label={mode === 'summary' ? 'Summary text' : 'Original chapter text'}
        onPointerDown={handlePointerDown}
        onClick={handleScrollerClick}
      >
        <div
          className={cx('reader__body', 'reader__rich-host')}
          style={
            readingMode === 'paged' && paneSize.width > 0 && paneSize.height > 0
              ? {
                  columnWidth: `${paneSize.width}px`,
                  columnGap: `${PAGED_GAP}px`,
                  height: `${paneSize.height}px`,
                }
              : undefined
          }
          onMouseUp={handleSelectionEnd}
          onClick={handleContentClick}
        >
          {loading && <div className="reader-pane__loading">Loading…</div>}
          {errorMessage !== null && (
            <div className="reader-pane__error" role="alert">
              {errorMessage}
            </div>
          )}
          {empty && (
            <div className="reader-pane__empty">
              {mode === 'summary' ? (
                <>
                  <p>No summary for this chapter yet.</p>
                  {onRefreshSummary !== undefined && (
                    <button
                      type="button"
                      className="btn btn--sm btn--primary"
                      onClick={onRefreshSummary}
                      disabled={refreshPhase !== null}
                    >
                      {refreshPhase === null ? 'Summarize this chapter' : 'Summarizing…'}
                    </button>
                  )}
                </>
              ) : (
                'The original text is not available for this chapter.'
              )}
            </div>
          )}
          {!loading && errorMessage === null && !empty && (
            <div ref={contentRef} className="reader__rich" />
          )}
        </div>
      </div>

      {readingMode === 'paged' && pageCount > 1 && (
        <div className="reader-pane__pager" aria-label="Page navigation">
          <button
            type="button"
            className="reader-pane__pager-btn"
            disabled={page === 0}
            onClick={() => goToPage(page - 1)}
            aria-label="Previous page"
          >
            ‹
          </button>
          <span className="reader-pane__page-indicator">
            {page + 1} / {pageCount}
          </span>
          <button
            type="button"
            className="reader-pane__pager-btn"
            disabled={page >= pageCount - 1}
            onClick={() => goToPage(page + 1)}
            aria-label="Next page"
          >
            ›
          </button>
        </div>
      )}

      {/* Floating next-chapter affordance */}
      {readingMode === 'scroll' && showNextFloat && hasNext && !loading && !empty && (
        <div className="reader-pane__next-float">
          <button type="button" className="reader-pane__next-btn" onClick={onNextChapter}>
            Next chapter →
          </button>
        </div>
      )}

      {/* Selection context menu */}
      {menu !== null && (
        <div
          ref={menuRef}
          className="reader-selection-menu"
          data-placement={menu.placement}
          style={{ left: `${menu.x}px`, top: `${menu.y}px` }}
          role="toolbar"
          aria-modal="true"
          aria-label="Selection actions"
          onMouseDown={(e) => e.stopPropagation()}
        >
          <div
            className="reader-selection-menu__swatches"
            role="group"
            aria-label="Highlight color"
          >
            {HIGHLIGHT_COLORS.map((c) => (
              <button
                key={c.value}
                type="button"
                className="reader-selection-menu__color"
                style={{ backgroundColor: c.swatch }}
                aria-label={`Highlight ${c.label.toLowerCase()}`}
                title={`Highlight in ${c.label}`}
                data-highlight-color={c.value}
                onClick={() => {
                  onHighlight(menu.start, menu.end, c.value, menu.excerpt);
                  window.getSelection()?.removeAllRanges();
                  closeMenu();
                }}
              />
            ))}
          </div>

          <div className="reader-selection-menu__divider" />

          <button
            type="button"
            className="reader-selection-menu__action"
            onClick={() => {
              onAddNote(menu.start, menu.end, menu.excerpt);
              closeMenu();
            }}
          >
            Note
          </button>

          <button
            type="button"
            className="reader-selection-menu__action"
            onClick={() => {
              void navigator.clipboard.writeText(menu.excerpt);
              closeMenu();
            }}
          >
            Copy
          </button>

          <button
            type="button"
            className="reader-selection-menu__action"
            onClick={() => {
              setDictionary({ word: menu.excerpt, anchor: { x: menu.x, y: menu.y } });
              overlayManager.openOverlay('dictionary');
              closeMenu();
            }}
          >
            Define
          </button>

<button
  type="button"
  className="reader-selection-menu__action"
  onClick={() => {
    onListenFrom(menu.start, mode);
    closeMenu();
  }}
>
  Listen
</button>
        </div>
      )}

      {/* Note editor popover — anchored card, not an in-flow flex child */}
      {noteEditorId !== null && (
        <div
          className="reader-note-editor"
          data-reader-overlay="note"
          role="dialog"
          aria-modal="true"
          aria-label="Edit note"
        >
          <div className="reader-note-editor__head">
            <strong>Note</strong>
            <button
              type="button"
              className="reader-note-editor__close"
              onClick={closeNoteEditor}
              aria-label="Close note editor"
            >
              ×
            </button>
          </div>
          <textarea
            value={noteDraft}
            onChange={(e) => setNoteDraft(e.target.value)}
            placeholder="Write a note (Markdown supported: **bold**, *italic*, lists)..."
            rows={4}
            autoFocus
          />
          <div className="reader-note-editor__actions">
            <button
              type="button"
              className="btn btn--sm btn--primary"
              onClick={() => {
                const ann = annotations.find((a) => a.id === noteEditorId);
                if (ann) onSaveNote(ann, noteDraft);
                closeNoteEditor();
              }}
            >
              Save
            </button>
            <button type="button" className="btn btn--sm btn--subtle" onClick={closeNoteEditor}>
              Cancel
            </button>
          </div>
        </div>
      )}

      {/* Dictionary popover — anchored beside the selected word */}
      {dictionary !== null && (
        <DictionaryPopover
          word={dictionary.word}
          anchor={dictionary.anchor}
          onDismiss={closeDictionary}
        />
      )}
    </div>
  );
}
