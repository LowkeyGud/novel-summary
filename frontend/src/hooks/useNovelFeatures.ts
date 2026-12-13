import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import type {
  Chapter,
  LibraryUpdateEntry,
  NovelHealthReport,
  NovelReadingStateExport,
  NovelReadingStateImportResponse,
  ReadingSession,
} from '../../../contracts/entities';

async function jsonFetch<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, {
    ...init,
    headers: {
      'Content-Type': 'application/json',
      ...(init?.headers ?? {}),
    },
  });
  if (!res.ok) {
    throw new Error(`Request failed (${res.status}): ${url}`);
  }
  return res.json() as Promise<T>;
}

export function useNovelHealth(novelId: number, enabled = true) {
  return useQuery<NovelHealthReport>({
    queryKey: ['novel-health', novelId],
    queryFn: () => jsonFetch<NovelHealthReport>(`/api/novels/${novelId}/health`),
    enabled,
  });
}

export function useReadingSessions(novelId: number, enabled = true) {
  return useQuery<ReadingSession[]>({
    queryKey: ['reading-sessions', novelId],
    queryFn: () => jsonFetch<ReadingSession[]>(`/api/novels/${novelId}/reading-sessions`),
    enabled,
  });
}

export function useLogReadingSession(novelId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (payload: { chapter_id: number; duration_seconds: number; words_read: number }) =>
      jsonFetch<ReadingSession>(`/api/novels/${novelId}/reading-sessions`, {
        method: 'POST',
        body: JSON.stringify(payload),
      }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['reading-sessions', novelId] });
    },
  });
}

export function useToggleChapterStar(novelId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ chapterId, isStarred }: { chapterId: number; isStarred: boolean }) =>
      jsonFetch<{ chapter_id: number; is_starred: boolean }>(`/api/chapters/${chapterId}/star`, {
        method: 'PATCH',
        body: JSON.stringify({ is_starred: isStarred }),
      }),
    onMutate: async ({ chapterId, isStarred }) => {
      const key = ['chapters', novelId];
      await queryClient.cancelQueries({ queryKey: key });
      const prev = queryClient.getQueryData<Chapter[]>(key);
      if (prev) {
        queryClient.setQueryData<Chapter[]>(
          key,
          prev.map((c) => (c.id === chapterId ? { ...c, is_starred: isStarred } : c)),
        );
      }
      return { prev };
    },
    onError: (_err, _vars, ctx) => {
      if (ctx?.prev) {
        queryClient.setQueryData(['chapters', novelId], ctx.prev);
      }
    },
    onSettled: () => {
      void queryClient.invalidateQueries({ queryKey: ['chapters', novelId] });
    },
  });
}

export function useUpdateChapterNotes(novelId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ chapterId, notes }: { chapterId: number; notes: string | null }) =>
      jsonFetch<{ chapter_id: number; notes: string | null }>(`/api/chapters/${chapterId}/notes`, {
        method: 'PATCH',
        body: JSON.stringify({ notes }),
      }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['chapters', novelId] });
    },
  });
}

export function useUpdateNovelScratchpad(novelId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (storySoFar: string | null) =>
      jsonFetch<{ novel_id: number; story_so_far: string | null }>(
        `/api/novels/${novelId}/scratchpad`,
        {
          method: 'PATCH',
          body: JSON.stringify({ story_so_far: storySoFar }),
        },
      ),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['novel', novelId] });
    },
  });
}

export function useUpdateNovelDefaults(novelId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (defaults: {
      default_preset_id: string | null;
      default_language: string | null;
      // Deprecated: concurrency is now the single global setting
      // (summarizer.parallel_lanes). Kept optional for API compatibility.
      default_lanes?: number | null;
    }) =>
      jsonFetch(`/api/novels/${novelId}/defaults`, {
        method: 'PATCH',
        body: JSON.stringify(defaults),
      }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['novel', novelId] });
    },
  });
}

export function useExportNovelState(novelId: number) {
  return useMutation({
    mutationFn: () => jsonFetch<NovelReadingStateExport>(`/api/novels/${novelId}/export-state`),
  });
}

export function useImportNovelState(novelId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (payload: NovelReadingStateExport) =>
      jsonFetch<NovelReadingStateImportResponse>(`/api/novels/${novelId}/import-state`, {
        method: 'POST',
        body: JSON.stringify(payload),
      }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['chapters', novelId] });
      void queryClient.invalidateQueries({ queryKey: ['novel', novelId] });
    },
  });
}

export function useLibraryUpdates(enabled = true) {
  return useQuery<LibraryUpdateEntry[]>({
    queryKey: ['library-updates'],
    queryFn: () => jsonFetch<LibraryUpdateEntry[]>('/api/library/updates'),
    enabled,
  });
}
