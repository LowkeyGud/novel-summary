/**
 * ReaderTocDrawer — the single, unified, virtualized table of contents.
 *
 * Opened ONLY by clicking the TOC button or pressing `T` (never by hover).
 * Supports pinning as a docked side panel inside the reader, filtering by
 * chapter index or title, "Jump to current", and full keyboard navigation
 * (ArrowUp/Down, PageUp/PageDown, Home/End, Enter).
 *
 * Virtualized with @tanstack/react-virtual so 5,000-chapter novels maintain 60fps
 * scrolling with only a few DOM nodes mounted at any time.
 */

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useVirtualizer } from '@tanstack/react-virtual';
import { Crosshair, Pin, PinOff, Search, X } from 'lucide-react';
import type { Chapter } from '../../../contracts/entities';
import { Badge } from '../components/Badge';
import { cx } from '../lib/cx';

export interface ReaderTocDrawerProps {
  open: boolean;
  pinned: boolean;
  chapters: Chapter[];
  currentIndex: number;
  onJump: (chapterIndex: number) => void;
  onClose: () => void;
  onTogglePin: () => void;
}

/** Filter chapters by index or title substring; best matches first. */
export function filterChapters(
  chapters: Chapter[],
  query: string,
  currentIndex: number,
): Chapter[] {
  const q = query.trim().toLowerCase();
  if (!q) return chapters;
  const scored = chapters
    .map((chapter) => {
      const title = (chapter.title ?? '').toLowerCase();
      const indexText = String(chapter.chapter_index);
      let score = -1;
      if (indexText === q || title === q) score = 0;
      else if (indexText.startsWith(q) || title.startsWith(q)) score = 1;
      else if (title.includes(q) || indexText.includes(q)) score = 2;
      return { chapter, score };
    })
    .filter((entry) => entry.score >= 0);
  scored.sort((a, b) => {
    if (a.score !== b.score) return a.score - b.score;
    return (
      Math.abs(a.chapter.chapter_index - currentIndex) -
      Math.abs(b.chapter.chapter_index - currentIndex)
    );
  });
  return scored.map((entry) => entry.chapter);
}

