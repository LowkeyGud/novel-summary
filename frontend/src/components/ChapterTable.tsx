import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useVirtualizer } from '@tanstack/react-virtual';
import * as DropdownMenu from '@radix-ui/react-dropdown-menu';
import {
  AlertTriangle,
  BookOpen,
  Check,
  CheckCircle2,
  ChevronsUpDown,
  Clock,
  MoreHorizontal,
  Sparkles,
} from 'lucide-react';
import type { Chapter } from '../../../contracts/entities';
import { Checkbox, Chip, IconButton, Tooltip } from './ui';
import { cx } from '../lib/cx';
import { cleanDisplayTitle, parseTitleChapterNumber } from '../lib/titleCleaner';
import { ChevronDownIcon, ChevronUpIcon } from './icons';

export type ChapterDensity = 'comfortable' | 'compact';

export interface ChapterVisibleColumns {
  length: boolean;
  read: boolean;
  scrape: boolean;
  summary: boolean;
}

export const DEFAULT_VISIBLE_COLUMNS: ChapterVisibleColumns = {
  length: true,
  read: false,
  scrape: true,
  summary: true,
};

export interface ChapterTableProps {
  chapters: Chapter[];
  /** Called when the user clicks Open on a scraped or summarized chapter. */
  onRead: (chapter: Chapter) => void;
  /** Optional Phase-4 quality tools action (regenerate/compare/history). */
  onQuality?: (chapter: Chapter) => void;
  /** Row context / overflow menu actions */
  onMarkRead?: (chapter: Chapter, read: boolean) => void;
  onMarkPreviousRead?: (chapter: Chapter) => void;
  onSummarizeFromHere?: (chapter: Chapter) => void;
  onScrapeChapter?: (chapter: Chapter) => void;
  onResummarizeChapter?: (chapter: Chapter) => void;
  onRenameChapter?: (chapter: Chapter) => void;
  /** Chapter indexes whose summary the user has opened. */
  readChapters?: ReadonlySet<number>;
  /** Last read / current chapter index to highlight and center on open. */
  currentChapterIndex?: number | null;
  /** Novel ID for persisting scroll position on return. */
  novelId?: number;
  /** Active column sort; when absent the table renders unsorted (No. asc). */
  sort?: ChapterSort;
  /** Header-click handler; omit to render non-interactive headers. */
  onSortChange?: (sort: ChapterSort) => void;
  /** Enables the leading checkbox column (reader v4 batch selection). */
  selectable?: boolean;
  /** Chapter indexes currently checked. */
  selected?: ReadonlySet<number>;
  onToggleSelected?: (chapterIndex: number) => void;
  /** Replace selection with a specific set (used for Shift+click range, Ctrl+A, Esc). */
  onSetSelected?: (next: ReadonlySet<number>) => void;
  /** Header checkbox: select every VISIBLE chapter / clear the selection. */
  onToggleSelectAll?: () => void;
  /** External jump request (e.g. from minimap click or toolbar). */
  jumpToChapterIndex?: number | null;
  /** Row density: comfortable (52px with snippet) or compact (36px). */
  density?: ChapterDensity;
  /** Parse chapter number from title when present. */
  showTitleNumbers?: boolean;
  /** Optional column visibility map. */
  visibleColumns?: ChapterVisibleColumns;
}

export type ChapterSortKey = 'index' | 'title' | 'length' | 'read' | 'scrape' | 'summary';
export interface ChapterSort {
  key: ChapterSortKey;
  dir: 'asc' | 'desc';
}

const SCRAPE_RANK: Record<string, number> = {
  PENDING: 0,
  SCRAPED: 1,
  SKIPPED: 2,
  FAILED: 3,
};
const SUMMARY_RANK: Record<string, number> = {
  PENDING: 0,
  SUMMARIZED: 1,
  SKIPPED: 2,
  FAILED: 3,
};

