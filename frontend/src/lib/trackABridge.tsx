/**
 * Bridge for Track A Round 3 APIs/components that land in parallel:
 * - pickFolder() from frontend/src/lib/native-dialog.ts
 * - SelectorRecorderWizard from frontend/src/features/selector-recorder/
 * - /api/summarizer/lanes
 * - /api/prompts/resolve
 *
 * When Track A merges, these fallbacks can be swapped to direct imports.
 */

import { useEffect, useState } from 'react';
import { Wand2 } from 'lucide-react';
import { Button } from '../components/Button';
import { resolveEffectivePrompt } from './qualityApi';

export interface LaneStatus {
  lane_id: number;
  status: 'idle' | 'busy' | 'error';
  novel_title?: string | null;
  chapter_index?: number | null;
  provider_id?: string | null;
  elapsed_ms?: number | null;
}

export async function pickFolder(defaultPath?: string): Promise<string | null> {
  try {
    const res = await fetch('/api/system/pick-folder', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ default_path: defaultPath ?? null }),
    });
    if (res.ok) {
      const data = (await res.json()) as { path?: string | null };
      return data.path ?? null;
    }
  } catch {
    // Fallback in dev:web / mock mode
  }
  const entered = window.prompt('Select export folder path:', defaultPath ?? '');
  return entered && entered.trim() ? entered.trim() : null;
}

export async function getSummarizerLanes(): Promise<{ lanes: LaneStatus[]; configured: number }> {
  try {
    const res = await fetch('/api/summarizer/lanes');
    if (res.ok) {
      return (await res.json()) as { lanes: LaneStatus[]; configured: number };
    }
  } catch {
    // Fallback mock
  }
  return {
    configured: 3,
    lanes: [
      { lane_id: 1, status: 'idle', novel_title: null, chapter_index: null },
      { lane_id: 2, status: 'idle', novel_title: null, chapter_index: null },
      { lane_id: 3, status: 'idle', novel_title: null, chapter_index: null },
    ],
  };
}

export type EffectivePresetSource = 'job' | 'provider' | 'global' | 'default';

export interface EffectivePreset {
  effective_preset_id: string;
  preset_name: string | null;
  source: EffectivePresetSource;
}

/**
 * The prompt preset a new job would send, per Settings → Providers.
 * Returns null when the sidecar is unreachable (mock/dev-web) so callers
 * simply omit the preview instead of showing invented data.
 */
export async function resolvePromptPreset(params: {
  provider_id?: string;
} = {}): Promise<EffectivePreset | null> {
  try {
    const resolved = await resolveEffectivePrompt(params.provider_id);
    const source: EffectivePresetSource =
      resolved.source === 'provider'
        ? 'provider'
        : resolved.source === 'global_default'
          ? 'global'
          : resolved.source === 'job'
            ? 'job'
            : 'default';
    return {
      effective_preset_id: resolved.preset_id,
      preset_name: resolved.preset_name,
      source,
    };
  } catch {
    return null;
  }
}

/** Human label like `15 lines (Settings → Providers)` for the active preset. */
export function useEffectivePromptPreset(enabled: boolean): string | null {
  const [label, setLabel] = useState<string | null>(null);
  useEffect(() => {
    if (!enabled) return;
    let cancelled = false;
    void resolvePromptPreset({}).then((resolved) => {
      if (cancelled || resolved === null) return;
      const name = resolved.preset_name ?? resolved.effective_preset_id;
      const suffix =
        resolved.source === 'provider'
          ? ' (Settings → Providers)'
          : resolved.source === 'global'
            ? ' (legacy setting)'
            : resolved.source === 'job'
              ? ''
              : ' (default)';
      setLabel(`${name}${suffix}`);
    });
    return () => {
      cancelled = true;
    };
  }, [enabled]);
  return label;
}

export interface SelectorRecorderWizardProps {
  providerId: string;
  onSaved?: () => void;
}

export function SelectorRecorderWizard({ providerId, onSaved }: SelectorRecorderWizardProps) {
  return (
    <div className="teach-site-card">
      <div className="teach-site-card__icon" aria-hidden="true">
        <Wand2 size={20} />
      </div>
      <div className="teach-site-card__body">
        <div className="teach-site-card__title-row">
          <strong className="teach-site-card__title">Teach this site</strong>
          <span className="badge badge--neutral">{providerId || 'default'}</span>
        </div>
        <p className="teach-site-card__desc">
          Opens the interactive selector recorder to point-and-click chat input, send button, and reply area.
        </p>
      </div>
      <Button
        variant="primary"
        onClick={() => {
          onSaved?.();
        }}
      >
        Teach this site
      </Button>
    </div>
  );
}
