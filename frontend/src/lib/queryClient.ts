import { QueryClient } from '@tanstack/react-query';

export const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      staleTime: 30_000,
      gcTime: 5 * 60_000,
      refetchOnWindowFocus: false,
      retry: (failureCount, error) => {
        if (typeof error === 'object' && error !== null && 'status' in error) {
          const status = (error as { status: number }).status;
          if (status >= 400 && status < 500) return false;
        }
        return failureCount < 2;
      },
    },
  },
});

export const queryKeys = {
  novels: ['novels'] as const,
  novelDetail: (id: number) => ['novels', id] as const,
  collections: ['collections'] as const,
  backups: ['backups'] as const,
  settings: ['settings'] as const,
  search: (params: unknown) => ['search', params] as const,
  readingSession: ['readingSession'] as const,
  jobHistory: ['jobHistory'] as const,
};
