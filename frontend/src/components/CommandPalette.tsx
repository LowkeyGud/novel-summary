import { useEffect, useId, useMemo, useRef, useState } from 'react';
import * as DialogPrimitive from '@radix-ui/react-dialog';
import { SearchIcon, XIcon } from './icons';
import { cx } from '../lib/cx';

export type CommandCategory = 'Navigation' | 'Novels' | 'Appearance' | 'Tools' | 'System';

export interface CommandItem {
  id: string;
  title: string;
  category: CommandCategory;
  shortcut?: string[];
  keywords?: string[];
  action: () => void;
}

export interface CommandPaletteProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  commands: CommandItem[];
}

export function CommandPalette({ open, onOpenChange, commands }: CommandPaletteProps) {
  const [query, setQuery] = useState('');
  const [selectedIndex, setSelectedIndex] = useState(0);
  const inputRef = useRef<HTMLInputElement>(null);
  const listRef = useRef<HTMLUListElement>(null);
  const listboxId = useId();

  // Reset state when opening
  useEffect(() => {
    if (open) {
      setQuery('');
      setSelectedIndex(0);
      setTimeout(() => inputRef.current?.focus(), 50);
    }
  }, [open]);

  // Filter commands by query (case-insensitive substring across title, category, keywords, shortcut)
  const filteredCommands = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return commands;
    return commands.filter((cmd) => {
      if (cmd.title.toLowerCase().includes(q)) return true;
      if (cmd.category.toLowerCase().includes(q)) return true;
      if (cmd.keywords?.some((k) => k.toLowerCase().includes(q))) return true;
      if (cmd.shortcut?.some((s) => s.toLowerCase().includes(q))) return true;
      return false;
    });
  }, [commands, query]);

  // Clamp selectedIndex within filtered range
  useEffect(() => {
    setSelectedIndex((prev) => (filteredCommands.length === 0 ? 0 : Math.min(prev, filteredCommands.length - 1)));
  }, [filteredCommands]);

  // Scroll active item into view
  useEffect(() => {
    if (!listRef.current) return;
    const items = listRef.current.querySelectorAll<HTMLLIElement>('[role="option"]');
    const selectedItem = items[selectedIndex];
    if (selectedItem) {
      selectedItem.scrollIntoView({ block: 'nearest' });
    }
  }, [selectedIndex]);

  function handleKeyDown(e: React.KeyboardEvent) {
    if (e.key === 'ArrowDown') {
      e.preventDefault();
      setSelectedIndex((prev) => (filteredCommands.length > 0 ? (prev + 1) % filteredCommands.length : 0));
    } else if (e.key === 'ArrowUp') {
      e.preventDefault();
      setSelectedIndex((prev) => (filteredCommands.length > 0 ? (prev - 1 + filteredCommands.length) % filteredCommands.length : 0));
    } else if (e.key === 'Enter') {
      e.preventDefault();
      const selected = filteredCommands[selectedIndex];
      if (selected) {
        onOpenChange(false);
        selected.action();
      }
    }
  }

  function handleSelect(cmd: CommandItem) {
    onOpenChange(false);
    cmd.action();
  }

  return (
    <DialogPrimitive.Root open={open} onOpenChange={onOpenChange}>
      <DialogPrimitive.Portal>
        <DialogPrimitive.Overlay className="dialog__overlay" />
        <DialogPrimitive.Content
          className="dialog__content command-palette"
          aria-describedby={undefined}
          onKeyDown={handleKeyDown}
        >
          <div className="command-palette__header">
            <SearchIcon size={18} className="command-palette__search-icon" aria-hidden="true" />
            <DialogPrimitive.Title className="sr-only">Command Palette</DialogPrimitive.Title>
            <input
              ref={inputRef}
              type="text"
              role="combobox"
              aria-expanded="true"
              aria-autocomplete="list"
              aria-controls={listboxId}
              aria-activedescendant={filteredCommands[selectedIndex] ? `cmd-${filteredCommands[selectedIndex].id}` : undefined}
              className="command-palette__input"
              placeholder="Type a command or search actions… (Esc to close)"
              value={query}
              onChange={(e) => {
                setQuery(e.target.value);
                setSelectedIndex(0);
              }}
            />
            {query && (
              <button
                type="button"
                className="command-palette__clear"
                onClick={() => {
                  setQuery('');
                  setSelectedIndex(0);
                  inputRef.current?.focus();
                }}
                aria-label="Clear command query"
              >
                <XIcon size={14} />
              </button>
            )}
            <DialogPrimitive.Close asChild>
              <button type="button" className="command-palette__close" aria-label="Esc — close command palette">
                <kbd>Esc</kbd>
              </button>
            </DialogPrimitive.Close>
          </div>

          <div className="command-palette__body" tabIndex={0}>
            {filteredCommands.length === 0 ? (
              <div className="command-palette__empty" role="status">
                No commands matching &ldquo;{query}&rdquo;
              </div>
            ) : (
              <ul ref={listRef} id={listboxId} role="listbox" className="command-palette__list">
                {filteredCommands.map((cmd, idx) => {
                  const isSelected = idx === selectedIndex;
                  return (
                    <li
                      key={cmd.id}
                      id={`cmd-${cmd.id}`}
                      role="option"
                      aria-selected={isSelected}
                      className={cx('command-palette__item', isSelected && 'command-palette__item--selected')}
                      onClick={() => handleSelect(cmd)}
                      onMouseEnter={() => setSelectedIndex(idx)}
                    >
                      <div className="command-palette__item-content">
                        <span className="command-palette__item-title">{cmd.title}</span>
                        <span className={cx('command-palette__category', `command-palette__category--${cmd.category.toLowerCase()}`)}>
                          {cmd.category}
                        </span>
                      </div>
                      {cmd.shortcut && (
                        <div className="command-palette__shortcut" aria-hidden="true">
                          {cmd.shortcut.map((key) => (
                            <kbd key={key}>{key}</kbd>
                          ))}
                        </div>
                      )}
                    </li>
                  );
                })}
              </ul>
            )}
          </div>

          <div className="command-palette__footer">
            <span className="command-palette__hint">
              <kbd>↑</kbd> <kbd>↓</kbd> to navigate
            </span>
            <span className="command-palette__hint">
              <kbd>↵</kbd> to select
            </span>
            <span className="command-palette__hint">
              <kbd>Esc</kbd> to dismiss
            </span>
          </div>
        </DialogPrimitive.Content>
      </DialogPrimitive.Portal>
    </DialogPrimitive.Root>
  );
}
