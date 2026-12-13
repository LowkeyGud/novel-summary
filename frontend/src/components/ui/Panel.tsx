import * as RadixDialog from '@radix-ui/react-dialog';
import { X } from 'lucide-react';
import type { ReactNode } from 'react';
import { IconButton } from './Button';
import { cx } from '../../lib/cx';

export interface PanelProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  title: string;
  variant?: 'dialog' | 'drawer';
  footer?: ReactNode;
  children: ReactNode;
  className?: string;
}

export function Panel({
  open,
  onOpenChange,
  title,
  variant = 'dialog',
  footer,
  children,
  className,
}: PanelProps) {
  return (
    <RadixDialog.Root open={open} onOpenChange={onOpenChange}>
      <RadixDialog.Portal>
        <RadixDialog.Overlay className="ns-panel-scrim" />
        <RadixDialog.Content className={cx('ns-panel', `ns-panel--${variant}`, className)}>
          <div className="ns-panel__header">
            <RadixDialog.Title className="ns-panel__title">{title}</RadixDialog.Title>
            <RadixDialog.Close asChild>
              <IconButton aria-label="Close">
                <X size={16} />
              </IconButton>
            </RadixDialog.Close>
          </div>
          <div className="ns-panel__body">{children}</div>
          {footer ? <div className="ns-panel__footer">{footer}</div> : null}
        </RadixDialog.Content>
      </RadixDialog.Portal>
    </RadixDialog.Root>
  );
}
