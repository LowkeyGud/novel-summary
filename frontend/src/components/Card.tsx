import type { ReactNode } from 'react';
import { cx } from '../lib/cx';

export interface CardProps {
  children: ReactNode;
  className?: string;
}

/** Simple surface card. */
export function Card({ children, className }: CardProps) {
  return <div className={cx('card', className)}>{children}</div>;
}
