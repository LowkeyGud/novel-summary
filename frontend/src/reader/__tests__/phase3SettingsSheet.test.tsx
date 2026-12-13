/**
 * Phase 3 of the reader refactor — the settings popover is now a five-tab
 * side sheet with real setting-level search, undo for every tab, and no
 * decorative controls.
 */

import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { ReaderSettingsPanel } from '../ReaderSettingsPanel';
import { DEFAULT_SETTINGS, type ReaderSettings } from '../readerSettings';

function renderPanel(overrides: Partial<ReaderSettings> = {}) {
  const onChange = vi.fn();
  const onToggleNovelOverride = vi.fn();
  const settings: ReaderSettings = { ...DEFAULT_SETTINGS, ...overrides };
  render(
    <ReaderSettingsPanel
      open
      settings={settings}
      voices={[
        { uri: 'voice-1', name: 'Voice One', lang: 'en-US' },
        { uri: 'voice-2', name: 'Voice Two', lang: 'en-GB' },
      ]}
      onChange={onChange}
      onToggleNovelOverride={onToggleNovelOverride}
      onClose={vi.fn()}
    />,
  );
  return { onChange, onToggleNovelOverride, settings };
}

function search(value: string) {
  const input = screen.getByRole('searchbox', { name: 'Search reader settings' });
  fireEvent.change(input, { target: { value } });
  return input;
}

describe('Phase 3: setting-level search', () => {
  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
  });

  it('matches individual settings across tabs, not just tab names', () => {
    renderPanel();

    search('font');
    expect(screen.getByText('Font family')).toBeInTheDocument();

    search('sepia');
    expect(screen.getByText('Theme')).toBeInTheDocument();

    search('voice');
    expect(screen.getByText('System voice')).toBeInTheDocument();

    search('hyphen');
    expect(screen.getByText('Hyphenation')).toBeInTheDocument();
  });

  it('shows an empty state with a working clear button when nothing matches', () => {
    renderPanel();
    const input = search('zzzz-not-a-setting');

    expect(screen.getByText(/No settings match/)).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Clear search' }));
    expect((input as HTMLInputElement).value).toBe('');
    // Back to the active tab (Appearance) after clearing.
    expect(screen.getByRole('group', { name: 'Reading theme' })).toBeInTheDocument();
  });
});

describe('Phase 3: undo', () => {
  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
  });

  it('undoes Appearance, Typography and Read Aloud changes alike', () => {
    const { onChange } = renderPanel();

    // Appearance
    fireEvent.click(screen.getByRole('button', { name: 'Dark' }));
    expect(onChange).toHaveBeenLastCalledWith({ theme: 'dark' });
    onChange.mockClear();
    fireEvent.keyDown(window, { key: 'z', ctrlKey: true });
    expect(onChange).toHaveBeenCalledTimes(1);

    // Typography
    fireEvent.click(screen.getByRole('tab', { name: 'Typography' }));
    fireEvent.click(screen.getByRole('checkbox', { name: 'Automatic hyphenation' }));
    expect(onChange).toHaveBeenLastCalledWith({ hyphens: false });
    onChange.mockClear();
    fireEvent.keyDown(window, { key: 'z', ctrlKey: true });
    expect(onChange).toHaveBeenCalledTimes(1);

    // Read Aloud
    fireEvent.click(screen.getByRole('tab', { name: 'Read Aloud' }));
    fireEvent.change(screen.getByRole('slider', { name: 'Speech playback rate' }), {
      target: { value: '2' },
    });
    expect(onChange).toHaveBeenLastCalledWith({ ttsRate: 2 });
    onChange.mockClear();
    fireEvent.keyDown(window, { key: 'z', ctrlKey: true });
    expect(onChange).toHaveBeenCalledTimes(1);
  });

  it('leaves Ctrl+Z alone while a text field owns the keyboard', () => {
    const { onChange } = renderPanel();

    // A settings change to undo.
    fireEvent.click(screen.getByRole('button', { name: 'Dark' }));
    expect(onChange).toHaveBeenCalled();
    onChange.mockClear();

    const searchInput = screen.getByRole('searchbox', { name: 'Search reader settings' });
    fireEvent.keyDown(searchInput, { key: 'z', ctrlKey: true });
    expect(onChange).not.toHaveBeenCalled();

    fireEvent.click(screen.getByText('Advanced'));
    const css = screen.getByRole('textbox', { name: 'Custom CSS' });
    fireEvent.keyDown(css, { key: 'z', ctrlKey: true });
    expect(onChange).not.toHaveBeenCalled();

    // Outside a text field the same chord still undoes.
    fireEvent.keyDown(window, { key: 'z', ctrlKey: true });
    expect(onChange).toHaveBeenCalledTimes(1);
  });
});

describe('Phase 3: no decorative controls', () => {
  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
  });

  it('activates every visible control in Appearance, Typography, Layout and Read Aloud', () => {
    const tabNames = ['Appearance', 'Typography', 'Layout', 'Read Aloud'];

    for (const tabName of tabNames) {
      const { onChange, onToggleNovelOverride } = renderPanel();
      fireEvent.click(screen.getByRole('tab', { name: tabName }));

      const panel = document.querySelector('.reader-settings-panel__body');
      expect(panel).not.toBeNull();
      const controls = within(panel as HTMLElement).queryAllByRole(
        'button',
      );
      // Plus non-button form controls, which get no role query above.
      const formControls = Array.from(
        (panel as HTMLElement).querySelectorAll<
          HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement
        >('input:not([type="color"]), select, textarea'),
      );

      expect(controls.length + formControls.length).toBeGreaterThan(0);

      for (const element of formControls) {
        if (element.disabled) continue;
        onChange.mockClear();
        onToggleNovelOverride.mockClear();
        if (element instanceof HTMLSelectElement) {
          const next = Array.from(element.options).find((o) => o.value !== element.value);
          if (next === undefined) continue;
          fireEvent.change(element, { target: { value: next.value } });
        } else if (element instanceof HTMLTextAreaElement) {
          fireEvent.change(element, { target: { value: '/* probe */' } });
        } else if (element.type === 'checkbox') {
          fireEvent.click(element);
        } else {
          fireEvent.change(element, { target: { value: element.max || '20' } });
        }
        expect(onChange.mock.calls.length + onToggleNovelOverride.mock.calls.length).toBe(1);
      }

      // Choice buttons are real controls too.
      const choiceButtons = Array.from(
        (panel as HTMLElement).querySelectorAll<HTMLButtonElement>(
          '.reader-settings__control button',
        ),
      );
      expect(choiceButtons.length).toBeGreaterThan(0);
      for (const button of choiceButtons) {
        onChange.mockClear();
        fireEvent.click(button);
        expect(onChange).toHaveBeenCalledTimes(1);
      }

      cleanup();
    }
  });
});
