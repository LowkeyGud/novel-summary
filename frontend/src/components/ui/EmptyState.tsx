import type { ReactNode } from 'react';
import { cx } from '../../lib/cx';

export interface EmptyStateProps {
  icon?: ReactNode;
  title: string;
  description?: string;
  action?: ReactNode;
  className?: string;
}

export function EmptyState({ icon, title, description, action, className }: EmptyStateProps) {
  return (
    <div className={cx('ns-empty-state', className)}>
      {icon ? <div className="ns-empty-state__icon">{icon}</div> : null}
      <h2 className="ns-empty-state__title">{title}</h2>
      {description ? <p className="ns-empty-state__desc">{description}</p> : null}
      {action ? <div>{action}</div> : null}
    </div>
  );
}
