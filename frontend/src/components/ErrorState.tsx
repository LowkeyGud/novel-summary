import type { ReactNode } from 'react';
import { AlertIcon } from './icons';
import { Button } from './Button';

export interface ErrorStateProps {
  title?: string;
  message: string;
  /** Optional retry handler; renders a Retry button when provided. */
  onRetry?: () => void;
}

/** Centered error block with optional retry action. */
export function ErrorState({ title = 'Something went wrong', message, onRetry }: ErrorStateProps) {
  return (
    <div className="error-state">
      <div className="error-state__icon">
        <AlertIcon size={36} />
      </div>
      <div className="error-state__title">{title}</div>
      <p className="error-state__msg">{message}</p>
      {onRetry && (
        <div className="empty__action">
          <Button variant="secondary" onClick={onRetry}>
            Retry
          </Button>
        </div>
      )}
    </div>
  );
}

/** Convenience: allow callers to inline a button node as the retry action. */
export function ErrorStateWithAction({
  title,
  message,
  action,
}: {
  title?: string;
  message: string;
  action: ReactNode;
}) {
  return (
    <div className="error-state">
      <div className="error-state__icon">
        <AlertIcon size={36} />
      </div>
      <div className="error-state__title">{title ?? 'Something went wrong'}</div>
      <p className="error-state__msg">{message}</p>
      {action && <div className="empty__action">{action}</div>}
    </div>
  );
}
