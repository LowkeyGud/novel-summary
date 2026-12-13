import { cx } from '../lib/cx';

export interface LoadingSkeletonProps {
  /**
   * 'lines' (paragraph), 'cards' (library grid), 'table' (rows),
   * 'form' (fields), 'reader' (serif prose for the summary reader).
   */
  variant?: 'lines' | 'cards' | 'table' | 'form' | 'reader';
  /** Number of shimmer blocks. */
  lines?: number;
  className?: string;
}

/** Shimmer placeholder blocks shown while data loads. */
export function LoadingSkeleton({ variant = 'lines', lines = 6, className }: LoadingSkeletonProps) {
  const blocks = Array.from({ length: lines }, (_, i) => i);

  if (variant === 'cards') {
    return (
      <div className={cx('lib-grid', className)}>
        {blocks.slice(0, 6).map((i) => (
          <div key={i} className="skeleton__card" />
        ))}
      </div>
    );
  }

  if (variant === 'table') {
    return (
      <div className={cx('skeleton skeleton--table', className)} aria-hidden>
        <div className="skeleton__line skeleton__line--heading" />
        {blocks.map((i) => (
          <div key={i} className="skeleton__block" />
        ))}
      </div>
    );
  }

  if (variant === 'form') {
    return (
      <div className={cx('skeleton skeleton--form', className)} aria-hidden>
        {blocks.map((i) => (
          <div key={i} className="skeleton__field">
            <div className="skeleton__line skeleton__line--label" />
            <div className="skeleton__block" />
          </div>
        ))}
      </div>
    );
  }

  if (variant === 'reader') {
    return (
      <div className={cx('skeleton skeleton--reader', className)} aria-hidden>
        <div className="skeleton__line skeleton__line--heading" />
        {blocks.map((i) => (
          <div key={i} className={cx('skeleton__line', i % 4 === 3 && 'skeleton__line--w60')} />
        ))}
      </div>
    );
  }

  return (
    <div className={cx('skeleton', className)} aria-hidden>
      {blocks.map((i) => (
        <div
          key={i}
          className={cx('skeleton__line', i % 3 === 1 && 'skeleton__line--w80', i % 3 === 2 && 'skeleton__line--w60')}
        />
      ))}
    </div>
  );
}
