/**
 * ReaderView — the reader shell (v3): everything the reader feature list
 * asks for, wired around the panes.
 *
 * - View modes: Summary | Original | Split (adjustable split ratio,
 *   synchronized chapter navigation — both panes always show the same
 *   chapter, each keeping its own reading position).
 * - Advanced experience: scrolling + paginated layouts, fullscreen
 *   distraction-free mode, light/dark/sepia/custom themes, typography
 *   (fonts, size, spacing, margins, column width), top/bottom/hidden
 *   toolbar (zen).
 * - TTS: Web Speech voices (local, no cloud), speed + voice choice,
 *   sentence highlighting in the pane, auto chapter transitions, sleep
 *   timer, background playback (keeps reading while you scroll/navigate).
 * - Intelligent progress: per-novel/per-chapter/per-mode positions stored
 *   in the sidecar (debounced saves), restore on open, next-chapter affordance.
 * - Annotations: bookmarks (toolbar / B), highlights (selection menu),
 *   notes (selection or click an anchored highlight), collection drawer.
 * - Productivity: configurable keyboard shortcuts, quick chapter search,
 *   auto-scroll with speed control, dictionary lookup, reading-time
 *   estimates + progress indicators.
 */

import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type CSSProperties,
} from 'react';
import './reader-tokens.css';
import {
  loadCanonicalPosition,
  mapPositionToPane,
  saveCanonicalPosition,
  type CanonicalPosition,
} from './readingPosition';
import type {
  Chapter,
  NovelWithProgress,
  ReaderAnnotation,
  SummaryResponse,
  ChapterContentResponse,
} from '../../../contracts/entities';
import * as dataService from '../lib/dataService';
import { ApiError, apiErrorMessage } from '../lib/api';
import { isModalOpen, isTextEntryTarget } from '../lib/shortcuts';
import { Tooltip } from '../components/Tooltip';
import { useToast } from '../components/Toast';
import { cx } from '../lib/cx';
import * as DropdownMenu from '@radix-ui/react-dropdown-menu';
import {
  ArrowLeftRight,
  BarChart3,
  Bookmark,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  Highlighter,
  Keyboard,
  List,
  Maximize,
  Maximize2,
  Minimize2,
  MoreHorizontal,
  MoveVertical,
  PanelLeft,
  Pause,
  Play,
  RefreshCw,
  SkipBack,
  SkipForward,
  Square,
  X,
} from 'lucide-react';
import { ReaderPane } from './ReaderPane';
import { useOverlayManager } from './useOverlayManager';
import { ReaderSettingsPanel } from './ReaderSettingsPanel';
import { ReaderTocDrawer } from './ReaderTocDrawer';
import { AnnotationsDrawer } from './AnnotationsDrawer';
import { usePinchZoom } from './usePinchZoom';
import { useTTS } from './useTTS';
import { useAutoScroll } from './useAutoScroll';
import {
  splitSentencesFromChunks,
  estimateReadingTime,
  countWords,
  type SentenceSegment,
} from './textUtils';
import { collectTextChunks, type TextChunk } from './highlightDom';
import {
  loadReaderSettings,
  saveReaderSettings,
  loadNovelOverrides,
  saveNovelOverrides,
  bindingMatches,
  type HighlightColorKey,
  type ReaderSettings,
  type ViewMode,
} from './readerSettings';
import { ReadingStatsDialog } from './ReadingStatsDialog';
import { recordReadingSeconds, recordChapterCompleted } from './readingStats';

export interface ReaderViewProps {
  novel: NovelWithProgress;
  chapters: Chapter[];
  /** Currently selected chapter index. */
  chapterIndex: number;
  /**
   * App-level layout: `immersive` = the reader owns the whole window (the app
   * hides the sidebar/main), `dock` = the resizable right-hand panel.
   * OS fullscreen stays available on click — a mount-time requestFullscreen()
   * is silently rejected by Chromium (no user activation).
   */
  mode: 'immersive' | 'dock';
  onToggleMode: () => void;
  onClose: () => void;
  onNavigateChapter: (chapterIndex: number) => void;
  /** Refresh the novel (counts/status) after a chapter re-summarize. */
  onNovelChanged?: () => void;
}

const SPLIT_RATIO_KEY = 'ns.reader.split-ratio';
const SPLIT_RATIO_MIN = 0.25;
const SPLIT_RATIO_MAX = 0.75;

const DOCK_WIDTH_KEY = 'ns.reader.dock-width';
const DOCK_WIDTH_MIN = 340;
const DOCK_WIDTH_MAX = 1200;
const DOCK_WIDTH_DEFAULT = 620;

function loadDockWidth(): number {
  try {
    const raw = window.localStorage.getItem(DOCK_WIDTH_KEY);
    if (raw === null) return DOCK_WIDTH_DEFAULT;
    const parsed = Number.parseInt(raw, 10);
    if (Number.isNaN(parsed)) return DOCK_WIDTH_DEFAULT;
    return Math.min(DOCK_WIDTH_MAX, Math.max(DOCK_WIDTH_MIN, parsed));
  } catch {
    return DOCK_WIDTH_DEFAULT;
  }
}

function loadSplitRatio(): number {
  try {
    const raw = window.localStorage.getItem(SPLIT_RATIO_KEY);
    const parsed = raw === null ? NaN : Number.parseFloat(raw);
    if (Number.isNaN(parsed)) return 0.5;
    return Math.min(SPLIT_RATIO_MAX, Math.max(SPLIT_RATIO_MIN, parsed));
  } catch {
    return 0.5;
  }
}

interface PaneState<T> {
  data: T | null;
  status: 'loading' | 'ready' | 'empty' | 'error';
  error: string | null;
}

