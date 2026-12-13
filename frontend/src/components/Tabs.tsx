import * as RadixTabs from '@radix-ui/react-tabs';
import type { ReactNode } from 'react';

export interface TabItem {
  value: string;
  label: string;
  badge?: string | number;
}

export interface TabsProps {
  value: string;
  onValueChange: (value: string) => void;
  items: TabItem[];
  children: ReactNode;
  ariaLabel?: string;
}

export function Tabs({ value, onValueChange, items, children, ariaLabel }: TabsProps) {
  return (
    <RadixTabs.Root className="ns-tabs" value={value} onValueChange={onValueChange}>
      <RadixTabs.List className="ns-tabs__list" aria-label={ariaLabel}>
        {items.map((item) => (
          <RadixTabs.Trigger key={item.value} value={item.value} className="ns-tabs__trigger">
            <span>{item.label}</span>
            {item.badge !== undefined && <span className="ns-tabs__badge">{item.badge}</span>}
          </RadixTabs.Trigger>
        ))}
      </RadixTabs.List>
      {children}
    </RadixTabs.Root>
  );
}

export const TabContent = RadixTabs.Content;
