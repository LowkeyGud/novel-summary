import type { ReactNode } from 'react';
import { cx } from '../lib/cx';

export interface PageHeaderProps {
  title: string;
  subtitle?: string;
  breadcrumb?: ReactNode;
  primaryAction?: ReactNode;
  secondaryActions?: ReactNode;
  className?: string;
}

/**
 * Unified PageHeader per docs/design/UX-ARCHITECTURE.md:
 * - 56px min-height, 16px bottom margin
 * - Left: h1 title + optional breadcrumb/subtitle
 * - Right: primary CTA (36px) + secondary actions (32px), 8px gap
 */
export function PageHeader({
  title,
  subtitle,
  breadcrumb,
  primaryAction,
  secondaryActions,
  className,
}: PageHeaderProps) {
  return (
    <header className={cx('page-header', className)}>
      <div className="page-header__left">
        {breadcrumb && <div className="page-header__breadcrumb">{breadcrumb}</div>}
        <h1 className="page-header__title">{title}</h1>
        {subtitle && <p className="page-header__subtitle">{subtitle}</p>}
      </div>
      {(secondaryActions || primaryAction) && (
        <div className="page-header__actions">
          {secondaryActions}
          {primaryAction}
        </div>
      )}
    </header>
  );
}
