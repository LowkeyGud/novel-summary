/**
 * Defer non-critical work until after the first paint (boot speed,
 * docs/perf/BOOT.md). The shell renders immediately; datafetches that only
 * influence secondary behaviour (onboarding check, launch restore) run in
 * an idle callback instead of competing with the initial render.
 *
 * Falls back to double requestAnimationFrame when requestIdleCallback is
 * unavailable (WebView2 always has it; the fallback keeps tests happy).
 */
export function afterFirstPaint(fn: () => void): () => void {
  if (typeof window.requestIdleCallback === 'function') {
    const handle = window.requestIdleCallback(() => fn());
    return () => window.cancelIdleCallback?.(handle);
  }
  let inner = 0;
  const outer = window.requestAnimationFrame(() => {
    inner = window.requestAnimationFrame(() => fn());
  });
  return () => {
    window.cancelAnimationFrame(outer);
    window.cancelAnimationFrame(inner);
  };
}
