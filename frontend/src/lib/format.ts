/**
 * Timestamp formatting helpers shared by the queue table and the log drawer.
 *
 * Two formats arrive at the UI:
 *   - Sidecar: "YYYY-MM-DD HH:MM:SS" — UTC, no timezone marker (SQLite
 *     datetime() output). Per the WHATWG spec `new Date(...)` parses that
 *     shape as LOCAL time, so it must be rewritten to an ISO string with a
 *     `Z` suffix before parsing to display the real instant.
 *   - Mock/legacy: ISO-8601 strings with an explicit `Z`/offset.
 *
 * Anything unparseable returns null from parseTimestamp; formatTimestamp then
 * falls back to the raw string so data is never silently dropped.
 */
const SIDECAR_TIMESTAMP = /^(\d{4})-(\d{2})-(\d{2})[ T](\d{2}):(\d{2}):(\d{2})$/;

/** Safe Date parse for both sidecar UTC strings and ISO-8601; null when invalid. */
export function parseTimestamp(value: string): Date | null {
  const trimmed = value.trim();
  if (trimmed === '') return null;

  const sidecar = SIDECAR_TIMESTAMP.exec(trimmed);
  if (sidecar) {
    const isoUtc = `${sidecar[1]}-${sidecar[2]}-${sidecar[3]}T${sidecar[4]}:${sidecar[5]}:${sidecar[6]}Z`;
    const date = new Date(isoUtc);
    return Number.isNaN(date.getTime()) ? null : date;
  }

  const date = new Date(trimmed);
  return Number.isNaN(date.getTime()) ? null : date;
}

/** Locale display string ("Nov 22, 2026, 3:04:11 PM"); raw value when unparseable. */
export function formatTimestamp(value: string): string {
  const date = parseTimestamp(value);
  if (!date) return value;
  return date.toLocaleString(undefined, {
    year: 'numeric',
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
  });
}
