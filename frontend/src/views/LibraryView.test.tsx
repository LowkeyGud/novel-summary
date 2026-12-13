import { describe, it, expect, vi, afterEach } from 'vitest';
import { render, screen, cleanup, fireEvent, waitFor } from '@testing-library/react';
import { ToastProvider } from '../components/Toast';
import { LibraryView } from './LibraryView';

const checkAllMock = vi.fn(async () => ({
  results: [],
  total_new: 3,
  checked_at: '2026-11-26T12:00:00Z',
}));

vi.mock('../lib/dataService', () => ({
  listNovels: vi.fn(async () => ({
    novels: [
      {
        id: 1,
        title: 'Test Chronicle',
        author: 'Author One',
        source_url: 'https://example.com/novel/1',
        cover_path: null,
        language: 'en',
        created_at: '2026-11-26T00:00:00Z',
        updated_at: '2026-11-26T00:00:00Z',
        total_chapters: 10,
        summarized_chapters: 5,
        failed_chapters: 0,
        new_chapters_count: 3,
        last_checked_at: '2026-11-26T12:00:00Z',
      },
    ],
  })),
  listJobs: vi.fn(async () => ({ jobs: [] })),
  listExports: vi.fn(async () => ({ exports: [], total: 0 })),
  listCollections: vi.fn(async () => ({ collections: [] })),
  fetchNovelCover: vi.fn(async () => {
    throw new Error('no cover');
  }),
  checkAllNovels: () => checkAllMock(),
}));

afterEach(() => {
  cleanup();
  checkAllMock.mockClear();
});

describe('LibraryView Scraper v2 updates', () => {
  it('renders N new chapters badge and runs Check for updates', async () => {
    render(
      <ToastProvider>
        <LibraryView onOpenNovel={vi.fn()} onJobCreated={vi.fn()} />
      </ToastProvider>,
    );

    expect(await screen.findByText('3 new chapters')).toBeTruthy();
    const button = await screen.findByRole('button', { name: /check for updates/i });
    fireEvent.click(button);

    await waitFor(() => {
      expect(checkAllMock).toHaveBeenCalledTimes(1);
    });
  });
});
