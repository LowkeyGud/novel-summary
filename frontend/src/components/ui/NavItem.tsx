import type { ReactNode } from 'react';

export interface NavItemProps {
  icon: ReactNode;
  label: string;
  active?: boolean;
  collapsed?: boolean;
  badge?: ReactNode;
  onClick?: () => void;
  title?: string;
  'data-testid'?: string;
}

export function NavItem({
  icon,
  label,
  active = false,
  collapsed = false,
  badge,
  onClick,
  title,
  'data-testid': testId,
}: NavItemProps) {
  return (
    <button
      type="button"
      className="ns-nav-item"
      data-active={active}
      data-collapsed={collapsed}
      aria-current={active ? 'page' : undefined}
      onClick={onClick}
      title={collapsed ? (title ?? label) : title}
      data-testid={testId}
    >
      <span className="ns-nav-item__icon" aria-hidden="true">
        {icon}
      </span>
      {!collapsed ? <span className="ns-nav-item__label">{label}</span> : null}
      {!collapsed && badge ? <span>{badge}</span> : null}
    </button>
  );
}