export function chapterComparator(
  sort: ChapterSort,
  readChapters: ReadonlySet<number>,
): (a: Chapter, b: Chapter) => number {
  const factor = sort.dir === 'asc' ? 1 : -1;
  return (a, b) => {
    let result = 0;
    switch (sort.key) {
      case 'index':
        result = a.chapter_index - b.chapter_index;
        break;
      case 'title':
        result = cleanDisplayTitle(a.title, a.chapter_index).localeCompare(
          cleanDisplayTitle(b.title, b.chapter_index),
          undefined,
          { numeric: true, sensitivity: 'base' },
        );
        break;
      case 'length':
        result = (a.word_count ?? 0) - (b.word_count ?? 0);
        break;
      case 'scrape':
        result = (SCRAPE_RANK[a.scrape_status] ?? 0) - (SCRAPE_RANK[b.scrape_status] ?? 0);
        break;
      case 'summary':
        result = (SUMMARY_RANK[a.summary_status] ?? 0) - (SUMMARY_RANK[b.summary_status] ?? 0);
        break;
      case 'read':
        result =
          Number(readChapters.has(a.chapter_index)) - Number(readChapters.has(b.chapter_index));
        break;
    }
    if (result !== 0) return result * factor;
    return a.chapter_index - b.chapter_index;
  };
}

function formatLengthMeta(wordCount: number | null | undefined): string {
  if (!wordCount || wordCount <= 0) return '—';
  const wordsLabel = wordCount >= 1000 ? `${(wordCount / 1000).toFixed(1)}k` : `${wordCount}`;
  const mins = Math.max(1, Math.round(wordCount / 220));
  return `${wordsLabel} · ${mins}m`;
}

function ScrapeStatusCell({ status }: { status: Chapter['scrape_status'] }) {
  if (status === 'SCRAPED') {
    return (
      <Tooltip content="Scraped">
        <span className="chapter-status-quiet" aria-label="Scraped">
          <CheckCircle2 size={15} aria-hidden="true" />
        </span>
      </Tooltip>
    );
  }
  if (status === 'FAILED') {
    return (
      <Chip className="chapter-status-chip is-danger">
        <AlertTriangle size={12} aria-hidden="true" />
        Failed
      </Chip>
    );
  }
  if (status === 'SKIPPED') {
    return <Chip className="chapter-status-chip is-neutral">Skipped</Chip>;
  }
  return (
    <Chip className="chapter-status-chip is-warning">
      <Clock size={12} aria-hidden="true" />
      Pending
    </Chip>
  );
}

function SummaryStatusCell({
  status,
  qualityFlagged,
}: {
  status: Chapter['summary_status'];
  qualityFlagged?: boolean;
}) {
  if (status === 'SUMMARIZED' && !qualityFlagged) {
    return (
      <Tooltip content="Summarized">
        <span className="chapter-status-quiet" aria-label="Summarized">
          <Sparkles size={15} aria-hidden="true" />
        </span>
      </Tooltip>
    );
  }
  if (qualityFlagged) {
    return (
      <Chip className="chapter-status-chip is-warning">
        <AlertTriangle size={12} aria-hidden="true" />
        Quality-flagged
      </Chip>
    );
  }
  if (status === 'FAILED') {
    return (
      <Chip className="chapter-status-chip is-danger">
        <AlertTriangle size={12} aria-hidden="true" />
        Failed
      </Chip>
    );
  }
  if (status === 'SKIPPED') {
    return <Chip className="chapter-status-chip is-neutral">Skipped</Chip>;
  }
  return (
    <Chip className="chapter-status-chip is-neutral">
      <Clock size={12} aria-hidden="true" />
      Pending
    </Chip>
  );
}

