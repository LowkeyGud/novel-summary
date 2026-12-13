import { useEffect, useState, useMemo } from 'react';
import type {
  Chapter,
  Collection,
  JobStatus,
  Novel,
  NovelWithProgress,
  TocEntry,
} from '../../../contracts/entities';
import * as dataService from '../lib/dataService';
import { apiErrorMessage } from '../lib/api';
import { getLastReadChapter } from '../lib/readingProgress';
import { useUIStore } from '../lib/stores/uiStore';
import { AddNovelDialog } from '../components/AddNovelDialog';
import { ImportNovelDialog } from '../components/ImportNovelDialog';
import { ManageShelvesDialog } from '../components/ManageShelvesDialog';
import { SetCoverDialog } from '../components/SetCoverDialog';
import { Badge } from '../components/Badge';
import { Button } from '../components/Button';
import { CreateJobDialog } from '../components/CreateJobDialog';
import { EmptyState } from '../components/EmptyState';
import { ErrorState } from '../components/ErrorState';
import { LoadingSkeleton } from '../components/LoadingSkeleton';
import { Select } from '../components/Select';
import { Tooltip } from '../components/Tooltip';
import { useToast } from '../components/Toast';
import { BookOpenIcon, HistoryIcon, PlusIcon } from '../components/icons';
import { ProgressBar } from '../components/ProgressBar';
import { NovelCover } from '../components/NovelCover';

export interface LibraryViewProps {
  onOpenNovel: (novel: Novel | NovelWithProgress) => void;
  onJobCreated: () => void;
  onOpenReader?: (novelId: number, chapterIndex: number, fullscreen?: boolean) => void;
  onNavigateQueue?: () => void;
}

interface JobPreset {
  novel: NovelWithProgress;
  chapters: Chapter[];
}

const UNFINISHED_JOB_STATUSES: ReadonlySet<JobStatus> = new Set([
  'QUEUED',
  'SCRAPING',
  'SUMMARIZING',
  'EXPORTING',
  'PAUSED',
]);

function deriveNovelStatus(novel: NovelWithProgress): 'DONE' | 'IN PROGRESS' | 'NEW' {
  if (novel.summarized_chapters >= novel.total_chapters && novel.total_chapters > 0) return 'DONE';
  if (novel.summarized_chapters === 0) return 'NEW';
  return 'IN PROGRESS';
}

const SORT_OPTIONS = [
  { value: 'recent', label: 'Sort: Recently Read' },
  { value: 'title', label: 'Sort: Title (A-Z)' },
  { value: 'progress', label: 'Sort: Summary Progress' },
  { value: 'custom', label: 'Sort: Custom Order' },
];

