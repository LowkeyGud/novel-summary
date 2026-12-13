import { useEffect, useMemo, useReducer, useRef, useState } from 'react';
import * as DropdownMenu from '@radix-ui/react-dropdown-menu';
import * as Popover from '@radix-ui/react-popover';
import {
  AlertTriangle,
  BookOpen,
  Check,
  ChevronRight,
  Columns3,
  Download,
  ExternalLink,
  Filter,
  MoreHorizontal,
  PanelLeftClose,
  PanelLeftOpen,
  RefreshCw,
  Rows3,
  Settings,
  X,
} from 'lucide-react';
import type { Chapter, NovelWithProgress } from '../../../contracts/entities';
import * as dataService from '../lib/dataService';
import { apiErrorMessage } from '../lib/api';
import { failedChapters } from '../lib/errorCodes';
import { useChapterReadState } from '../hooks/useChapterReadState';
import { useChapterSelection } from '../hooks/useChapterSelection';
import { useEffectivePromptPreset } from '../lib/trackABridge';
import {
  chapterFilterReducer,
  DEFAULT_CHAPTER_FILTERS,
  filterAndSortChapters,
  type ChapterSortKey as FilterSortKey,
  type TriState,
} from '../lib/chapterFilters';
import { computeNovelDetailStats } from '../lib/novelStats';
import { loadCanonicalPosition } from '../reader/readingPosition';
import {
  Button,
  ButtonGroup,
  Chip,
  IconButton,
  Page,
  SearchInput,
  Tooltip,
} from '../components/ui';
import {
  ChapterTable,
  DEFAULT_VISIBLE_COLUMNS,
  type ChapterDensity,
  type ChapterSort,
  type ChapterVisibleColumns,
} from '../components/ChapterTable';
import { ChapterMiniMap } from '../components/ChapterMiniMap';
import { ChapterQualityDialog } from '../components/ChapterQualityDialog';
import { NovelSummarySettingsDialog } from '../components/NovelSummarySettingsDialog';
import { CreateJobDialog } from '../components/CreateJobDialog';
import { Dialog } from '../components/Dialog';
import { EmptyState } from '../components/EmptyState';
import { EditNovelDialog } from '../components/EditNovelDialog';
import { FailedChapterPanel } from '../components/FailedChapterPanel';
import { NovelCover } from '../components/NovelCover';
import { useToast } from '../components/Toast';
import {
  ChevronLeftIcon,
  PencilIcon,
  PlusIcon,
  TrashIcon,
  XIcon,
} from '../components/icons';

export interface NovelDetailViewProps {
  novel: NovelWithProgress;
  chapters: Chapter[];
  onJobCreated: () => void;
  onDeleted: () => void;
  onBack: () => void;
  onReadChapter: (chapter: Chapter) => void;
  readVersion?: number;
  onNovelUpdated?: () => void;
}

function safeHost(url: string): string {
  try {
    return new URL(url).host;
  } catch {
    return url;
  }
}

function deriveStatus(novel: NovelWithProgress): 'Done' | 'In progress' | 'New' {
  if (novel.total_chapters > 0 && novel.summarized_chapters >= novel.total_chapters) return 'Done';
  if (novel.summarized_chapters === 0) return 'New';
  return 'In progress';
}

function nextTriState(current: TriState): TriState {
  if (current === 'any') return 'include';
  if (current === 'include') return 'exclude';
  return 'any';
}

