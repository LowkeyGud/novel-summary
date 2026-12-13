import type { ReactNode } from 'react';
import { cx } from '../../lib/cx';

export interface SettingRowProps {
  label: ReactNode;
  description?: ReactNode;
  control: ReactNode;
  reset?: ReactNode;
  className?: string;
}

export function SettingRow({ label, description, control, reset, className }: SettingRowProps) {
  return (
    <div className={cx('ns-setting-row', className)}>
      <div className="ns-setting-row__info">
        <div className="ns-setting-row__label">{label}</div>
        {description ? <div className="ns-setting-row__desc">{description}</div> : null}
      </div>
      <div className="ns-setting-row__control">
        {control}
        {reset}
      </div>
    </div>
  );
}
