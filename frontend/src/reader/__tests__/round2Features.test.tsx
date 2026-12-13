import { describe, expect, it } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import {
  BUILT_IN_PROFILES,
  exportProfilesJson,
  importProfilesJson,
} from '../readingProfiles';
import {
  applyPronunciationOverrides,
  fetchTtsEngines,
  fetchTtsVoices,
  getNovelVoiceMemory,
  setNovelVoiceMemory,
} from '../ttsClient';
import { CatchUpPanel } from '../CatchUpPanel';
import type { Chapter } from '../../../../contracts/entities';

describe('Round 2 Track B: Reading Profiles', () => {
  it('round-trips profiles via JSON export and import', () => {
    const json = exportProfilesJson(BUILT_IN_PROFILES);
    const imported = importProfilesJson(json);
    expect(imported.length).toBe(BUILT_IN_PROFILES.length);
    expect(imported[0].name).toBe('Night');
    expect(imported[1].name).toBe('Commute');
  });
});

describe('Round 2 Track B: TTS Client & Stub', () => {
  it('falls back to stubbed engines and voices when sidecar is unavailable', async () => {
    const eng = await fetchTtsEngines('http://127.0.0.1:1');
    expect(eng.stubbed).toBe(true);
    expect(eng.engines.some((e) => e.kind === 'local-neural')).toBe(true);

    const voices = await fetchTtsVoices('http://127.0.0.1:1');
    expect(voices.stubbed).toBe(true);
    expect(voices.voices.length).toBeGreaterThan(0);
  });

  it('applies pronunciation overrides and remembers per-novel voice', () => {
    const out = applyPronunciationOverrides('Klein Moretti entered the gray fog.', [
      { word: 'Klein', replacement: 'Kline' },
    ]);
    expect(out).toBe('Kline Moretti entered the gray fog.');

    setNovelVoiceMemory(42, 'kokoro-af_heart');
    expect(getNovelVoiceMemory(42)).toBe('kokoro-af_heart');
  });
});

describe('Round 2 Track B: CatchUpPanel', () => {
  const chapters = [
    {
      chapter_index: 1,
      title: 'Crimson',
      summary_text: '<characters>\n- Klein: Protagonist\n</characters>\n<key_events>\n- Woke up in Tingen\n</key_events>',
    },
    {
      chapter_index: 2,
      title: 'Divination',
      summary_text: '<characters>\n- Klein: Protagonist\n- Dunn Smith: Captain\n</characters>\n<key_events>\n- Joined Nighthawks\n</key_events>',
    },
  ] as unknown as Chapter[];

  it('renders Catch up, Characters, and Timeline tabs and jumps to chapter', () => {
    let jumped = 0;
    render(
      <CatchUpPanel
        open={true}
        chapters={chapters}
        currentChapterIndex={2}
        onJumpToChapter={(idx) => {
          jumped = idx;
        }}
        onClose={() => {}}
      />,
    );

    expect(screen.getByText(/Crimson/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('tab', { name: /Characters/i }));
    expect(screen.getByText('Dunn Smith')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('tab', { name: /Timeline/i }));
    expect(screen.getByText('Joined Nighthawks')).toBeInTheDocument();

    const jumpButtons = screen.getAllByRole('button', { name: 'Jump' });
    fireEvent.click(jumpButtons[0]);
    expect(jumped).toBe(1);
  });
});
