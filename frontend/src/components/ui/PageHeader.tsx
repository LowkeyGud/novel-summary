import type { ReactNode } from 'react';
import { cx } from '../../lib/cx';

export interface PageHeaderProps {
  title: string;
  breadcrumb?: ReactNode;
  actions?: ReactNode;
  className?: string;
}

/**
 * Unified PageHeader — the ONLY place a top-level page title (<h1>) appears.
 */
export function PageHeader({ title, breadcrumb, actions, className }: PageHeaderProps) {
  return (
    <header className={cx('ns-page-header', className)} data-testid="page-header">
      <div className="ns-page-header__left">
        {breadcrumb ? <div className="ns-page-header__breadcrumb">{breadcrumb}</div> : null}
        <h1 className="ns-page-header__title">{title}</h1>
      </div>
      {actions ? <div className="ns-page-header__actions">{actions}</div> : null}
    </header>
  );
}
