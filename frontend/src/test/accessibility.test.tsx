import { describe, it, expect, vi, afterEach } from 'vitest';
import { render, cleanup, screen } from '@testing-library/react';
import axe from 'axe-core';
import { ToastProvider } from '../components/Toast';
import { Sidebar } from '../components/Sidebar';
import { LibraryView } from '../views/LibraryView';
import { QueueView } from '../views/QueueView';
import { SettingsView } from '../views/SettingsView';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { NovelDetailView } from '../views/NovelDetailView';

vi.mock('../lib/dataService', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../lib/dataService')>();
  return {
    ...actual,
    listNovels: vi.fn(async () => ({
      novels: [
        {
          id: 1,
          title: 'Accessibility Chronicle',
          author: 'A11y Author',
          source_url: 'https://example.com/novel/1',
          cover_path: null,
          language: 'en',
          created_at: '2026-11-26T00:00:00Z',
          updated_at: '2026-11-26T00:00:00Z',
          total_chapters: 10,
          summarized_chapters: 5,
          failed_chapters: 0,
          new_chapters_count: 0,
        },
      ],
    })),
    listJobs: vi.fn(async () => ({ jobs: [] })),
    listExports: vi.fn(async () => ({ exports: [], total: 0 })),
    listCollections: vi.fn(async () => ({ collections: [] })),
    fetchNovelCover: vi.fn(async () => {
      throw new Error('no cover');
    }),
    getNovel: vi.fn(async () => ({
      id: 1,
      title: 'Accessibility Chronicle',
      author: 'A11y Author',
      source_url: 'https://example.com/novel/1',
      cover_path: null,
      language: 'en',
      created_at: '2026-11-26T00:00:00Z',
      updated_at: '2026-11-26T00:00:00Z',
      total_chapters: 10,
      summarized_chapters: 5,
      failed_chapters: 0,
      new_chapters_count: 0,
    })),
    getChapters: vi.fn(async () => []),
    listSettings: vi.fn(async () => ({ settings: [] })),
    listProviderHealth: vi.fn(async () => ({ records: [] })),
    listPresets: vi.fn(async () => ({ presets: [], applied: 'chatgpt' })),
    listReadingProgress: vi.fn(async () => ({ progress: [] })),
    getNovelQuality: vi.fn(async () => ({ auto_rescrape_on_empty: true, summary_style_preset: 'concise' })),
    listJobLogs: vi.fn(async () => ({ logs: [] })),
    listAutomationSteps: vi.fn(async () => ({ steps: [] })),
    getSummarizerLimits: vi.fn(async () => ({
      daily_calls: 0,
      daily_limit: 100,
      circuit_broken: false,
      rpm_current: 0,
      rpm_cap: 10,
    })),
    getSummarizerDoctor: vi.fn(async () => ({
      ok: true,
      url: 'https://chatgpt.com',
      checked_at: '2026-11-26T12:00:00Z',
      checks: [],
    })),
    getDiagnostics: vi.fn(async () => ({
      app_version: '1.0.0',
      python_version: '3.12.0',
      platform: 'Windows 10',
      uptime_seconds: 120,
      db_version: 1,
      data_dir: 'C:/data',
      db_path: 'C:/data/db.sqlite',
      settings: {},
      recent_logs: [],
    })),
    listBackups: vi.fn(async () => ({ backups: [] })),
    listScraperAdapters: vi.fn(async () => ({ adapters: [] })),
    checkAllNovels: vi.fn(async () => ({ results: [], total_new: 0, checked_at: '2026-11-26T12:00:00Z' })),
    health: vi.fn(async () => ({ ok: true, version: '1.0.0', database: 'connected' })),
    subscribeJobEvents: vi.fn(() => () => {}),
    getInterruptedJobs: vi.fn(async () => ({ interrupted_jobs: [] })),
  };
});

afterEach(() => {
  cleanup();
});