export function ChapterTable({
  chapters,
  onRead,
  onQuality,
  onMarkRead,
  onMarkPreviousRead,
  onSummarizeFromHere,
  onScrapeChapter,
  onResummarizeChapter,
  onRenameChapter,
  readChapters = new Set(),
  currentChapterIndex = null,
  novelId,
  sort,
  onSortChange,
  selectable = false,
  selected = new Set(),
  onToggleSelected,
  onSetSelected,
  onToggleSelectAll,
  jumpToChapterIndex = null,
  density = 'comfortable',
  showTitleNumbers = false,
  visibleColumns = DEFAULT_VISIBLE_COLUMNS,
}: ChapterTableProps) {
  const parentRef = useRef<HTMLDivElement>(null);
  const [anchorPos, setAnchorPos] = useState<number | null>(null);
  const [focusPos, setFocusPos] = useState<number | null>(null);
  const [contextMenu, setContextMenu] = useState<{
    chapter: Chapter;
    x: number;
    y: number;
  } | null>(null);
  const initialCenteredRef = useRef(false);

  const rowHeight = density === 'compact' ? 36 : 52;
  const scrollStorageKey = novelId != null ? `ns.chapterTable.scroll.${novelId}` : null;

  const virtualizer = useVirtualizer({
    count: chapters.length,
    getScrollElement: () => parentRef.current,
    estimateSize: () => rowHeight,
    overscan: 10,
    initialRect: { width: 900, height: 480 },
  });

  useEffect(() => {
    virtualizer.measure();
  }, [rowHeight, virtualizer]);

  const scrollToPos = useCallback(
    (pos: number, align: 'center' | 'start' | 'end' = 'center') => {
      if (pos < 0 || pos >= chapters.length) return;
      virtualizer.scrollToIndex(pos, { align });
      setFocusPos(pos);
    },
    [chapters.length, virtualizer],
  );

  // Restore scroll or center on currentChapterIndex on initial mount.
  useEffect(() => {
    if (initialCenteredRef.current || chapters.length === 0) return;
    initialCenteredRef.current = true;
    if (scrollStorageKey) {
      try {
        const saved = sessionStorage.getItem(scrollStorageKey);
        if (saved !== null && parentRef.current) {
          const offset = Number(saved);
          if (Number.isFinite(offset) && offset > 0) {
            parentRef.current.scrollTop = offset;
            return;
          }
        }
      } catch {
        // ignore
      }
    }
    if (currentChapterIndex != null) {
      const pos = chapters.findIndex((c) => c.chapter_index === currentChapterIndex);
      if (pos >= 0) {
        requestAnimationFrame(() => scrollToPos(pos, 'center'));
      }
    }
  }, [chapters, currentChapterIndex, scrollStorageKey, scrollToPos]);

  // External jump (e.g. minimap click or toolbar)
  useEffect(() => {
    if (jumpToChapterIndex == null) return;
    const pos = chapters.findIndex((c) => c.chapter_index === jumpToChapterIndex);
    if (pos >= 0) {
      scrollToPos(pos, 'center');
    }
  }, [jumpToChapterIndex, chapters, scrollToPos]);

  // Close context menu on outside click or Escape
  useEffect(() => {
    if (!contextMenu) return;
    const close = () => setContextMenu(null);
    window.addEventListener('click', close);
    window.addEventListener('scroll', close, true);
    return () => {
      window.removeEventListener('click', close);
      window.removeEventListener('scroll', close, true);
    };
  }, [contextMenu]);

  const handleScroll = useCallback(() => {
    if (!scrollStorageKey || !parentRef.current) return;
    try {
      sessionStorage.setItem(scrollStorageKey, String(parentRef.current.scrollTop));
    } catch {
      // ignore
    }
  }, [scrollStorageKey]);

  const selectRange = useCallback(
    (fromPos: number, toPos: number, additive: boolean) => {
      const start = Math.max(0, Math.min(fromPos, toPos));
      const end = Math.min(chapters.length - 1, Math.max(fromPos, toPos));
      const next = new Set(additive ? selected : []);
      for (let i = start; i <= end; i++) {
        next.add(chapters[i].chapter_index);
      }
      if (onSetSelected) {
        onSetSelected(next);
      } else if (onToggleSelected) {
        for (let i = start; i <= end; i++) {
          if (!selected.has(chapters[i].chapter_index)) {
            onToggleSelected(chapters[i].chapter_index);
          }
        }
      }
    },
    [chapters, selected, onSetSelected, onToggleSelected],
  );

  const handleRowSelect = useCallback(
    (pos: number, chapterIndex: number, shiftKey: boolean, ctrlOrMeta: boolean) => {
      if (shiftKey && anchorPos !== null) {
        selectRange(anchorPos, pos, ctrlOrMeta);
        setFocusPos(pos);
        return;
      }
      setAnchorPos(pos);
      setFocusPos(pos);
      onToggleSelected?.(chapterIndex);
    },
    [anchorPos, selectRange, onToggleSelected],
  );

  const handleKeyDown = useCallback(
    (e: React.KeyboardEvent<HTMLDivElement>) => {
      if (!selectable || chapters.length === 0) return;
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'a') {
        e.preventDefault();
        const all = new Set(chapters.map((c) => c.chapter_index));
        onSetSelected?.(all);
        return;
      }
      if (e.key === 'Escape') {
        if (contextMenu) {
          setContextMenu(null);
          return;
        }
        if (selected.size > 0) {
          e.preventDefault();
          onSetSelected?.(new Set());
          return;
        }
      }
      if (e.shiftKey && (e.key === 'ArrowDown' || e.key === 'ArrowUp')) {
        e.preventDefault();
        const base = focusPos ?? anchorPos ?? 0;
        const nextPos =
          e.key === 'ArrowDown'
            ? Math.min(chapters.length - 1, base + 1)
            : Math.max(0, base - 1);
        const anchor = anchorPos ?? base;
        if (anchorPos === null) setAnchorPos(base);
        selectRange(anchor, nextPos, false);
        setFocusPos(nextPos);
        virtualizer.scrollToIndex(nextPos, { align: 'auto' });
      }
    },
    [
      selectable,
      chapters,
      selected.size,
      contextMenu,
      focusPos,
      anchorPos,
      selectRange,
      onSetSelected,
      virtualizer,
    ],
  );

  // Build shared CSS grid column template so header and rows share ONE template
  const gridTemplateColumns = useMemo(() => {
    const cols: string[] = [];
    if (selectable) cols.push('48px');
    cols.push('76px'); // No.
    cols.push('minmax(240px, 1fr)'); // Title
    if (visibleColumns.length) cols.push('108px');
    if (visibleColumns.read) cols.push('88px');
    if (visibleColumns.scrape) cols.push('112px');
    if (visibleColumns.summary) cols.push('128px');
    cols.push('104px'); // Actions
    return cols.join(' ');
  }, [selectable, visibleColumns]);

  if (chapters.length === 0) {
    return (
      <div className="empty">
        <p className="empty__title">No chapters match</p>
        <p className="empty__hint">Try clearing the search or filter chips.</p>
      </div>
    );
  }

  const visibleSelectedCount = selectable
    ? chapters.reduce((acc, c) => acc + (selected.has(c.chapter_index) ? 1 : 0), 0)
    : 0;
  const allVisibleSelected = selectable && visibleSelectedCount === chapters.length;
  const someVisibleSelected =
    selectable && visibleSelectedCount > 0 && visibleSelectedCount < chapters.length;

  function toggleSort(key: ChapterSortKey) {
    if (!onSortChange) return;
    if (sort?.key === key) {
      onSortChange({ key, dir: sort.dir === 'asc' ? 'desc' : 'asc' });
    } else {
      onSortChange({ key, dir: 'asc' });
    }
  }

  const getAriaSort = (key: ChapterSortKey): 'ascending' | 'descending' | 'none' => {
    if (!onSortChange) return 'none';
    if (sort?.key !== key) return 'none';
    return sort.dir === 'asc' ? 'ascending' : 'descending';
  };

  const renderSortHeader = (key: ChapterSortKey, label: string, tooltipText?: string) => {
    const active = sort?.key === key;
    const content = onSortChange ? (
      <button
        type="button"
        className={cx('chapter-grid__sort-btn', active && 'is-active')}
        onClick={() => toggleSort(key)}
      >
        <span>{label}</span>
        <span className={cx('chapter-grid__sort-icon', !active && 'is-inactive')} aria-hidden="true">
          {active ? (
            sort.dir === 'asc' ? <ChevronUpIcon size={12} /> : <ChevronDownIcon size={12} />
          ) : (
            <ChevronsUpDown size={12} />
          )}
        </span>
      </button>
    ) : (
      <span>{label}</span>
    );

    if (tooltipText) {
      return <Tooltip content={tooltipText}>{content}</Tooltip>;
    }
    return content;
  };

  const renderRowMenuItems = (ch: Chapter, isRead: boolean) => (
    <>
      {onMarkRead && (
        <DropdownMenu.Item
          className="ui-menu__item"
          onSelect={() => onMarkRead(ch, !isRead)}
        >
          {isRead ? 'Mark unread' : 'Mark read'}
        </DropdownMenu.Item>
      )}
      {onMarkPreviousRead && (
        <DropdownMenu.Item
          className="ui-menu__item"
          onSelect={() => onMarkPreviousRead(ch)}
        >
          Mark all previous as read
        </DropdownMenu.Item>
      )}
      {onSummarizeFromHere && (
        <DropdownMenu.Item
          className="ui-menu__item"
          onSelect={() => onSummarizeFromHere(ch)}
        >
          Summarize from here
        </DropdownMenu.Item>
      )}
      {onScrapeChapter && (
        <DropdownMenu.Item
          className="ui-menu__item"
          onSelect={() => onScrapeChapter(ch)}
        >
          Scrape chapter
        </DropdownMenu.Item>
      )}
      {onResummarizeChapter && (
        <DropdownMenu.Item
          className="ui-menu__item"
          onSelect={() => onResummarizeChapter(ch)}
        >
          Re-summarize
        </DropdownMenu.Item>
      )}
      <DropdownMenu.Separator className="ui-menu__sep" />
      <DropdownMenu.Item
        className="ui-menu__item"
        onSelect={() => {
          const text = cleanDisplayTitle(ch.title, ch.chapter_index);
          void navigator.clipboard?.writeText(text);
        }}
      >
        Copy title
      </DropdownMenu.Item>
      {onRenameChapter && (
        <DropdownMenu.Item
          className="ui-menu__item"
          onSelect={() => onRenameChapter(ch)}
        >
          Rename
        </DropdownMenu.Item>
      )}
    </>
  );

  const virtualItems = virtualizer.getVirtualItems();
  const totalSize = virtualizer.getTotalSize();

  return (
    <div
      className="chapter-table-wrap"
      onKeyDown={handleKeyDown}
      tabIndex={selectable ? 0 : undefined}
      style={{ '--chapter-table-cols': gridTemplateColumns } as React.CSSProperties}
    >
      <div
        ref={parentRef}
        className="chapter-table-scroll"
        onScroll={handleScroll}
        data-testid="chapter-table-scroll"
        role="table"
        aria-label="Chapters"
      >
        {/* Sticky CSS-grid header sharing --chapter-table-cols */}
        <div className="chapter-grid__header" role="rowgroup">
          <div className="chapter-grid__header-row" role="row">
            {selectable && (
              <div className="chapter-grid__th chapter-grid__th--select" role="columnheader">
                <Checkbox
                  aria-label={allVisibleSelected ? 'Deselect all visible' : 'Select all visible'}
                  checked={allVisibleSelected ? true : someVisibleSelected ? 'indeterminate' : false}
                  onCheckedChange={() => onToggleSelectAll?.()}
                />
              </div>
            )}
            <div className="chapter-grid__th chapter-grid__th--num" role="columnheader" aria-sort={getAriaSort('index')}>
              {renderSortHeader('index', 'No.', "Position in the site's table of contents")}
            </div>
            <div className="chapter-grid__th chapter-grid__th--title" role="columnheader" aria-sort={getAriaSort('title')}>
              {renderSortHeader('title', 'Title')}
            </div>
            {visibleColumns.length && (
              <div className="chapter-grid__th chapter-grid__th--length" role="columnheader" aria-sort={getAriaSort('length')}>
                {renderSortHeader('length', 'Length')}
              </div>
            )}
            {visibleColumns.read && (
              <div className="chapter-grid__th chapter-grid__th--read" role="columnheader" aria-sort={getAriaSort('read')}>
                {renderSortHeader('read', 'Read')}
              </div>
            )}
            {visibleColumns.scrape && (
              <div className="chapter-grid__th chapter-grid__th--scrape" role="columnheader" aria-sort={getAriaSort('scrape')}>
                {renderSortHeader('scrape', 'Scrape')}
              </div>
            )}
            {visibleColumns.summary && (
              <div className="chapter-grid__th chapter-grid__th--summary" role="columnheader" aria-sort={getAriaSort('summary')}>
                {renderSortHeader('summary', 'Summary')}
              </div>
            )}
            <div className="chapter-grid__th chapter-grid__th--actions" role="columnheader">
              <span className="sr-only">Actions</span>
            </div>
          </div>
        </div>

        {/* Virtualized rows */}
        <div
          className="chapter-grid__body"
          role="rowgroup"
          style={{ height: `${totalSize}px`, position: 'relative' }}
        >
          {virtualItems.map((vRow) => {
            const ch = chapters[vRow.index];
            const isRead = readChapters.has(ch.chapter_index);
            const isSelected = selectable && selected.has(ch.chapter_index);
            const isCurrent = currentChapterIndex === ch.chapter_index;
            const canOpen =
              ch.scrape_status === 'SCRAPED' || ch.summary_status === 'SUMMARIZED';
            const hasSummary = ch.summary_status === 'SUMMARIZED';
            const displayTitle = cleanDisplayTitle(ch.title, ch.chapter_index);
            const rawTitle = ch.title?.trim() || `Chapter ${ch.chapter_index}`;
            const parsedNum = showTitleNumbers ? parseTitleChapterNumber(ch.title) : null;
            const displayNumber = parsedNum ?? ch.chapter_index;
            const qualityFlagged = Boolean(
              (ch as Chapter & { quality_flagged?: boolean }).quality_flagged,
            );
            const snippet =
              density === 'comfortable' && hasSummary
                ? (ch as Chapter & { summary_preview?: string }).summary_preview ?? null
                : null;

            return (
              <div
                key={ch.id}
                role="row"
                data-index={vRow.index}
                data-chapter-index={ch.chapter_index}
                tabIndex={-1}
                onContextMenu={(e) => {
                  e.preventDefault();
                  setContextMenu({ chapter: ch, x: e.clientX, y: e.clientY });
                }}
                className={cx(
                  'chapter-grid__row',
                  density === 'compact' && 'is-compact',
                  isRead && 'is-read',
                  isSelected && 'is-selected',
                  isCurrent && 'is-current',
                )}
                style={{
                  position: 'absolute',
                  top: 0,
                  left: 0,
                  width: '100%',
                  height: `${vRow.size}px`,
                  transform: `translateY(${vRow.start}px)`,
                }}
              >
                {selectable && (
                  <div
                    className="chapter-grid__td chapter-grid__td--select"
                    role="cell"
                    onClick={(e) => {
                      e.stopPropagation();
                      handleRowSelect(vRow.index, ch.chapter_index, e.shiftKey, e.ctrlKey || e.metaKey);
                    }}
                  >
                    <Checkbox
                      checked={isSelected}
                      onCheckedChange={() => {}}
                      aria-label={`Select chapter ${ch.chapter_index}`}
                    />
                  </div>
                )}

                <div className="chapter-grid__td chapter-grid__td--num" role="cell">
                  {canOpen ? (
                    <button
                      type="button"
                      className="chapter-grid__open-btn"
                      onClick={() => onRead(ch)}
                      aria-label={`Open chapter ${ch.chapter_index}`}
                    >
                      <span className="chapter-grid__num">{displayNumber}</span>
                    </button>
                  ) : (
                    <span className="chapter-grid__num">{displayNumber}</span>
                  )}
                </div>

                <div className="chapter-grid__td chapter-grid__td--title" role="cell">
                  <Tooltip content={isRead ? `${rawTitle} (Read)` : rawTitle}>
                    {canOpen ? (
                      <button
                        type="button"
                        className="chapter-grid__open-btn"
                        onClick={() => onRead(ch)}
                        aria-label={`Open ${rawTitle}`}
                      >
                        <span className={cx('chapter-grid__title-text', isRead && 'is-read')}>
                          {displayTitle}
                          {isRead && <span className="sr-only"> (Read)</span>}
                        </span>
                      </button>
                    ) : (
                      <span className={cx('chapter-grid__title-text', isRead && 'is-read')}>
                        {displayTitle}
                        {isRead && <span className="sr-only"> (Read)</span>}
                      </span>
                    )}
                  </Tooltip>
                  {snippet && (
                    <span className="chapter-grid__snippet">{snippet}</span>
                  )}
                </div>

                {visibleColumns.length && (
                  <div className="chapter-grid__td chapter-grid__td--length" role="cell">
                    <span className="chapter-grid__meta">{formatLengthMeta(ch.word_count)}</span>
                  </div>
                )}

                {visibleColumns.read && (
                  <div className="chapter-grid__td chapter-grid__td--read" role="cell">
                    {isRead ? (
                      <span className="chapter-status-quiet">
                        <Check size={14} aria-hidden="true" />
                        <span>Read</span>
                      </span>
                    ) : (
                      <span className="chapter-grid__meta">Unread</span>
                    )}
                  </div>
                )}

                {visibleColumns.scrape && (
                  <div className="chapter-grid__td chapter-grid__td--scrape" role="cell">
                    <ScrapeStatusCell status={ch.scrape_status} />
                  </div>
                )}

                {visibleColumns.summary && (
                  <div className="chapter-grid__td chapter-grid__td--summary" role="cell">
                    <SummaryStatusCell
                      status={ch.summary_status}
                      qualityFlagged={qualityFlagged}
                    />
                  </div>
                )}

                <div className="chapter-grid__td chapter-grid__td--actions" role="cell">
                  <IconButton
                    disabled={!canOpen}
                    aria-label={
                      hasSummary
                        ? `Open summary for chapter ${ch.chapter_index}`
                        : `Open original for chapter ${ch.chapter_index}`
                    }
                    title={
                      !canOpen
                        ? 'Chapter not scraped yet'
                        : hasSummary
                          ? 'Open summary'
                          : 'Open original'
                    }
                    onClick={() => onRead(ch)}
                  >
                    <BookOpen size={15} aria-hidden="true" />
                  </IconButton>

                  {hasSummary && onQuality && (
                    <IconButton
                      aria-label={`Summary quality for chapter ${ch.chapter_index}`}
                      title="Summary quality"
                      onClick={() => onQuality(ch)}
                    >
                      <Sparkles size={15} aria-hidden="true" />
                    </IconButton>
                  )}

                  <DropdownMenu.Root>
                    <DropdownMenu.Trigger asChild>
                      <IconButton
                        aria-label={`More actions for chapter ${ch.chapter_index}`}
                        title="More actions"
                      >
                        <MoreHorizontal size={15} aria-hidden="true" />
                      </IconButton>
                    </DropdownMenu.Trigger>
                    <DropdownMenu.Portal>
                      <DropdownMenu.Content className="ui-menu" align="end" sideOffset={4}>
                        {renderRowMenuItems(ch, isRead)}
                      </DropdownMenu.Content>
                    </DropdownMenu.Portal>
                  </DropdownMenu.Root>
                </div>
              </div>
            );
          })}
        </div>
      </div>

      {/* Right-click context menu */}
      {contextMenu && (
        <DropdownMenu.Root open onOpenChange={(open) => !open && setContextMenu(null)}>
          <DropdownMenu.Trigger asChild>
            <span
              aria-hidden="true"
              style={{
                position: 'fixed',
                top: contextMenu.y,
                left: contextMenu.x,
                width: 1,
                height: 1,
                pointerEvents: 'none',
              }}
            />
          </DropdownMenu.Trigger>
          <DropdownMenu.Portal>
            <DropdownMenu.Content className="ui-menu" align="start" collisionPadding={8}>
              {renderRowMenuItems(
                contextMenu.chapter,
                readChapters.has(contextMenu.chapter.chapter_index),
              )}
            </DropdownMenu.Content>
          </DropdownMenu.Portal>
        </DropdownMenu.Root>
      )}
    </div>
  );
}
