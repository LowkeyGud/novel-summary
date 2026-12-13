import { useEffect, useState } from 'react';

/**
 * Simulated loading window so each view shows its LoadingSkeleton for
 * ~400 ms before mock data renders. Exercises the skeleton states in Phase 0
 * and avoids a content flash. `dep` restarts the window when it changes
 * (e.g. when a different novel is opened).
 */
export function useSimulatedLoading(dep: unknown, delayMs = 400): boolean {
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    setLoading(true);
    const timer = setTimeout(() => setLoading(false), delayMs);
    return () => clearTimeout(timer);
  }, [dep, delayMs]);

  return loading;
}
