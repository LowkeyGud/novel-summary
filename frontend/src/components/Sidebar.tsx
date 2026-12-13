import { useRef, useState } from 'react';
import * as DropdownMenu from '@radix-ui/react-dropdown-menu';
import {
  BookOpen,
  ListChecks,
  PanelLeftClose,
  PanelLeftOpen,
  Pin,
  Search,
  Settings,
  SlidersHorizontal,
} from 'lucide-react';
import type { NavItem, View } from '../types/nav';
import {
  SIDEBAR_COLLAPSED_WIDTH,
  useSidebarStore,
  type SidebarNavId,
} from '../lib/stores/sidebarStore';
import { ConnectionBanner } from './ConnectionBanner';
import { LogoMark, MoonIcon, SunIcon } from './icons';
import { cx } from '../lib/cx';

const NAV_META: Record<SidebarNavId, NavItem & { icon: typeof BookOpen }> = {
  library: { id: 'library', label: 'Library', icon: BookOpen },
  search: { id: 'search', label: 'Search', icon: Search },
  queue: { id: 'queue', label: 'Queue', icon: ListChecks },
  settings: { id: 'settings', label: 'Settings', icon: Settings },
};

export interface SidebarProps {
  view: View;
  onNavigate: (view: View) => void;
  theme: 'dark' | 'light' | 'sepia' | 'custom';
  onToggleTheme: () => void;
  /** Number of active (running/queued) jobs for the Queue activity indicator. */
  activeJobsCount?: number;
  /** Current app-wide page zoom (1 = 100%), shown as a percentage. */
  pageZoom?: number;
  onPageZoomIn?: () => void;
  onPageZoomOut?: () => void;
  onPageZoomReset?: () => void;
}

