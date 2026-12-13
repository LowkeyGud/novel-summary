import { cx } from '../lib/cx';

export type BadgeColor = 'primary' | 'success' | 'warning' | 'error' | 'muted';

/**
 * Status → color mapping per the design spec:
 * PENDING muted · SCRAPED/SUMMARIZED/DONE success · QUEUED/SCRAPING/
 * SUMMARIZING/EXPORTING primary · FAILED error · PAUSED warning ·
 * SKIPPED muted · CANCELLED muted. Derived library statuses:
 * IN PROGRESS primary, NEW muted. Unknown statuses fall back to muted.
 */
const STATUS_COLORS: Record<string, BadgeColor> = {
  PENDING: 'muted',
  SCRAPED: 'success',
  SUMMARIZED: 'success',
  DONE: 'success',
  QUEUED: 'primary',
  SCRAPING: 'primary',
  SUMMARIZING: 'primary',
  EXPORTING: 'primary',
  FAILED: 'error',
  PAUSED: 'warning',
  SKIPPED: 'muted',
  CANCELLED: 'muted',
  'IN PROGRESS': 'primary',
  NEW: 'muted',
};

export interface BadgeProps {
  status: string;
  className?: string;
}

/** Colored pill for status strings (contracts enums + derived statuses). */
export function Badge({ status, className }: BadgeProps) {
  const color = STATUS_COLORS[status] ?? 'muted';
  return <span className={cx('badge', `badge--${color}`, className)}>{status}</span>;
}
