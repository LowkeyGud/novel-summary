/**
 * Split a job's total concurrent-tab count across selected providers.
 *
 * Mirrors the sidecar's `summarizer.lanes.split_lanes` exactly:
 * `base = total // k` tabs each, the first `total % k` providers (in
 * selection order, duplicates removed) get one extra — 10 tabs over
 * 2 providers is 5+5, over 3 is 4+3+3. Providers can receive 0 when
 * there are fewer tabs than providers; the sidecar drops those.
 */
export function splitLanes(
  total: number,
  providerIds: readonly string[],
): Record<string, number> {
  const seen: string[] = [];
  for (const pid of providerIds) {
    if (pid && !seen.includes(pid)) seen.push(pid);
  }
  if (seen.length === 0) return {};
  const clamped = Math.max(0, Math.trunc(total));
  const base = Math.floor(clamped / seen.length);
  const remainder = clamped % seen.length;
  const out: Record<string, number> = {};
  seen.forEach((pid, index) => {
    out[pid] = base + (index < remainder ? 1 : 0);
  });
  return out;
}

export interface LaneSplitProvider {
  id: string;
  name: string;
}

/** Human-readable split, e.g. "ChatGPT 5 tabs, Gemini 5 tabs". */
export function formatLaneSplit(
  total: number,
  providers: readonly LaneSplitProvider[],
): string {
  const split = splitLanes(
    total,
    providers.map((p) => p.id),
  );
  return providers
    .filter((p) => (split[p.id] ?? 0) > 0)
    .map((p) => `${p.name} ${split[p.id]} tabs`)
    .join(', ');
}
