import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent, waitFor, cleanup } from '@testing-library/react';
import type { ProviderPreset } from '../../../contracts/entities';
import * as dataService from '../lib/dataService';
import * as qualityApi from '../lib/qualityApi';
import { ToastProvider } from './Toast';
import { ProviderPresetsPanel } from './ProviderPresetsPanel';

vi.mock('../lib/dataService', () => ({
  listProviderPresets: vi.fn(),
  applyProviderPreset: vi.fn(),
  saveProviderPreset: vi.fn(),
  deleteProviderPreset: vi.fn(),
  duplicateProviderPreset: vi.fn(),
  exportProviderPreset: vi.fn(),
  importProviderPreset: vi.fn(),
}));

// The Radix Select needs pointer-capture polyfills under jsdom; exercise the
// panel logic through a native <select> with the same props contract.
vi.mock('./Select', async () => {
  const React = await import('react');
  interface MockOption {
    value: string;
    label: string;
  }
  function MockSelect({
    label,
    value,
    onValueChange,
    options,
    disabled,
  }: {
    label?: string;
    value: string;
    onValueChange: (value: string) => void;
    options: MockOption[];
    disabled?: boolean;
  }) {
    return React.createElement(
      'label',
      null,
      label,
      React.createElement(
        'select',
        {
          'aria-label': label ?? 'select',
          value,
          disabled,
          onChange: (event: React.ChangeEvent<HTMLSelectElement>) =>
            onValueChange(event.target.value),
        },
        options.map((option) =>
          React.createElement(
            'option',
            { key: option.value, value: option.value },
            option.label,
          ),
        ),
      ),
    );
  }
  return { Select: MockSelect };
});

vi.mock('../lib/qualityApi', () => ({
  getProviderPreset: vi.fn(),
  listCustomPresets: vi.fn(),
  setProviderPreset: vi.fn(),
}));

function makePreset(overrides: Partial<ProviderPreset> = {}): ProviderPreset {
  return {
    id: 'gemini',
    name: 'Google Gemini',
    url: 'https://gemini.google.com/app',
    selectors: {},
    timing: {},
    builtin: true,
    applied: true,
    verified: false,
    ...overrides,
  };
}

const CUSTOM_PRESET: qualityApi.CustomPreset = {
  id: 'custom_15lines',
  name: '15 lines',
  description: '',
  template: 'Fifteen lines: {text}',
  output_contract: '',
  default_language: 'en',
  default_length: 'standard',
  sort_order: 1,
  is_builtin: false,
};

function renderPanel() {
  return render(
    <ToastProvider>
      <ProviderPresetsPanel onApplied={vi.fn()} />
    </ToastProvider>,
  );
}

describe('ProviderPresetsPanel prompt presets', () => {
  afterEach(() => {
    cleanup();
  });

  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(dataService.listProviderPresets).mockResolvedValue({
      presets: [
        makePreset(),
        makePreset({ id: 'chatgpt', name: 'ChatGPT', url: 'https://chatgpt.com/', applied: false, verified: true }),
      ],
      applied_id: 'gemini',
    });
    vi.mocked(qualityApi.listCustomPresets).mockResolvedValue([CUSTOM_PRESET]);
    vi.mocked(qualityApi.getProviderPreset).mockResolvedValue({
      provider_id: 'gemini',
      preset_id: null,
      response_parser_json: '{}',
    } as qualityApi.ProviderPresetMapping);
    vi.mocked(qualityApi.setProviderPreset).mockResolvedValue({
      provider_id: 'gemini',
      preset_id: 'custom_15lines',
      response_parser_json: '{}',
    } as qualityApi.ProviderPresetMapping);
  });

  it('labels the active provider differently from inactive ones', async () => {
    renderPanel();
    expect(
      await screen.findByText('Active provider — new jobs send this prompt preset.'),
    ).toBeTruthy();
    expect(screen.getByText('Applies when this provider is the active one.')).toBeTruthy();
  });

  it('saves and verifies the mapping when the active provider preset changes', async () => {
    renderPanel();
    const selects = await screen.findAllByLabelText('Prompt preset');
    fireEvent.change(selects[0], { target: { value: 'custom_15lines' } });

    await waitFor(() => {
      expect(qualityApi.setProviderPreset).toHaveBeenCalledWith('gemini', 'custom_15lines');
    });
    // Load (2 providers) + post-save verification read.
    await waitFor(() => {
      expect(vi.mocked(qualityApi.getProviderPreset).mock.calls.length).toBeGreaterThanOrEqual(3);
    });
  });

  it('reverts the selection when the save does not persist', async () => {
    // getProviderPreset keeps reporting null (the pre-fix silent no-op): the
    // panel must revert instead of showing a selection jobs will ignore.
    renderPanel();
    const selects = await screen.findAllByLabelText('Prompt preset');
    fireEvent.change(selects[0], { target: { value: 'custom_15lines' } });

    await waitFor(() => {
      expect(qualityApi.setProviderPreset).toHaveBeenCalled();
    });
    await waitFor(() => {
      expect((selects[0] as HTMLSelectElement).value).toBe('');
    });
  });

  it('surfaces mapping load failures instead of fake "global default"', async () => {
    vi.mocked(qualityApi.getProviderPreset).mockRejectedValue(new Error('sidecar down'));
    renderPanel();
    expect(
      await screen.findByText(/Could not load the prompt-preset assignment/),
    ).toBeTruthy();
  });
});