export function NovelDetailView({
  novel,
  chapters,
  onJobCreated,
  onDeleted,
  onBack,
  onReadChapter,
  onNovelUpdated,
}: NovelDetailViewProps) {
  const { toast } = useToast();
  const [dialogOpen, setDialogOpen] = useState(false);
  const [deleteDialogOpen, setDeleteDialogOpen] = useState(false);
  const [editOpen, setEditOpen] = useState(false);
  const [exportOpen, setExportOpen] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [retrying, setRetrying] = useState(false);
  const [retryError, setRetryError] = useState<string | null>(null);
  const [checkingUpdates, setCheckingUpdates] = useState(false);
  const [batchBusy, setBatchBusy] = useState<'ORIGINAL' | 'SUMMARY' | null>(null);
  const batchBusyRef = useRef(false);
  const chapterSearchRef = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && !e.shiftKey && !e.altKey && e.key.toLowerCase() === 'f') {
        if (document.querySelector('[role="dialog"]')) return;
        e.preventDefault();
        chapterSearchRef.current?.focus();
        chapterSearchRef.current?.select();
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, []);
  const [batchSize, setBatchSize] = useState<number>(() => {
    const raw = localStorage.getItem(`novel_batch_size_${novel.id}`);
    const parsed = raw ? parseInt(raw, 10) : 100;
    return Number.isFinite(parsed) && parsed >= 1 ? parsed : 100;
  });
  const [summarySettingsOpen, setSummarySettingsOpen] = useState(false);
  const [qualityChapter, setQualityChapter] = useState<Chapter | null>(null);
  const [failedExpanded, setFailedExpanded] = useState(false);
  const [synopsisExpanded, setSynopsisExpanded] = useState(false);
  const [bulkBusy, setBulkBusy] = useState<'rescrape' | 'resummarize' | null>(null);
  const [activeTab, setActiveTab] = useState<'chapters' | 'overview'>('chapters');
  const [jumpTarget, setJumpTarget] = useState<number | null>(null);

  const [railCollapsed, setRailCollapsed] = useState<boolean>(() => {
    try {
      return localStorage.getItem('ns.detail.railCollapsed') === '1';
    } catch {
      return false;
    }
  });

  const [density, setDensity] = useState<ChapterDensity>(() => {
    try {
      return localStorage.getItem('ns.detail.density') === 'compact' ? 'compact' : 'comfortable';
    } catch {
      return 'comfortable';
    }
  });

  const [showTitleNumbers, setShowTitleNumbers] = useState<boolean>(() => {
    try {
      return localStorage.getItem('ns.detail.showTitleNumbers') === '1';
    } catch {
      return false;
    }
  });

  const [visibleColumns, setVisibleColumns] = useState<ChapterVisibleColumns>(() => {
    try {
      const raw = localStorage.getItem('ns.detail.visibleColumns');
      if (raw) return { ...DEFAULT_VISIBLE_COLUMNS, ...JSON.parse(raw) };
    } catch {
      // ignore
    }
    return DEFAULT_VISIBLE_COLUMNS;
  });

  const [filterState, dispatchFilter] = useReducer(
    chapterFilterReducer,
    novel.id,
    (id) => {
      try {
        const raw = localStorage.getItem(`ns.detail.filters.${id}`);
        if (raw) return { ...DEFAULT_CHAPTER_FILTERS, ...JSON.parse(raw) };
      } catch {
        // ignore
      }
      return DEFAULT_CHAPTER_FILTERS;
    },
  );

  useEffect(() => {
    try {
      localStorage.setItem(`ns.detail.filters.${novel.id}`, JSON.stringify(filterState));
    } catch {
      // ignore
    }
  }, [novel.id, filterState]);

  useEffect(() => {
    try {
      localStorage.setItem('ns.detail.railCollapsed', railCollapsed ? '1' : '0');
    } catch {
      // ignore
    }
  }, [railCollapsed]);

  useEffect(() => {
    try {
      localStorage.setItem('ns.detail.density', density);
    } catch {
      // ignore
    }
  }, [density]);

  useEffect(() => {
    try {
      localStorage.setItem('ns.detail.showTitleNumbers', showTitleNumbers ? '1' : '0');
    } catch {
      // ignore
    }
  }, [showTitleNumbers]);

  useEffect(() => {
    try {
      localStorage.setItem('ns.detail.visibleColumns', JSON.stringify(visibleColumns));
    } catch {
      // ignore
    }
  }, [visibleColumns]);

  const readState = useChapterReadState(novel.id, { onChanged: onNovelUpdated });

  const readChapters = useMemo(() => {
    const set = new Set<number>();
    for (const ch of chapters) {
      if (ch.is_read) set.add(ch.chapter_index);
    }
    return set;
  }, [chapters]);

  const stats = useMemo(
    () => computeNovelDetailStats(chapters, readChapters, novel.total_chapters),
    [chapters, readChapters, novel.total_chapters],
  );

  const canonicalPos = useMemo(() => loadCanonicalPosition(novel.id, chapters.length), [novel.id, chapters.length]);
  const currentChapterIndex = useMemo(() => {
    if (!canonicalPos) return null;
    const ch = chapters.find((c) => c.id === canonicalPos.chapterId);
    return ch ? ch.chapter_index : null;
  }, [canonicalPos, chapters]);

  const firstUnreadChapter = useMemo(
    () =>
      chapters.find(
        (c) => c.summary_status === 'SUMMARIZED' && !readChapters.has(c.chapter_index),
      ) ?? chapters.find((c) => !readChapters.has(c.chapter_index)) ?? null,
    [chapters, readChapters],
  );

  const continueChapter = useMemo(() => {
    if (currentChapterIndex != null) {
      const found = chapters.find((c) => c.chapter_index === currentChapterIndex);
      if (found) return found;
    }
    return firstUnreadChapter ?? chapters[0] ?? null;
  }, [chapters, currentChapterIndex, firstUnreadChapter]);

  const continueTooltip = useMemo(() => {
    const posLabel =
      currentChapterIndex != null ? `Reading position: Chapter ${currentChapterIndex}` : 'Reading position: Not started';
    const unreadLabel = firstUnreadChapter
      ? `First unread: Chapter ${firstUnreadChapter.chapter_index}`
      : 'First unread: All read';
    return `${posLabel} · ${unreadLabel}`;
  }, [currentChapterIndex, firstUnreadChapter]);

  const filteredChapters = useMemo(
    () => filterAndSortChapters(chapters, filterState).items,
    [chapters, filterState],
  );

  const selection = useChapterSelection(filteredChapters);
  // Already-SUMMARIZED chapters in the current selection: the selection
  // bar's Summarize skips them (re-summarizing would waste a provider
  // call and, historically, demote the good summary on failure). The
  // backend bulk endpoint enforces the same skip authoritatively.
  const summarizedSelectedCount = useMemo(() => {
    const byIndex = new Map(chapters.map((c) => [c.chapter_index, c]));
    let count = 0;
    for (const idx of selection.selected) {
      if (byIndex.get(idx)?.summary_status === 'SUMMARIZED') count += 1;
    }
    return count;
  }, [chapters, selection.selected]);
  // Effective prompt preset (Settings → Providers) shown in the selection
  // bar so the style a Summarize job will send is visible before running.
  const promptPresetLabel = useEffectivePromptPreset(selection.selected.size > 0);

  const failed = useMemo(() => failedChapters(chapters), [chapters]);
  const errorTypesCount = useMemo(() => {
    const codes = new Set(failed.map((c) => c.error_code ?? 'UNKNOWN'));
    return codes.size;
  }, [failed]);

  const tableSort: ChapterSort | undefined = useMemo(() => {
    if (filterState.sort === 'index_asc') return { key: 'index', dir: 'asc' };
    if (filterState.sort === 'index_desc') return { key: 'index', dir: 'desc' };
    return undefined;
  }, [filterState.sort]);

  const handleTableSortChange = (next: ChapterSort) => {
    if (next.key === 'index') {
      dispatchFilter({
        type: 'set_sort',
        value: next.dir === 'asc' ? 'index_asc' : 'index_desc',
      });
    }
  };

  async function handleRetryFailed() {
    setRetrying(true);
    setRetryError(null);
    try {
      await dataService.createJob({ novel_id: novel.id, chapter_indices: failed.map((c) => c.chapter_index) } as never);
      toast({
        variant: 'success',
        title: 'Retry job queued',
        description: `${failed.length} failed chapter${failed.length === 1 ? '' : 's'} queued.`,
      });
      onJobCreated();
    } catch (err) {
      setRetryError(apiErrorMessage(err));
    } finally {
      setRetrying(false);
    }
  }

  async function handleBatchNext(mode: 'ORIGINAL' | 'SUMMARY') {
    if (batchBusyRef.current) return;
    batchBusyRef.current = true;
    setBatchBusy(mode);
    try {
      const sorted = [...chapters].sort((a, b) => a.chapter_index - b.chapter_index);
      if (mode === 'ORIGINAL') {
        const lastScraped = sorted.reduce(
          (max, c) => (c.scrape_status === 'SCRAPED' && c.chapter_index > max ? c.chapter_index : max),
          0,
        );
        const candidates = sorted.filter(
          (c) => c.chapter_index > lastScraped && c.scrape_status !== 'SCRAPED',
        );
        if (candidates.length === 0) {
          toast({
            variant: 'info',
            title: 'No chapters to scrape',
            description:
              lastScraped > 0
                ? `All chapters after #${lastScraped} are already scraped.`
                : 'All chapters are already scraped.',
          });
          return;
        }
        const batch = candidates.slice(0, batchSize);
        const start = batch[0].chapter_index;
        const end = batch[batch.length - 1].chapter_index;
        await dataService.createJob({
          novel_id: novel.id,
          start_chapter_index: start,
          end_chapter_index: end,
          output_mode: 'ORIGINAL',
        });
        toast({
          variant: 'success',
          title: `Queued scrape for ${batch.length} chapter${batch.length === 1 ? '' : 's'}`,
          description: `Chapters ${start}–${end}`,
        });
      } else {
        const lastSummarized = sorted.reduce(
          (max, c) =>
            c.summary_status === 'SUMMARIZED' && c.chapter_index > max ? c.chapter_index : max,
          0,
        );
        const candidates = sorted.filter(
          (c) =>
            c.chapter_index > lastSummarized &&
            c.scrape_status === 'SCRAPED' &&
            c.summary_status !== 'SUMMARIZED',
        );
        if (candidates.length === 0) {
          toast({
            variant: 'info',
            title: 'No chapters ready to summarize',
            description:
              lastSummarized > 0
                ? `No scraped chapters ready after #${lastSummarized}. Scrape more chapters first.`
                : 'No scraped chapters ready to summarize. Scrape chapters first.',
          });
          return;
        }
        const batch = candidates.slice(0, batchSize);
        const start = batch[0].chapter_index;
        const end = batch[batch.length - 1].chapter_index;
        await dataService.createJob({
          novel_id: novel.id,
          start_chapter_index: start,
          end_chapter_index: end,
          output_mode: 'SUMMARY',
        });
        toast({
          variant: 'success',
          title: `Queued summary for ${batch.length} chapter${batch.length === 1 ? '' : 's'}`,
          description: `Chapters ${start}–${end}`,
        });
      }
      onJobCreated?.();
    } catch (err) {
      toast({
        variant: 'error',
        title: `Could not queue ${mode === 'ORIGINAL' ? 'scrape' : 'summary'} job`,
        description: apiErrorMessage(err),
      });
    } finally {
      batchBusyRef.current = false;
      setBatchBusy(null);
    }
  }

  async function handleCheckUpdates() {
    setCheckingUpdates(true);
    try {
      const res = await dataService.checkNovelChapters(novel.id);
      const added = res.new_chapters?.length ?? 0;
      toast({
        variant: 'success',
        title: added > 0 ? `Found ${added} new chapter${added === 1 ? '' : 's'}` : 'Up to date',
        description: `Total chapters on source: ${res.total_remote}`,
      });
      onNovelUpdated?.();
    } catch (err) {
      toast({ variant: 'error', title: 'Update check failed', description: apiErrorMessage(err) });
    } finally {
      setCheckingUpdates(false);
    }
  }

  async function handleDelete() {
    setDeleting(true);
    try {
      await dataService.deleteNovel(novel.id);
      setDeleteDialogOpen(false);
      onDeleted();
    } catch (err) {
      toast({ variant: 'error', title: 'Could not delete novel', description: apiErrorMessage(err) });
    } finally {
      setDeleting(false);
    }
  }

  const statusLabel = deriveStatus(novel);
  const synopsis = (novel as NovelWithProgress & { synopsis?: string | null }).synopsis ?? null;

  const activeFilterChips: Array<{ key: string; label: string; onRemove: () => void }> = [];
  (['read', 'unread'] as const).forEach((k) => {
    const v = filterState.reading[k];
    if (v !== 'any') {
      activeFilterChips.push({
        key: `reading-${k}`,
        label: `${v === 'exclude' ? 'Not ' : ''}${k}`,
        onRemove: () => dispatchFilter({ type: 'set_reading', key: k, value: 'any' }),
      });
    }
  });
  (['scraped', 'unscraped', 'failed'] as const).forEach((k) => {
    const v = filterState.scrape[k];
    if (v !== 'any') {
      activeFilterChips.push({
        key: `scrape-${k}`,
        label: `Scrape: ${v === 'exclude' ? 'not ' : ''}${k}`,
        onRemove: () => dispatchFilter({ type: 'set_scrape', key: k, value: 'any' }),
      });
    }
  });
  (['summarized', 'pending', 'failed', 'qualityFlagged'] as const).forEach((k) => {
    const v = filterState.summary[k];
    if (v !== 'any') {
      const labelName = k === 'qualityFlagged' ? 'quality-flagged' : k;
      activeFilterChips.push({
        key: `summary-${k}`,
        label: `Summary: ${v === 'exclude' ? 'not ' : ''}${labelName}`,
        onRemove: () => dispatchFilter({ type: 'set_summary', key: k, value: 'any' }),
      });
    }
  });

  const activeFilterCount = activeFilterChips.length;

  return (
    <Page className="detail-page">
      {/* Breadcrumb bar */}
      <div className="detail__breadcrumb">
        <Button variant="ghost" size="sm" onClick={onBack}>
          <ChevronLeftIcon size={14} />
          Library
        </Button>
        <ChevronRight size={14} className="detail__breadcrumb-sep" aria-hidden="true" />
        <span className="detail__breadcrumb-title">{novel.title}</span>
        <div className="detail__breadcrumb-spacer" />
        <IconButton
          aria-label={railCollapsed ? 'Expand info rail' : 'Collapse info rail'}
          title={railCollapsed ? 'Expand info rail' : 'Collapse info rail'}
          onClick={() => setRailCollapsed((v) => !v)}
          className="detail__rail-toggle"
        >
          {railCollapsed ? <PanelLeftOpen size={16} /> : <PanelLeftClose size={16} />}
        </IconButton>
      </div>

      {/* Two-column layout */}
      <div className={`detail__columns${railCollapsed ? ' is-rail-collapsed' : ''}`}>
        {/* Left Sticky Info Rail */}
        {!railCollapsed && (
          <aside className="detail__rail" aria-label="Novel information">
            <div className="detail__rail-hero">
              <div className="detail__rail-cover">
                <NovelCover novelId={novel.id} title={novel.title} />
              </div>
              <div className="detail__rail-meta">
                <h1 className="detail__title">{novel.title}</h1>
                {novel.author && <p className="detail__author">{novel.author}</p>}
                <a
                  href={novel.source_url}
                  target="_blank"
                  rel="noreferrer"
                  className="detail__source-link"
                >
                  <span>{safeHost(novel.source_url)}</span>
                  <ExternalLink size={12} aria-hidden="true" />
                </a>
                <div className="detail__status-row">
                  <Chip className={`detail__status-chip is-${statusLabel.toLowerCase().replace(/\s+/g, '-')}`}>
                    {statusLabel}
                  </Chip>
                  <Tooltip content={`${stats.readCount.toLocaleString()} / ${stats.totalCount.toLocaleString()} chapters`}>
                    <Chip>
                      Read {stats.readPercent}%
                    </Chip>
                  </Tooltip>
                </div>
              </div>
            </div>

            {synopsis && (
              <div className="detail__synopsis-wrap">
                <p className={`detail__synopsis${synopsisExpanded ? ' is-expanded' : ''}`}>
                  {synopsis}
                </p>
                <button
                  type="button"
                  className="detail__synopsis-more"
                  onClick={() => setSynopsisExpanded((v) => !v)}
                >
                  {synopsisExpanded ? 'Less' : 'More'}
                </button>
              </div>
            )}

            {/* Compact 2-column stat list */}
            <dl className="detail__stat-grid">
              <div className="detail__stat-item">
                <dt>Read</dt>
                <dd>
                  {stats.readCount.toLocaleString()} / {stats.totalCount.toLocaleString()}
                </dd>
              </div>
              <div className="detail__stat-item">
                <dt>Summarized</dt>
                <dd>{stats.summarizedCount.toLocaleString()}</dd>
              </div>
              <div className="detail__stat-item">
                <dt>Scraped</dt>
                <dd>{stats.scrapedCount.toLocaleString()}</dd>
              </div>
              <div className="detail__stat-item">
                <dt>Read time left</dt>
                <dd>
                  <Tooltip
                    content={`Estimated from ~${stats.avgWordsPerChapter.toLocaleString()} words/chapter × ${stats.unreadCount.toLocaleString()} unread chapters`}
                  >
                    <span>{stats.readTimeLeftLabel}</span>
                  </Tooltip>
                </dd>
              </div>
              <div className="detail__stat-item">
                <dt>Last read</dt>
                <dd title={stats.lastReadTooltip}>{stats.lastReadLabel}</dd>
              </div>
              <div className="detail__stat-item">
                <dt>Words (scraped)</dt>
                <dd>{stats.scrapedWords.toLocaleString()}</dd>
              </div>
            </dl>

            {/* Horizontal ButtonGroup */}
            <div className="detail__actions">
              <ButtonGroup className="detail__action-group">
                {continueChapter && (
                  <Tooltip content={continueTooltip}>
                    <Button
                      variant="primary"
                      size="sm"
                      onClick={() => onReadChapter(continueChapter)}
                    >
                      <BookOpen size={14} aria-hidden="true" />
                      Continue reading
                    </Button>
                  </Tooltip>
                )}
                <Button variant="secondary" size="sm" onClick={() => setDialogOpen(true)}>
                  <PlusIcon size={14} />
                  Create job
                </Button>
                <Button
                  variant="secondary"
                  size="sm"
                  disabled={batchBusy !== null}
                  onClick={() => void handleBatchNext('ORIGINAL')}
                >
                  {batchBusy === 'ORIGINAL' ? 'Queuing…' : `Scrape next ${batchSize}`}
                </Button>
                <Button
                  variant="secondary"
                  size="sm"
                  disabled={batchBusy !== null}
                  onClick={() => void handleBatchNext('SUMMARY')}
                >
                  {batchBusy === 'SUMMARY' ? 'Queuing…' : `Summarize next ${batchSize}`}
                </Button>
                <Button
                  variant="secondary"
                  size="sm"
                  disabled={checkingUpdates}
                  onClick={handleCheckUpdates}
                >
                  <RefreshCw size={14} aria-hidden="true" />
                  {checkingUpdates ? 'Checking…' : 'Check for updates'}
                </Button>
                <Button variant="secondary" size="sm" onClick={() => setExportOpen(true)}>
                  <Download size={14} aria-hidden="true" />
                  Export
                </Button>
                <DropdownMenu.Root>
                  <DropdownMenu.Trigger asChild>
                    <IconButton
                      aria-label="More novel actions"
                      title="More novel actions"
                    >
                      <MoreHorizontal size={15} aria-hidden="true" />
                    </IconButton>
                  </DropdownMenu.Trigger>
                  <DropdownMenu.Portal>
                    <DropdownMenu.Content className="ui-menu" align="end" sideOffset={4}>
                      <DropdownMenu.Item className="ui-menu__item" onSelect={() => setEditOpen(true)}>
                        <PencilIcon size={14} />
                        Edit novel
                      </DropdownMenu.Item>
                      <DropdownMenu.Item
                        className="ui-menu__item"
                        onSelect={() => setSummarySettingsOpen(true)}
                      >
                        <Settings size={14} aria-hidden="true" />
                        Summary settings
                      </DropdownMenu.Item>
                      <DropdownMenu.Separator className="ui-menu__sep" />
                      <DropdownMenu.Item
                        className="ui-menu__item ui-menu__item--danger"
                        onSelect={() => setDeleteDialogOpen(true)}
                      >
                        <TrashIcon size={14} />
                        Delete novel
                      </DropdownMenu.Item>
                    </DropdownMenu.Content>
                  </DropdownMenu.Portal>
                </DropdownMenu.Root>
              </ButtonGroup>
            </div>
          </aside>
        )}

        {/* Right Main Pane */}
        <div className="detail__main">
          {/* Tabs */}
          <div className="detail__tabs" role="tablist" aria-label="Novel sections">
            <button
              type="button"
              role="tab"
              aria-selected={activeTab === 'chapters'}
              className={`detail__tab${activeTab === 'chapters' ? ' is-active' : ''}`}
              onClick={() => setActiveTab('chapters')}
            >
              <span>Chapters</span>
              <span className="detail__tab-badge">{chapters.length.toLocaleString()}</span>
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={activeTab === 'overview'}
              className={`detail__tab${activeTab === 'overview' ? ' is-active' : ''}`}
              onClick={() => setActiveTab('overview')}
            >
              <span>Overview &amp; Notes</span>
            </button>
          </div>

          {activeTab === 'chapters' ? (
            <div className="detail__chapters-pane">
              {/* Slim 40px failed-chapters alert row */}
              {failed.length > 0 && (
                <div className="detail__failed-strip">
                  <div className="detail__failed-row">
                    <AlertTriangle size={15} className="detail__failed-icon" aria-hidden="true" />
                    <span className="detail__failed-text">
                      {failed.length} failed · {errorTypesCount} error type{errorTypesCount === 1 ? '' : 's'}
                    </span>
                    <div className="detail__failed-actions">
                      <Button
                        size="sm"
                        variant="secondary"
                        disabled={retrying}
                        onClick={handleRetryFailed}
                      >
                        {retrying ? 'Retrying…' : 'Retry failed chapters'}
                      </Button>
                      <Button
                        size="sm"
                        variant="ghost"
                        onClick={() => setFailedExpanded((v) => !v)}
                      >
                        {failedExpanded ? 'Hide details' : 'Details'}
                      </Button>
                    </div>
                  </div>
                  {retryError && <p className="detail__failed-err">{retryError}</p>}
                  {failedExpanded && (
                    <div className="detail__failed-drawer">
                      <FailedChapterPanel
                        chapters={chapters}
                        onRetry={handleRetryFailed}
                        retrying={retrying}
                      />
                    </div>
                  )}
                </div>
              )}

              {/* Minimap */}
              <ChapterMiniMap
                chapters={chapters}
                readChapters={readChapters}
                currentChapterIndex={currentChapterIndex}
                onJumpToChapter={(idx) => setJumpTarget(idx)}
              />

              {/* Single-row Toolbar */}
              <div className="detail__toolbar" role="toolbar" aria-label="Chapter controls">
                <SearchInput
                  ref={chapterSearchRef}
                  containerClassName="detail__search"
                  placeholder="Search title, #12, or 12-40… (Ctrl+F)"
                  value={filterState.search}
                  onValueChange={(value) => dispatchFilter({ type: 'set_search', value })}
                  aria-label="Search chapters"
                  clearLabel="Clear chapter search"
                />

                {/* Tri-state Filter Popover */}
                <Popover.Root>
                  <Popover.Trigger asChild>
                    <Button size="sm" variant="secondary">
                      <Filter size={14} aria-hidden="true" />
                      Filter
                      {activeFilterCount > 0 && (
                        <span className="detail__filter-badge">{activeFilterCount}</span>
                      )}
                    </Button>
                  </Popover.Trigger>
                  <Popover.Portal>
                    <Popover.Content className="ui-popover detail__filter-popover" align="start" sideOffset={6}>
                      <div className="detail__filter-section">
                        <span className="detail__filter-heading">Reading</span>
                        <div className="detail__filter-pills">
                          {(['read', 'unread'] as const).map((k) => {
                            const val = filterState.reading[k];
                            return (
                              <button
                                key={k}
                                type="button"
                                className={`detail__tri-pill is-${val}`}
                                onClick={() =>
                                  dispatchFilter({
                                    type: 'set_reading',
                                    key: k,
                                    value: nextTriState(val),
                                  })
                                }
                              >
                                {val === 'exclude' ? `Not ${k}` : k}
                              </button>
                            );
                          })}
                        </div>
                      </div>

                      <div className="detail__filter-section">
                        <span className="detail__filter-heading">Scrape</span>
                        <div className="detail__filter-pills">
                          {(['scraped', 'unscraped', 'failed'] as const).map((k) => {
                            const val = filterState.scrape[k];
                            return (
                              <button
                                key={k}
                                type="button"
                                className={`detail__tri-pill is-${val}`}
                                onClick={() =>
                                  dispatchFilter({
                                    type: 'set_scrape',
                                    key: k,
                                    value: nextTriState(val),
                                  })
                                }
                              >
                                {val === 'exclude' ? `Not ${k}` : k}
                              </button>
                            );
                          })}
                        </div>
                      </div>

                      <div className="detail__filter-section">
                        <span className="detail__filter-heading">Summary</span>
                        <div className="detail__filter-pills">
                          {(['summarized', 'pending', 'failed', 'qualityFlagged'] as const).map((k) => {
                            const val = filterState.summary[k];
                            const label = k === 'qualityFlagged' ? 'quality-flagged' : k;
                            return (
                              <button
                                key={k}
                                type="button"
                                className={`detail__tri-pill is-${val}`}
                                onClick={() =>
                                  dispatchFilter({
                                    type: 'set_summary',
                                    key: k,
                                    value: nextTriState(val),
                                  })
                                }
                              >
                                {val === 'exclude' ? `Not ${label}` : label}
                              </button>
                            );
                          })}
                        </div>
                      </div>
                    </Popover.Content>
                  </Popover.Portal>
                </Popover.Root>

                {/* Sort menu */}
                <DropdownMenu.Root>
                  <DropdownMenu.Trigger asChild>
                    <Button size="sm" variant="secondary">
                      Sort
                    </Button>
                  </DropdownMenu.Trigger>
                  <DropdownMenu.Portal>
                    <DropdownMenu.Content className="ui-menu" align="end" sideOffset={4}>
                      <DropdownMenu.RadioGroup
                        value={filterState.sort}
                        onValueChange={(value) =>
                          dispatchFilter({ type: 'set_sort', value: value as FilterSortKey })
                        }
                      >
                        {(
                          [
                            ['index_asc', 'Chapter number (asc)'],
                            ['index_desc', 'Chapter number (desc)'],
                            ['recently_read', 'Recently read'],
                            ['recently_summarized', 'Recently summarized'],
                          ] as Array<[FilterSortKey, string]>
                        ).map(([k, label]) => (
                          <DropdownMenu.RadioItem
                            key={k}
                            value={k}
                            className={`ui-menu__item${filterState.sort === k ? ' is-active' : ''}`}
                          >
                            <span className="ui-menu__indicator">
                              <DropdownMenu.ItemIndicator>
                                <Check size={12} aria-hidden="true" />
                              </DropdownMenu.ItemIndicator>
                            </span>
                            {label}
                          </DropdownMenu.RadioItem>
                        ))}
                      </DropdownMenu.RadioGroup>
                    </DropdownMenu.Content>
                  </DropdownMenu.Portal>
                </DropdownMenu.Root>

                {/* Jump Segmented Control */}
                <ButtonGroup aria-label="Jump to chapter">
                  <Button
                    size="sm"
                    variant="secondary"
                    disabled={currentChapterIndex == null}
                    onClick={() => currentChapterIndex != null && setJumpTarget(currentChapterIndex)}
                  >
                    Current
                  </Button>
                  <Button
                    size="sm"
                    variant="secondary"
                    disabled={!firstUnreadChapter}
                    onClick={() =>
                      firstUnreadChapter && setJumpTarget(firstUnreadChapter.chapter_index)
                    }
                  >
                    First unread
                  </Button>
                  <Button
                    size="sm"
                    variant="secondary"
                    disabled={chapters.length === 0}
                    onClick={() =>
                      chapters.length > 0 &&
                      setJumpTarget(chapters[chapters.length - 1].chapter_index)
                    }
                  >
                    Last
                  </Button>
                </ButtonGroup>

                {/* Density Toggle */}
                <Tooltip content={density === 'comfortable' ? 'Switch to compact rows' : 'Switch to comfortable rows'}>
                  <IconButton
                    aria-label="Toggle row density"
                    onClick={() =>
                      setDensity((d) => (d === 'comfortable' ? 'compact' : 'comfortable'))
                    }
                  >
                    <Rows3 size={15} aria-hidden="true" />
                  </IconButton>
                </Tooltip>

                {/* Column Visibility Menu */}
                <DropdownMenu.Root>
                  <DropdownMenu.Trigger asChild>
                    <IconButton
                      aria-label="Column visibility"
                      title="Columns & numbering"
                    >
                      <Columns3 size={15} aria-hidden="true" />
                    </IconButton>
                  </DropdownMenu.Trigger>
                  <DropdownMenu.Portal>
                    <DropdownMenu.Content className="ui-menu" align="end" sideOffset={4}>
                      <DropdownMenu.CheckboxItem
                        className="ui-menu__item"
                        checked={visibleColumns.length}
                        onCheckedChange={(c) =>
                          setVisibleColumns((v) => ({ ...v, length: Boolean(c) }))
                        }
                      >
                        <span className="ui-menu__indicator">
                          <DropdownMenu.ItemIndicator>
                            <Check size={12} aria-hidden="true" />
                          </DropdownMenu.ItemIndicator>
                        </span>
                        Length
                      </DropdownMenu.CheckboxItem>
                      <DropdownMenu.CheckboxItem
                        className="ui-menu__item"
                        checked={visibleColumns.read}
                        onCheckedChange={(c) =>
                          setVisibleColumns((v) => ({ ...v, read: Boolean(c) }))
                        }
                      >
                        <span className="ui-menu__indicator">
                          <DropdownMenu.ItemIndicator>
                            <Check size={12} aria-hidden="true" />
                          </DropdownMenu.ItemIndicator>
                        </span>
                        Read status
                      </DropdownMenu.CheckboxItem>
                      <DropdownMenu.CheckboxItem
                        className="ui-menu__item"
                        checked={visibleColumns.scrape}
                        onCheckedChange={(c) =>
                          setVisibleColumns((v) => ({ ...v, scrape: Boolean(c) }))
                        }
                      >
                        <span className="ui-menu__indicator">
                          <DropdownMenu.ItemIndicator>
                            <Check size={12} aria-hidden="true" />
                          </DropdownMenu.ItemIndicator>
                        </span>
                        Scrape status
                      </DropdownMenu.CheckboxItem>
                      <DropdownMenu.CheckboxItem
                        className="ui-menu__item"
                        checked={visibleColumns.summary}
                        onCheckedChange={(c) =>
                          setVisibleColumns((v) => ({ ...v, summary: Boolean(c) }))
                        }
                      >
                        <span className="ui-menu__indicator">
                          <DropdownMenu.ItemIndicator>
                            <Check size={12} aria-hidden="true" />
                          </DropdownMenu.ItemIndicator>
                        </span>
                        Summary status
                      </DropdownMenu.CheckboxItem>
                      <DropdownMenu.Separator className="ui-menu__sep" />
                      <DropdownMenu.CheckboxItem
                        className="ui-menu__item"
                        checked={showTitleNumbers}
                        onCheckedChange={(c) => setShowTitleNumbers(Boolean(c))}
                      >
                        <span className="ui-menu__indicator">
                          <DropdownMenu.ItemIndicator>
                            <Check size={12} aria-hidden="true" />
                          </DropdownMenu.ItemIndicator>
                        </span>
                        Show title numbers
                      </DropdownMenu.CheckboxItem>
                    </DropdownMenu.Content>
                  </DropdownMenu.Portal>
                </DropdownMenu.Root>

                <span className="detail__showing-count">
                  Showing {filteredChapters.length.toLocaleString()} of {chapters.length.toLocaleString()}
                </span>
              </div>

              {/* Active Filter Chips */}
              {activeFilterChips.length > 0 && (
                <div className="detail__active-filters">
                  {activeFilterChips.map((chip) => (
                    <Chip key={chip.key} className="detail__active-chip">
                      <span>{chip.label}</span>
                      <button
                        type="button"
                        className="detail__chip-x"
                        aria-label={`Remove ${chip.label} filter`}
                        onClick={chip.onRemove}
                      >
                        <X size={11} />
                      </button>
                    </Chip>
                  ))}
                  <Button
                    size="sm"
                    variant="ghost"
                    onClick={() => dispatchFilter({ type: 'clear_all' })}
                  >
                    Clear all
                  </Button>
                </div>
              )}

              {/* Selection Bar */}
              {selection.selected.size > 0 && (
                <div className="detail__selection-bar" role="region" aria-label="Bulk chapter actions">
                  <span className="detail__selection-count">
                    {selection.selected.size} selected
                  </span>
                  {promptPresetLabel !== null && (
                    <span className="detail__muted-hint">Prompt: {promptPresetLabel}</span>
                  )}
                  <Button
                    size="sm"
                    variant="secondary"
                    disabled={bulkBusy !== null}
                    onClick={async () => {
                      const indices = Array.from(selection.selected);
                      setBulkBusy('rescrape');
                      try {
                        await dataService.bulkChapterAction(novel.id, {
                          chapter_indices: indices,
                          action: 'rescrape',
                        });
                        toast({
                          variant: 'success',
                          title: 'Scrape job queued',
                          description: `Scraping ${indices.length} selected ${indices.length === 1 ? 'chapter' : 'chapters'}.`,
                        });
                        selection.clearSelection();
                        onJobCreated();
                      } catch (err: unknown) {
                        toast({
                          variant: 'error',
                          title: 'Could not start scrape job',
                          description: apiErrorMessage(err),
                        });
                      } finally {
                        setBulkBusy(null);
                      }
                    }}
                  >
                    {bulkBusy === 'rescrape' ? 'Scraping…' : 'Scrape'}
                  </Button>
                  <Button
                    size="sm"
                    variant="secondary"
                    disabled={
                      bulkBusy !== null ||
                      selection.selected.size - summarizedSelectedCount === 0
                    }
                    title={
                      summarizedSelectedCount > 0
                        ? `${summarizedSelectedCount} selected already summarized — skipped`
                        : undefined
                    }
                    onClick={async () => {
                      const byIndex = new Map(chapters.map((c) => [c.chapter_index, c]));
                      const indices = Array.from(selection.selected).filter(
                        (idx) => byIndex.get(idx)?.summary_status !== 'SUMMARIZED',
                      );
                      const skipped = selection.selected.size - indices.length;
                      if (indices.length === 0) {
                        toast({
                          variant: 'info',
                          title: 'Nothing to summarize',
                          description: 'All selected chapters are already summarized.',
                        });
                        return;
                      }
                      setBulkBusy('resummarize');
                      try {
                        const res = await dataService.bulkChapterAction(novel.id, {
                          chapter_indices: indices,
                          action: 'resummarize',
                        });
                        if (res.job_id == null && res.affected_count === 0) {
                          // Server-side race: everything became SUMMARIZED
                          // between render and submit.
                          toast({
                            variant: 'info',
                            title: 'Nothing to summarize',
                            description: 'All selected chapters are already summarized.',
                          });
                          return;
                        }
                        const totalSkipped = skipped + (res.skipped_count ?? 0);
                        toast({
                          variant: 'success',
                          title: 'Summarize job queued',
                          description:
                            `Summarizing ${indices.length} selected ${indices.length === 1 ? 'chapter' : 'chapters'}.` +
                            (totalSkipped > 0
                              ? ` Skipped ${totalSkipped} already summarized.`
                              : ''),
                        });
                        selection.clearSelection();
                        onJobCreated();
                      } catch (err: unknown) {
                        toast({
                          variant: 'error',
                          title: 'Could not start summarize job',
                          description: apiErrorMessage(err),
                        });
                      } finally {
                        setBulkBusy(null);
                      }
                    }}
                  >
                    {bulkBusy === 'resummarize' ? 'Summarizing…' : 'Summarize'}
                  </Button>
                  <Button
                    size="sm"
                    variant="secondary"
                    disabled={bulkBusy !== null}
                    onClick={() => {
                      readState.markRead(Array.from(selection.selected));
                      selection.clearSelection();
                    }}
                  >
                    Mark read
                  </Button>
                  <Button
                    size="sm"
                    variant="secondary"
                    disabled={bulkBusy !== null}
                    onClick={() => {
                      readState.markUnread(Array.from(selection.selected));
                      selection.clearSelection();
                    }}
                  >
                    Mark unread
                  </Button>
                  <Button
                    size="sm"
                    variant="ghost"
                    disabled={bulkBusy !== null}
                    onClick={selection.clearSelection}
                  >
                    <XIcon size={13} />
                    Clear
                  </Button>
                </div>
              )}

              {/* Single-surface Chapter Table */}
              <div className="detail__table-surface">
                {chapters.length === 0 ? (
                  <EmptyState
                    title="No chapters yet"
                    hint="Create a scrape job to fetch chapters from the source."
                    action={
                      <Button variant="primary" size="sm" onClick={() => setDialogOpen(true)}>
                        Create job
                      </Button>
                    }
                  />
                ) : (
                  <ChapterTable
                    chapters={filteredChapters}
                    novelId={novel.id}
                    readChapters={readChapters}
                    currentChapterIndex={currentChapterIndex}
                    sort={tableSort}
                    onSortChange={handleTableSortChange}
                    onRead={onReadChapter}
                    onQuality={(ch) => setQualityChapter(ch)}
                    onMarkRead={(ch, read) =>
                      read ? readState.markRead([ch.chapter_index]) : readState.markUnread([ch.chapter_index])
                    }
                    onMarkPreviousRead={(ch) => readState.markPrevious(ch.chapter_index, true)}
                    selectable
                    selected={selection.selected}
                    onToggleSelected={(idx) => selection.toggleRow(idx, false)}
                    onSetSelected={(next) => selection.setSelected(new Set(next))}
                    onToggleSelectAll={() =>
                      selection.selected.size === filteredChapters.length
                        ? selection.clearSelection()
                        : selection.selectAllVisible()
                    }
                    jumpToChapterIndex={jumpTarget}
                    density={density}
                    showTitleNumbers={showTitleNumbers}
                    visibleColumns={visibleColumns}
                  />
                )}
              </div>
            </div>
          ) : (
            <div className="detail__overview-pane">
              <p className="detail__author">
                {novel.title} · {chapters.length.toLocaleString()} chapters
              </p>
            </div>
          )}
        </div>
      </div>

      {/* Dialogs */}
      <CreateJobDialog
        open={dialogOpen}
        novel={novel}
        chapters={chapters}
        onClose={() => setDialogOpen(false)}
        onCreated={() => {
          setDialogOpen(false);
          onJobCreated();
        }}
      />

      <EditNovelDialog
        open={editOpen}
        novel={novel}
        onClose={() => setEditOpen(false)}
        onSaved={() => {
          setEditOpen(false);
          onNovelUpdated?.();
        }}
      />

      {exportOpen && (
        <Dialog
          open={exportOpen}
          onOpenChange={(open) => !open && setExportOpen(false)}
          title="Export novel"
          description="Use the Queue view to export completed summarization jobs."
        >
          <div className="dialog__actions">
            <Button variant="secondary" onClick={() => setExportOpen(false)}>
              Close
            </Button>
          </div>
        </Dialog>
      )}

      <NovelSummarySettingsDialog
        open={summarySettingsOpen}
        novel={novel}
        onClose={() => {
          setSummarySettingsOpen(false);
          const raw = localStorage.getItem(`novel_batch_size_${novel.id}`);
          const parsed = raw ? parseInt(raw, 10) : 100;
          setBatchSize(Number.isFinite(parsed) && parsed >= 1 ? parsed : 100);
        }}
        onSaved={() => {
          setSummarySettingsOpen(false);
          const raw = localStorage.getItem(`novel_batch_size_${novel.id}`);
          const parsed = raw ? parseInt(raw, 10) : 100;
          setBatchSize(Number.isFinite(parsed) && parsed >= 1 ? parsed : 100);
          onNovelUpdated?.();
        }}
      />

      {qualityChapter && (
        <ChapterQualityDialog
          open
          chapter={qualityChapter}
          onClose={() => setQualityChapter(null)}
          onChanged={() => onNovelUpdated?.()}
        />
      )}

      <Dialog
        open={deleteDialogOpen}
        onOpenChange={(open) => !open && !deleting && setDeleteDialogOpen(false)}
        title="Delete novel"
        description={`Delete "${novel.title}" and all its chapters and summaries? This cannot be undone.`}
      >
        <div className="dialog__actions">
          <Button
            variant="secondary"
            disabled={deleting}
            onClick={() => setDeleteDialogOpen(false)}
          >
            Cancel
          </Button>
          <Button variant="danger" disabled={deleting} onClick={handleDelete}>
            {deleting ? 'Deleting…' : 'Delete'}
          </Button>
        </div>
      </Dialog>
    </Page>
  );
}
