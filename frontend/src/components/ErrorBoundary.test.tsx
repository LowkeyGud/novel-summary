import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { ErrorBoundary } from './ErrorBoundary';
import * as dataService from '../lib/dataService';

vi.mock('../lib/dataService', () => ({
  getDiagnostics: vi.fn(),
}));

function ProblemChild(): never {
  throw new Error('Test exploding child component');
}

describe('ErrorBoundary', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    // Prevent vitest from failing on expected react console.error
    vi.spyOn(console, 'error').mockImplementation(() => {});
  });

  it('renders children when no error occurs', () => {
    render(
      <ErrorBoundary>
        <div>Happy Child</div>
      </ErrorBoundary>,
    );
    expect(screen.getByText('Happy Child')).toBeInTheDocument();
  });

  it('renders error UI and copies diagnostics when child throws', async () => {
    const writeTextMock = vi.fn().mockResolvedValue(undefined);
    Object.assign(navigator, {
      clipboard: {
        writeText: writeTextMock,
      },
    });

    vi.mocked(dataService.getDiagnostics).mockResolvedValue({
      app_version: '1.0.0',
      python_version: '3.12.0',
      platform: 'Windows-10',
      uptime_seconds: 120,
      db_version: 11,
      data_dir: 'C:\\data',
      db_path: 'C:\\data\\novel-summary.db',
      settings: { 'ui.theme': 'dark' },
      recent_logs: ['log line 1'],
    });

    render(
      <ErrorBoundary>
        <ProblemChild />
      </ErrorBoundary>,
    );

    expect(screen.getByText('Something went wrong')).toBeInTheDocument();
    expect(screen.getByText('Test exploding child component')).toBeInTheDocument();

    const copyBtn = screen.getByRole('button', { name: /copy diagnostics/i });
    fireEvent.click(copyBtn);

    await waitFor(() => {
      expect(writeTextMock).toHaveBeenCalledTimes(1);
    });

    const copiedPayload = JSON.parse(writeTextMock.mock.calls[0][0]);
    expect(copiedPayload.client.error.message).toBe('Test exploding child component');
    expect(copiedPayload.sidecar.app_version).toBe('1.0.0');
    expect(screen.getByText('Copied diagnostics!')).toBeInTheDocument();
  });
});
