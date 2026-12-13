import type { ReactNode } from 'react';
import { cx } from '../../lib/cx';

export type ContentWidthMode = 'fit' | 'wide' | 'comfortable';

export interface PageProps {
  children: ReactNode;
  width?: ContentWidthMode;
  className?: string;
  'data-testid'?: string;
}

/**
 * ONE canonical page container used by every top-level view.
 * Fills 100% of the area right of the sidebar with fluid gutters.
 */
export function Page({
  children,
  width = 'fit',
  className,
  'data-testid': testId = 'page-container',
}: PageProps) {
  return (
    <div
      className={cx('ns-page', className)}
      data-width={width}
      data-testid={testId}
    >
      {children}
    </div>
  );
}
