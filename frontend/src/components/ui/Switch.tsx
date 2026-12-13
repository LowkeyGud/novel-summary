import * as RadixSwitch from '@radix-ui/react-switch';
import { cx } from '../../lib/cx';

export interface SwitchProps {
  checked: boolean;
  onCheckedChange: (checked: boolean) => void;
  disabled?: boolean;
  id?: string;
  'aria-label'?: string;
  className?: string;
}

export function Switch({
  checked,
  onCheckedChange,
  disabled,
  id,
  'aria-label': ariaLabel,
  className,
}: SwitchProps) {
  return (
    <RadixSwitch.Root
      id={id}
      checked={checked}
      onCheckedChange={onCheckedChange}
      disabled={disabled}
      aria-label={ariaLabel}
      className={cx('ns-switch', className)}
    >
      <RadixSwitch.Thumb className="ns-switch__thumb" />
    </RadixSwitch.Root>
  );
}
