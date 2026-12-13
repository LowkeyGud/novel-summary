import { useEffect, useMemo, useRef, useState } from 'react';
import type { Chapter, NovelDetailResponse } from '../../contracts/entities';
import * as dataService from './lib/dataService';
import { apiErrorMessage } from './lib/api';
import { quitApp, useAppShortcuts } from './lib/shortcuts';
import { usePageZoom } from './lib/pageZoom';
import { getLastReadChapter, setLastReadChapter } from './lib/readingProgress';
import type { View } from './types/nav';
import { Suspense, lazy } from 'react';
import { Sidebar } from './components/Sidebar';
import { TopBar } from './components/TopBar';
import { LoadingSkeleton } from './components/LoadingSkeleton';
import { ErrorState } from './components/ErrorState';
import { SidecarGate } from './components/SidecarGate';
import { useToast } from './components/Toast';
import { CommandPalette, type CommandItem } from './components/CommandPalette';
import { useUIStore } from './lib/stores/uiStore';
import { useThemeStore, type Theme } from './lib/stores/themeStore';
import { afterFirstPaint } from './lib/afterFirstPaint';
import { LibraryView } from './views/LibraryView';
import { NovelDetailView } from './views/NovelDetailView';
import { cx } from './lib/cx';

/**
 * Route-level code splitting (boot speed, docs/perf/BOOT.md): the entry
 * bundle carries only the shell; every top-level view, the reader (with
 * epubjs/react-reader) and the heavy shell dialogs load on demand with a
 * skeleton fallback instead of a blank screen.
 */
// Library and NovelDetail stay EAGER: they are the default flow (the
// app opens on the Library), and a lazy first view delayed the heading by
// a Suspense scheduling quantum (~350 ms) in boot measurements
// (docs/perf/BOOT.md). Everything else — including the whole epub stack —
// is code-split below.
const QueueView = lazy(() =>
  import('./views/QueueView').then((m) => ({ default: m.QueueView })),
);
const SearchView = lazy(() =>
  import('./views/SearchView').then((m) => ({ default: m.SearchView })),
);
const SettingsView = lazy(() =>
  import('./views/SettingsView').then((m) => ({ default: m.SettingsView })),
);
const ReaderView = lazy(() =>
  import('./reader/ReaderView').then((m) => ({ default: m.ReaderView })),
);
const GlobalSearchModal = lazy(() =>
  import('./components/GlobalSearchModal').then((m) => ({ default: m.GlobalSearchModal })),
);
const ShortcutsModal = lazy(() =>
  import('./components/ShortcutsModal').then((m) => ({ default: m.ShortcutsModal })),
);
const OnboardingWizardDialog = lazy(() =>
  import('./components/OnboardingWizardDialog').then((m) => ({
    default: m.OnboardingWizardDialog,
  })),
);

export type { Theme };
export type ReducedMotion = 'system' | 'reduce' | 'no-preference';
export type ReaderLayout = 'immersive' | 'dock';

const THEME_STORAGE_KEY = 'ns.theme';
const REDUCED_MOTION_KEY = 'ns.reduced-motion';
const LAST_NOVEL_KEY = 'ns.app.last-novel';
const OPEN_READER_KEY = 'ns.app.open-reader-on-launch';
const READER_LAYOUT_KEY = 'ns.app.reader-layout';

function readStoredReducedMotion(): ReducedMotion {
  try {
    const stored = window.localStorage.getItem(REDUCED_MOTION_KEY);
    if (stored === 'reduce' || stored === 'no-preference') return stored;
  } catch {
    // localStorage can throw
  }
  return 'system';
}

function readBool(key: string, fallback: boolean): boolean {
  try {
    const raw = window.localStorage.getItem(key);
    if (raw === null) return fallback;
    return raw !== 'false';
  } catch {
    return fallback;
  }
}

function readReaderLayout(): ReaderLayout {
  try {
    return window.localStorage.getItem(READER_LAYOUT_KEY) === 'dock' ? 'dock' : 'immersive';
  } catch {
    return 'immersive';
  }
}

function store(key: string, value: string): void {
  try {
    window.localStorage.setItem(key, value);
  } catch {
    // Best-effort only.
  }
}

/**
 * Closest existing chapter index to {@code wanted} (null when the novel has no
 * chapters). Used when a stored position no longer exists after a TOC change.
 */