describe('Accessibility audit with axe-core', () => {
  it('Sidebar passes axe accessibility checks', async () => {
    const { container } = render(
      <Sidebar
        view="library"
        onNavigate={vi.fn()}
        theme="dark"
        onToggleTheme={vi.fn()}
        pageZoom={1}
        onPageZoomIn={vi.fn()}
        onPageZoomOut={vi.fn()}
        onPageZoomReset={vi.fn()}
      />
    );

    // Run axe with standard WCAG AA rules
    const results = await axe.run(container, {
      rules: {
        // In jsdom color contrast calculations may lack full layout rendering
        'color-contrast': { enabled: false },
      },
    });

    const violations = results.violations.map((v) => ({
      id: v.id,
      impact: v.impact,
      description: v.description,
      nodes: v.nodes.map((n) => n.html),
    }));

    expect(violations).toEqual([]);
  });

  it('LibraryView passes axe accessibility checks', async () => {
    const { container } = render(
      <ToastProvider>
        <main role="main" aria-label="Library">
          <LibraryView onOpenNovel={vi.fn()} onJobCreated={vi.fn()} />
        </main>
      </ToastProvider>
    );

    await screen.findByText('Accessibility Chronicle');

    const results = await axe.run(container, {
      rules: {
        'color-contrast': { enabled: false },
      },
    });

    const violations = results.violations.map((v) => ({
      id: v.id,
      impact: v.impact,
      description: v.description,
      nodes: v.nodes.map((n) => n.html),
    }));

    expect(violations).toEqual([]);
  });

  it('QueueView passes axe accessibility checks', async () => {
    const { container } = render(
      <ToastProvider>
        <main role="main" aria-label="Queue">
          <QueueView />
        </main>
      </ToastProvider>
    );

    const results = await axe.run(container, {
      rules: {
        'color-contrast': { enabled: false },
      },
    });

    const violations = results.violations.map((v) => ({
      id: v.id,
      impact: v.impact,
      description: v.description,
      nodes: v.nodes.map((n) => n.html),
    }));

    expect(violations).toEqual([]);
  });

  it('NovelDetailView passes axe accessibility checks', async () => {
    const sampleNovel = {
      id: 1,
      title: 'Accessibility Chronicle',
      author: 'A11y Author',
      source_url: 'https://example.com/novel/1',
      cover_path: null,
      language: 'en',
      created_at: '2026-11-26T00:00:00Z',
      updated_at: '2026-11-26T00:00:00Z',
      total_chapters: 10,
      summarized_chapters: 5,
      failed_chapters: 0,
    };

    const { container } = render(
      <ToastProvider>
        <main role="main" aria-label="Novel Detail">
          <QueryClientProvider client={new QueryClient()}>
            <NovelDetailView
              novel={sampleNovel}
              chapters={[]}
              onJobCreated={vi.fn()}
              onDeleted={vi.fn()}
              onBack={vi.fn()}
              onReadChapter={vi.fn()}
              onNovelUpdated={vi.fn()}
              readVersion={0}
            />
          </QueryClientProvider>
        </main>
      </ToastProvider>
    );

    const results = await axe.run(container, {
      rules: {
        'color-contrast': { enabled: false },
      },
    });

    const violations = results.violations.map((v) => ({
      id: v.id,
      impact: v.impact,
      description: v.description,
      nodes: v.nodes.map((n) => n.html),
    }));

    expect(violations).toEqual([]);
  });

  it('SettingsView passes axe accessibility checks', async () => {
    const { container } = render(
      <ToastProvider>
        <main role="main" aria-label="Settings">
          <SettingsView />
        </main>
      </ToastProvider>
    );

    const results = await axe.run(container, {
      rules: {
        'color-contrast': { enabled: false },
      },
    });

    const violations = results.violations.map((v) => ({
      id: v.id,
      impact: v.impact,
      description: v.description,
      nodes: v.nodes.map((n) => n.html),
    }));

    expect(violations).toEqual([]);
  });
});
