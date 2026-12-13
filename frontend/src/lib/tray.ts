/**
 * tray.ts — Tauri system tray integration.
 *
 * Coordinates active job status with the Rust desktop shell. When jobs are
 * actively running, the shell intercepts window close requests and hides the
 * window into the Windows system tray rather than killing in-flight work.
 */

export async function setActiveJobsInTray(active: boolean): Promise<void> {
  if (
    typeof window === 'undefined' ||
    !(window as unknown as { __TAURI_INTERNALS__?: unknown }).__TAURI_INTERNALS__
  ) {
    return;
  }
  try {
    const { invoke } = await import('@tauri-apps/api/core');
    await invoke('set_has_active_jobs', { active });
  } catch (err) {
    // Best-effort in Tauri environment, silent ignore in browser/test
    console.debug('[tray] failed to set active jobs state:', err);
  }
}
