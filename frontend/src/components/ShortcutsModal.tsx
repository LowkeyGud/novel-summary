import { useId, useMemo, useState } from 'react';
import * as DialogPrimitive from '@radix-ui/react-dialog';
import { SHORTCUT_GROUPS } from '../lib/shortcuts';
import { SearchIcon, XIcon } from './icons';

export interface ShortcutsModalProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
}

export function ShortcutsModal({ open, onOpenChange }: ShortcutsModalProps) {
  const [query, setQuery] = useState('');
  const titleId = useId();

  const filteredGroups = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return SHORTCUT_GROUPS;

    return SHORTCUT_GROUPS.map((group) => {
      const matchingShortcuts = group.shortcuts.filter((s) => {
        if (s.action.toLowerCase().includes(q)) return true;
        if (s.keys.some((k) => k.toLowerCase().includes(q))) return true;
        if (group.title.toLowerCase().includes(q)) return true;
        return false;
      });
      return {
        ...group,
        shortcuts: matchingShortcuts,
      };
    }).filter((group) => group.shortcuts.length > 0);
  }, [query]);

  return (
    <DialogPrimitive.Root open={open} onOpenChange={onOpenChange}>
      <DialogPrimitive.Portal>
        <DialogPrimitive.Overlay className="dialog__overlay" />
        <DialogPrimitive.Content
          className="dialog__content shortcuts-modal"
          aria-labelledby={titleId}
        >
          <div className="shortcuts-modal__header">
            <h2 id={titleId} className="shortcuts-modal__title">
              Keyboard Shortcuts Cheatsheet
            </h2>
            <DialogPrimitive.Close asChild>
              <button type="button" className="btn--icon btn--ghost" aria-label="Close shortcuts cheatsheet">
                <XIcon size={16} />
              </button>
            </DialogPrimitive.Close>
          </div>

          <div className="shortcuts-modal__search">
            <SearchIcon size={16} className="shortcuts-modal__search-icon" aria-hidden="true" />
            <input
              type="text"
              className="shortcuts-modal__input"
              placeholder="Filter shortcuts (e.g. search, zoom, reader)…"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              aria-label="Filter keyboard shortcuts"
            />
            {query && (
              <button
                type="button"
                className="command-palette__clear"
                onClick={() => setQuery('')}
                aria-label="Clear shortcuts filter"
              >
                <XIcon size={14} />
              </button>
            )}
          </div>

          <div className="shortcuts-modal__body" tabIndex={0}>
            {filteredGroups.length === 0 ? (
              <div className="shortcuts-modal__empty" role="status">
                No shortcuts found matching &ldquo;{query}&rdquo;
              </div>
            ) : (
              filteredGroups.map((group) => (
                <div key={group.title} className="shortcuts-modal__group">
                  <h3 className="shortcuts-modal__group-title">{group.title}</h3>
                  <table className="shortcuts-modal__table">
                    <tbody>
                      {group.shortcuts.map((shortcut) => (
                        <tr key={shortcut.action} className="shortcuts-modal__row">
                          <td className="shortcuts-modal__action">{shortcut.action}</td>
                          <td className="shortcuts-modal__keys">
                            {shortcut.keys.map((key) => (
                              <kbd key={key} className="shortcuts-modal__kbd">
                                {key}
                              </kbd>
                            ))}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              ))
            )}
          </div>

          <div className="shortcuts-modal__footer">
            <span className="muted">
              Press <kbd>?</kbd> anywhere outside text boxes or <kbd>Ctrl</kbd> + <kbd>Shift</kbd> + <kbd>P</kbd> for the Command Palette.
            </span>
          </div>
        </DialogPrimitive.Content>
      </DialogPrimitive.Portal>
    </DialogPrimitive.Root>
  );
}
