import { cx } from '../lib/cx';

export interface ProgressBarProps {
  /** Explicit 0–100 percent (alternative to done/total). */
  value?: number;
  /** done/total pair — percent is derived, label defaults to "d / t". */
  done?: number;
  total?: number;
  /** Optional label, e.g. "42 / 120 summarized". */
  label?: string;
  className?: string;
}

function clampPercent(n: number): number {
  return Math.min(100, Math.max(0, n));
}

/** Thin progress bar with optional label ("42 / 120 summarized"). */
export function ProgressBar({ value, done, total, label, className }: ProgressBarProps) {
  let percent: number;
  let displayLabel = label;

  if (done !== undefined && total !== undefined && total > 0) {
    percent = clampPercent((done / total) * 100);
    if (displayLabel === undefined) displayLabel = `${done} / ${total}`;
  } else if (value !== undefined) {
    percent = clampPercent(value);
  } else {
    percent = 0;
  }

  return (
    <div className={cx('progress', className)}>
      <div
        className="progress__track"
        role="progressbar"
        aria-label={displayLabel || (total ? `${done ?? 0} of ${total}` : 'Progress')}
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={Math.round(percent)}
      >
        <div className="progress__fill" style={{ width: `${percent}%` }} />
      </div>
      {displayLabel !== undefined && <span className="progress__label">{displayLabel}</span>}
    </div>
  );
}
