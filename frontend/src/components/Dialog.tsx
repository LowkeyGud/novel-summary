import type { ReactNode } from 'react';
import * as DialogPrimitive from '@radix-ui/react-dialog';
import { cx } from '../lib/cx';
import { Tooltip } from './Tooltip';
import { XIcon } from './icons';

export interface DialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  title: string;
  description?: string;
  children?: ReactNode;
  /** Buttons row pinned to the bottom. */
  footer?: ReactNode;
  /** 'modal' (centered) or 'right' (full-height drawer). */
  variant?: 'modal' | 'right';
  className?: string;
}

/**
 * Radix dialog wrapper. Modal variant for forms; 'right' variant renders a
 * full-height side drawer (used for the job logs panel).
 */
export function Dialog({
  open,
  onOpenChange,
  title,
  description,
  children,
  footer,
  variant = 'modal',
  className,
}: DialogProps) {
  return (
    <DialogPrimitive.Root open={open} onOpenChange={onOpenChange}>
      <DialogPrimitive.Portal>
        <DialogPrimitive.Overlay className="dialog__overlay" />
        <DialogPrimitive.Content
          className={cx(
            'dialog__content',
            variant === 'right' && 'dialog__content--right',
            className,
          )}
        >
          <DialogPrimitive.Title className="dialog__title">{title}</DialogPrimitive.Title>
          <DialogPrimitive.Description
            className={cx('dialog__desc', !description && 'visually-hidden')}
          >
            {description ?? title}
          </DialogPrimitive.Description>
          <Tooltip label="Close" side="left">
            <DialogPrimitive.Close className="dialog__close" aria-label="Close dialog">
              <XIcon size={14} />
            </DialogPrimitive.Close>
          </Tooltip>
          {children}
          {footer && <div className="dialog__footer">{footer}</div>}
        </DialogPrimitive.Content>
      </DialogPrimitive.Portal>
    </DialogPrimitive.Root>
  );
}
