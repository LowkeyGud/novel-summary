/**
 * QueueView Phase 2 — Automation steps timeline in log drawer.
 */
import { describe, it, expect, vi, afterEach } from 'vitest';
import { render, screen, cleanup, fireEvent, waitFor } from '@testing-library/react';
import { ToastProvider } from '../components/Toast';
import { QueueView } from './QueueView';

vi.mock('../lib/dataService', () => ({
  listJobs: vi.fn(async () => ({
    jobs: [
      {
        id: 1,
        novel_id: 1,
        novel_title: 'Test Novel',
        output_mode: 'SUMMARY',
        status: 'DONE',
        start_chapter_index: 0,
        end_chapter_index: 2,
        created_at: '2026-11-01T00:00:00Z',
        updated_at: '2026-11-01T00:01:00Z',
        error_message: null,
        chapters_done: 2,
        chapters_total: 2,
        units_done: 2,
        units_total: 2,
      },
      {
        id: 2,
        novel_id: 1,
        novel_title: 'Scrape Only',
        output_mode: 'ORIGINAL',
        status: 'SCRAPING',
        start_chapter_index: 1,
        end_chapter_index: 4,
        created_at: '2026-11-01T00:02:00Z',
        updated_at: '2026-11-01T00:03:00Z',
        error_message: null,
        chapters_done: 0,
        chapters_total: 4,
        units_done: 1,
        units_total: 4,
      },
    ],
  })),
  listExports: vi.fn(async () => ({ exports: [] })),
  getJob: vi.fn(async () => ({
    job: {
      id: 1,
      novel_id: 1,
      novel_title: 'Test Novel',
      status: 'DONE',
      start_chapter_index: 0,
      end_chapter_index: 2,
      created_at: '2026-11-01T00:00:00Z',
      updated_at: '2026-11-01T00:01:00Z',
      error_message: null,
      chapters_done: 2,
      chapters_total: 2,
      progress_pct: 100,
      active_tabs: 0,
    },
    logs: [],
  })),
  getJobSteps: vi.fn(async () => ({
    job_id: 1,
    steps: [
      {
        id: 1,
        job_id: 1,
        step: 'submit_input',
        status: 'ok',
        chapter_index: 0,
        provider_id: 'duck-ai',
        duration_ms: 320,
        detail: 'Input submitted (1024 chars)',
        screenshot_path: null,
        created_at: '2026-11-01T00:00:30Z',
      },
      {
        id: 2,
        job_id: 1,
        step: 'extract_response',
        status: 'ok',
        chapter_index: 0,
        provider_id: 'duck-ai',
        duration_ms: 4200,
        detail: 'Response captured (512 chars)',
        screenshot_path: null,
        created_at: '2026-11-01T00:00:35Z',
      },
    ],
  })),
  pauseJob: vi.fn(),
  resumeJob: vi.fn(),
  cancelJob: vi.fn(),
  retryFailed: vi.fn(),
}));

afterEach(() => {
  cleanup();
});

describe('QueueView — automation steps timeline', () => {
  it('fetches getJobSteps when log drawer opens and renders timeline', async () => {
    const dataService = await import('../lib/dataService');

    render(
      <ToastProvider>
        <QueueView />
      </ToastProvider>,
    );

    // Wait for jobs to load and open the logs drawer of job 1
    const logsBtn = await screen.findByRole('button', { name: 'View logs for job 1' });
    fireEvent.click(logsBtn);

    // The getJobSteps call should have been made
    await waitFor(() => {
      expect(dataService.getJobSteps).toHaveBeenCalledWith(1, 20);
    });

    // Timeline steps should appear
    expect(await screen.findByText('submit_input')).toBeTruthy();
    expect(await screen.findByText('extract_response')).toBeTruthy();
    expect(await screen.findByText(/Input submitted/)).toBeTruthy();
  });

  it('shows unit progress for ORIGINAL rows and summary progress otherwise', async () => {
    render(
      <ToastProvider>
        <QueueView />
      </ToastProvider>,
    );

    const bars = await screen.findAllByRole('progressbar');
    const named = (label: string) => bars.find((bar) => bar.getAttribute('aria-label') === label);

    // ORIGINAL (scrape only): the bar follows the work units, not the
    // summarized-chapter counter (which stays 0 forever for this mode).
    expect(named('1 / 4 scraped')?.getAttribute('aria-valuenow')).toBe('25');
    // SUMMARY keeps the existing summarized-chapter counter.
    expect(named('2 / 2')?.getAttribute('aria-valuenow')).toBe('100');
  });
});
