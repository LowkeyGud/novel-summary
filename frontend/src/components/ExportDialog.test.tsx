import { describe, it, expect, vi, afterEach, beforeEach } from 'vitest';
import { render, screen, cleanup, fireEvent, waitFor } from '@testing-library/react';
import type { JobWithProgress } from '../../../contracts/entities';
import * as dataService from '../lib/dataService';
import { ToastProvider } from './Toast';
import { ExportDialog } from './ExportDialog';

vi.mock('../lib/dataService', () => ({
  getSettings: vi.fn(),
  previewExport: vi.fn(),
  createExportTask: vi.fn(),
  getExportTask: vi.fn(),
  cancelExportTask: vi.fn(),
  openPath: vi.fn(),
}));

const mockJob: JobWithProgress = {
  id: 42,
  novel_id: 1,
  start_chapter_index: 1,
  end_chapter_index: 20,
  output_mode: 'BOTH',
  status: 'DONE',
  current_chapter_index: null,
  current_phase: null,
  error_message: null,
  chapters_total: 20,
  chapters_done: 20,
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
  novel_title: 'Legendary Journey',
};

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

beforeEach(() => {
  vi.mocked(dataService.getSettings).mockResolvedValue({
    settings: [],
  });
});

function renderDialog(open = true) {
  return render(
    <ToastProvider>
      <ExportDialog job={mockJob} open={open} onClose={vi.fn()} onExported={vi.fn()} />
    </ToastProvider>,
  );
}

describe('ExportDialog', () => {
  it('renders chapter range seeded from job', async () => {
    renderDialog();
    expect(screen.getByText('Export job #42')).toBeInTheDocument();
    expect(screen.getByLabelText('Start chapter')).toHaveValue(1);
    expect(screen.getByLabelText('End chapter')).toHaveValue(20);
    expect(screen.getByText('Include reader highlights')).toBeInTheDocument();
    expect(screen.getByText('Include reader notes')).toBeInTheDocument();
    expect(screen.getByText('One chapter per page (page break)')).toBeInTheDocument();
  });

  it('triggers preview when Preview button is clicked', async () => {
    vi.mocked(dataService.previewExport).mockResolvedValue({
      html: '<h1>Preview of Legend</h1><p>Sample chapter text.</p>',
      total_chapters: 20,
      sample_chapters: 2,
    });

    renderDialog();
    const previewBtn = screen.getByRole('button', { name: 'Preview' });
    fireEvent.click(previewBtn);

    await waitFor(() => {
      expect(dataService.previewExport).toHaveBeenCalledWith(
        expect.objectContaining({
          job_id: 42,
          start_chapter_index: 1,
          end_chapter_index: 20,
          sample_chapters: 2,
        }),
      );
    });

    expect(await screen.findByText('Showing sample of 2 of 20 chapters')).toBeInTheDocument();
    expect(screen.getByText('Preview of Legend')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Back to options' })).toBeInTheDocument();
  });

  it('initiates export task and displays ready result on completion', async () => {
    vi.mocked(dataService.createExportTask).mockResolvedValue({
      task: {
        id: 'task-test-123',
        job_id: 42,
        format: 'MARKDOWN',
        content_mode: 'SUMMARY',
        status: 'completed',
        progress: 1.0,
        message: 'Completed',
        export: {
          id: 101,
          job_id: 42,
          format: 'MARKDOWN',
          content_mode: 'SUMMARY',
          file_path: 'C:\\exports\\novel.md',
          created_at: '2026-01-01T00:00:00Z',
        },
        error: null,
        created_at: '2026-01-01T00:00:00Z',
        updated_at: '2026-01-01T00:00:00Z',
      },
    });

    renderDialog();
    const exportBtn = screen.getByRole('button', { name: 'Export' });
    fireEvent.click(exportBtn);

    await waitFor(() => {
      expect(screen.getAllByText('Export ready').length).toBeGreaterThanOrEqual(1);
      expect(screen.getByText('C:\\exports\\novel.md')).toBeInTheDocument();
      expect(screen.getByRole('button', { name: /Open folder/i })).toBeInTheDocument();
      expect(screen.getByRole('button', { name: /Share/i })).toBeInTheDocument();
    });
  });
});
