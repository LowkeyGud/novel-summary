import type { ReactNode } from 'react';
import { BookOpenIcon } from './icons';

export interface EmptyStateProps {
  title: string;
  hint?: string;
  /** Optional custom icon (defaults to an open book). */
  icon?: ReactNode;
  /** Optional action button rendered under the hint. */
  action?: ReactNode;
  /** Optional inline help guide link */
  helpLink?: {
    label: string;
    href?: string;
    onClick?: () => void;
  };
}

/** Centered "nothing here" block with icon, title, hint and optional action. */
export function EmptyState({ title, hint, icon, action, helpLink }: EmptyStateProps) {
  return (
    <div className="empty">
      <div className="empty__icon">{icon ?? <BookOpenIcon size={36} />}</div>
      <div className="empty__title">{title}</div>
      {hint && <p className="empty__hint">{hint}</p>}
      {helpLink && (
        <div style={{ marginTop: '0.5rem', fontSize: '0.85rem' }}>
          <a
            href={helpLink.href ?? '#'}
            onClick={(e) => {
              if (helpLink.onClick) {
                e.preventDefault();
                helpLink.onClick();
              }
            }}
            style={{ color: 'var(--color-primary)', textDecoration: 'underline', cursor: 'pointer' }}
          >
            📖 {helpLink.label}
          </a>
        </div>
      )}
      {action && <div className="empty__action">{action}</div>}
    </div>
  );
}
