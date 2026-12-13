import { describe, it, expect, vi, beforeEach } from 'vitest';
import { setActiveJobsInTray } from './tray';

describe('setActiveJobsInTray', () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    delete (window as unknown as { __TAURI_INTERNALS__?: unknown }).__TAURI_INTERNALS__;
  });

  it('no-ops safely when running in a plain browser without Tauri internals', async () => {
    await expect(setActiveJobsInTray(true)).resolves.toBeUndefined();
  });

  it('invokes set_has_active_jobs when __TAURI_INTERNALS__ is present', async () => {
    (window as unknown as { __TAURI_INTERNALS__: Record<string, unknown> }).__TAURI_INTERNALS__ = {};

    const invokeMock = vi.fn().mockResolvedValue(undefined);
    vi.doMock('@tauri-apps/api/core', () => ({
      invoke: invokeMock,
    }));

    await setActiveJobsInTray(true);
    expect(invokeMock).toHaveBeenCalledWith('set_has_active_jobs', { active: true });

    await setActiveJobsInTray(false);
    expect(invokeMock).toHaveBeenCalledWith('set_has_active_jobs', { active: false });
  });
});
