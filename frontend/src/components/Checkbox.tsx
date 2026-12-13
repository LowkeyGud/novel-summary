import { useId } from 'react';
import * as CheckboxPrimitive from '@radix-ui/react-checkbox';
import { cx } from '../lib/cx';
import { CheckIcon } from './icons';

export interface CheckboxProps {
  label: string;
  checked: boolean;
  onCheckedChange: (checked: boolean) => void;
  description?: string;
  id?: string;
  className?: string;
  /** Disabled checkboxes stay visible but ignore interaction. */
  disabled?: boolean;
}

/** Radix checkbox with label + optional description. */
export function Checkbox({
  label,
  checked,
  onCheckedChange,
  description,
  id,
  className,
  disabled,
}: CheckboxProps) {
  const autoId = useId();
  const checkboxId = id ?? autoId;

  return (
    <div className={cx('checkbox-row', disabled && 'checkbox-row--disabled', className)}>
      <CheckboxPrimitive.Root
        id={checkboxId}
        className="checkbox"
        checked={checked}
        disabled={disabled}
        onCheckedChange={(value) => onCheckedChange(value === true)}
      >
        <CheckboxPrimitive.Indicator className="checkbox__indicator">
          <CheckIcon size={12} />
        </CheckboxPrimitive.Indicator>
      </CheckboxPrimitive.Root>
      <label htmlFor={checkboxId} style={{ display: 'flex', flexDirection: 'column' }}>
        <span className="checkbox__label">{label}</span>
        {description && <span className="checkbox__desc">{description}</span>}
      </label>
    </div>
  );
}
