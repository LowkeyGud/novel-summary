/**
 * notifications — desktop notifications for terminal job states (Phase 2-B).
 *
 * Delivery order (all best-effort, none may throw into the caller):
 *   1. The "ui.notifications" setting gates everything (JSON boolean;
 *      anything other than a parsed `false` counts as enabled — absent means
 *      enabled, matching the backend allowlist semantics). The resolved
 *      boolean is cached for ~30 s so the queue's 2 s poll does not refetch
 *      settings on every status transition.
 *   2. Tauri notification plugin (registered in src-tauri main.rs, capability
 *      grants "notification:default"), loaded via dynamic import so a plain
 *      browser context cannot crash the module.
 *   3. Fallback: the Web Notification API, guarded — if both channels fail
 *      (e.g. vite dev without the Tauri shell) we silently return.
 */

import * as dataService from './dataService';

export type JobNotificationKind = 'DONE' | 'FAILED' | 'PAUSED';

/** Structural subset of JobWithProgress — keeps callers decoupled from the full row. */
export interface JobNotificationInfo {
  id: number;
  novel_title: string | null;
  start_chapter_index: number;
  end_chapter_index: number;
  error_message?: string | null;
}

const SETTING_KEY = 'ui.notifications';
const SETTING_CACHE_MS = 30_000;

let cachedEnabled: { value: boolean; expiresAt: number } | null = null;

/** Anything other than a JSON-parsed `false` counts as enabled. */
function parseNotificationsEnabled(value: string | undefined): boolean {
  if (value === undefined) return true; // absent = enabled (backend semantics)
  try {
    const parsed: unknown = JSON.parse(value);
    return parsed !== false;
  } catch {
    return true; // malformed value — stay on the safe default
  }
}

/** Resolve the gate from the settings table (cached ~30 s). Never throws. */
async function resolveNotificationsEnabled(): Promise<boolean> {
  const now = Date.now();
  if (cachedEnabled !== null && cachedEnabled.expiresAt > now) {
    return cachedEnabled.value;
  }
  let enabled = true;
  try {
    const res = await dataService.getSettings();
    enabled = parseNotificationsEnabled(res.settings.find((s) => s.key === SETTING_KEY)?.value);
  } catch {
    // Settings unavailable — keep the ON default (mirrors "absent = enabled").
  }
  cachedEnabled = { value: enabled, expiresAt: Date.now() + SETTING_CACHE_MS };
  return enabled;
}

/** Tauri plugin path — throws when not running inside the Tauri shell. */
async function sendViaTauri(title: string, body: string): Promise<void> {
  const plugin = await import('@tauri-apps/plugin-notification');
  let granted = await plugin.isPermissionGranted();
  if (!granted) {
    const permission = await plugin.requestPermission();
    granted = permission === 'granted';
  }
  if (!granted) return;
  await plugin.sendNotification({ title, body });
}

/** Web Notification API fallback (plain browser / degraded WebView). */
async function sendViaWeb(title: string, body: string): Promise<void> {
  if (typeof Notification === 'undefined') return;
  // Read into a local first: the static is readonly, so TS keeps any control-
  // flow narrowing across the await and rejects the re-check below otherwise.
  const permission: string = Notification.permission;
  if (permission === 'denied') return;
  if (permission !== 'granted') {
    await Notification.requestPermission(); // best-effort ask; re-checked after
  }
  if (Notification.permission !== 'granted') return;
  new Notification(title, { body });
}

function buildContent(
  kind: JobNotificationKind,
  job: JobNotificationInfo,
): { title: string; body: string } {
  const novel = job.novel_title ?? 'Unknown novel';
  const range = `${job.start_chapter_index}–${job.end_chapter_index}`;
  switch (kind) {
    case 'DONE':
      return {
        title: `Job #${job.id} finished`,
        body: `${novel} — chapters ${range} summarized.`,
      };
    case 'FAILED':
      return {
        title: `Job #${job.id} failed`,
        body: `${novel} — chapters ${range}. ${
          job.error_message ? job.error_message : 'See the Queue view for details.'
        }`,
      };
    case 'PAUSED':
      return {
        title: `Job #${job.id} paused`,
        body: `${novel} — ${job.error_message ? job.error_message : 'paused'}.`,
      };
  }
}

/**
 * Fire a desktop notification for a job that transitioned into DONE, FAILED
 * or (with a pause reason) PAUSED. Never rejects and never throws: failures
 * degrade to a single console.debug and a silent return, so callers can just
 * `void notifyJobTerminal(...)` from a polling loop.
 */
export async function notifyJobTerminal(
  kind: JobNotificationKind,
  job: JobNotificationInfo,
): Promise<void> {
  try {
    const enabled = await resolveNotificationsEnabled();
    if (!enabled) return;
    const { title, body } = buildContent(kind, job);
    try {
      await sendViaTauri(title, body);
      return;
    } catch (err: unknown) {
      console.debug('notifyJobTerminal: Tauri plugin unavailable — trying the Web Notification API', err);
    }
    try {
      await sendViaWeb(title, body);
    } catch {
      // Web notifications unavailable/denied too — silently give up.
    }
  } catch {
    // Notifications must never break the queue UI.
  }
}
