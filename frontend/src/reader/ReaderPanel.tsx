/**
 * ReaderPanel — shared overlay primitive for all reader dialogs, drawers, and popovers.
 *
 * Conforms to docs/design/OVERLAY-SPEC.md:
 * - Header (min-height 48px, title + close X button >= 24px hit target)
 * - Scrollable body (overflow-y: auto, flex: 1 1 auto)
 * - Optional sticky footer (right-aligned actions)
 * - Viewport-bounded max-height/max-width so nothing is ever clipped
 * - data-reader-overlay attribute for OverlayManager click-outside dismissal
 */

import type { ReactNode } from 'react';
import { X } from 'lucide-react';
import { cx } from '../lib/cx';

export type ReaderPanelVariant = 'dialog' | 'drawer' | 'popover';

export interface ReaderPanelProps {
  id: string;
  title: string;
  open: boolean;
  onClose: () => void;
  variant?: ReaderPanelVariant;
  footer?: ReactNode;
  headerActions?: ReactNode;
  className?: string;
  children: ReactNode;
}

export function ReaderPanel({
  id,
  title,
  open,
  onClose,
  variant = 'dialog',
  footer,
  headerActions,
  className,
  children,
}: ReaderPanelProps) {
  if (!open) return null;

  const isDrawer = variant === 'drawer';
  const maxHeight = isDrawer ? '100vh' : 'calc(100vh - 32px)';
  const maxWidth = isDrawer
    ? 'min(420px, calc(100vw - 32px))'
    : 'min(560px, calc(100vw - 32px))';

  return (
    <section
      data-reader-overlay={id}
      role="dialog"
      aria-label={title}
      className={cx('reader-panel', `reader-panel--${variant}`, className)}
      style={{
        display: 'flex',
        flexDirection: 'column',
        maxHeight,
        maxWidth,
        backgroundColor: 'var(--surface-1)',
        color: 'var(--text-primary)',
        border: '1px solid var(--border-subtle)',
        borderRadius: isDrawer ? 0 : 'var(--radius-lg, 12px)',
        boxShadow: 'var(--shadow-lg, 0 12px 32px rgba(0, 0, 0, 0.24))',
        overflow: 'hidden',
        zIndex: isDrawer ? 200 : 300,
      }}
    >
      <header
        className="reader-panel__header"
        style={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          gap: '12px',
          minHeight: '48px',
          padding: '12px 16px',
          borderBottom: '1px solid var(--border-subtle)',
          flexShrink: 0,
        }}
      >
        <h2
          className="reader-panel__title"
          style={{
            margin: 0,
            fontSize: '16px',
            fontWeight: 600,
            lineHeight: 1.3,
          }}
        >
          {title}
        </h2>
        <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
          {headerActions}
          <button
            type="button"
            onClick={onClose}
            aria-label="Close"
            className="reader-panel__close"
            style={{
              display: 'inline-flex',
              alignItems: 'center',
              justifyContent: 'center',
              minWidth: '28px',
              minHeight: '28px',
              padding: '4px',
              borderRadius: 'var(--radius-sm, 6px)',
              border: '1px solid transparent',
              background: 'transparent',
              color: 'var(--text-secondary)',
              cursor: 'pointer',
            }}
          >
            <X size={16} aria-hidden="true" />
          </button>
        </div>
      </header>

      <div
        className="reader-panel__body"
        style={{
          padding: '16px 20px',
          overflowY: 'auto',
          flex: '1 1 auto',
          minHeight: 0,
        }}
      >
        {children}
      </div>

      {footer && (
        <footer
          className="reader-panel__footer"
          style={{
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'flex-end',
            gap: '8px',
            padding: '12px 20px',
            borderTop: '1px solid var(--border-subtle)',
            flexShrink: 0,
          }}
        >
          {footer}
        </footer>
      )}
    </section>
  );
}