export function LibraryView({
  onOpenNovel,
  onJobCreated,
  onOpenReader,
  onNavigateQueue,
}: LibraryViewProps) {
  const { toast } = useToast();
  const [novels, setNovels] = useState<NovelWithProgress[] | null>(null);
  const [collections, setCollections] = useState<Collection[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [reloadNonce, setReloadNonce] = useState(0);

  // Dialog states
  const [addOpen, setAddOpen] = useState(false);
  const [importOpen, setImportOpen] = useState(false);
  const [shelvesOpen, setShelvesOpen] = useState(false);
  const [coverDialogNovel, setCoverDialogNovel] = useState<NovelWithProgress | null>(null);
  const [jobPreset, setJobPreset] = useState<JobPreset | null>(null);
  const [checkingUpdates, setCheckingUpdates] = useState(false);

  // UI state from Zustand store
  const viewMode = useUIStore((s) => s.viewMode);
  const setViewMode = useUIStore((s) => s.setViewMode);
  const statusFilter = useUIStore((s) => s.statusFilter);
  const setStatusFilter = useUIStore((s) => s.setStatusFilter);
  const selectedCollectionId = useUIStore((s) => s.selectedCollectionId);
  const setSelectedCollectionId = useUIStore((s) => s.setSelectedCollectionId);
  const selectedTag = useUIStore((s) => s.selectedTag);
  const setSelectedTag = useUIStore((s) => s.setSelectedTag);
  const sortMode = useUIStore((s) => s.sortMode);
  const setSortMode = useUIStore((s) => s.setSortMode);

  // Card enrichments
  const [unfinishedNovelIds, setUnfinishedNovelIds] = useState<ReadonlySet<number>>(new Set());
  const [exportCounts, setExportCounts] = useState<Map<number, number>>(new Map());

  // Fetch novels & collections
  useEffect(() => {
    let cancelled = false;
    setError(null);

    dataService
      .listNovels()
      .then((res) => {
        if (!cancelled) setNovels(res.novels);
      })
      .catch((err: unknown) => {
        if (cancelled) return;
        const message = apiErrorMessage(err);
        setError(message);
        toast({
          variant: 'error',
          title: 'Could not load the library',
          description: message,
        });
      });

    if (typeof dataService.listCollections === 'function') {
      dataService
        .listCollections()
        .then((res) => {
          if (!cancelled) setCollections(res.collections);
        })
        .catch(() => {});
    }

    return () => {
      cancelled = true;
    };
  }, [reloadNonce, toast]);

  // Fetch jobs & exports
  useEffect(() => {
    let cancelled = false;
    dataService
      .listJobs()
      .then(async (res) => {
        const unfinished = new Set<number>();
        const novelByJobId = new Map<number, number>();
        for (const job of res.jobs) {
          novelByJobId.set(job.id, job.novel_id);
          if (UNFINISHED_JOB_STATUSES.has(job.status)) unfinished.add(job.novel_id);
        }
        if (cancelled) return;
        setUnfinishedNovelIds(unfinished);
        try {
          const exportsRes = await dataService.listExports();
          if (cancelled) return;
          const counts = new Map<number, number>();
          for (const exp of exportsRes.exports) {
            const novelId = novelByJobId.get(exp.job_id);
            if (novelId === undefined) continue;
            counts.set(novelId, (counts.get(novelId) ?? 0) + 1);
          }
          setExportCounts(counts);
        } catch {
          if (!cancelled) setExportCounts(new Map());
        }
      })
      .catch(() => {
        if (cancelled) return;
        setUnfinishedNovelIds(new Set());
        setExportCounts(new Map());
      });
    return () => {
      cancelled = true;
    };
  }, [reloadNonce]);

  function handleCreateJobNow(novel: Novel, toc: TocEntry[]) {
    setAddOpen(false);
    setJobPreset({
      novel: {
        ...novel,
        total_chapters: toc.length,
        summarized_chapters: 0,
        failed_chapters: 0,
      },
      chapters: [],
    });
  }

  async function handleCheckAllUpdates() {
    if (checkingUpdates) return;
    setCheckingUpdates(true);
    try {
      const res = await dataService.checkAllNovels();
      toast({
        variant: res.total_new > 0 ? 'success' : 'info',
        title:
          res.total_new > 0
            ? `${res.total_new} new ${res.total_new === 1 ? 'chapter' : 'chapters'} found`
            : 'Library is up to date',
        description:
          res.total_new > 0
            ? 'New chapters were added to your library.'
            : `Checked ${res.results.length} ${res.results.length === 1 ? 'novel' : 'novels'}.`,
      });
      setReloadNonce((n) => n + 1);
    } catch (err: unknown) {
      toast({
        variant: 'error',
        title: 'Could not check for new chapters',
        description: apiErrorMessage(err),
      });
    } finally {
      setCheckingUpdates(false);
    }
  }

  // All unique tags across novels
  const allTags = useMemo(() => {
    if (!novels) return [];
    const set = new Set<string>();
    for (const n of novels) {
      if (Array.isArray(n.tags)) {
        for (const t of n.tags) {
          if (t) set.add(t);
        }
      }
    }
    return Array.from(set).sort();
  }, [novels]);

  // Continue reading novels list
  const continueNovels = useMemo(() => {
    if (!novels) return [];
    return novels
      .map((novel) => {
        const lastRead = getLastReadChapter(novel.id) ?? novel.last_read_chapter_index;
        return { novel, lastRead };
      })
      .filter((item): item is { novel: NovelWithProgress; lastRead: number } => item.lastRead !== null && item.lastRead !== undefined)
      .slice(0, 3);
  }, [novels]);

  // Filtered and sorted novels
  const displayNovels = useMemo(() => {
    if (!novels) return null;
    let list = [...novels];

    // Status filter
    if (statusFilter !== 'all') {
      list = list.filter((n) => (n.status ?? 'reading') === statusFilter);
    }

    // Shelf / Collection filter
    if (selectedCollectionId !== null) {
      list = list.filter((n) => Array.isArray(n.collections) && n.collections.includes(selectedCollectionId));
    }

    // Tag filter
    if (selectedTag !== null) {
      list = list.filter((n) => Array.isArray(n.tags) && n.tags.includes(selectedTag));
    }

    // Sort
    if (sortMode === 'title') {
      list.sort((a, b) => a.title.localeCompare(b.title));
    } else if (sortMode === 'progress') {
      list.sort((a, b) => {
        const pA = a.total_chapters > 0 ? a.summarized_chapters / a.total_chapters : 0;
        const pB = b.total_chapters > 0 ? b.summarized_chapters / b.total_chapters : 0;
        return pB - pA;
      });
    } else if (sortMode === 'custom') {
      list.sort((a, b) => (a.sort_order ?? a.id) - (b.sort_order ?? b.id));
    } else {
      // recent
      list.sort((a, b) => {
        const timeA = a.last_read_at ? new Date(a.last_read_at).getTime() : a.id;
        const timeB = b.last_read_at ? new Date(b.last_read_at).getTime() : b.id;
        return timeB - timeA;
      });
    }

    return list;
  }, [novels, statusFilter, selectedCollectionId, selectedTag, sortMode]);

  // Reorder action in custom mode
  const handleMoveNovel = async (novelId: number, direction: 'up' | 'down') => {
    if (!displayNovels) return;
    const idx = displayNovels.findIndex((n) => n.id === novelId);
    if (idx === -1) return;
    if (direction === 'up' && idx === 0) return;
    if (direction === 'down' && idx === displayNovels.length - 1) return;

    const targetIdx = direction === 'up' ? idx - 1 : idx + 1;
    const reordered = [...displayNovels];
    const temp = reordered[idx];
    reordered[idx] = reordered[targetIdx];
    reordered[targetIdx] = temp;

    setNovels(reordered);

    try {
      await dataService.reorderNovels(reordered.map((n) => n.id));
    } catch {
      toast({ variant: 'error', title: 'Failed to save new order' });
      setReloadNonce((n) => n + 1);
    }
  };

  const shelfOptions = [
    { value: 'all', label: 'All Shelves' },
    ...collections.map((col) => ({
      value: String(col.id),
      label: `${col.name} (${col.novel_count ?? 0})`,
    })),
  ];

  return (
    <div className="page">
      <div className="page-head">
        <h1 className="page__title">Library</h1>
        <div className="page-head__actions" style={{ display: 'flex', gap: '0.5rem', alignItems: 'center' }}>
          {novels !== null && novels.length > 0 && (
            <Button
              variant="secondary"
              disabled={checkingUpdates}
              onClick={() => void handleCheckAllUpdates()}
            >
              {checkingUpdates ? 'Checking…' : 'Check for updates'}
            </Button>
          )}
          <Button variant="secondary" onClick={() => setImportOpen(true)}>
            Import (EPUB/TXT)
          </Button>
          <Button variant="primary" onClick={() => setAddOpen(true)}>
            <PlusIcon size={14} />
            Add Novel
          </Button>
        </div>
      </div>

      {/* Continue reading row */}
      {continueNovels.length > 0 && (
        <section className="lib-continue-section">
          <h2 className="lib-continue-title">
            <HistoryIcon size={16} />
            Continue Reading
          </h2>
          <div className="lib-continue-grid">
            {continueNovels.map(({ novel, lastRead }) => (
              <div key={novel.id} className="lib-continue-card">
                <NovelCover
                  novelId={novel.id}
                  title={novel.title}
                  gradientIndex={novel.id % 3}
                  onClick={() => onOpenReader?.(novel.id, lastRead, true)}
                />
                <div className="lib-continue-info">
                  <h4 title={novel.title}>{novel.title}</h4>
                  <p>Chapter {lastRead} of {novel.total_chapters}</p>
                  <ProgressBar
                    done={novel.summarized_chapters}
                    total={novel.total_chapters}
                  />
                </div>
                {onOpenReader && (
                  <Button
                    variant="primary"
                    size="sm"
                    onClick={() => onOpenReader(novel.id, lastRead, true)}
                  >
                    Resume
                  </Button>
                )}
              </div>
            ))}
          </div>
        </section>
      )}

      {/* Library Toolbar */}
      <div className="lib-toolbar">
        <div className="lib-toolbar__primary">
          {/* Status Tabs */}
          <div className="lib-tabs">
            {(['all', 'reading', 'on_hold', 'completed'] as const).map((s) => (
              <button
                key={s}
                type="button"
                className={`lib-tab ${statusFilter === s ? 'lib-tab--active' : ''}`}
                onClick={() => setStatusFilter(s)}
              >
                {s === 'all'
                  ? 'All'
                  : s === 'reading'
                  ? 'Reading'
                  : s === 'on_hold'
                  ? 'On Hold'
                  : 'Completed'}
              </button>
            ))}
          </div>

          {/* Shelves & Sort Controls */}
          <div style={{ display: 'flex', gap: '0.75rem', alignItems: 'center' }}>
            <div style={{ minWidth: '160px' }}>
              <Select
                placeholder="Filter by shelf"
                value={selectedCollectionId === null ? 'all' : String(selectedCollectionId)}
                onValueChange={(val) => setSelectedCollectionId(val === 'all' ? null : Number.parseInt(val, 10))}
                options={shelfOptions}
              />
            </div>
            <Button variant="secondary" size="sm" onClick={() => setShelvesOpen(true)}>
              Shelves…
            </Button>
            <div style={{ minWidth: '170px' }}>
              <Select
                placeholder="Sort order"
                value={sortMode}
                onValueChange={(val) => setSortMode(val as typeof sortMode)}
                options={SORT_OPTIONS}
              />
            </div>

            {/* Grid / List toggle */}
            <div style={{ display: 'flex', border: '1px solid var(--color-border)', borderRadius: '6px', overflow: 'hidden' }}>
              <button
                type="button"
                aria-label="Grid view"
                onClick={() => setViewMode('grid')}
                style={{
                  padding: '5px 10px',
                  background: viewMode === 'grid' ? 'var(--color-primary)' : 'var(--color-bg-secondary)',
                  color: viewMode === 'grid' ? 'var(--on-accent)' : 'var(--color-text)',
                  border: 'none',
                  cursor: 'pointer',
                  fontSize: '0.8rem',
                }}
              >
                Grid
              </button>
              <button
                type="button"
                aria-label="List view"
                onClick={() => setViewMode('list')}
                style={{
                  padding: '5px 10px',
                  background: viewMode === 'list' ? 'var(--color-primary)' : 'var(--color-bg-secondary)',
                  color: viewMode === 'list' ? 'var(--on-accent)' : 'var(--color-text)',
                  border: 'none',
                  cursor: 'pointer',
                  fontSize: '0.8rem',
                }}
              >
                List
              </button>
            </div>
          </div>
        </div>

        {/* Tags bar if tags exist */}
        {allTags.length > 0 && (
          <div className="lib-tag-bar">
            <span style={{ fontSize: '0.75rem', color: 'var(--color-text-muted)', fontWeight: 500 }}>
              Tags:
            </span>
            <button
              type="button"
              className={`tag-pill ${selectedTag === null ? 'tag-pill--active' : ''}`}
              onClick={() => setSelectedTag(null)}
            >
              All Tags
            </button>
            {allTags.map((tag) => (
              <button
                key={tag}
                type="button"
                className={`tag-pill ${selectedTag === tag ? 'tag-pill--active' : ''}`}
                onClick={() => setSelectedTag(selectedTag === tag ? null : tag)}
              >
                #{tag}
              </button>
            ))}
          </div>
        )}
      </div>

      {error !== null ? (
        <ErrorState message={error} onRetry={() => setReloadNonce((n) => n + 1)} />
      ) : displayNovels === null ? (
        <LoadingSkeleton variant="cards" />
      ) : displayNovels.length === 0 ? (
        <EmptyState
          title={
            statusFilter !== 'all' || selectedCollectionId !== null || selectedTag !== null
              ? 'No novels match the selected filters'
              : 'No novels yet — add or import one to get started'
          }
          hint={
            statusFilter !== 'all' || selectedCollectionId !== null || selectedTag !== null
              ? 'Try switching to "All" status or clearing the shelf and tag filters.'
              : 'Paste a novel URL to register it, or import an EPUB/TXT file.'
          }
          helpLink={{
            label: 'User Guide: Managing Your Library & Shelves',
            href: '#',
            onClick: () => {
              toast({
                variant: 'info',
                title: 'User Guide',
                description: 'See docs/user-guide/01-adding-a-novel.md and docs/user-guide/09-library-search-and-backups.md',
              });
            },
          }}
        />
      ) : viewMode === 'grid' ? (
        /* Grid layout */
        <div className="lib-grid">
          {displayNovels.map((novel, idx) => {
            const hasUnfinishedJob = unfinishedNovelIds.has(novel.id);
            const exportCount = exportCounts.get(novel.id) ?? 0;
            const lastReadChapter = getLastReadChapter(novel.id) ?? novel.last_read_chapter_index ?? null;

            return (
              <article key={novel.id} className="novel-card card">
                <div style={{ position: 'relative' }}>
                  <NovelCover
                    novelId={novel.id}
                    title={novel.title}
                    gradientIndex={novel.id % 3}
                    onClick={() => onOpenNovel(novel)}
                  />
                </div>

                <h2 className="novel-card__title">{novel.title}</h2>
                <p className="novel-card__author muted">{novel.author ?? 'Unknown author'}</p>

                {novel.tags && novel.tags.length > 0 && (
                  <div style={{ display: 'flex', flexWrap: 'wrap', gap: '4px', margin: '2px 0' }}>
                    {novel.tags.slice(0, 3).map((t) => (
                      <span
                        key={t}
                        style={{
                          fontSize: '0.7rem',
                          padding: '1px 6px',
                          background: 'var(--color-bg-secondary)',
                          borderRadius: '8px',
                          color: 'var(--color-text-muted)',
                        }}
                      >
                        #{t}
                      </span>
                    ))}
                  </div>
                )}

                <ProgressBar
                  done={novel.summarized_chapters}
                  total={novel.total_chapters}
                  label={`${novel.summarized_chapters} / ${novel.total_chapters} summarized`}
                />

                <div className="novel-card__meta">
                  <Badge status={deriveNovelStatus(novel)} />
                  {(novel.new_chapters_count ?? 0) > 0 && (
                    <span className="badge badge--primary novel-card__new-badge">
                      {novel.new_chapters_count}{' '}
                      {novel.new_chapters_count === 1 ? 'new chapter' : 'new chapters'}
                    </span>
                  )}
                  {novel.failed_chapters > 0 && <Badge status="FAILED" />}
                  {hasUnfinishedJob && (
                    <span className="badge badge--warning novel-card__job-badge">Job active</span>
                  )}
                  {exportCount > 0 && (
                    <button
                      type="button"
                      className="badge badge--muted novel-card__exports"
                      onClick={() => onNavigateQueue?.()}
                      aria-label={`${exportCount} ${exportCount === 1 ? 'export' : 'exports'} — open the Queue view`}
                      title="View exports in the Queue"
                    >
                      {exportCount} {exportCount === 1 ? 'export' : 'exports'}
                    </button>
                  )}
                  {sortMode === 'custom' && (
                    <div style={{ marginLeft: 'auto', display: 'flex', gap: '2px' }}>
                      <button
                        type="button"
                        disabled={idx === 0}
                        onClick={() => handleMoveNovel(novel.id, 'up')}
                        style={{ padding: '2px 6px', fontSize: '0.75rem', cursor: 'pointer' }}
                        title="Move Up"
                      >
                        ▲
                      </button>
                      <button
                        type="button"
                        disabled={idx === displayNovels.length - 1}
                        onClick={() => handleMoveNovel(novel.id, 'down')}
                        style={{ padding: '2px 6px', fontSize: '0.75rem', cursor: 'pointer' }}
                        title="Move Down"
                      >
                        ▼
                      </button>
                    </div>
                  )}
                </div>

                <div className="novel-card__actions">
                  <Button variant="secondary" onClick={() => onOpenNovel(novel)}>
                    <BookOpenIcon size={14} />
                    Open
                  </Button>
                  {lastReadChapter !== null && onOpenReader !== undefined ? (
                    <Tooltip label={`Continue at chapter ${lastReadChapter} (full screen)`}>
                      <Button
                        variant="primary"
                        onClick={() => onOpenReader(novel.id, lastReadChapter, true)}
                      >
                        <HistoryIcon size={14} />
                        Continue
                      </Button>
                    </Tooltip>
                  ) : (
                    <Tooltip label="Open the novel and read a chapter first — Continue reopens that summary full screen">
                      <span className="novel-card__continue-disabled">
                        <Button variant="primary" disabled aria-label="Continue (no reading position yet)">
                          <HistoryIcon size={14} />
                          Continue
                        </Button>
                      </span>
                    </Tooltip>
                  )}
                </div>
              </article>
            );
          })}
        </div>
      ) : (
        /* List layout */
        <div className="lib-list">
          {displayNovels.map((novel, idx) => {
            const hasUnfinishedJob = unfinishedNovelIds.has(novel.id);
            const exportCount = exportCounts.get(novel.id) ?? 0;
            const lastReadChapter = getLastReadChapter(novel.id) ?? novel.last_read_chapter_index ?? null;

            return (
              <div key={novel.id} className="lib-list-row">
                <NovelCover
                  novelId={novel.id}
                  title={novel.title}
                  gradientIndex={novel.id % 3}
                  onClick={() => onOpenNovel(novel)}
                />

                <div className="lib-list-row__info">
                  <h3
                    className="lib-list-row__title"
                    onClick={() => onOpenNovel(novel)}
                  >
                    {novel.title}
                  </h3>
                  <p className="lib-list-row__author">{novel.author ?? 'Unknown author'}</p>
                  {novel.tags && novel.tags.length > 0 && (
                    <div style={{ display: 'flex', gap: '4px', marginTop: '4px' }}>
                      {novel.tags.map((t) => (
                        <span key={t} style={{ fontSize: '0.7rem', color: 'var(--color-text-muted)' }}>
                          #{t}
                        </span>
                      ))}
                    </div>
                  )}
                </div>

                <div className="lib-list-row__progress">
                  <ProgressBar
                    done={novel.summarized_chapters}
                    total={novel.total_chapters}
                    label={`${novel.summarized_chapters}/${novel.total_chapters}`}
                  />
                </div>

                <div className="lib-list-row__meta">
                  <Badge status={deriveNovelStatus(novel)} />
                  {(novel.new_chapters_count ?? 0) > 0 && (
                    <span className="badge badge--primary">
                      {novel.new_chapters_count} new
                    </span>
                  )}
                  {hasUnfinishedJob && <span className="badge badge--warning">Job active</span>}
                  {exportCount > 0 && (
                    <span className="badge badge--muted">{exportCount} exp</span>
                  )}
                </div>

                {sortMode === 'custom' && (
                  <div style={{ display: 'flex', flexDirection: 'column', gap: '2px' }}>
                    <button
                      type="button"
                      disabled={idx === 0}
                      onClick={() => handleMoveNovel(novel.id, 'up')}
                      style={{ padding: '1px 5px', fontSize: '0.7rem', cursor: 'pointer' }}
                    >
                      ▲
                    </button>
                    <button
                      type="button"
                      disabled={idx === displayNovels.length - 1}
                      onClick={() => handleMoveNovel(novel.id, 'down')}
                      style={{ padding: '1px 5px', fontSize: '0.7rem', cursor: 'pointer' }}
                    >
                      ▼
                    </button>
                  </div>
                )}

                <div className="lib-list-row__actions">
                  <Button variant="secondary" size="sm" onClick={() => onOpenNovel(novel)}>
                    Open
                  </Button>
                  {lastReadChapter !== null && onOpenReader !== undefined && (
                    <Button
                      variant="primary"
                      size="sm"
                      onClick={() => onOpenReader(novel.id, lastReadChapter, true)}
                    >
                      Continue
                    </Button>
                  )}
                </div>
              </div>
            );
          })}
        </div>
      )}

      {/* Dialogs */}
      <AddNovelDialog
        open={addOpen}
        onOpenChange={setAddOpen}
        onAdded={() => setReloadNonce((n) => n + 1)}
        onOpenNovel={onOpenNovel}
        onCreateJobNow={handleCreateJobNow}
      />

      <ImportNovelDialog
        open={importOpen}
        onOpenChange={setImportOpen}
        onImported={() => setReloadNonce((n) => n + 1)}
      />

      <ManageShelvesDialog
        open={shelvesOpen}
        onOpenChange={setShelvesOpen}
        onChanged={() => setReloadNonce((n) => n + 1)}
      />

      {coverDialogNovel !== null && (
        <SetCoverDialog
          open
          onOpenChange={(op) => {
            if (!op) setCoverDialogNovel(null);
          }}
          novelId={coverDialogNovel.id}
          novelTitle={coverDialogNovel.title}
          onCoverUpdated={() => setReloadNonce((n) => n + 1)}
        />
      )}

      {jobPreset !== null && (
        <CreateJobDialog
          novel={jobPreset.novel}
          chapters={jobPreset.chapters}
          open
          onClose={() => setJobPreset(null)}
          onCreated={onJobCreated}
        />
      )}
    </div>
  );
}
