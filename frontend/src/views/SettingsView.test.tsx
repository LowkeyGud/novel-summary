import { describe, it, expect, vi, afterEach } from 'vitest';
import { render, screen, cleanup, fireEvent, waitFor } from '@testing-library/react';
import { ToastProvider } from '../components/Toast';
import { SettingsView } from './SettingsView';
import * as dataService from '../lib/dataService';

const openLogsFolderMock = vi.fn(async () => ({ ok: true, detail: 'opened' }));

vi.mock('../lib/dataService', () => ({
  getSettings: vi.fn(async () => ({ settings: [] })),
  getSystemPaths: vi.fn(async () => ({
    data_dir: 'C:/Users/Test/AppData/Roaming/NovelSummary',
    db_path: 'C:/Users/Test/AppData/Roaming/NovelSummary/novel-summary.db',
    default_export_dir: 'C:/Users/Test/AppData/Roaming/NovelSummary/exports',
    export_dir: 'C:/Users/Test/AppData/Roaming/NovelSummary/exports',
    logs_dir: 'C:/Users/Test/AppData/Roaming/NovelSummary/logs',
    profiles_dir: 'C:/Users/Test/AppData/Roaming/NovelSummary/profiles',
    is_custom: false,
  })),
  // Phase 1 / legacy name kept for safety
  getProviderPresets: vi.fn(async () => ({ presets: [], active_provider_id: null })),
  listProviderPresets: vi.fn(async () => ({ presets: [], active_provider_id: null })),
  getSummarizerLimits: vi.fn(async () => ({
    provider_name: 'user-custom-chat',
    url: 'https://user-ai-site.example.com',
    guard_active: false,
    quota_date: '2026-11-26',
    min_interval_seconds: 20,
    cooldown_calls: 8,
    cooldown_seconds: 180,
    daily_quota: 40,
    chats_created_today: 0,
    quota_remaining: 40,
    sends_made: 0,
    chats_since_cooldown: 0,
    cooldowns_applied: 0,
    circuit_open: false,
    circuit_reason: null,
    consecutive_failures: 0,
    total_failures: 0,
    cache_entries: 0,
    cache_hits: 0,
  })),
  getSummarizerHealth: vi.fn(async () => ({ providers: [], active_provider_id: null })),
  openLogsFolder: () => openLogsFolderMock(),
  openPath: vi.fn(async () => ({ ok: true, detail: 'opened' })),
  listBackups: vi.fn(async () => ({ backups: [], last_weekly_backup_at: null })),
  updateSetting: vi.fn(async () => ({ key: 'k', value: 'v', updated_at: '' })),
  getSummarizerDoctor: vi.fn(),
  getSelectorDoctor: vi.fn(async () => ({
    status: 'ready',
    message: 'All selectors found',
    url: 'https://example.com',
    provider_name: 'duck-ai',
    logged_in: null,
    checks: [],
    screenshot_path: null,
    html_path: null,
    stages: [],
    proposed_selectors: {},
    mini_reply: null,
    response_ms: null,
  })),
  acceptDoctorSelectors: vi.fn(async () => ({ key: 'summarizer.provider', value: '{}', updated_at: '' })),
  resetSummarizerCircuit: vi.fn(),
  applyProviderPreset: vi.fn(async () => ({ key: 'summarizer.provider_id', value: '', updated_at: '' })),
  saveProviderPreset: vi.fn(async () => ({ presets: [], active_provider_id: null })),
  deleteProviderPreset: vi.fn(async () => ({ presets: [], active_provider_id: null })),
  duplicateProviderPreset: vi.fn(async () => ({ presets: [], active_provider_id: null })),
  exportProviderPreset: vi.fn(async () => ({})),
  importProviderPreset: vi.fn(async () => ({ presets: [], active_provider_id: null })),
  listScraperAdapters: vi.fn(async () => ({
    adapters: [],
    user_adapters_dir: 'C:/Users/Test/AppData/Roaming/NovelSummary/adapters',
  })),
  listJobs: vi.fn(async () => ({ jobs: [] })),
}));

afterEach(() => {
  cleanup();
  openLogsFolderMock.mockClear();
});

