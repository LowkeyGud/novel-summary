import { useCallback, useEffect, useState } from 'react';
import type { Chapter } from '../../../contracts/entities';

/**
 * Scalable chapter selection hook for 3,000+ chapter tables:
 * - Click / Ctrl+Click toggles
 * - Shift+Click selects range from anchor to clicked row in visible order
 * - Ctrl+A selects all visible chapters; Esc clears
 */
export function useChapterSelection(visibleChapters: readonly Chapter[]) {
  const [selected, setSelected] = useState<Set<number>>(() => new Set());
  const [anchorIndex, setAnchorIndex] = useState<number | null>(null);

  const toggleRow = useCallback(
    (chapterIndex: number, shiftKey: boolean) => {
      setSelected((prev) => {
        const next = new Set(prev);
        if (shiftKey && anchorIndex !== null) {
          const posA = visibleChapters.findIndex((c) => c.chapter_index === anchorIndex);
          const posB = visibleChapters.findIndex((c) => c.chapter_index === chapterIndex);
          if (posA !== -1 && posB !== -1) {
            const lo = Math.min(posA, posB);
            const hi = Math.max(posA, posB);
            for (let i = lo; i <= hi; i += 1) {
              next.add(visibleChapters[i].chapter_index);
            }
            return next;
          }
        }
        if (next.has(chapterIndex)) {
          next.delete(chapterIndex);
        } else {
          next.add(chapterIndex);
        }
        return next;
      });
      setAnchorIndex(chapterIndex);
    },
    [anchorIndex, visibleChapters],
  );

  const selectAllVisible = useCallback(() => {
    setSelected(new Set(visibleChapters.map((c) => c.chapter_index)));
  }, [visibleChapters]);

  const clearSelection = useCallback(() => {
    setSelected(new Set());
    setAnchorIndex(null);
  }, []);

  const invertVisible = useCallback(() => {
    setSelected((prev) => {
      const next = new Set<number>();
      for (const ch of visibleChapters) {
        if (!prev.has(ch.chapter_index)) next.add(ch.chapter_index);
      }
      return next;
    });
  }, [visibleChapters]);

  const selectRange = useCallback(
    (fromIndex: number, toIndex: number) => {
      const lo = Math.min(fromIndex, toIndex);
      const hi = Math.max(fromIndex, toIndex);
      setSelected((prev) => {
        const next = new Set(prev);
        for (const ch of visibleChapters) {
          if (ch.chapter_index >= lo && ch.chapter_index <= hi) {
            next.add(ch.chapter_index);
          }
        }
        return next;
      });
    },
    [visibleChapters],
  );

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      const target = e.target as HTMLElement | null;
      if (target && (target.tagName === 'INPUT' || target.tagName === 'TEXTAREA')) return;
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'a') {
        e.preventDefault();
        selectAllVisible();
      } else if (e.key === 'Escape' && selected.size > 0) {
        clearSelection();
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [selectAllVisible, clearSelection, selected.size]);

  return {
    selected,
    setSelected,
    toggleRow,
    selectAllVisible,
    clearSelection,
    invertVisible,
    selectRange,
  };
}
