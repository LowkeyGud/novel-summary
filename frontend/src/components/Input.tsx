import { useId } from 'react';
import type { ComponentPropsWithRef } from 'react';
import { cx } from '../lib/cx';

export interface InputProps extends Omit<ComponentPropsWithRef<'input'>, 'className'> {
  /** Visible label rendered above the input. */
  label: string;
  /** Validation error shown under the input (switches the border red). */
  error?: string | null;
  className?: string;
}

/** Labeled text/number input with optional validation error. */
export function Input({ label, error, className, id, ...rest }: InputProps) {
  const autoId = useId();
  const inputId = id ?? autoId;
  const errorId = `${inputId}-error`;

  return (
    <div className={cx('field', className)}>
      <label className="field__label" htmlFor={inputId}>
        {label}
      </label>
      <input
        id={inputId}
        className={cx('field__input', error && 'field__input--invalid')}
        aria-invalid={error ? true : undefined}
        aria-describedby={error ? errorId : undefined}
        {...rest}
      />
      {error && (
        <span className="field__error" id={errorId} role="alert">
          {error}
        </span>
      )}
    </div>
  );
}
