/**
 * Native folder picker helper (Task 6).
 * Uses Tauri dialog plugin when running inside Tauri, or falls back to
 * POST /api/system/pick-folder in dev:web mode.
 */

export async function pickFolder(apiBaseUrl = ''): Promise<string | null> {
  const isTauri = typeof window !== 'undefined' && '__TAURI_INTERNALS__' in window;
  if (isTauri) {
    try {
      const tauri = (window as unknown as { __TAURI_INTERNALS__?: { invoke: (cmd: string, args?: unknown) => Promise<unknown> } }).__TAURI_INTERNALS__;
      if (tauri) {
        const selected = await tauri.invoke('plugin:dialog|open', {
          options: { directory: true, multiple: false },
        });
        return typeof selected === 'string' ? selected : null;
      }
    } catch {
      // Fall through to sidecar fallback if plugin unavailable
    }
  }
  const resp = await fetch(`${apiBaseUrl}/api/system/pick-folder`, {
    method: 'POST',
  });
  if (!resp.ok) return null;
  const data = (await resp.json()) as { path?: string | null; cancelled?: boolean };
  return data.cancelled ? null : (data.path ?? null);
}
