import { describe, it, expect, vi, afterEach } from 'vitest';
import { render, screen, waitFor, cleanup } from '@testing-library/react';
import { ConnectionBanner } from './ConnectionBanner';

// The banner probes the sidecar through dataService.health; stub it.
vi.mock('../lib/dataService', () => ({
  health: vi.fn(),
}));

import { health } from '../lib/dataService';

const healthMock = vi.mocked(health);

function setBootstrap(value: { port: number; token: string } | null) {
  if (value === null) {
    delete (window as { __NOVEL_SUMMARY__?: unknown }).__NOVEL_SUMMARY__;
  } else {
    (window as { __NOVEL_SUMMARY__?: unknown }).__NOVEL_SUMMARY__ = value;
  }
}

afterEach(() => {
  cleanup();
  setBootstrap(null);
  vi.clearAllMocks();
});

describe('ConnectionBanner', () => {
  it('shows "true" once the health probe succeeds', async () => {
    setBootstrap({ port: 1234, token: 'tok' });
    healthMock.mockResolvedValue({ status: 'ok', version: '1.0.0' });
    render(<ConnectionBanner />);
    await waitFor(() => expect(screen.getByText('Sidecar connected: true')).toBeInTheDocument());
  });

  it('shows "false" while the bootstrap global has not landed yet', async () => {
    setBootstrap(null); // shell injection still pending
    healthMock.mockRejectedValue(new Error('Sidecar not connected'));
    render(<ConnectionBanner />);
    await waitFor(() => expect(screen.getByText('Sidecar connected: false')).toBeInTheDocument());
  });

  it('flips to "false" when the probe starts failing (sidecar died)', async () => {
    setBootstrap({ port: 1234, token: 'tok' });
    healthMock.mockResolvedValueOnce({ status: 'ok', version: '1.0.0' });
    render(<ConnectionBanner />);
    await waitFor(() => expect(screen.getByText('Sidecar connected: true')).toBeInTheDocument());
    healthMock.mockRejectedValue(new Error('Network error'));
    // The failure surfaces on the next 2 s poll tick, not instantly.
    await waitFor(
      () => expect(screen.getByText('Sidecar connected: false')).toBeInTheDocument(),
      { timeout: 3500 },
    );
  });
});
