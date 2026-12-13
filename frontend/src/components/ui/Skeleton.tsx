import { cx } from '../../lib/cx';

export interface SkeletonProps {
  width?: string | number;
  height?: string | number;
  className?: string;
}

export function Skeleton({ width = '100%', height = 16, className }: SkeletonProps) {
  return (
    <div
      className={cx('ns-skeleton', className)}
      style={{ width, height }}
      aria-hidden="true"
    />
  );
}
