import { useState } from 'react';
import { Eye, EyeOff, GripVertical, Star } from 'lucide-react';
import { useSidebarStore, type SidebarNavId } from '../../lib/stores/sidebarStore';
import { Button } from '../Button';
import { cx } from '../../lib/cx';

const NAV_LABELS: Record<SidebarNavId, string> = {
  library: 'Library',
  queue: 'Queue',
  search: 'Search',
  settings: 'Settings',
};

export function SidebarCustomizeSection() {
  const {
    order,
    hidden,
    pinned,
    collapsed,
    width,
    moveItem,
    setOrder,
    toggleVisible,
    togglePinned,
    setCollapsed,
    resetWidth,
    resetAll,
  } = useSidebarStore();
  const [draggedId, setDraggedId] = useState<SidebarNavId | null>(null);
  const [dragOverId, setDragOverId] = useState<SidebarNavId | null>(null);

  return (
    <section className="card settings-card">
      <div className="settings-card__header">
        <div>
          <h2 className="settings-card__title">Sidebar customization</h2>
          <p className="settings-card__subtitle">
            Drag or use Alt+Arrow keys to reorder navigation items, pin favorites, or toggle
            visibility. Drag the sidebar edge to resize ({width}px).
          </p>
        </div>
        <Button size="sm" variant="secondary" onClick={resetAll}>
          Reset sidebar
        </Button>
      </div>

      <div className="sidebar-customize__options">
        <label className="sidebar-customize__switch">
          <input
            type="checkbox"
            role="switch"
            aria-checked={collapsed}
            checked={collapsed}
            onChange={(e) => setCollapsed(e.target.checked)}
          />
          <span>Collapse sidebar to icons</span>
        </label>
        <Button size="sm" variant="ghost" onClick={resetWidth}>
          Reset width (240px)
        </Button>
      </div>

      <ul className="sidebar-customize__list" aria-label="Sidebar items">
        {order.map((id) => {
          const isHidden = hidden.includes(id);
          const isPinned = pinned.includes(id);
          return (
            <li
              key={id}
              draggable
              tabIndex={0}
              onDragStart={() => setDraggedId(id)}
              onDragOver={(e) => {
                e.preventDefault();
                if (dragOverId !== id) setDragOverId(id);
              }}
              onDragLeave={() => {
                if (dragOverId === id) setDragOverId(null);
              }}
              onDrop={(e) => {
                e.preventDefault();
                if (draggedId && draggedId !== id) {
                  const next = order.filter((item) => item !== draggedId);
                  const targetIdx = next.indexOf(id);
                  if (targetIdx !== -1) {
                    next.splice(targetIdx, 0, draggedId);
                    setOrder(next);
                  }
                }
                setDraggedId(null);
                setDragOverId(null);
              }}
              onDragEnd={() => {
                setDraggedId(null);
                setDragOverId(null);
              }}
              onKeyDown={(e) => {
                if (e.altKey && e.key === 'ArrowUp') {
                  e.preventDefault();
                  moveItem(id, 'up');
                } else if (e.altKey && e.key === 'ArrowDown') {
                  e.preventDefault();
                  moveItem(id, 'down');
                }
              }}
              className={cx(
                'sidebar-customize__item',
                draggedId === id && 'is-dragging',
                dragOverId === id && 'is-drag-over',
                isHidden && 'is-hidden',
              )}
            >
              <span className="sidebar-customize__handle" aria-hidden="true">
                <GripVertical size={16} />
              </span>
              <span className="sidebar-customize__name">{NAV_LABELS[id]}</span>
              <div className="sidebar-customize__actions">
                <button
                  type="button"
                  className={cx('icon-btn', isPinned && 'is-active')}
                  onClick={() => togglePinned(id)}
                  aria-pressed={isPinned}
                  aria-label={isPinned ? `Unpin ${NAV_LABELS[id]}` : `Pin ${NAV_LABELS[id]}`}
                  title={isPinned ? 'Pinned' : 'Pin'}
                >
                  <Star size={16} fill={isPinned ? 'currentColor' : 'none'} />
                </button>
                {id !== 'settings' && (
                  <button
                    type="button"
                    className={cx('icon-btn', isHidden && 'is-muted')}
                    onClick={() => toggleVisible(id)}
                    aria-pressed={!isHidden}
                    aria-label={isHidden ? `Show ${NAV_LABELS[id]}` : `Hide ${NAV_LABELS[id]}`}
                    title={isHidden ? 'Hidden' : 'Visible'}
                  >
                    {isHidden ? <EyeOff size={16} /> : <Eye size={16} />}
                  </button>
                )}
              </div>
            </li>
          );
        })}
      </ul>
    </section>
  );
}
