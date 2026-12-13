import { forwardRef, useRef, type InputHTMLAttributes } from 'react';
import { Search, X } from 'lucide-react';
import { cx } from '../../lib/cx';

export interface SearchInputProps extends Omit<InputHTMLAttributes<HTMLInputElement>, 'type' | 'onChange'> {
  value: string;
  onValueChange: (value: string) => void;
  clearLabel?: string;
  containerClassName?: string;
}

/**
 * Shared search input with leading icon, focus-within ring, and theme-consistent clear button.
 */
export const SearchInput = forwardRef<HTMLInputElement, SearchInputProps>(
  (
    {
      value,
      onValueChange,
      clearLabel = 'Clear search',
      className,
      containerClassName,
      onKeyDown,
      ...rest
    },
    ref,
  ) => {
    const innerRef = useRef<HTMLInputElement | null>(null);
    const setRefs = (el: HTMLInputElement | null) => {
      innerRef.current = el;
      if (typeof ref === 'function') ref(el);
      else if (ref) ref.current = el;
    };

    const handleClear = () => {
      onValueChange('');
      innerRef.current?.focus();
    };

    return (
      <div className={cx('ui-search-input', containerClassName)} role="search">
        <Search size={14} className="ui-search-input__icon" aria-hidden="true" />
        <input
          ref={setRefs}
          type="search"
          className={cx('ui-search-input__field', className)}
          value={value}
          onChange={(e) => onValueChange(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Escape' && value) {
              e.stopPropagation();
              onValueChange('');
            }
            onKeyDown?.(e);
          }}
          {...rest}
        />
        {value && (
          <button
            type="button"
            className="ui-search-input__clear"
            onClick={handleClear}
            aria-label={clearLabel}
          >
            <X size={13} aria-hidden="true" />
          </button>
        )}
      </div>
    );
  },
);

SearchInput.displayName = 'SearchInput';
