import { useEffect, useRef } from 'react';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import * as dataService from '../lib/dataService';
import { clearLegacyReadChapters, getLegacyReadChapters } from '../lib/readingProgress';
import type { Chapter } from '../../../contracts/entities';

export interface UseChapterReadStateOptions {
  /** Optional callback to notify non-Query parents (e.g. App.tsx state) after mutation. */
  onChanged?: () => void;
}

/**
 * Single source of truth for chapter read state, backed by SQLite via
 * TanStack Query with optimistic updates, rollback on error, and one-time
 * migration of legacy `ns.reader.read-chapters.<novelId>` localStorage data.
 */
export function useChapterReadState(novelId: number, options?: UseChapterReadStateOptions) {
  const queryClient = useQueryClient();
  const migratedRef = useRef<number | null>(null);

  const applyOptimistic = (
    updater: (chapters: Chapter[]) => Chapter[],
  ): { prevChapters?: Chapter[] } => {
    const key = ['chapters', novelId];
    const prevChapters = queryClient.getQueryData<Chapter[]>(key);
    if (prevChapters) {
      queryClient.setQueryData<Chapter[]>(key, updater(prevChapters));
    }
    return { prevChapters };
  };

  const invalidateAll = () => {
    void queryClient.invalidateQueries({ queryKey: ['chapters', novelId] });
    void queryClient.invalidateQueries({ queryKey: ['novel', novelId] });
    void queryClient.invalidateQueries({ queryKey: ['novels'] });
    options?.onChanged?.();
  };

  const markIndices = useMutation({
    mutationFn: ({ indices, read }: { indices: number[]; read: boolean }) =>
      dataService.bulkChapterAction(novelId, {
        chapter_indices: indices,
        action: read ? 'mark_read' : 'mark_unread',
      }),
    onMutate: async ({ indices, read }) => {
      await queryClient.cancelQueries({ queryKey: ['chapters', novelId] });
      const set = new Set(indices);
      const now = read ? new Date().toISOString() : null;
      return applyOptimistic((chs) =>
        chs.map((c) => (set.has(c.chapter_index) ? { ...c, is_read: read, read_at: now } : c)),
      );
    },
    onError: (_err, _vars, ctx) => {
      if (ctx?.prevChapters) {
        queryClient.setQueryData(['chapters', novelId], ctx.prevChapters);
      }
    },
    onSettled: invalidateAll,
  });

  const markRange = useMutation({
    mutationFn: ({ fromIndex, toIndex, read }: { fromIndex: number; toIndex: number; read: boolean }) =>
      dataService.markChaptersRange(novelId, {
        from_index: fromIndex,
        to_index: toIndex,
        read,
      }),
    onMutate: async ({ fromIndex, toIndex, read }) => {
      await queryClient.cancelQueries({ queryKey: ['chapters', novelId] });
      const lo = Math.min(fromIndex, toIndex);
      const hi = Math.max(fromIndex, toIndex);
      const now = read ? new Date().toISOString() : null;
      return applyOptimistic((chs) =>
        chs.map((c) =>
          c.chapter_index >= lo && c.chapter_index <= hi ? { ...c, is_read: read, read_at: now } : c,
        ),
      );
    },
    onError: (_err, _vars, ctx) => {
      if (ctx?.prevChapters) {
        queryClient.setQueryData(['chapters', novelId], ctx.prevChapters);
      }
    },
    onSettled: invalidateAll,
  });

  const markPrevious = useMutation({
    mutationFn: ({ index, read }: { index: number; read: boolean }) =>
      dataService.markChaptersPrevious(novelId, { index, read }),
    onMutate: async ({ index, read }) => {
      await queryClient.cancelQueries({ queryKey: ['chapters', novelId] });
      const now = read ? new Date().toISOString() : null;
      return applyOptimistic((chs) =>
        chs.map((c) => (c.chapter_index <= index ? { ...c, is_read: read, read_at: now } : c)),
      );
    },
    onError: (_err, _vars, ctx) => {
      if (ctx?.prevChapters) {
        queryClient.setQueryData(['chapters', novelId], ctx.prevChapters);
      }
    },
    onSettled: invalidateAll,
  });

  // One-time migration from legacy localStorage read-chapters set -> backend DB.
  useEffect(() => {
    if (migratedRef.current === novelId) return;
    migratedRef.current = novelId;
    const legacy = getLegacyReadChapters(novelId);
    if (legacy === null) return;
    if (legacy.length === 0) {
      clearLegacyReadChapters(novelId);
      return;
    }
    dataService
      .bulkChapterAction(novelId, {
        chapter_indices: legacy,
        action: 'mark_read',
      })
      .then(() => {
        clearLegacyReadChapters(novelId);
        invalidateAll();
      })
      .catch(() => {
        // Keep legacy key if migration fails so no data is lost; will retry next mount.
        migratedRef.current = null;
      });
  }, [novelId]);

  return {
    markRead: (indices: number[]) => markIndices.mutateAsync({ indices, read: true }),
    markUnread: (indices: number[]) => markIndices.mutateAsync({ indices, read: false }),
    markRange: (fromIndex: number, toIndex: number, read: boolean) =>
      markRange.mutateAsync({ fromIndex, toIndex, read }),
    markPrevious: (index: number, read: boolean) =>
      markPrevious.mutateAsync({ index, read }),
    isPending: markIndices.isPending || markRange.isPending || markPrevious.isPending,
  };
}