export function ReaderView({
  novel,
  chapters,
  chapterIndex,
  mode,
  onToggleMode,
  onClose,
  onNavigateChapter,
  onNovelChanged,
}: ReaderViewProps) {
  const { toast } = useToast();

  // --- settings -----------------------------------------------------------
  const [settings, setSettings] = useState<ReaderSettings>(loadReaderSettings);
  const overlayManager = useOverlayManager();
  const settingsOpen = overlayManager.isOpen('settings');
  /** Section the settings panel should show when it next opens. */
  const [settingsTab, setSettingsTab] = useState<'keys' | undefined>(undefined);
  const openSettingsOn = useCallback(
    (tab?: 'keys') => {
      setSettingsTab(tab);
      overlayManager.openOverlay('settings');
    },
    [overlayManager],
  );
  const setSettingsOpen = useCallback(
    (open: boolean | ((prev: boolean) => boolean)) => {
      const next = typeof open === 'function' ? open(overlayManager.isOpen('settings')) : open;
      if (next) openSettingsOn();
      else overlayManager.closeOverlay();
    },
    [openSettingsOn, overlayManager],
  );
  const [viewMode, setViewMode] = useState<ViewMode>('summary');
  const [splitRatio, setSplitRatio] = useState<number>(loadSplitRatio);
  const [fullscreen, setFullscreen] = useState(false);
  const [dockWidth, setDockWidth] = useState<number>(loadDockWidth);
  const [resizing, setResizing] = useState(false);
  const [zenReveal, setZenReveal] = useState(false);
  const drawerOpen = overlayManager.isOpen('annotations');
  const setDrawerOpen = useCallback(
    (open: boolean | ((prev: boolean) => boolean)) => {
      const next = typeof open === 'function' ? open(overlayManager.isOpen('annotations')) : open;
      if (next) overlayManager.openOverlay('annotations');
      else overlayManager.closeOverlay();
    },
    [overlayManager],
  );
  const statsOpen = overlayManager.isOpen('stats');
  const setStatsOpen = useCallback(
    (open: boolean | ((prev: boolean) => boolean)) => {
      const next = typeof open === 'function' ? open(overlayManager.isOpen('stats')) : open;
      if (next) overlayManager.openOverlay('stats');
      else overlayManager.closeOverlay();
    },
    [overlayManager],
  );
  const [hasNovelOverride, setHasNovelOverride] = useState(false);
  const [chromeRevealed, setChromeRevealed] = useState(true);
  const hideChromeTimerRef = useRef<number | null>(null);
  const isSyncingRef = useRef(false);

  // --- table of contents (persisted pin, click/keyboard only) --------------
  const [tocPinned, setTocPinned] = useState<boolean>(() => {
    try {
      return window.localStorage.getItem('reader.tocPinned') === '1';
    } catch {
      return false;
    }
  });
  const toggleTocPinned = useCallback(() => {
    setTocPinned((prev) => {
      const next = !prev;
      try {
        window.localStorage.setItem('reader.tocPinned', next ? '1' : '0');
      } catch {
        // ignore storage errors
      }
      if (!next) {
        overlayManager.closeOverlay();
      }
      return next;
    });
  }, [overlayManager]);

  // --- chapter refresh (re-summarize in place) -----------------------------
  const [refreshPhase, setRefreshPhase] = useState<string | null>(null);
  const refreshJobRef = useRef<number | null>(null);
  const refreshPoll = useRef<number | null>(null);
  /** Bumped to force the summary fetch effect to re-run after a refresh. */
  const [summaryNonce, setSummaryNonce] = useState(0);

  // --- chapter data ---------------------------------------------------------
  const [summary, setSummary] = useState<PaneState<SummaryResponse>>({
    data: null,
    status: 'loading',
    error: null,
  });
  const [content, setContent] = useState<PaneState<ChapterContentResponse>>({
    data: null,
    status: 'loading',
    error: null,
  });

  // --- annotations ----------------------------------------------------------
  const [chapterAnnotations, setChapterAnnotations] = useState<ReaderAnnotation[]>([]);
  const [allAnnotations, setAllAnnotations] = useState<ReaderAnnotation[]>([]);

  // --- progress ---------------------------------------------------------------

  const [restoreFractions, setRestoreFractions] = useState<{ summary: number | null; original: number | null }>({
    summary: null,
    original: null,
  });
  /** Live fractions (per pane) — drives the status bar and the saves. */
  const fractionsRef = useRef<{ summary: number; original: number }>({ summary: 0, original: 0 });
  const [paneFractions, setPaneFractions] = useState<{ summary: number; original: number }>({
    summary: 0,
    original: 0,
  });
  const saveTimers = useRef<Record<string, number>>({});

  // --- pane plumbing -----------------------------------------------------------
  const rootRef = useRef<HTMLDivElement>(null);

  /**
   * Shell width: a pinned TOC pushes the panes only when the dock is wide
   * enough for a real column; below 640px it falls back to an overlay (a
   * 288px column would leave <352px of reading width).
   */
  const [shellWidth, setShellWidth] = useState(0);
  useEffect(() => {
    const el = rootRef.current;
    if (el === null) return;
    setShellWidth(el.clientWidth);
    if (typeof ResizeObserver === 'undefined') return;
    const observer = new ResizeObserver((entries) => {
      const width = entries[0]?.contentRect.width;
      if (typeof width === 'number') setShellWidth(width);
    });
    observer.observe(el);
    return () => observer.disconnect();
  }, []);
  const tocPushed = tocPinned && shellWidth >= 640;
  /** Width budget for keyboard/resize helpers that need a numeric bound. */
  const splitPercent = Math.round(splitRatio * 100);
  const summaryScrollRef = useRef<HTMLElement | null>(null);
  const originalScrollRef = useRef<HTMLElement | null>(null);
  /** Rendered pane text + hard-break chunks, captured from `.reader__rich`
   * (same anchor space as selectionOffsets). */
  const [paneTexts, setPaneTexts] = useState<{
    summary: { text: string; chunks: TextChunk[] };
    original: { text: string; chunks: TextChunk[] };
  }>({
    summary: { text: '', chunks: [] },
    original: { text: '', chunks: [] },
  });
  /** Bumped on every successful pane capture; guards stale deferred actions. */
  const captureEpochRef = useRef<{ summary: number; original: number }>({
    summary: 0,
    original: 0,
  });
  /** Set when "Listen" targets the non-active pane; consumed after that pane
   * is captured. Cleared on manual navigation so it cannot fire stale. */
  const pendingListenRef = useRef<{
    offset: number;
    mode: 'summary' | 'original';
    epoch: number;
  } | null>(null);
  /** Set by end-of-text auto-advance; consumed once the next chapter's text
   * is captured. Cleared by every manual navigation. */
  const resumeAfterChapter = useRef(false);

  // Sorted chapter indexes — navigation bounds.
  const chapterIndexes = useMemo(
    () => Array.from(new Set(chapters.map((c) => c.chapter_index))).sort((a, b) => a - b),
    [chapters],
  );
  const prevIndex = useMemo(() => {
    const smaller = chapterIndexes.filter((i) => i < chapterIndex);
    return smaller.length > 0 ? smaller[smaller.length - 1] : null;
  }, [chapterIndexes, chapterIndex]);
  const nextIndex = useMemo(() => {
    const larger = chapterIndexes.find((i) => i > chapterIndex);
    return larger === undefined ? null : larger;
  }, [chapterIndexes, chapterIndex]);
  const chapterEntry = useMemo(
    () => chapters.find((c) => c.chapter_index === chapterIndex) ?? null,
    [chapters, chapterIndex],
  );

  /** Manual chapter navigation — cancels a pending auto-advance resume and
   * any deferred listen so they cannot fire on the wrong chapter. */
  const navigateChapter = useCallback(
    (index: number) => {
      resumeAfterChapter.current = false;
      pendingListenRef.current = null;
      onNavigateChapter(index);
    },
    [onNavigateChapter],
  );
  const goToPrev = useCallback(() => {
    if (prevIndex !== null) navigateChapter(prevIndex);
  }, [navigateChapter, prevIndex]);
  const goToNext = useCallback(() => {
    recordChapterCompleted(novel.id, chapterIndex);
    if (nextIndex !== null) navigateChapter(nextIndex);
  }, [chapterIndex, navigateChapter, nextIndex, novel.id]);

  // --- settings persistence -----------------------------------------------------
  useEffect(() => {
    const overrides = loadNovelOverrides(novel.id);
    if (overrides) {
      setHasNovelOverride(true);
      setSettings((prev) => ({ ...prev, ...overrides }));
    } else {
      setHasNovelOverride(false);
      setSettings(loadReaderSettings());
    }
  }, [novel.id]);

  const updateSettings = useCallback(
    (patch: Partial<ReaderSettings>) => {
      setSettings((prev) => {
        const next = { ...prev, ...patch };
        saveReaderSettings(next);
        if (hasNovelOverride) {
          saveNovelOverrides(novel.id, next);
        }
        return next;
      });
    },
    [hasNovelOverride, novel.id],
  );

  const handleToggleNovelOverride = useCallback(
    (enable: boolean) => {
      if (enable) {
        saveNovelOverrides(novel.id, settings);
        setHasNovelOverride(true);
      } else {
        saveNovelOverrides(novel.id, null);
        setHasNovelOverride(false);
        setSettings(loadReaderSettings());
      }
    },
    [novel.id, settings],
  );

  useEffect(() => {
    try {
      window.localStorage.setItem(SPLIT_RATIO_KEY, String(splitRatio));
    } catch {
      // Best-effort.
    }
  }, [splitRatio]);

  useEffect(() => {
    try {
      window.localStorage.setItem(DOCK_WIDTH_KEY, String(dockWidth));
    } catch {
      // Best-effort.
    }
  }, [dockWidth]);

  const startDockResize = useCallback(
    (event: React.PointerEvent<HTMLDivElement>) => {
      if (event.button !== 0) return;
      event.preventDefault();
      const startX = event.clientX;
      const startWidth = dockWidth;
      const target = event.currentTarget;
      target.setPointerCapture(event.pointerId);
      setResizing(true);
      const onMove = (moveEvent: PointerEvent) => {
        const next = startWidth + (startX - moveEvent.clientX);
        setDockWidth(Math.min(DOCK_WIDTH_MAX, Math.max(DOCK_WIDTH_MIN, next)));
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
    [dockWidth],
  );

  // --- fullscreen ---------------------------------------------------------------

  useEffect(() => {
    function onFullscreenChange() {
      setFullscreen(document.fullscreenElement === rootRef.current);
    }
    document.addEventListener('fullscreenchange', onFullscreenChange);
    return () => document.removeEventListener('fullscreenchange', onFullscreenChange);
  }, []);

  async function toggleFullscreen() {
    try {
      if (document.fullscreenElement) await document.exitFullscreen();
      else await rootRef.current?.requestFullscreen();
    } catch {
      // Fullscreen unavailable — the reader still works windowed.
    }
  }

  // --- data loading ------------------------------------------------------------

  useEffect(() => {
    let cancelled = false;
    setSummary({ data: null, status: 'loading', error: null });
    dataService
      .getSummary(novel.id, chapterIndex)
      .then((res) => {
        if (cancelled) return;
        setSummary({
          data: res,
          status: res.summary_text.trim().length === 0 ? 'empty' : 'ready',
          error: null,
        });
      })
      .catch((err: unknown) => {
        if (cancelled) return;
        // 404 for a chapter that exists = not summarized yet (friendly empty).
        if (err instanceof ApiError && err.status === 404 && chapterEntry !== null) {
          setSummary({ data: null, status: 'empty', error: null });
          return;
        }
        setSummary({ data: null, status: 'error', error: apiErrorMessage(err) });
      });
    return () => {
      cancelled = true;
    };
  }, [novel.id, chapterIndex, chapterEntry, summaryNonce]);

  useEffect(() => {
    let cancelled = false;
    setContent({ data: null, status: 'loading', error: null });
    dataService
      .getChapterContent(novel.id, chapterIndex)
      .then((res) => {
        if (cancelled) return;
        setContent({ data: res, status: res.text.trim().length === 0 ? 'empty' : 'ready', error: null });
      })
      .catch((err: unknown) => {
        if (cancelled) return;
        if (err instanceof ApiError && err.status === 404) {
          setContent({ data: null, status: 'empty', error: null });
          return;
        }
        setContent({ data: null, status: 'error', error: apiErrorMessage(err) });
      });
    return () => {
      cancelled = true;
    };
  }, [novel.id, chapterIndex]);

  // --- progress: load once, save debounced -----------------------------------

  useEffect(() => {
    let cancelled = false;
    dataService
      .getReadingProgress(novel.id)
      .then((res) => {
        if (cancelled) return;
        // Restore the CURRENT chapter's stored positions per pane.
        const forChapter = res.positions.filter((p) => p.chapter_index === chapterIndex);
        setRestoreFractions({
          summary: forChapter.find((p) => p.reading_mode === 'summary')?.position ?? null,
          original: forChapter.find((p) => p.reading_mode === 'original')?.position ?? null,
        });
      })
      .catch(() => undefined); // progress is optional
    return () => {
      cancelled = true;
    };
  }, [novel.id, chapterIndex]);

  const canonicalPosRef = useRef<CanonicalPosition | null>(
    loadCanonicalPosition(novel.id, chapterIndex),
  );

  useEffect(() => {
    canonicalPosRef.current = loadCanonicalPosition(novel.id, chapterIndex);
  }, [novel.id, chapterIndex]);

  useLayoutEffect(() => {
    const canonical = canonicalPosRef.current;
    if (!canonical) return;
    const targets: Array<'summary' | 'original'> =
      viewMode === 'split' ? ['summary', 'original'] : [viewMode];
    for (const target of targets) {
      const scroller =
        target === 'summary' ? summaryScrollRef.current : originalScrollRef.current;
      if (!scroller) continue;
      const srcScroller =
        canonical.sourcePane === 'summary'
          ? summaryScrollRef.current
          : originalScrollRef.current;
      const srcCount = srcScroller?.querySelectorAll('p[data-p-idx]').length ?? 0;
      const dstParas = scroller.querySelectorAll('p[data-p-idx]');
      const mapped = mapPositionToPane(canonical, target, srcCount, dstParas.length);
      const targetPara = dstParas[mapped.paragraphIdx] as HTMLElement | undefined;
      if (targetPara && targetPara.offsetTop > 0) {
        scroller.scrollTop = targetPara.offsetTop;
      } else {
        const maxScroll = scroller.scrollHeight - scroller.clientHeight;
        if (maxScroll > 0) {
          scroller.scrollTop = mapped.fraction * maxScroll;
        }
      }
    }
  }, [viewMode, chapterIndex, settings.fontSize, settings.lineHeight, settings.theme]);
  const handlePaneProgress = useCallback(
    (mode: 'summary' | 'original', fraction: number) => {
      fractionsRef.current[mode] = fraction;
      const scroller =
        mode === 'summary' ? summaryScrollRef.current : originalScrollRef.current;
      const paraCount = scroller?.querySelectorAll('p[data-p-idx]').length ?? 0;
      const paragraphIdx =
        paraCount > 1 ? Math.round(fraction * (paraCount - 1)) : 0;
      const nextCanonical: CanonicalPosition = {
        chapterId: chapterIndex,
        paragraphIdx,
        charOffset: 0,
        fraction,
        sourcePane: mode,
        ts: Date.now(),
      };
      canonicalPosRef.current = nextCanonical;
      saveCanonicalPosition(novel.id, chapterIndex, nextCanonical);
      setPaneFractions((prev) =>
        Math.abs(prev[mode] - fraction) < 0.005 ? prev : { ...prev, [mode]: fraction },
      );

      // Synchronized scroll between summary and original panes when enabled in split view
      if (viewMode === 'split' && settings.syncScroll && !isSyncingRef.current) {
        const targetScroller = mode === 'summary' ? originalScrollRef.current : summaryScrollRef.current;
        if (targetScroller) {
          isSyncingRef.current = true;
          const targetMax = targetScroller.scrollHeight - targetScroller.clientHeight;
          if (targetMax > 0) {
            targetScroller.scrollTop = fraction * targetMax;
          }
          window.requestAnimationFrame(() => {
            isSyncingRef.current = false;
          });
        }
      }

      // Debounced per-(chapter, mode) save — the position survives restarts.
      const key = `${mode}`;
      const existing = saveTimers.current[key];
      if (existing !== undefined) window.clearTimeout(existing);
      saveTimers.current[key] = window.setTimeout(() => {
        saveTimers.current[key] = 0;
        void dataService
          .putReadingProgress(novel.id, {
            chapter_index: chapterIndex,
            position: fraction,
            reading_mode: mode,
          })
          .catch(() => undefined); // progress is best-effort
      }, 700);
    },
    [chapterIndex, novel.id, settings.syncScroll, viewMode],
  );

  // --- annotations -------------------------------------------------------------

  const refreshAnnotations = useCallback(() => {
    dataService
      .listReaderAnnotations(novel.id)
      .then((res) => {
        setAllAnnotations(res.annotations);
        setChapterAnnotations(res.annotations.filter((a) => a.chapter_index === chapterIndex));
      })
      .catch(() => undefined); // annotations are optional
  }, [novel.id, chapterIndex]);

  useEffect(() => {
    refreshAnnotations();
  }, [refreshAnnotations]);

  function handleHighlight(start: number, end: number, color: HighlightColorKey, excerpt: string) {
    void dataService
      .createReaderAnnotation({
        novel_id: novel.id,
        chapter_index: chapterIndex,
        kind: 'highlight',
        mode: activeMode,
        color,
        start_offset: start,
        end_offset: end,
        excerpt,
      })
      .then(() => refreshAnnotations())
      .catch((err) => toast({ variant: 'error', title: 'Highlight failed', description: apiErrorMessage(err) }));
  }

  function handleAddNote(start: number, end: number, excerpt: string) {
    void dataService
      .createReaderAnnotation({
        novel_id: novel.id,
        chapter_index: chapterIndex,
        kind: 'note',
        mode: activeMode,
        start_offset: start,
        end_offset: end,
        excerpt,
        note: '',
      })
      .then(() => refreshAnnotations())
      .catch((err) => toast({ variant: 'error', title: 'Note failed', description: apiErrorMessage(err) }));
  }

  function handleSaveNote(annotation: ReaderAnnotation, note: string) {
    void dataService
      .updateReaderAnnotation(annotation.id, { note })
      .then(() => refreshAnnotations())
      .catch((err) => toast({ variant: 'error', title: 'Save failed', description: apiErrorMessage(err) }));
  }

  /** Bookmark toggle: create at this position, or remove the one already here. */
  function handleBookmark() {
    const existing = bookmarkAtCurrent;
    if (existing !== null) {
      void dataService
        .deleteReaderAnnotation(existing.id)
        .then(() => {
          refreshAnnotations();
          toast({ variant: 'info', title: 'Bookmark removed', description: 'The saved position was removed.' });
        })
        .catch((err) => toast({ variant: 'error', title: 'Bookmark failed', description: apiErrorMessage(err) }));
      return;
    }
    const fraction = fractionsRef.current[activeMode] ?? 0;
    void dataService
      .createReaderAnnotation({
        novel_id: novel.id,
        chapter_index: chapterIndex,
        kind: 'bookmark',
        mode: activeMode,
        position: fraction,
      })
      .then(() => {
        refreshAnnotations();
        toast({
          variant: 'success',
          title: 'Bookmarked',
          description: `Chapter ${chapterIndex} (${activeMode} pane) at ${Math.round(fraction * 100)}%.`,
        });
      })
      .catch((err) => toast({ variant: 'error', title: 'Bookmark failed', description: apiErrorMessage(err) }));
  }

  /** Jump to an annotation from the collection: chapter + pane + position. */
  function navigateToAnnotation(annotation: ReaderAnnotation) {
    setDrawerOpen(false);
    if (annotation.mode === 'original' && viewMode === 'summary') setViewMode('split');
    if (annotation.mode === 'summary' && viewMode === 'original') setViewMode('split');
    if (annotation.chapter_index !== chapterIndex) {
      navigateChapter(annotation.chapter_index);
    }
    // Restore the exact position and trigger pulse animation
    const fraction =
      annotation.kind === 'bookmark' ? annotation.position : annotation.start_offset !== null ? null : null;
    if (fraction !== null) {
      setRestoreFractions((prev) => ({ ...prev, [annotation.mode]: fraction }));
    }

    window.setTimeout(() => {
      const scroller =
        annotation.mode === 'summary' ? summaryScrollRef.current : originalScrollRef.current;
      if (!scroller) return;
      if (annotation.start_offset !== null) {
        const mark = scroller.querySelector(`[data-annotation-id="${annotation.id}"]`);
        if (mark) {
          mark.scrollIntoView({ behavior: 'smooth', block: 'center' });
          mark.classList.add('reader-paragraph--pulse');
          window.setTimeout(() => mark.classList.remove('reader-paragraph--pulse'), 2000);
          return;
        }
      }
      if (annotation.position > 0) {
        scroller.scrollTop = annotation.position * (scroller.scrollHeight - scroller.clientHeight);
      }
    }, 150);
  }

  // --- TTS ---------------------------------------------------------------------

  const activeMode: 'summary' | 'original' =
    viewMode === 'original' ? 'original' : 'summary';
  const activePaneChunks = paneTexts[activeMode].chunks;

  /**
   * A bookmark exactly here (same chapter/pane/position). Used as the toggle
   * pressed state and to stop duplicate bookmarks piling up at one spot.
   */
  const bookmarkAtCurrent = useMemo(() => {
    const fraction = paneFractions[activeMode] ?? 0;
    return chapterAnnotations.find(
      (a) =>
        a.kind === 'bookmark' &&
        a.mode === activeMode &&
        Math.abs(a.position - fraction) <= 0.01,
    ) ?? null;
  }, [chapterAnnotations, activeMode, paneFractions]);


  const ttsSegments = useMemo<SentenceSegment[]>(
    () => splitSentencesFromChunks(activePaneChunks),
    [activePaneChunks],
  );

  const handleTtsEnd = useCallback(() => {
    if (!settings.ttsAutoAdvance) return;
    if (nextIndex === null) return;
    // Navigate; the effect below resumes playback once the new text is
    // captured (and cleared by any manual navigation meanwhile).
    resumeAfterChapter.current = true;
    onNavigateChapter(nextIndex);
  }, [nextIndex, onNavigateChapter, settings.ttsAutoAdvance]);

  const tts = useTTS({
    segments: ttsSegments,
    engine: settings.ttsEngine,
    voiceURI: settings.ttsVoiceURI,
    neuralVoice: settings.ttsNeuralVoice,
    rate: settings.ttsRate,
    pitch: settings.ttsPitch,
    runKey: `${novel.id}:${chapterIndex}:${activeMode}`,
    title: chapterEntry?.title ?? summary.data?.title ?? `Chapter ${chapterIndex}`,
    artist: novel.title,
    onEndOfText: handleTtsEnd,
    onNeuralFallback: (reason) =>
      toast({
        variant: 'warning',
        title: 'Neural voice unavailable',
        description: reason
          ? `Using your system voice for now. (${reason})`
          : 'Using your system voice for now.',
      }),
  });

  // Silence TTS when the reader unmounts — speech must not outlive the view.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  useEffect(() => () => tts.stop(), []);

  // Active reading time heartbeat
  useEffect(() => {
    const timer = window.setInterval(() => {
      if (document.hasFocus() && (tts.speaking || !document.hidden)) {
        recordReadingSeconds(5);
      }
    }, 5000);
    return () => window.clearInterval(timer);
  }, [tts.speaking]);

  // Neural voice catalogue (only needed by the settings panel). A failure is
  // not an error: the picker shows the server-provided fallback list or none.
  // Re-runnable so a voice-pack install/remove can refresh it.
  const [neuralVoices, setNeuralVoices] = useState<Array<{ id: string; name: string; locale: string }>>([]);
  const [neuralAvailable, setNeuralAvailable] = useState(false);
  const refreshNeuralVoices = useCallback(() => {
    dataService
      .getTtsVoices()
      .then((res) => {
        setNeuralVoices(res.voices.map((v) => ({ id: v.id, name: v.name, locale: v.locale })));
        setNeuralAvailable(res.engine === 'edge' && res.voices.length > 0);
        // Drop a stale selection (e.g. its pack was just removed).
        if (
          settings.ttsNeuralVoice !== null &&
          res.voices.length > 0 &&
          !res.voices.some((v) => v.id === settings.ttsNeuralVoice)
        ) {
          updateSettings({ ttsNeuralVoice: null });
        }
      })
      .catch(() => undefined);
  }, [settings.ttsNeuralVoice, updateSettings]);
  // eslint-disable-next-line react-hooks/exhaustive-deps
  useEffect(() => void refreshNeuralVoices(), []);

  // Auto-advance resume: segments only change once the new chapter's text is
  // captured (capture is ready-gated), so playing immediately is safe — the
  // runKey reset above put the position at sentence 0. The old 350 ms
  // timeout fired against "Loading…" garbage and chain-advanced chapters.
  useEffect(() => {
    if (resumeAfterChapter.current && ttsSegments.length > 0) {
      resumeAfterChapter.current = false;
      tts.play();
    }
    // Fires when segments change after the auto-advance flag was set.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [ttsSegments]);

  const ttsRange = useMemo(() => {
    if (tts.activeStart === null || tts.activeEnd === null) return null;
    return { start: tts.activeStart, end: tts.activeEnd };
  }, [tts.activeStart, tts.activeEnd]);

  /** The pane the TTS mark belongs to (TTS reads the active pane). */
  const ttsPane: 'summary' | 'original' =
    viewMode === 'original' ? 'original' : 'summary';

  function listenFrom(offset: number, mode: 'summary' | 'original') {
    if (activeMode === mode) {
      // Same pane: offsets are already in its anchor space — start now.
      tts.startFromOffset(offset);
      return;
    }
    // Different pane (e.g. selected in Original while in split view):
    // switch first, then start once that pane's text has been captured.
    pendingListenRef.current = { offset, mode, epoch: captureEpochRef.current[mode] };
    setViewMode(mode);
  }

  // Consume a deferred "Listen" after the target pane was captured. Declared
  // after the capture effect's state so segmentsRef is already fresh when it
  // runs (useTTS's sync effect precedes ReaderView effects).
  useEffect(() => {
    const pending = pendingListenRef.current;
    if (pending === null) return;
    if (captureEpochRef.current[pending.mode] === pending.epoch) return;
    pendingListenRef.current = null;
    tts.startFromOffset(pending.offset);
    // Epoch is only bumped by capture, which always updates paneTexts.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [paneTexts]);

  // --- auto-scroll ---------------------------------------------------------------

  const [activePane, setActivePane] = useState<'summary' | 'original'>('summary');
  const effectiveActivePane: 'summary' | 'original' =
    viewMode === 'split' ? activePane : viewMode;

  const activeScrollRef = useRef<HTMLElement | null>(null);
  useEffect(() => {
    activeScrollRef.current =
      effectiveActivePane === 'original'
        ? originalScrollRef.current
        : summaryScrollRef.current;
  }, [effectiveActivePane, viewMode, chapterIndex, summary.status, content.status]);

  const autoScroll = useAutoScroll(activeScrollRef);

  // Optical zoom (pinch / Ctrl+wheel over a pane). It magnifies without
  // reflowing, so line lengths stay stable while inspecting a passage.
  const pinch = usePinchZoom(activeScrollRef, true, viewMode);

  const tocOpen = tocPinned || overlayManager.isOpen('toc');

  // --- chapter refresh (item 6) ---------------------------------------------

  const stopRefreshPolling = useCallback(() => {
    if (refreshPoll.current !== null) {
      window.clearInterval(refreshPoll.current);
      refreshPoll.current = null;
    }
  }, []);

  useEffect(() => () => stopRefreshPolling(), [stopRefreshPolling]);

  const handleRefreshSummary = useCallback(async () => {
    if (refreshPhase !== null) return;
    tts.stop(); // never keep reading text that is about to be replaced
    setRefreshPhase('starting');
    try {
      const res = await dataService.refreshChapterSummary(novel.id, chapterIndex, {
        force: true,
      });
      refreshJobRef.current = res.job.id;
      setRefreshPhase(res.reused ? 'already running' : 'queued');
      if (res.reused) {
        toast({
          variant: 'info',
          title: 'A job is already working on this chapter',
          description: `Job #${res.job.id} — the summary appears when it finishes.`,
        });
      }

      stopRefreshPolling();
      const jobId = res.job.id;
      const tick = async () => {
        try {
          const { job } = await dataService.getJob(jobId);
          if (refreshJobRef.current !== jobId) return;
          setRefreshPhase(job.status.toLowerCase());
          if (job.status === 'DONE') {
            stopRefreshPolling();
            refreshJobRef.current = null;
            setRefreshPhase(null);
            setSummaryNonce((n) => n + 1);
            onNovelChanged?.();
            toast({ variant: 'success', title: 'Chapter re-summarized' });
          } else if (
            job.status === 'FAILED' ||
            job.status === 'CANCELLED' ||
            job.status === 'PAUSED'
          ) {
            stopRefreshPolling();
            refreshJobRef.current = null;
            setRefreshPhase(null);
            onNovelChanged?.();
            toast({
              variant: job.status === 'PAUSED' ? 'warning' : 'error',
              title: `Re-summarize ${job.status.toLowerCase()}`,
              description:
                job.error_message ??
                'Your previous summary was kept. See the Queue for details.',
            });
          }
        } catch {
          // Transient read failure — keep polling until the job settles.
        }
      };
      void tick();
      refreshPoll.current = window.setInterval(() => void tick(), 2000);
    } catch (err: unknown) {
      setRefreshPhase(null);
      toast({
        variant: 'error',
        title: 'Could not re-summarize',
        description: apiErrorMessage(err),
      });
    }
  }, [
    chapterIndex,
    novel.id,
    onNovelChanged,
    refreshPhase,
    stopRefreshPolling,
    toast,
    tts,
  ]);

  // --- reading time ---------------------------------------------------------------

  const summaryWords = useMemo(
    () => (summary.data ? countWords(summary.data.summary_text) : 0),
    [summary.data],
  );
  const originalWords = useMemo(
    () =>
      content.data?.word_count ??
      (content.data ? countWords(content.data.text) : 0),
    [content.data],
  );
  const activeWords = activeMode === 'original' ? originalWords : summaryWords;
  const activeFraction = paneFractions[activeMode] ?? 0;
  const remainingWords = Math.max(0, Math.round(activeWords * (1 - activeFraction)));
  const timeEstimate = estimateReadingTime(remainingWords, settings.wpm);

  // --- pane registration ------------------------------------------------------------

  const registerSummaryScroll = useCallback((el: HTMLElement | null) => {
    summaryScrollRef.current = el;
    if (el !== null && viewMode !== 'original') activeScrollRef.current = el;
  }, [viewMode]);
  const registerOriginalScroll = useCallback((el: HTMLElement | null) => {
    originalScrollRef.current = el;
    if (el !== null && viewMode === 'original') activeScrollRef.current = el;
  }, [viewMode]);

  const handlePaneCapture = useCallback(
    (mode: 'summary' | 'original', capture: { text: string; chunks: TextChunk[] }) => {
      setPaneTexts((prev) =>
        prev[mode].text === capture.text ? prev : { ...prev, [mode]: capture },
      );
    },
    [],
  );

  // --- shortcuts ---------------------------------------------------------------------

  const shortcutHandlers = useRef<Record<string, () => void>>({});
  shortcutHandlers.current = {
    prevChapter: goToPrev,
    nextChapter: goToNext,
    closeReader: onClose,
    switchPane: () => {
      if (viewMode === 'split') {
        setActivePane((p) => (p === 'summary' ? 'original' : 'summary'));
      }
    },
    fullscreen: () => void toggleFullscreen(),
    cycleMode: () =>
      setViewMode((mode) => (mode === 'summary' ? 'original' : mode === 'original' ? 'split' : 'summary')),
    togglePaged: () =>
      updateSettings({ readingMode: settings.readingMode === 'paged' ? 'scroll' : 'paged' }),
    ttsPlayPause: () => tts.toggle(),
    bookmark: handleBookmark,
    autoScroll: () => autoScroll.toggle(),
    chapterSearch: () => overlayManager.toggleOverlay('toc'),
    annotations: () => setDrawerOpen((open) => !open),
    settingsPanel: () => setSettingsOpen((open) => !open),
    ttsPrevSentence: () => tts.prevSentence(),
    ttsNextSentence: () => tts.nextSentence(),
    tableOfContents: () => {
      if (tocPinned) {
        toggleTocPinned();
      } else {
        overlayManager.toggleOverlay('toc');
      }
    },
    reSummarize: () => void handleRefreshSummary(),
    swapPanes: () => updateSettings({ swapPanes: !settings.swapPanes }),
    statsModal: () => setStatsOpen((open) => !open),
  };

  /**
   * Key handling order (reader v4):
   *   1. Ctrl/Alt/Meta combinations fall through to the configurable
   *      bindings (page zoom owns Ctrl +/-/0 at the app level).
   *   2. While read-aloud is speaking/paused, LEFT/RIGHT step sentences —
   *      that is item 5, and it must win over chapter navigation.
   *   3. Scrolling keys move the ACTIVE pane (arrows/PageUp/Down/Space/
   *      Home/End). In paged mode they flip pages instead.
   *   4. Everything else matches the user's bindings.
   */
  useEffect(() => {
    function onKeyDown(event: KeyboardEvent) {
      if (isModalOpen()) return;
      if (isTextEntryTarget(event.target)) return;
      // Escape belongs to the overlay stack first: `closeReader` must never
      // run while a note editor, selection menu, dictionary, drawer or\.
      // panel is open (the manager closes the topmost one).
      if (event.key === 'Escape' && overlayManager.hasOverlays()) return;
      const modified = event.ctrlKey || event.metaKey || event.altKey;
      const interactive = (event.target as HTMLElement | null)?.closest?.(
        'button, a, [role="button"], [role="menuitem"], [role="option"]',
      );

      // The TOC drawer owns its own ArrowUp/Down/PageUp/PageDown/Home/End
      // keys on its focused list — the reader must never hijack those from
      // the reading pane just because the TOC happens to be pinned open.

      const ttsActive = tts.speaking || tts.paused;
      if (
        !modified &&
        ttsActive &&
        (event.key === 'ArrowLeft' || event.key === 'ArrowRight')
      ) {
        event.preventDefault();
        if (event.key === 'ArrowLeft') tts.prevSentence();
        else tts.nextSentence();
        return;
      }

      if (!modified) {
        const scroller = activeScrollRef.current;
        const paged = settings.readingMode === 'paged';
        const line = Math.max(18, settings.fontSize * Math.max(1.3, settings.lineHeight));
        const viewport = scroller === null ? 400 : scroller.clientHeight;
        const smooth: ScrollBehavior = window.matchMedia('(prefers-reduced-motion: reduce)')
          .matches
          ? 'auto'
          : 'smooth';
        const flipPage = (direction: 1 | -1) => {
          scroller?.dispatchEvent(new CustomEvent('reader:page-flip', { detail: direction }));
        };

        if (!interactive) {
          switch (event.key) {
            case 'ArrowDown':
            case 'j':
              event.preventDefault();
              scroller?.scrollBy({ top: line, behavior: smooth });
              return;
            case 'ArrowUp':
            case 'k':
              event.preventDefault();
              scroller?.scrollBy({ top: -line, behavior: smooth });
              return;
            case 'PageDown':
              event.preventDefault();
              if (paged) flipPage(1);
              else scroller?.scrollBy({ top: viewport * 0.9, behavior: smooth });
              return;
            case 'PageUp':
              event.preventDefault();
              if (paged) flipPage(-1);
              else scroller?.scrollBy({ top: -viewport * 0.9, behavior: smooth });
              return;
            case ' ':
              event.preventDefault();
              if (paged) flipPage(event.shiftKey ? -1 : 1);
              else
                scroller?.scrollBy({
                  top: (event.shiftKey ? -1 : 1) * viewport * 0.9,
                  behavior: smooth,
                });
              return;
            case 'Home':
              if (!paged) {
                event.preventDefault();
                scroller?.scrollTo({ top: 0, behavior: smooth });
                return;
              }
              break;
            case 'End':
              if (!paged) {
                event.preventDefault();
                scroller?.scrollTo({ top: scroller.scrollHeight, behavior: smooth });
                return;
              }
              break;
            case 'ArrowLeft':
              if (paged) {
                event.preventDefault();
                flipPage(-1);
                return;
              }
              break;
            case 'ArrowRight':
              if (paged) {
                event.preventDefault();
                flipPage(1);
                return;
              }
              break;
            default:
              break;
          }
        }
      }

      for (const [action, binding] of Object.entries(settings.shortcuts)) {
        if (bindingMatches(event, binding)) {
          const handler = shortcutHandlers.current[action];
          if (handler !== undefined) {
            event.preventDefault();
            handler();
            return;
          }
        }
      }
    }
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [
    settings.readingMode,
    settings.fontSize,
    settings.lineHeight,
    settings.shortcuts,
    tocOpen,
    tts,
    overlayManager,
  ]);

  // Zen reveal: moving the mouse near the top edge reveals a hidden toolbar.
  function handleMouseMove(event: React.MouseEvent) {
    resetChromeTimer();
    if (settings.toolbar !== 'hidden' || fullscreen) return;
    setZenReveal(event.clientY < 72);
  }

  // --- split divider -------------------------------------------------------------------

  const splitContainerRef = useRef<HTMLDivElement>(null);
  function startSplitDrag(event: React.PointerEvent<HTMLDivElement>) {
    if (event.button !== 0) return;
    event.preventDefault();
    const container = splitContainerRef.current;
    if (container === null) return;
    const target = event.currentTarget;
    target.setPointerCapture(event.pointerId);
    const onMove = (moveEvent: PointerEvent) => {
      const bounds = container.getBoundingClientRect();
      const ratio = (moveEvent.clientX - bounds.left) / bounds.width;
      setSplitRatio(Math.min(SPLIT_RATIO_MAX, Math.max(SPLIT_RATIO_MIN, ratio)));
    };
    const onUp = () => {
      target.removeEventListener('pointermove', onMove);
      target.removeEventListener('pointerup', onUp);
      target.removeEventListener('pointercancel', onUp);
    };
    target.addEventListener('pointermove', onMove);
    target.addEventListener('pointerup', onUp);
    target.addEventListener('pointercancel', onUp);
  }

  // --- typography CSS variables -----------------------------------------------------------

  const fontFamilyCss =
    settings.fontFamily === 'literata'
      ? '"Literata", Georgia, serif'
      : settings.fontFamily === 'atkinson'
        ? '"Atkinson Hyperlegible", -apple-system, sans-serif'
        : settings.fontFamily === 'serif'
          ? 'Georgia, "Iowan Old Style", "Palatino Linotype", serif'
          : settings.fontFamily === 'sans'
            ? 'system-ui, "Segoe UI", -apple-system, sans-serif'
            : settings.fontFamily === 'dyslexic'
              ? '"Verdana", "Tahoma", "Comic Sans MS", sans-serif'
              : '"Cascadia Code", "Consolas", monospace';

  const themeCss = useMemo<CSSProperties>(() => {
    if (settings.theme !== 'custom') return {};
    return {
      '--pane-bg': settings.customColors.background,
      '--pane-surface': settings.customColors.background,
      '--pane-text': settings.customColors.text,
      '--pane-accent': settings.customColors.accent,
    } as CSSProperties;
  }, [settings.theme, settings.customColors]);

  const paneStyle = useMemo<CSSProperties>(
    () =>
      ({
        ...themeCss,
        '--reader-font-size': `${settings.fontSize}px`,
        '--reader-line-height': String(settings.lineHeight),
        '--reader-paragraph-spacing': `${settings.paragraphSpacing}em`,
        '--reader-font-family': fontFamilyCss,
        '--reader-max-width': settings.fitPane ? 'none' : `${settings.maxWidth}px`,
        '--reader-pane-padding': `${settings.panePadding}px`,
        '--reader-text-align': settings.textAlign,
        '--reader-hyphens': settings.hyphens ? 'auto' : 'manual',
      }) as CSSProperties,
    [
      fontFamilyCss,
      settings.fitPane,
      settings.fontSize,
      settings.lineHeight,
      settings.paragraphSpacing,
      settings.maxWidth,
      settings.panePadding,
      settings.textAlign,
      settings.hyphens,
      themeCss,
    ],
  );

  const resetChromeTimer = useCallback(() => {
    setChromeRevealed(true);
    if (hideChromeTimerRef.current !== null) {
      window.clearTimeout(hideChromeTimerRef.current);
    }
    if (settings.autoHideChrome || fullscreen) {
      hideChromeTimerRef.current = window.setTimeout(() => {
        setChromeRevealed(false);
      }, 3000);
    }
  }, [fullscreen, settings.autoHideChrome]);

  const headerTitle = chapterEntry?.title ?? summary.data?.title ?? `Chapter ${chapterIndex}`;

  const toolbarVisible =
    (settings.toolbar !== 'hidden' || zenReveal) && (!settings.autoHideChrome || chromeRevealed);
  const toolbarBottom = settings.toolbar === 'bottom';
  // One scrim behind the non-modal panels (the stats dialog brings its own).
  const scrimVisible =
    !statsOpen && ((tocOpen && !tocPinned) || settingsOpen || drawerOpen);

  const renderToolbar = () => (
    <header className="reader-toolbar-v3" role="toolbar" aria-label="Reader controls">
      <div className="reader-toolbar-v3__group">
        <Tooltip label="Close reader" side="bottom">
          <button type="button" onClick={onClose} aria-label="Close reader" className="reader-toolbar-v3__btn">
            <X size={16} aria-hidden="true" />
          </button>
        </Tooltip>
        <Tooltip label="Previous chapter" side="bottom">
          <button
            type="button"
            onClick={goToPrev}
            disabled={prevIndex === null}
            aria-label="Previous chapter"
            className="reader-toolbar-v3__btn"
          >
            <ChevronLeft size={16} aria-hidden="true" />
          </button>
        </Tooltip>
        <button
          type="button"
          className="reader-toolbar-v3__chapter"
          onClick={() => {
            if (tocOpen) {
              if (tocPinned) toggleTocPinned();
              else overlayManager.closeOverlay();
            } else {
              overlayManager.openOverlay('toc');
            }
          }}
          aria-label={`Table of contents — chapter ${chapterIndex}`}
          aria-pressed={tocOpen}
        >
          <List size={15} aria-hidden="true" className="reader-toolbar-v3__chapter-icon" />
          <span className="reader-toolbar-v3__chapter-index">#{chapterIndex}</span>
          <span className="reader-toolbar-v3__chapter-title" title={headerTitle}>
            {headerTitle}
          </span>
          <ChevronDown size={13} aria-hidden="true" className="reader-toolbar-v3__chapter-caret" />
        </button>
        <Tooltip label="Next chapter" side="bottom">
          <button
            type="button"
            onClick={goToNext}
            disabled={nextIndex === null}
            aria-label="Next chapter"
            className="reader-toolbar-v3__btn"
          >
            <ChevronRight size={16} aria-hidden="true" />
          </button>
        </Tooltip>
      </div>

      <div
        className="reader-toolbar-v3__group reader-toolbar-v3__group--center"
        role="group"
        aria-label="View mode"
      >
        {(['summary', 'original', 'split'] as ViewMode[]).map((mode) => (
          <button
            key={mode}
            type="button"
            className={cx(
              'reader-toolbar-v3__mode',
              viewMode === mode && 'reader-toolbar-v3__mode--active',
            )}
            aria-pressed={viewMode === mode}
            onClick={() => setViewMode(mode)}
          >
            {mode === 'summary' ? 'Summary' : mode === 'original' ? 'Original' : 'Split'}
          </button>
        ))}
      </div>

      <div className="reader-toolbar-v3__group">
        <Tooltip label="Display settings" side="bottom">
          <button
            type="button"
            onClick={() => setSettingsOpen((open) => !open)}
            className={cx('reader-toolbar-v3__btn', settingsOpen && 'reader-toolbar-v3__btn--active')}
            aria-label="Reader display settings"
            aria-pressed={settingsOpen}
          >
            Aa
          </button>
        </Tooltip>
        <Tooltip label="Saved highlights, notes & bookmarks" side="bottom">
          <button
            type="button"
            onClick={() => setDrawerOpen((open) => !open)}
            className={cx('reader-toolbar-v3__btn', drawerOpen && 'reader-toolbar-v3__btn--active')}
            aria-label="Open annotations collection"
            aria-pressed={drawerOpen}
          >
            <Highlighter size={16} aria-hidden="true" />
          </button>
        </Tooltip>
        <Tooltip label="More reader actions" side="bottom">
          <DropdownMenu.Root>
            <DropdownMenu.Trigger asChild>
              <button
                type="button"
                className="reader-toolbar-v3__btn"
                aria-label="More reader actions"
              >
                <MoreHorizontal size={16} aria-hidden="true" />
              </button>
            </DropdownMenu.Trigger>
            <DropdownMenu.Portal>
              <DropdownMenu.Content
                className="reader-toolbar-v3__menu"
                sideOffset={6}
                align="end"
                aria-label="More reader actions"
              >
                <DropdownMenu.Item
                  className="reader-toolbar-v3__menu-item"
                  disabled={viewMode === 'original' || refreshPhase !== null}
                  onSelect={() => void handleRefreshSummary()}
                >
                  <RefreshCw size={14} aria-hidden="true" />
                  {refreshPhase === null ? 'Re-summarize chapter' : `Re-summarizing (${refreshPhase})…`}
                </DropdownMenu.Item>
                {tts.supported && (
                  <DropdownMenu.Item
                    className="reader-toolbar-v3__menu-item"
                    onSelect={() => tts.toggle()}
                  >
                    {tts.speaking || tts.paused ? (
                      <Pause size={14} aria-hidden="true" />
                    ) : (
                      <Play size={14} aria-hidden="true" />
                    )}
                    {tts.speaking || tts.paused ? 'Stop read aloud' : 'Read aloud'}
                  </DropdownMenu.Item>
                )}
                <DropdownMenu.CheckboxItem
                  className="reader-toolbar-v3__menu-item"
                  checked={autoScroll.active}
                  onCheckedChange={() => autoScroll.toggle()}
                  data-autoscroll-control=""
                >
                  <MoveVertical size={14} aria-hidden="true" />
                  Auto-scroll
                </DropdownMenu.CheckboxItem>
                <DropdownMenu.CheckboxItem
                  className="reader-toolbar-v3__menu-item"
                  checked={bookmarkAtCurrent !== null}
                  onCheckedChange={() => handleBookmark()}
                >
                  <Bookmark size={14} aria-hidden="true" />
                  Bookmark chapter
                </DropdownMenu.CheckboxItem>
                {viewMode === 'split' && (
                  <DropdownMenu.CheckboxItem
                    className="reader-toolbar-v3__menu-item"
                    checked={settings.swapPanes}
                    onCheckedChange={() => updateSettings({ swapPanes: !settings.swapPanes })}
                  >
                    <ArrowLeftRight size={14} aria-hidden="true" />
                    Swap Summary and Original
                  </DropdownMenu.CheckboxItem>
                )}
                <DropdownMenu.Separator className="reader-toolbar-v3__menu-sep" />
                <DropdownMenu.Item
                  className="reader-toolbar-v3__menu-item"
                  onSelect={() => setStatsOpen(true)}
                >
                  <BarChart3 size={14} aria-hidden="true" />
                  Reading stats & goals
                </DropdownMenu.Item>
                <DropdownMenu.Item
                  className="reader-toolbar-v3__menu-item"
                  onSelect={onToggleMode}
                >
                  {mode === 'immersive' ? (
                    <PanelLeft size={14} aria-hidden="true" />
                  ) : (
                    <Maximize2 size={14} aria-hidden="true" />
                  )}
                  {mode === 'immersive' ? 'Dock beside the library' : 'Expand to the whole window'}
                </DropdownMenu.Item>
                <DropdownMenu.Item
                  className="reader-toolbar-v3__menu-item"
                  onSelect={() => void toggleFullscreen()}
                >
                  {fullscreen ? (
                    <Minimize2 size={14} aria-hidden="true" />
                  ) : (
                    <Maximize size={14} aria-hidden="true" />
                  )}
                  {fullscreen ? 'Exit fullscreen' : 'Fullscreen reading'}
                </DropdownMenu.Item>
              </DropdownMenu.Content>
            </DropdownMenu.Portal>
          </DropdownMenu.Root>
        </Tooltip>
      </div>
    </header>
  );

  const renderPane = (mode: 'summary' | 'original') => {
    const paneSummary = mode === 'summary' ? summary : null;
    const paneContent = mode === 'original' ? content : null;
    const loading = mode === 'summary' ? summary.status === 'loading' : content.status === 'loading';
    const errorMessage =
      mode === 'summary' ? summary.error : content.error;
    const isActive =
      viewMode === 'split' ? true : viewMode === mode;
    // One next-chapter float at a time: the rightmost visible pane.
    const isRightmost = viewMode === 'summary' ? mode === 'summary' : mode === 'original';
    return (
      <ReaderPane
        key={`${mode}-${chapterIndex}`}
        chapterKey={`${chapterIndex}`}
        mode={mode}
        active={isActive}
        loading={loading}
        errorMessage={errorMessage}
        summary={paneSummary?.data ?? null}
        content={paneContent?.data ?? null}
        annotations={chapterAnnotations}
        ttsRange={ttsPane === mode ? ttsRange : null}
        paneStyle={paneStyle}
        readingMode={settings.readingMode}
        hasNext={nextIndex !== null}
        showNextFloat={isRightmost}
        onProgress={(fraction) => handlePaneProgress(mode, fraction)}
        onNextChapter={goToNext}
        onHighlight={handleHighlight}
        onAddNote={handleAddNote}
        onSaveNote={handleSaveNote}
        onListenFrom={listenFrom}
        registerScrollContainer={mode === 'summary' ? registerSummaryScroll : registerOriginalScroll}
        restoreFraction={restoreFractions[mode]}
        zoomScale={pinch.scale}
        refreshPhase={refreshPhase}
        onRefreshSummary={() => void handleRefreshSummary()}
        bionicReading={settings.bionicReading}
        focusLine={settings.focusLine}
        tapZones={settings.tapZones}
        onToggleChrome={() => setChromeRevealed((prev) => !prev)}
        novelId={novel.id}
        chapterIndex={chapterIndex}
      />
    );
  };

  // Report pane text chunks for TTS segmentation (from rendered content).
  // Captured from `.reader__rich` — the same element selectionOffsets
  // measures — and only while the pane is READY, so "Loading…" / error /
  // empty-state chrome can never become TTS segments. ReaderPane renders
  // static HTML and restores it in a layout effect, so the DOM is final by
  // the time this effect runs.
  useEffect(() => {
    const mode = viewMode === 'original' ? 'original' : 'summary';
    const paneState = mode === 'original' ? content : summary;
    if (paneState.status !== 'ready') return;
    const scroller = mode === 'original' ? originalScrollRef.current : summaryScrollRef.current;
    if (scroller === null) return;
    const rich = scroller.querySelector<HTMLElement>('.reader__rich');
    if (rich === null) return;
    const chunks = collectTextChunks(rich);
    captureEpochRef.current[mode] += 1;
    handlePaneCapture(mode, { text: chunks.map((c) => c.text).join(''), chunks });
  }, [handlePaneCapture, viewMode, summary, content]);

  const splitStyle = viewMode === 'split' ? { flexBasis: `${splitRatio * 100}%` } : undefined;
  const originalStyle = viewMode === 'split' ? { flexBasis: `${(1 - splitRatio) * 100}%` } : undefined;

  return (
    <div
      ref={rootRef}
      tabIndex={-1}
      role="region"
      data-reader-theme={settings.theme}
      className={cx(
        'reader-shell',
        mode === 'immersive' && 'reader-shell--immersive',
        fullscreen && 'reader-shell--fullscreen',
        fullscreen && toolbarVisible && 'reader-shell--floating-toolbar',
        resizing && 'reader-shell--resizing',
        settings.autoHideChrome && 'reader-shell--autohide',
        chromeRevealed && 'reader-shell--chrome-revealed',
        settings.theme === 'dark' && 'reader-shell--dark',
        settings.theme === 'sepia' && 'reader-shell--sepia',
        settings.theme === 'custom' && 'reader-shell--custom',
      )}
      style={{
        ...paneStyle,
        flexBasis: fullscreen || mode === 'immersive' ? undefined : `${dockWidth}px`,
      }}
      onMouseMove={handleMouseMove}
      aria-label="Reader"
    >
      {!fullscreen && mode === 'dock' && (
        <div
          className="reader-shell__resize"
          role="separator"
          aria-orientation="vertical"
          aria-label="Resize reader"
          aria-valuemin={DOCK_WIDTH_MIN}
          aria-valuemax={DOCK_WIDTH_MAX}
          aria-valuenow={Math.round(dockWidth)}
          tabIndex={0}
          title="Drag to resize — double-click to reset"
          onPointerDown={startDockResize}
          onDoubleClick={() => setDockWidth(DOCK_WIDTH_DEFAULT)}
          onKeyDown={(e) => {
            if (e.key !== 'ArrowLeft' && e.key !== 'ArrowRight') return;
            e.preventDefault();
            // The reader grows leftwards: ArrowLeft adds width.
            const delta = e.key === 'ArrowLeft' ? 24 : -24;
            setDockWidth((width) =>
              Math.min(DOCK_WIDTH_MAX, Math.max(DOCK_WIDTH_MIN, width + delta)),
            );
          }}
        />
      )}
      {scrimVisible && (
        <div
          className="reader-scrim"
          role="presentation"
          onClick={() => overlayManager.closeOverlay()}
        />
      )}
      {!fullscreen && toolbarVisible && (
        <div className={cx('reader-toolbar-v3__host', toolbarBottom && 'reader-toolbar-v3__host--bottom')}>
          {renderToolbar()}
        </div>
      )}
      {fullscreen && toolbarVisible && (
        <div className="reader-toolbar-v3__host reader-toolbar-v3__host--float">{renderToolbar()}</div>
      )}

      <div
        ref={splitContainerRef}
        className={cx(
          'reader-shell__panes',
          viewMode === 'split' && 'reader-shell__panes--split',
          settings.readingMode === 'paged' && 'reader-shell__panes--paged',
          tocPushed && 'reader-shell__panes--toc-pushed',
        )}
      >
        <ReaderTocDrawer
          open={tocOpen}
          pinned={tocPinned}
          chapters={chapters}
          currentIndex={chapterIndex}
          onJump={navigateChapter}
          onClose={() => {
            if (tocPinned) {
              toggleTocPinned();
            } else {
              overlayManager.closeOverlay();
            }
          }}
          onTogglePin={toggleTocPinned}
        />
        {/* The panes live in their own row so a pushed TOC is a sibling
            column (the split ratio stays relative to the reading area). */}
        <div className="reader-shell__panes-body">
        {pinch.zoomed && (
          <button
            type="button"
            className="reader-zoom-chip"
            onClick={pinch.reset}
            title="Reset magnification"
          >
            {pinch.scale.toFixed(1)}× · reset
          </button>
        )}
        {(() => {
          const summaryEl = (
            <div
              key="summary-pane"
              role="region"
              aria-label="Summary pane"
              className={`reader-shell__pane${
                viewMode === 'split' && effectiveActivePane === 'summary'
                  ? ' reader-shell__pane--active'
                  : ''
              }`}
              data-active-pane={effectiveActivePane === 'summary' ? 'true' : 'false'}
              style={splitStyle}
              onPointerDown={() => setActivePane('summary')}
              onFocus={() => setActivePane('summary')}
              onWheel={() => setActivePane('summary')}
            >
              {renderPane('summary')}
            </div>
          );
          const originalEl = (
            <div
              key="original-pane"
              role="region"
              aria-label="Original chapter pane"
              className={`reader-shell__pane${
                viewMode === 'split' && effectiveActivePane === 'original'
                  ? ' reader-shell__pane--active'
                  : ''
              }`}
              data-active-pane={effectiveActivePane === 'original' ? 'true' : 'false'}
              style={originalStyle}
              onPointerDown={() => setActivePane('original')}
              onFocus={() => setActivePane('original')}
              onWheel={() => setActivePane('original')}
            >
              {renderPane('original')}
            </div>
          );
          const dividerEl = (
            <div
              key="split-divider"
              className="reader-shell__divider"
              role="separator"
              aria-orientation="vertical"
              aria-label="Adjust split ratio"
              aria-valuemin={25}
              aria-valuemax={75}
              aria-valuenow={splitPercent}
              tabIndex={0}
              onPointerDown={startSplitDrag}
              onDoubleClick={() => setSplitRatio(0.5)}
              onKeyDown={(e) => {
                if (e.key !== 'ArrowLeft' && e.key !== 'ArrowRight') return;
                e.preventDefault();
                const delta = (e.key === 'ArrowLeft' ? -2 : 2) / 100;
                setSplitRatio((ratio) =>
                  Math.min(SPLIT_RATIO_MAX, Math.max(SPLIT_RATIO_MIN, ratio + delta)),
                );
              }}
            />
          );

          if (viewMode === 'summary') return summaryEl;
          if (viewMode === 'original') return originalEl;

          if (settings.swapPanes) {
            return (
              <>
                {originalEl}
                {dividerEl}
                {summaryEl}
              </>
            );
          }
          return (
            <>
              {summaryEl}
              {dividerEl}
              {originalEl}
            </>
          );
        })()}
        </div>
      </div>

      {/* TTS now-reading bar: an in-flow row between the panes and the
          status bar, so it can never collide with the pager, the
          next-chapter pill or the zoom chip. */}
      {(tts.speaking || tts.paused) && ttsRange !== null && (
        <div className="reader-ttsbar" aria-label="Read aloud controls">
          <button
            type="button"
            className="reader-toolbar-v3__btn"
            onClick={tts.prevSentence}
            aria-label="Previous sentence"
          >
            <SkipBack size={15} aria-hidden="true" />
          </button>
          <button
            type="button"
            className="reader-toolbar-v3__btn"
            onClick={tts.toggle}
            aria-label={tts.paused ? 'Resume read aloud' : 'Pause read aloud'}
          >
            {tts.paused ? <Play size={15} aria-hidden="true" /> : <Pause size={15} aria-hidden="true" />}
          </button>
          <button
            type="button"
            className="reader-toolbar-v3__btn"
            onClick={tts.nextSentence}
            aria-label="Next sentence"
          >
            <SkipForward size={15} aria-hidden="true" />
          </button>
          <span className="reader-ttsbar__sentence">
            {(() => {
              const segments = ttsSegments;
              const start = tts.activeStart ?? 0;
              const segment = segments.find((s) => s.start === start);
              return segment?.text.trim() ?? '';
            })()}
          </span>
          <select
            className="reader-ttsbar__sleep"
            value={tts.sleepRemainingMinutes ?? 0}
            onChange={(e) => tts.setSleepTimer(Number(e.target.value) === 0 ? null : Number(e.target.value))}
            aria-label="Sleep timer"
          >
            <option value={0}>Sleep: off</option>
            {[5, 15, 30, 60].map((minutes) => (
              <option key={minutes} value={minutes}>
                {minutes} min
              </option>
            ))}
          </select>
          <button
            type="button"
            className="reader-toolbar-v3__btn"
            onClick={tts.stop}
            aria-label="Stop reading"
          >
            <Square size={13} aria-hidden="true" />
          </button>
        </div>
      )}
      {/* Announce engine state changes only — the sentence itself is not a
          live region (previous per-sentence aria-live spam). */}
      <span
        role="status"
        aria-live="polite"
        style={{
          position: 'absolute',
          width: 1,
          height: 1,
          overflow: 'hidden',
          clip: 'rect(0 0 0 0)',
          whiteSpace: 'nowrap',
        }}
      >
        {tts.speaking ? 'Read aloud playing' : tts.paused ? 'Read aloud paused' : ''}
      </span>

      {/* Zen mode: the status bar is chrome too — hide it with the toolbar. */}
      {toolbarVisible && (
        <footer className="reader-statusbar" role="region" aria-label="Reading status">
          <span className="reader-statusbar__cell reader-statusbar__cell--left">
            {settings.statusBarItems.chapterTitle && (
              <span className="reader-statusbar__chapter" title={headerTitle}>
                Chapter {chapterIndex} · {headerTitle}
              </span>
            )}
            {settings.statusBarItems.percentRead && activeWords > 0 && (
              <span className="reader-statusbar__percent">{Math.round(activeFraction * 100)}%</span>
            )}
          </span>
          <span className="reader-statusbar__cell reader-statusbar__cell--center">
            {settings.statusBarItems.timeLeft && activeWords > 0 && timeEstimate !== '' && (
              <span>{timeEstimate} left</span>
            )}
            {autoScroll.active && (
              <label className="reader-statusbar__autoscroll" data-autoscroll-control="">
                <span className="reader-statusbar__speed" aria-hidden="true">
                  {autoScroll.speed} px/s
                </span>
                <input
                  type="range"
                  min={8}
                  max={200}
                  value={autoScroll.speed}
                  aria-label="Auto-scroll speed"
                  onChange={(e) => autoScroll.setSpeed(Number(e.target.value))}
                />
              </label>
            )}
            {tts.sleepRemainingMinutes !== null && <span>sleep {tts.sleepRemainingMinutes}m</span>}
          </span>
          <span className="reader-statusbar__cell reader-statusbar__cell--right">
            <Tooltip label="Reader keyboard shortcuts" side="top">
              <button
                type="button"
                className="reader-statusbar__keys"
                onClick={() => openSettingsOn('keys')}
              >
                <Keyboard size={13} aria-hidden="true" /> Keys
              </button>
            </Tooltip>
          </span>
        </footer>
      )}

      {settingsOpen && (
        <ReaderSettingsPanel
          open={settingsOpen}
          initialTab={settingsTab}
          settings={settings}
          voices={tts.voices}
          neuralVoices={neuralVoices}
          neuralAvailable={neuralAvailable}
          onTtsVoicesChanged={refreshNeuralVoices}
          novelId={novel.id}
          hasNovelOverride={hasNovelOverride}
          onToggleNovelOverride={handleToggleNovelOverride}
          onChange={updateSettings}
          onClose={() => setSettingsOpen(false)}
        />
      )}

      {statsOpen && <ReadingStatsDialog open={statsOpen} onClose={() => setStatsOpen(false)} />}

      <AnnotationsDrawer
        open={drawerOpen}
        novelId={novel.id}
        novel={novel}
        chapters={chapters}
        annotations={allAnnotations}
        onNavigate={navigateToAnnotation}
        onChanged={refreshAnnotations}
        onClose={() => setDrawerOpen(false)}
      />

    </div>
  );
}