export function ReaderTocDrawer({
  open,
  pinned,
  chapters,
  currentIndex,
  onJump,
  onClose,
  onTogglePin,
}: ReaderTocDrawerProps) {
  const scrollContainerRef = useRef<HTMLDivElement>(null);
  const filterInputRef = useRef<HTMLInputElement>(null);
  const [query, setQuery] = useState('');
  const [focusedRowIdx, setFocusedRowIdx] = useState<number>(-1);

  const filteredChapters = useMemo(
    () => filterChapters(chapters, query, currentIndex),
    [chapters, query, currentIndex],
  );

  const virtualizer = useVirtualizer({
    count: filteredChapters.length,
    getScrollElement: () => scrollContainerRef.current,
    estimateSize: () => 40,
    overscan: 10,
    initialRect: { width: 300, height: 600 },
  });

  const scrollToCurrent = useCallback(
    (behavior: 'auto' | 'smooth' = 'auto') => {
      if (filteredChapters.length === 0) return;
      const targetIdx = filteredChapters.findIndex((c) => c.chapter_index === currentIndex);
      if (targetIdx >= 0) {
        virtualizer.scrollToIndex(targetIdx, { align: 'center', behavior });
        setFocusedRowIdx(targetIdx);
      }
    },
    [filteredChapters, currentIndex, virtualizer],
  );

  // Scroll current chapter into view (centered) whenever drawer opens or currentIndex changes.
  useEffect(() => {
    if (!open || filteredChapters.length === 0) return;
    const raf = window.requestAnimationFrame(() => {
      scrollToCurrent('auto');
    });
    return () => window.cancelAnimationFrame(raf);
  }, [open, currentIndex, filteredChapters.length, scrollToCurrent]);

  const handleListKeyDown = useCallback(
    (e: React.KeyboardEvent<HTMLDivElement>) => {
      if (filteredChapters.length === 0) return;
      const currentFocus =
        focusedRowIdx >= 0 && focusedRowIdx < filteredChapters.length
          ? focusedRowIdx
          : Math.max(
              0,
              filteredChapters.findIndex((c) => c.chapter_index === currentIndex),
            );

      let nextIdx: number | null = null;
      if (e.key === 'ArrowDown') {
        nextIdx = Math.min(filteredChapters.length - 1, currentFocus + 1);
      } else if (e.key === 'ArrowUp') {
        nextIdx = Math.max(0, currentFocus - 1);
      } else if (e.key === 'PageDown') {
        nextIdx = Math.min(filteredChapters.length - 1, currentFocus + 10);
      } else if (e.key === 'PageUp') {
        nextIdx = Math.max(0, currentFocus - 10);
      } else if (e.key === 'Home') {
        nextIdx = 0;
      } else if (e.key === 'End') {
        nextIdx = filteredChapters.length - 1;
      } else if (e.key === 'Enter' && currentFocus >= 0 && currentFocus < filteredChapters.length) {
        e.preventDefault();
        onJump(filteredChapters[currentFocus].chapter_index);
        if (!pinned) onClose();
        return;
      }

      if (nextIdx !== null) {
        e.preventDefault();
        setFocusedRowIdx(nextIdx);
        virtualizer.scrollToIndex(nextIdx, { align: 'auto' });
      }
    },
    [filteredChapters, focusedRowIdx, currentIndex, onJump, pinned, onClose, virtualizer],
  );

  const virtualItems = virtualizer.getVirtualItems();

  return (
    <aside
      data-reader-overlay={pinned ? undefined : 'toc'}
      data-reader-toc-pinned={pinned ? 'true' : undefined}
      className={cx(
        'reader-toc',
        open && 'reader-toc--open',
        pinned && 'reader-toc--pinned',
      )}
      aria-label="Table of contents"
      aria-hidden={!open}
      inert={!open}
    >
      <header className="reader-toc__head">
        <span className="reader-toc__title">Contents ({chapters.length})</span>
        <div className="reader-toc__actions">
          <button
            type="button"
            className="reader-toc__btn"
            onClick={() => scrollToCurrent('smooth')}
            title="Jump to current chapter"
            aria-label="Jump to current chapter"
            disabled={chapters.length === 0}
          >
            <Crosshair size={14} aria-hidden="true" />
            <span>Current</span>
          </button>
          <button
            type="button"
            className={cx('reader-toc__btn', pinned && 'reader-toc__btn--active')}
            onClick={onTogglePin}
            aria-pressed={pinned}
            title={pinned ? 'Unpin table of contents' : 'Pin table of contents as side panel'}
            aria-label={pinned ? 'Unpin table of contents' : 'Pin table of contents'}
          >
            {pinned ? <PinOff size={14} aria-hidden="true" /> : <Pin size={14} aria-hidden="true" />}
            <span>{pinned ? 'Pinned' : 'Pin'}</span>
          </button>
          <button
            type="button"
            className="reader-toc__btn"
            onClick={onClose}
            aria-label="Close table of contents"
          >
            <X size={14} aria-hidden="true" />
          </button>
        </div>
      </header>

      <div className="reader-toc__search" role="search">
        <div className="reader-toc__search-inner">
          <Search size={14} aria-hidden="true" style={{ opacity: 0.6, flexShrink: 0 }} />
          <input
            ref={filterInputRef}
            type="search"
            className="reader-toc__search-input"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter' && filteredChapters.length > 0) {
                e.preventDefault();
                onJump(filteredChapters[0].chapter_index);
                if (!pinned) onClose();
              } else if (e.key === 'ArrowDown') {
                e.preventDefault();
                scrollContainerRef.current?.focus();
              }
            }}
            placeholder="Filter by # or title…"
            aria-label="Filter chapters"
          />
        </div>
      </div>

      {filteredChapters.length === 0 ? (
        <p className="reader-toc__empty muted">
          {chapters.length === 0 ? 'No chapters registered yet.' : 'No matching chapters.'}
        </p>
      ) : (
        <div
          ref={scrollContainerRef}
          className="reader-toc__list-container"
          style={{ flex: '1 1 auto', minHeight: 0, overflowY: 'auto', position: 'relative' }}
          tabIndex={0}
          role="region"
          aria-label="Chapter list"
          onKeyDown={handleListKeyDown}
        >
          <ul
            className="reader-toc__list"
            style={{
              height: `${virtualizer.getTotalSize()}px`,
              width: '100%',
              position: 'relative',
              margin: 0,
              padding: 0,
              listStyle: 'none',
            }}
            aria-label="Chapters"
          >
            {virtualItems.map((virtualRow) => {
              const chapter = filteredChapters[virtualRow.index];
              const isCurrent = chapter.chapter_index === currentIndex;
              const isFocused = virtualRow.index === focusedRowIdx;

              return (
                <li
                  key={chapter.id}
                  className={cx(
                    'reader-toc__item',
                    isCurrent && 'reader-toc__item--current',
                    isFocused && 'reader-toc__item--focused',
                  )}
                  style={{
                    position: 'absolute',
                    top: 0,
                    left: 0,
                    width: '100%',
                    height: `${virtualRow.size}px`,
                    transform: `translateY(${virtualRow.start}px)`,
                  }}
                >
                  <button
                    type="button"
                    className="reader-toc__row"
                    aria-current={isCurrent ? 'location' : undefined}
                    onClick={() => {
                      onJump(chapter.chapter_index);
                      if (!pinned) onClose();
                    }}
                  >
                    <span className="reader-toc__index">#{chapter.chapter_index}</span>
                    <span
                      className="reader-toc__label"
                      title={chapter.title ?? `Chapter ${chapter.chapter_index}`}
                    >
                      {chapter.title ?? `Chapter ${chapter.chapter_index}`}
                    </span>
                    <Badge status={chapter.summary_status} className="reader-toc__badge" />
                  </button>
                </li>
              );
            })}
          </ul>
        </div>
      )}
    </aside>
  );
}