/** Adjustable left rail: brand header, reorderable/pinnable nav items, resize handle, theme toggle. */
export function Sidebar({
  view,
  onNavigate,
  theme,
  onToggleTheme,
  activeJobsCount = 0,
  pageZoom,
  onPageZoomIn,
  onPageZoomOut,
  onPageZoomReset,
}: SidebarProps) {
  const {
    order,
    hidden,
    pinned,
    collapsed,
    width,
    setOrder,
    moveItem,
    setCollapsed,
    setWidth,
    resetWidth,
  } = useSidebarStore();

  const [draggedId, setDraggedId] = useState<SidebarNavId | null>(null);
  const [contextMenuPos, setContextMenuPos] = useState<{ x: number; y: number } | null>(null);
  const resizingRef = useRef(false);

  const visibleOrder = order.filter((id) => !hidden.includes(id));
  const sortedItems = [
    ...visibleOrder.filter((id) => pinned.includes(id)),
    ...visibleOrder.filter((id) => !pinned.includes(id)),
  ];

  function handleResizeStart(e: React.PointerEvent<HTMLDivElement>) {
    if (collapsed) return;
    e.preventDefault();
    resizingRef.current = true;
    const startX = e.clientX;
    const startWidth = width;

    const onMove = (ev: PointerEvent) => {
      if (!resizingRef.current) return;
      setWidth(startWidth + (ev.clientX - startX));
    };
    const onUp = () => {
      resizingRef.current = false;
      window.removeEventListener('pointermove', onMove);
      window.removeEventListener('pointerup', onUp);
    };
    window.addEventListener('pointermove', onMove);
    window.addEventListener('pointerup', onUp);
  }

  function handleDrop(targetId: SidebarNavId) {
    if (!draggedId || draggedId === targetId) return;
    const next = [...order];
    const fromIdx = next.indexOf(draggedId);
    const toIdx = next.indexOf(targetId);
    if (fromIdx === -1 || toIdx === -1) return;
    next.splice(fromIdx, 1);
    next.splice(toIdx, 0, draggedId);
    setOrder(next);
    setDraggedId(null);
  }

  return (
    <aside
      className={cx('app__sidebar', collapsed && 'app__sidebar--collapsed')}
      style={{ width: collapsed ? `${SIDEBAR_COLLAPSED_WIDTH}px` : `${width}px` }}
      onContextMenu={(e) => {
        e.preventDefault();
        setContextMenuPos({ x: e.clientX, y: e.clientY });
      }}
    >
      <div className="sidebar">
        <div className="sidebar__brand">
          <div className="sidebar__brand-mark">
            <LogoMark size={28} />
          </div>
          {!collapsed && (
            <div className="sidebar__brand-text">
              <div className="sidebar__brand-name">NovelSummary</div>
            </div>
          )}
          <button
            type="button"
            className="sidebar__collapse-btn"
            onClick={() => setCollapsed(!collapsed)}
            aria-label={collapsed ? 'Expand sidebar' : 'Collapse sidebar'}
            aria-expanded={!collapsed}
            title={collapsed ? 'Expand sidebar' : 'Collapse sidebar'}
          >
            {collapsed ? <PanelLeftOpen size={15} /> : <PanelLeftClose size={15} />}
          </button>
        </div>

        <nav className="sidebar__nav" aria-label="Main navigation">
          {sortedItems.map((id) => {
            const item = NAV_META[id];
            const Icon = item.icon;
            const active = view === item.id;
            const showActivity = item.id === 'queue' && activeJobsCount > 0;
            const isPinned = pinned.includes(id);
            return (
              <button
                key={item.id}
                type="button"
                draggable
                onDragStart={() => setDraggedId(id)}
                onDragOver={(e) => e.preventDefault()}
                onDrop={() => handleDrop(id)}
                onKeyDown={(e) => {
                  if (e.altKey && e.key === 'ArrowUp') {
                    e.preventDefault();
                    moveItem(id, 'up');
                  } else if (e.altKey && e.key === 'ArrowDown') {
                    e.preventDefault();
                    moveItem(id, 'down');
                  }
                }}
                className={cx('ns-nav-item', 'sidebar__nav-item', active && 'is-active')}
                data-active={active}
                data-collapsed={collapsed}
                aria-current={active ? 'page' : undefined}
                aria-label={collapsed ? item.label : undefined}
                title={collapsed ? item.label : undefined}
                onClick={() => onNavigate(item.id)}
              >
                <span className="ns-nav-item__icon sidebar__nav-icon" aria-hidden="true">
                  <Icon size={17} />
                </span>
                {!collapsed && <span className="ns-nav-item__label sidebar__nav-label">{item.label}</span>}
                {!collapsed && isPinned && (
                  <Pin size={12} className="sidebar__nav-pin" aria-label="Pinned" />
                )}
                {showActivity && (
                  <span
                    className="sidebar__nav-badge"
                    aria-label={`${activeJobsCount} active job${activeJobsCount === 1 ? '' : 's'}`}
                  >
                    {activeJobsCount}
                  </span>
                )}
              </button>
            );
          })}
        </nav>

        <div className="sidebar__footer">
          <ConnectionBanner />
          {!collapsed && (
            <button
              type="button"
              className="sidebar__customize-btn"
              onClick={() => onNavigate('settings')}
              title="Customize sidebar in Settings"
            >
              <SlidersHorizontal size={13} aria-hidden="true" />
              <span>Customize sidebar</span>
            </button>
          )}
          {contextMenuPos && (
            <DropdownMenu.Root open onOpenChange={(open) => !open && setContextMenuPos(null)}>
              <DropdownMenu.Trigger asChild>
                <span
                  aria-hidden="true"
                  style={{
                    position: 'fixed',
                    top: contextMenuPos.y,
                    left: contextMenuPos.x,
                    width: 1,
                    height: 1,
                    pointerEvents: 'none',
                  }}
                />
              </DropdownMenu.Trigger>
              <DropdownMenu.Portal>
                <DropdownMenu.Content className="ui-menu" align="start" collisionPadding={8}>
                  <DropdownMenu.Item
                    className="ui-menu__item"
                    onSelect={() => {
                      setContextMenuPos(null);
                      onNavigate('settings');
                    }}
                  >
                    Customize sidebar…
                  </DropdownMenu.Item>
                  <DropdownMenu.Item
                    className="ui-menu__item"
                    onSelect={() => {
                      setContextMenuPos(null);
                      resetWidth();
                    }}
                  >
                    Reset width
                  </DropdownMenu.Item>
                </DropdownMenu.Content>
              </DropdownMenu.Portal>
            </DropdownMenu.Root>
          )}
          {typeof pageZoom === 'number' && onPageZoomIn && onPageZoomOut && onPageZoomReset && (
            <div className="sidebar__zoom" role="group" aria-label="Page zoom">
              <button
                type="button"
                className="sidebar__zoom-btn"
                onClick={onPageZoomOut}
                title="Zoom out (Ctrl+-)"
                aria-label="Zoom out"
              >
                -
              </button>
              <button
                type="button"
                className="sidebar__zoom-readout"
                onClick={onPageZoomReset}
                title="Reset zoom (Ctrl+0)"
                aria-label={`Page zoom ${Math.round(pageZoom * 100)}%, click to reset`}
              >
                {Math.round(pageZoom * 100)}%
              </button>
              <button
                type="button"
                className="sidebar__zoom-btn"
                onClick={onPageZoomIn}
                title="Zoom in (Ctrl+=)"
                aria-label="Zoom in"
              >
                +
              </button>
            </div>
          )}
          <button
            type="button"
            className="sidebar__theme-btn"
            onClick={onToggleTheme}
            title={`Theme: ${theme}. Click to cycle.`}
          >
            {theme === 'dark' ? <SunIcon size={15} /> : <MoonIcon size={15} />}
            {!collapsed && (
              <span>
                Theme:{' '}
                {theme === 'dark'
                  ? 'Dark'
                  : theme === 'light'
                    ? 'Light'
                    : theme === 'sepia'
                      ? 'Sepia'
                      : 'Custom'}
              </span>
            )}
          </button>
        </div>
      </div>
      {!collapsed && (
        <div
          className="sidebar__resize-handle"
          role="separator"
          aria-orientation="vertical"
          aria-label="Resize sidebar"
          onPointerDown={handleResizeStart}
          onDoubleClick={resetWidth}
          title="Drag to resize, double-click to reset"
        />
      )}
    </aside>
  );
}