export function nearestChapterIndex(indexes: number[], wanted: number): number | null {
  if (indexes.length === 0) return null;
  let best = indexes[0];
  for (const index of indexes) {
    if (Math.abs(index - wanted) < Math.abs(best - wanted)) best = index;
  }
  return best;
}

/**
 * App shell: fixed left sidebar, center content, and the reader — either as a
 * docked right panel or as a full-window immersive surface (reader v4).
 *
 * Launch behaviour (reader v4): the app restores the most recent reading
 * position from the sidecar (`GET /api/reader/last`) and opens the reader
 * there in full-window mode. `ui.openReaderOnLaunch` disables it, and a novel
 * that has since been deleted simply falls back to the Library.
 */
export default function App() {
  const { toast } = useToast();
  const pageZoom = usePageZoom();

  // Boot-speed marker (measured by tests/measure-boot.mjs): the shell's
  // first effects have run and the initial view is mounted.
  useEffect(() => {
    try {
      performance.mark('ns-app-ready');
    } catch {
      // Performance API unavailable — measurement is best-effort.
    }
  }, []);

  const [view, setView] = useState<View>('library');
  const { theme, setTheme, cycleTheme } = useThemeStore();
  const [reducedMotion] = useState<ReducedMotion>(readStoredReducedMotion);

  useEffect(() => {
    document.documentElement.setAttribute('data-theme', theme);
    store(THEME_STORAGE_KEY, theme);
  }, [theme]);

  useEffect(() => {
    if (reducedMotion === 'system') {
      document.documentElement.removeAttribute('data-reduced-motion');
    } else {
      document.documentElement.setAttribute('data-reduced-motion', reducedMotion);
    }
    store(REDUCED_MOTION_KEY, reducedMotion);
  }, [reducedMotion]);

  const [selectedNovelId, setSelectedNovelId] = useState<number | null>(null);
  const [detail, setDetail] = useState<NovelDetailResponse | null>(null);
  const [detailError, setDetailError] = useState<string | null>(null);
  const [detailNonce, setDetailNonce] = useState(0);

  const [readerChapterIndex, setReaderChapterIndex] = useState<number | null>(null);
  /**
   * Chapter to open the reader at once the novel detail has loaded (search
   * result / library "Continue" / launch restore). Null = no pending request.
   */
  const [pendingReaderChapter, setPendingReaderChapter] = useState<number | null>(null);
  /** Immersive = the reader owns the whole window (no sidebar, no main). */
  const [readerLayout, setReaderLayout] = useState<ReaderLayout>(readReaderLayout);
  /**
   * Bumped every time a chapter is marked read — NovelDetailView recomputes
   * its read/unread filter counts from localStorage when this changes.
   */
  // Reader chapter state

  const launchHandled = useRef(false);
  const missingLaunchNovel = useRef(false);

  const searchModalOpen = useUIStore((s) => s.searchModalOpen);
  const setSearchModalOpen = useUIStore((s) => s.setSearchModalOpen);
  const commandPaletteOpen = useUIStore((s) => s.commandPaletteOpen);
  const setCommandPaletteOpen = useUIStore((s) => s.setCommandPaletteOpen);
  const shortcutsModalOpen = useUIStore((s) => s.shortcutsModalOpen);
  const setShortcutsModalOpen = useUIStore((s) => s.setShortcutsModalOpen);
  const onboardingModalOpen = useUIStore((s) => s.onboardingModalOpen);
  const setOnboardingModalOpen = useUIStore((s) => s.setOnboardingModalOpen);

  // Global keyboard shortcuts (Ctrl+K opens Search, Ctrl+Q quits) — the
  // hooks are window-level and no-ops while a dialog owns the keyboard.
  useAppShortcuts({
    onOpenSearch: () => setSearchModalOpen(true),
    onOpenCommandPalette: () => setCommandPaletteOpen(true),
    onOpenShortcuts: () => setShortcutsModalOpen(true),
    onQuit: () => void quitApp(),
  });

  // Apply the chosen theme to <html data-theme="…"> and persist the choice.
  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    store(THEME_STORAGE_KEY, theme);
  }, [theme]);

  // First-run onboarding check — deferred off the critical paint path.
  useEffect(() => {
    const cancel = afterFirstPaint(() => {
      try {
        const completed = window.localStorage.getItem('ns.onboarding_completed');
        if (completed !== 'true') {
          dataService
            .listNovels()
            .then((res) => {
              if (res.novels.length === 0) {
                setOnboardingModalOpen(true);
              }
            })
            .catch(() => {
              setOnboardingModalOpen(true);
            });
        }
      } catch {
        // ignore
      }
    });
    return cancel;
  }, [setOnboardingModalOpen]);

  // --- Launch restore -------------------------------------------------------
  // Deferred until after the first paint: the shell renders instantly and
  // the reader destination (a secondary concern) resolves during idle time.
  useEffect(() => {
    let cancelled = false;

    async function restoreLaunch() {
      let openOnLaunch = readBool(OPEN_READER_KEY, true);
      let layout = readReaderLayout();
      let checkUpdatesOnLaunch = false;
      try {
        const res = await dataService.getSettings();
        const rows = res.settings;
        const find = (key: string) => rows.find((s) => s.key === key)?.value;
        const rawOpen = find('ui.openReaderOnLaunch');
        if (rawOpen !== undefined) openOnLaunch = rawOpen.trim() !== 'false';
        const rawLayout = find('ui.readerDefaultLayout');
        if (rawLayout !== undefined && !rawLayout.includes('dock')) layout = 'immersive';
        if (rawLayout !== undefined && rawLayout.includes('dock')) layout = 'dock';
        const rawCheck = find('scraper.check_on_launch');
        if (rawCheck !== undefined) checkUpdatesOnLaunch = rawCheck.trim() === 'true';
      } catch {
        // Settings unavailable — the local defaults stand.
      }
      if (cancelled) return;
      if (checkUpdatesOnLaunch && typeof dataService.checkAllNovels === 'function') {
        void dataService
          .checkAllNovels()
          .then((res) => {
            if (!cancelled && res.total_new > 0) {
              toast({
                variant: 'info',
                title: `${res.total_new} new ${res.total_new === 1 ? 'chapter' : 'chapters'} available`,
                description: 'Open the Library to see updated novels.',
              });
            }
          })
          .catch(() => {
            // Background launch update check is best-effort.
          });
      }
      if (!openOnLaunch) return;
      setReaderLayout(layout);

      // 1) Sidecar truth (survives a WebView cache clear).
      try {
        const { session } = await dataService.getLastSession();
        if (cancelled) return;
        if (session !== null) {
          setSelectedNovelId(session.novel_id);
          setPendingReaderChapter(session.chapter_index);
          return;
        }
      } catch {
        // Fall through to the local hint.
      }

      // 2) Local hint (works before any progress row exists).
      let lastNovel: number | null = null;
      try {
        const raw = window.localStorage.getItem(LAST_NOVEL_KEY);
        lastNovel = raw === null ? null : Number.parseInt(raw, 10);
      } catch {
        lastNovel = null;
      }
      if (cancelled || lastNovel === null || Number.isNaN(lastNovel)) return;
      const lastChapter = getLastReadChapter(lastNovel);
      if (lastChapter === null) return;
      setSelectedNovelId(lastNovel);
      setPendingReaderChapter(lastChapter);
    }

    if (launchHandled.current) return;
    const cancel = afterFirstPaint(() => {
      launchHandled.current = true;
      void restoreLaunch();
    });
    return () => {
      cancelled = true;
      cancel();
    };
  }, [toast]);

  // Once a pending reader chapter has its novel detail loaded, open the
  // reader there (launch restore / search result / library "Continue").
  useEffect(() => {
    if (detail === null || pendingReaderChapter === null) return;
    const indexes = detail.chapters.map((chapter) => chapter.chapter_index);
    const target = nearestChapterIndex(indexes, pendingReaderChapter);
    setPendingReaderChapter(null);
    if (target === null) {
      setReaderChapterIndex(null);
      toast({
        variant: 'error',
        title: 'This novel has no chapters yet',
        description: 'Create a job to fetch its table of contents first.',
      });
      return;
    }
    setReaderChapterIndex(target);
  }, [detail, pendingReaderChapter, toast]);

  // A launch target that no longer exists must clear itself instead of
  // leaving the app on a permanent error screen.
  useEffect(() => {
    if (detailError === null || !missingLaunchNovel.current) return;
    missingLaunchNovel.current = false;
    setSelectedNovelId(null);
    setPendingReaderChapter(null);
    setReaderLayout(readReaderLayout());
    toast({
      variant: 'warning',
      title: 'Last book is gone',
      description: 'It was deleted or moved — opening the Library instead.',
    });
  }, [detailError, toast]);

  // Remember the furthest reading position per novel (library "Continue")
  // and mark each opened chapter's summary as read (read/unread filters).
  useEffect(() => {
    if (detail !== null && readerChapterIndex !== null) {
      setLastReadChapter(detail.novel.id, readerChapterIndex);
      void dataService
        .bulkChapterAction(detail.novel.id, {
          chapter_indices: [readerChapterIndex],
          action: 'mark_read',
        })
        .catch(() => {});
    }
  }, [detail, readerChapterIndex]);

  // Load novel detail (header + chapters) whenever a novel is selected.
  useEffect(() => {
    if (selectedNovelId === null) {
      setDetail(null);
      setDetailError(null);
      return;
    }
    let cancelled = false;
    setDetail(null);
    setDetailError(null);
    dataService
      .getNovel(selectedNovelId)
      .then((res) => {
        if (!cancelled) setDetail(res);
      })
      .catch((err: unknown) => {
        if (!cancelled) {
          // Distinguish "the launch target vanished" from an ordinary error.
          missingLaunchNovel.current = pendingReaderChapter !== null || readerChapterIndex !== null;
          setDetailError(apiErrorMessage(err));
        }
      });
    return () => {
      cancelled = true;
    };
    // `pendingReaderChapter` is read only for the error branch; re-running on
    // it would double-fetch the detail for no gain.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selectedNovelId, detailNonce]);

  function handleNavigate(next: View) {
    setView(next);
    setSelectedNovelId(null);
    setReaderChapterIndex(null);
    setPendingReaderChapter(null);
    setDetail(null);
    setDetailError(null);
  }

  function handleOpenNovel(novelId: number) {
    setSelectedNovelId(novelId);
    setReaderChapterIndex(null);
    setPendingReaderChapter(null);
    setReaderLayout('dock');
    setView('library');
    store(LAST_NOVEL_KEY, String(novelId));
  }

  /**
   * Open the reader directly at a chapter (search results, or the library
   * "Continue" button at the last-read position). The reader needs the novel
   * detail (chapters + progress), so the chapter is parked as pending until
   * the detail fetch resolves.
   */
  function handleOpenReader(novelId: number, chapterIndex: number, immersive = false) {
    setSelectedNovelId(novelId);
    setReaderChapterIndex(null);
    setPendingReaderChapter(chapterIndex);
    setReaderLayout(immersive ? 'immersive' : 'dock');
    setView('library');
    store(LAST_NOVEL_KEY, String(novelId));
  }

  function handleReadChapter(chapter: Chapter) {
    if (chapter.summary_status === 'SUMMARIZED') {
      setReaderChapterIndex(chapter.chapter_index);
    }
  }

  function handleToggleReaderLayout() {
    setReaderLayout((layout) => {
      const next: ReaderLayout = layout === 'immersive' ? 'dock' : 'immersive';
      store(READER_LAYOUT_KEY, next);
      return next;
    });
  }

  /** Toast + navigate after a CreateJobDialog submit succeeded. */
  function handleJobCreated() {
    toast({
      variant: 'success',
      title: 'Job created',
      description: 'The job is queued — track it on the Queue page.',
    });
    handleNavigate('queue');
  }

  /** Navigate back to the library after a successful novel delete. */
  function handleNovelDeleted() {
    handleNavigate('library');
  }

  const commands: CommandItem[] = useMemo(() => [
    {
      id: 'nav-library',
      title: 'Go to Library',
      category: 'Navigation',
      shortcut: ['Ctrl', '1'],
      keywords: ['home', 'books', 'novels'],
      action: () => handleNavigate('library'),
    },
    {
      id: 'nav-search',
      title: 'Go to Search',
      category: 'Navigation',
      shortcut: ['Ctrl', 'K'],
      keywords: ['find', 'query'],
      action: () => setSearchModalOpen(true),
    },
    {
      id: 'nav-queue',
      title: 'Go to Queue',
      category: 'Navigation',
      shortcut: ['Ctrl', '2'],
      keywords: ['jobs', 'tasks', 'progress'],
      action: () => handleNavigate('queue'),
    },
    {
      id: 'nav-settings',
      title: 'Go to Settings',
      category: 'Navigation',
      shortcut: ['Ctrl', '3'],
      keywords: ['preferences', 'config'],
      action: () => handleNavigate('settings'),
    },
    {
      id: 'action-shelves',
      title: 'Manage Shelves & Collections',
      category: 'Novels',
      keywords: ['collections', 'organize', 'shelves'],
      action: () => useUIStore.getState().setCreateShelfModalOpen(true),
    },
    {
      id: 'action-import',
      title: 'Import Novel from File (EPUB / TXT)',
      category: 'Novels',
      keywords: ['file', 'epub', 'book'],
      action: () => useUIStore.getState().setImportModalOpen(true),
    },
    {
      id: 'action-sample',
      title: 'Add Sample Novel (Demo)',
      category: 'Novels',
      keywords: ['demo', 'sample', 'onboarding'],
      action: async () => {
        try {
          const res = await dataService.createSampleNovel();
          toast({
            variant: 'success',
            title: 'Sample novel added',
            description: `${res.title} is now in your library.`,
          });
          handleNavigate('library');
        } catch (e) {
          toast({ variant: 'error', title: 'Failed to add sample novel', description: String(e) });
        }
      },
    },
    {
      id: 'action-check-updates',
      title: 'Check All Novels for Chapter Updates',
      category: 'Novels',
      keywords: ['updates', 'new chapters', 'sync'],
      action: async () => {
        try {
          const res = await dataService.checkAllNovels();
          toast({
            variant: 'info',
            title: `${res.total_new} new chapter(s) found`,
            description: 'Library updated.',
          });
        } catch {
          toast({ variant: 'error', title: 'Update check failed', description: 'Could not contact scraper.' });
        }
      },
    },
    {
      id: 'theme-dark',
      title: 'Switch to Dark Theme',
      category: 'Appearance',
      keywords: ['night', 'dark mode'],
      action: () => setTheme('dark'),
    },
    {
      id: 'theme-light',
      title: 'Switch to Light Theme',
      category: 'Appearance',
      keywords: ['day', 'light mode'],
      action: () => setTheme('light'),
    },
    {
      id: 'theme-sepia',
      title: 'Switch to Sepia Theme',
      category: 'Appearance',
      keywords: ['warm', 'parchment', 'book'],
      action: () => setTheme('sepia'),
    },
    {
      id: 'theme-custom',
      title: 'Switch to Custom Theme',
      category: 'Appearance',
      keywords: ['slate', 'teal', 'custom mode'],
      action: () => setTheme('custom'),
    },
    {
      id: 'zoom-in',
      title: 'Zoom In',
      category: 'Appearance',
      shortcut: ['Ctrl', '+'],
      action: () => pageZoom.zoomIn(),
    },
    {
      id: 'zoom-out',
      title: 'Zoom Out',
      category: 'Appearance',
      shortcut: ['Ctrl', '-'],
      action: () => pageZoom.zoomOut(),
    },
    {
      id: 'zoom-reset',
      title: 'Reset Zoom to 100%',
      category: 'Appearance',
      shortcut: ['Ctrl', '0'],
      action: () => pageZoom.reset(),
    },
    {
      id: 'tool-onboarding',
      title: 'Run First-Run Onboarding Wizard',
      category: 'Tools',
      keywords: ['setup', 'welcome', 'wizard', 'prerequisites', 'doctor'],
      action: () => setOnboardingModalOpen(true),
    },
    {
      id: 'tool-shortcuts',
      title: 'Keyboard Shortcuts Cheatsheet',
      category: 'Tools',
      shortcut: ['?'],
      keywords: ['help', 'keys', 'cheat sheet'],
      action: () => setShortcutsModalOpen(true),
    },
    {
      id: 'tool-logs',
      title: 'Open Sidecar Logs Folder',
      category: 'Tools',
      keywords: ['debug', 'logs', 'troubleshooting'],
      action: () => void dataService.openLogsFolder(),
    },
    {
      id: 'sys-quit',
      title: 'Quit NovelSummary',
      category: 'System',
      shortcut: ['Ctrl', 'Q'],
      action: () => void quitApp(),
    },
  ], [pageZoom, toast]);

  const readerOpen = detail !== null && readerChapterIndex !== null;
  const immersive = readerOpen && readerLayout === 'immersive';

  /** Suspense fallback while a lazy view chunk loads. */
  const viewFallback = <LoadingSkeleton variant="form" lines={6} />;

  const reader =
    readerOpen && detail !== null ? (
      <ReaderView
        novel={detail.novel}
        chapters={detail.chapters}
        chapterIndex={readerChapterIndex as number}
        mode={readerLayout}
        onToggleMode={handleToggleReaderLayout}
        onClose={() => {
          setReaderChapterIndex(null);
          if (readerLayout === 'immersive') setSelectedNovelId(null);
        }}
        onNavigateChapter={setReaderChapterIndex}
        onNovelChanged={() => setDetailNonce((n) => n + 1)}
      />
    ) : null;

  return (
    <SidecarGate>
      <a href="#main-content" className="skip-link">
        Skip to main content
      </a>
      <div className={cx('app', immersive && 'app--reader-immersive')}>
        {!immersive && (
          <Sidebar
            view={view}
            onNavigate={handleNavigate}
            theme={theme}
            onToggleTheme={cycleTheme}
            pageZoom={pageZoom.zoom}
            onPageZoomIn={() => pageZoom.zoomIn()}
            onPageZoomOut={() => pageZoom.zoomOut()}
            onPageZoomReset={() => pageZoom.reset()}
          />
        )}

        {!immersive && (
          <main
            id="main-content"
            className="app__main"
            data-content-width={useUIStore.getState().contentWidth}
            tabIndex={-1}
            role="main"
            aria-label="Main content"
          >
            <TopBar
              view={view}
              theme={theme}
              onToggleTheme={cycleTheme}
              onOpenCommandPalette={() => setSearchModalOpen(true)}
              onNavigateLibrary={() => handleNavigate('library')}
              onOpenQueue={() => handleNavigate('queue')}
            />
            <Suspense fallback={viewFallback}>
            {view === 'queue' && <QueueView />}
            {view === 'settings' && <SettingsView />}
            {view === 'search' && <SearchView onOpenResult={handleOpenReader} />}
            {view === 'library' && selectedNovelId === null && (
              <LibraryView
                onOpenNovel={(novel) => handleOpenNovel(novel.id)}
                onJobCreated={handleJobCreated}
                onOpenReader={handleOpenReader}
                onNavigateQueue={() => handleNavigate('queue')}
              />
            )}
            {view === 'library' && selectedNovelId !== null && (
              detail ? (
                <NovelDetailView
                  novel={detail.novel}
                  chapters={detail.chapters}
                  onJobCreated={handleJobCreated}
                  onDeleted={handleNovelDeleted}
                  onBack={() => handleNavigate('library')}
                  onReadChapter={handleReadChapter}
                  onNovelUpdated={() => setDetailNonce((n) => n + 1)}
                />
              ) : detailError ? (
                <div className="page">
                  <h1 className="page__title">Novel</h1>
                  <ErrorState message={detailError} onRetry={() => setDetailNonce((n) => n + 1)} />
                </div>
              ) : (
                <div className="page">
                  <h1 className="page__title">Novel</h1>
                  <LoadingSkeleton variant="form" lines={5} />
                </div>
              )
            )}
            </Suspense>
          </main>
        )}

        <Suspense fallback={<LoadingSkeleton variant="reader" />}>
          {reader}
        </Suspense>
      </div>

      <Suspense fallback={null}>
        <GlobalSearchModal
          open={searchModalOpen}
          onOpenChange={setSearchModalOpen}
          onOpenResult={handleOpenReader}
        />
      </Suspense>

      <CommandPalette
        open={commandPaletteOpen}
        onOpenChange={setCommandPaletteOpen}
        commands={commands}
      />

      <Suspense fallback={null}>
        <ShortcutsModal
          open={shortcutsModalOpen}
          onOpenChange={setShortcutsModalOpen}
        />

        <OnboardingWizardDialog
          open={onboardingModalOpen}
          onOpenChange={setOnboardingModalOpen}
          onComplete={() => handleNavigate('library')}
        />
      </Suspense>
    </SidecarGate>
  );
}
