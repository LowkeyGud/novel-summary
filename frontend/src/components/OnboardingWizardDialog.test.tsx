import { describe, it, expect, vi, afterEach } from 'vitest';
import { render, screen, cleanup, fireEvent, waitFor } from '@testing-library/react';
import axe from 'axe-core';
import { OnboardingWizardDialog } from './OnboardingWizardDialog';
import * as dataService from '../lib/dataService';

vi.mock('../lib/dataService', () => ({
  getSystemPrerequisites: vi.fn(async () => ({
    browser: {
      available: true,
      channel: 'msedge',
      edge_path: 'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe',
      chrome_path: null,
      message: 'System Microsoft Edge ready',
    },
    webview2: {
      available: true,
      version: '131.0.2903.86',
      message: 'WebView2 runtime active',
    },
    overall_ok: true,
  })),
  listProviderPresets: vi.fn(async () => ({
    presets: [
      { id: 'chatgpt', name: 'ChatGPT', url: 'https://chatgpt.com', selectors: {}, timing: {}, builtin: true, applied: true, verified: true },
      { id: 'duck', name: 'Duck.ai', url: 'https://duck.ai', selectors: {}, timing: {}, builtin: true, applied: false, verified: true },
    ],
    applied_id: 'chatgpt',
  })),
  getSummarizerDoctor: vi.fn(async () => ({
    ok: true,
    url: 'https://chatgpt.com',
    checked_at: '2026-11-26T12:00:00Z',
    checks: [{ name: 'Reachability', ok: true, detail: 'Connection verified' }],
  })),
  applyProviderPreset: vi.fn(async () => ({ key: 'summarizer.provider', value: '{}' })),
  createSampleNovel: vi.fn(async () => ({
    novel_id: 1,
    title: 'The Ledger of Drowned Ships',
    chapter_count: 8,
    message: 'Sample novel created.',
  })),
  updateSetting: vi.fn(async () => ({ key: 'app.onboarding_completed', value: 'true' })),
}));

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe('OnboardingWizardDialog', () => {
  it('completes onboarding flow on fresh profile', async () => {
    const onOpenChange = vi.fn();
    const onComplete = vi.fn();

    render(<OnboardingWizardDialog open={true} onOpenChange={onOpenChange} onComplete={onComplete} />);

    // Step 1: Prerequisites
    expect(await screen.findByText('First-Run Setup Wizard')).toBeInTheDocument();
    expect(screen.getByText('System Browser (Edge / Chrome)')).toBeInTheDocument();
    expect(screen.getByText('WebView2 Desktop Runtime')).toBeInTheDocument();

    // Advance to Step 2: Provider
    fireEvent.click(screen.getByText(/Next Step →/i));
    expect(await screen.findByText('ChatGPT')).toBeInTheDocument();
    expect(screen.getByText('Duck.ai')).toBeInTheDocument();

    // Pick Duck.ai
    fireEvent.click(screen.getByText('Duck.ai'));

    // Advance to Step 3: Doctor Probe
    fireEvent.click(screen.getByText(/Next Step →/i));
    expect(await screen.findByText(/Testing configuration and reachability/i)).toBeInTheDocument();
    expect(await screen.findByText('Connection to AI site verified.')).toBeInTheDocument();

    // Advance to Step 4: Sample Book
    fireEvent.click(screen.getByText(/Next Step →/i));
    expect(await screen.findByText(/Add sample novel: The Ledger of Drowned Ships/i)).toBeInTheDocument();

    // Complete setup
    fireEvent.click(screen.getByText(/Start Reading →/i));

    await waitFor(() => {
      expect(dataService.applyProviderPreset).toHaveBeenCalledWith('duck');
      expect(dataService.createSampleNovel).toHaveBeenCalledTimes(1);
      expect(onOpenChange).toHaveBeenCalledWith(false);
      expect(onComplete).toHaveBeenCalledTimes(1);
    });
  });

  it('passes axe accessibility checks', async () => {
    const { container } = render(<OnboardingWizardDialog open={true} onOpenChange={vi.fn()} />);

    const results = await axe.run(container, {
      rules: {
        'color-contrast': { enabled: false },
      },
    });

    const violations = results.violations.map((v) => ({
      id: v.id,
      impact: v.impact,
      description: v.description,
    }));

    expect(violations).toEqual([]);
  });
});
