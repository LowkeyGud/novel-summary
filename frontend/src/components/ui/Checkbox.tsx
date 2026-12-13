import * as RadixCheckbox from '@radix-ui/react-checkbox';
import { Check, Minus } from 'lucide-react';
import type { ReactNode } from 'react';
import { cx } from '../../lib/cx';

export interface CheckboxProps {
  checked?: boolean | 'indeterminate';
  onCheckedChange?: (checked: boolean | 'indeterminate') => void;
  disabled?: boolean;
  label?: ReactNode;
  id?: string;
  className?: string;
  'aria-label'?: string;
}

export function Checkbox({
  checked = false,
  onCheckedChange,
  disabled,
  label,
  id,
  className,
  'aria-label': ariaLabel,
}: CheckboxProps) {
  const control = (
    <RadixCheckbox.Root
      id={id}
      checked={checked}
      onCheckedChange={onCheckedChange}
      disabled={disabled}
      aria-label={ariaLabel}
      data-ns-checkbox="true"
      className={cx('ns-checkbox', className)}
    >
      <RadixCheckbox.Indicator>
        {checked === 'indeterminate' ? <Minus size={12} /> : <Check size={12} />}
      </RadixCheckbox.Indicator>
    </RadixCheckbox.Root>
  );

  if (!label) return control;

  return (
    <label className="ns-checkbox-label">
      {control}
      <span>{label}</span>
    </label>
  );
}
