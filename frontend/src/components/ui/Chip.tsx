import type { ReactNode } from 'react';
import { cx } from '../../lib/cx';

export type ChipVariant = 'neutral' | 'accent' | 'success' | 'warning' | 'danger';

export interface ChipProps {
  variant?: ChipVariant;
  children: ReactNode;
  className?: string;
}

export function Chip({ variant = 'neutral', children, className }: ChipProps) {
  return (
    <span className={cx('ns-chip', variant !== 'neutral' && `ns-chip--${variant}`, className)}>
      {children}
    </span>
  );
}

export const Badge = Chip;
