import { describe, it, expect, vi, afterEach } from 'vitest';
import { render, screen, cleanup, fireEvent } from '@testing-library/react';
import { CommandPalette, type CommandItem } from './CommandPalette';
import { ShortcutsModal } from './ShortcutsModal';

afterEach(() => {
  cleanup();
});

describe('CommandPalette', () => {
  const dummyCommands: CommandItem[] = [
    {
      id: 'nav-lib',
      title: 'Go to Library',
      category: 'Navigation',
      shortcut: ['Ctrl', '1'],
      keywords: ['books'],
      action: vi.fn(),
    },
    {
      id: 'theme-dark',
      title: 'Switch to Dark Theme',
      category: 'Appearance',
      keywords: ['night'],
      action: vi.fn(),
    },
  ];

  it('renders command list when open', () => {
    render(<CommandPalette open={true} onOpenChange={vi.fn()} commands={dummyCommands} />);
    expect(screen.getByPlaceholderText(/Type a command/i)).toBeInTheDocument();
    expect(screen.getByText('Go to Library')).toBeInTheDocument();
    expect(screen.getByText('Switch to Dark Theme')).toBeInTheDocument();
  });

  it('filters commands when query is typed', () => {
    render(<CommandPalette open={true} onOpenChange={vi.fn()} commands={dummyCommands} />);
    const input = screen.getByPlaceholderText(/Type a command/i);
    fireEvent.change(input, { target: { value: 'dark' } });
    expect(screen.getByText('Switch to Dark Theme')).toBeInTheDocument();
    expect(screen.queryByText('Go to Library')).not.toBeInTheDocument();
  });

  it('executes command action on Enter and closes palette', () => {
    const onOpenChange = vi.fn();
    const actionMock = vi.fn();
    const testCommands: CommandItem[] = [
      {
        id: 'test-cmd',
        title: 'Run Diagnostic Test',
        category: 'Tools',
        action: actionMock,
      },
    ];

    render(<CommandPalette open={true} onOpenChange={onOpenChange} commands={testCommands} />);
    const input = screen.getByPlaceholderText(/Type a command/i);
    fireEvent.keyDown(input, { key: 'Enter' });
    expect(actionMock).toHaveBeenCalledTimes(1);
    expect(onOpenChange).toHaveBeenCalledWith(false);
  });
});

describe('ShortcutsModal', () => {
  it('renders keyboard shortcuts cheat sheet', () => {
    render(<ShortcutsModal open={true} onOpenChange={vi.fn()} />);
    expect(screen.getByText(/Keyboard Shortcuts Cheatsheet/i)).toBeInTheDocument();
    expect(screen.getByText('Open Command Palette')).toBeInTheDocument();
    expect(screen.getByText('Open Search')).toBeInTheDocument();
  });

  it('filters shortcuts by query', () => {
    render(<ShortcutsModal open={true} onOpenChange={vi.fn()} />);
    const input = screen.getByPlaceholderText(/Filter shortcuts/i);
    fireEvent.change(input, { target: { value: 'reader' } });
    expect(screen.getByText(/Summary Reader/i)).toBeInTheDocument();
  });
});