describe('SettingsView Diagnostics & logs', () => {
  it('renders Open logs folder action and invokes openLogsFolder', async () => {
    render(
      <ToastProvider>
        <SettingsView initialCategory="diagnostics" />
      </ToastProvider>,
    );

    const button = await screen.findByRole('button', { name: /open logs folder/i });
    fireEvent.click(button);

    await waitFor(() => {
      expect(openLogsFolderMock).toHaveBeenCalledTimes(1);
    });
  });
});

describe('SettingsView Phase 2 — Doctor v2 and Provider Health', () => {
  it('renders Run Doctor v2 button', async () => {
    render(
      <ToastProvider>
        <SettingsView initialCategory="providers" />
      </ToastProvider>,
    );
    expect(await screen.findByRole('button', { name: /run doctor v2/i })).toBeTruthy();
  });

  it('calls getSelectorDoctor(true) on Doctor v2 button click and renders stages', async () => {
    vi.mocked(dataService.getSelectorDoctor).mockResolvedValueOnce({
      status: 'ready',
      message: 'Live test passed',
      url: 'https://example.com',
      screenshot_path: null,
      html_path: null,
      stages: [{ name: 'page_load', status: 'pass', detail: 'OK', suggested_fix: null, duration_ms: 123 }],
      proposed_selectors: undefined,
      mini_reply: 'OK',
      response_ms: 1240,
      provider_name: 'duck-ai',
      logged_in: null,
      checks: [],
    });

    render(
      <ToastProvider>
        <SettingsView initialCategory="providers" />
      </ToastProvider>,
    );

    const btn = await screen.findByRole('button', { name: /run doctor v2/i });
    fireEvent.click(btn);

    await waitFor(() => {
      expect(dataService.getSelectorDoctor).toHaveBeenCalledWith(true);
    });
    expect(await screen.findByText(/live test reply/i)).toBeTruthy();
  });

  it('renders "Accept all proposed selectors" when proposed_selectors returned', async () => {
    vi.mocked(dataService.getSelectorDoctor).mockResolvedValueOnce({
      status: 'ready',
      message: 'Selectors proposed',
      url: 'https://example.com',
      screenshot_path: null,
      html_path: null,
      stages: [],
      proposed_selectors: {
        input_selector: [
          {
            key: 'input_selector',
            selector: 'textarea[data-id="x"]',
            strategy: 'role',
            score: 1.0,
            reason: 'largest textarea',
            match_count: 1,
            visible: true,
          },
        ],
      },
      mini_reply: null,
      response_ms: null,
      provider_name: 'duck-ai',
      logged_in: null,
      checks: [],
    });

    render(
      <ToastProvider>
        <SettingsView initialCategory="providers" />
      </ToastProvider>,
    );

    const liveBtn = await screen.findByRole('button', { name: /run doctor v2/i });
    fireEvent.click(liveBtn);

    const acceptAll = await screen.findByRole('button', { name: /accept all proposed selectors/i });
    fireEvent.click(acceptAll);

    await waitFor(() => {
      expect(dataService.acceptDoctorSelectors).toHaveBeenCalledWith(
        expect.objectContaining({ selectors: { input_selector: 'textarea[data-id="x"]' } }),
      );
    });
  });

  it('renders Provider Health section heading', async () => {
    render(
      <ToastProvider>
        <SettingsView initialCategory="providers" />
      </ToastProvider>,
    );
    // The section heading "Provider health" is rendered by SettingsView
    const headings = await screen.findAllByRole('heading', { name: /provider health/i });
    expect(headings.length).toBeGreaterThan(0);
  });

  it('renders Chat hygiene section with New chat every N field', async () => {
    render(
      <ToastProvider>
        <SettingsView initialCategory="providers" />
      </ToastProvider>,
    );
    expect(await screen.findByLabelText(/new chat every n/i)).toBeTruthy();
  });

  it('renders failover checkbox (automatically switch to backup)', async () => {
    render(
      <ToastProvider>
        <SettingsView initialCategory="providers" />
      </ToastProvider>,
    );
    // The checkbox label: "Automatically switch to backup providers on quota errors"
    const toggle = await screen.findByRole('checkbox', { name: /automatically switch to backup/i });
    fireEvent.click(toggle);
    // No crash — toggle state changes locally
    expect(toggle).toBeTruthy();
  });
});
