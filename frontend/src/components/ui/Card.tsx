import type { ReactNode } from 'react';
import { cx } from '../../lib/cx';

export interface CardProps {
  children: ReactNode;
  className?: string;
  'data-testid'?: string;
}

export function Card({ children, className, 'data-testid': testId }: CardProps) {
  return (
    <div className={cx('ns-card', className)} data-testid={testId}>
      {children}
    </div>
  );
}

export interface SectionProps {
  title?: string;
  actions?: ReactNode;
  children: ReactNode;
  className?: string;
}

export function Section({ title, actions, children, className }: SectionProps) {
  return (
    <section className={cx('ns-section', className)}>
      {title || actions ? (
        <div className="ns-section__header">
          {title ? <h2 className="ns-section__title">{title}</h2> : <span />}
          {actions}
        </div>
      ) : null}
      {children}
    </section>
  );
}
