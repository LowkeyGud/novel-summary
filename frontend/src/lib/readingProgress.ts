/**
 * readingProgress — localStorage helpers for "continue where you left off".
 *
 * Stores the last-read chapter index per novel under
 * `ns.reader.last-chapter.<novelId>`. This is a per-device convenience
 * (deliberately NOT the sidecar `reading_progress` table — the queue/library
 * views only need a cheap local hint, and the backend field is owned by the
 * Summary Reader flow).
 *
 * localStorage can throw (privacy modes, disabled storage), so every access
 * is guarded: a failed write simply means the position is not persisted, and
 * a failed/absent read yields null.
 */

const KEY_PREFIX = 'ns.reader.last-chapter.';
const READ_KEY_PREFIX = 'ns.reader.read-chapters.';

function storageKey(novelId: number): string {
  return `${KEY_PREFIX}${novelId}`;
}

function readSetKey(novelId: number): string {
  return `${READ_KEY_PREFIX}${novelId}`;
}

/** Last chapter index the user read for this novel; null when absent/invalid. */
export function getLastReadChapter(novelId: number): number | null {
  try {
    const raw = window.localStorage.getItem(storageKey(novelId));
    if (raw === null) return null;
    const parsed = Number.parseInt(raw, 10);
    return Number.isNaN(parsed) || parsed < 0 ? null : parsed;
  } catch {
    // localStorage unavailable (privacy mode) — no stored position.
    return null;
  }
}

/** Persist the last-read chapter index (best-effort; never throws). */
export function setLastReadChapter(novelId: number, chapterIndex: number): void {
  try {
    window.localStorage.setItem(storageKey(novelId), String(chapterIndex));
  } catch {
    // localStorage unavailable — the position simply does not persist.
  }
}

/**
 * One-time migration helper: returns any legacy localStorage read chapter
 * indices for this novel, or null if none exist. Callers should union these
 * into the backend via `mark_read` and then call `clearLegacyReadChapters`.
 */
export function getLegacyReadChapters(novelId: number): number[] | null {
  try {
    const raw = window.localStorage.getItem(readSetKey(novelId));
    if (raw === null) return null;
    const parsed: unknown = JSON.parse(raw);
    if (!Array.isArray(parsed)) return null;
    const indices = parsed.filter(
      (value): value is number => typeof value === 'number' && Number.isInteger(value) && value > 0,
    );
    return indices.length > 0 ? indices : [];
  } catch {
    return null;
  }
}

/** Delete the legacy localStorage read-chapters key after migration to backend. */
export function clearLegacyReadChapters(novelId: number): void {
  try {
    window.localStorage.removeItem(readSetKey(novelId));
  } catch {
    // localStorage unavailable
  }
}
