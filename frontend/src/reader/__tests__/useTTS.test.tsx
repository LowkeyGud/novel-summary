import { describe, expect, it, vi, beforeEach, afterEach } from 'vitest';
import { renderHook, act } from '@testing-library/react';
import { useTTS } from '../useTTS';
import * as dataService from '../../lib/dataService';

vi.mock('../../lib/dataService', () => ({
  speakTts: vi.fn(),
}));

describe('useTTS neural engine', () => {
  const originalAudio = globalThis.Audio;
  const originalCreateObjectURL = URL.createObjectURL;
  const originalRevokeObjectURL = URL.revokeObjectURL;

  let audioInstances: Array<{
    src: string;
    play: ReturnType<typeof vi.fn>;
    pause: ReturnType<typeof vi.fn>;
    onended: (() => void) | null;
    onerror: (() => void) | null;
  }>;

  beforeEach(() => {
    audioInstances = [];
    vi.mocked(dataService.speakTts).mockResolvedValue(new Blob(['wav'], { type: 'audio/wav' }));
    URL.createObjectURL = vi.fn(() => `blob:mock-${audioInstances.length + 1}`);
    URL.revokeObjectURL = vi.fn();

    globalThis.Audio = class MockAudio {
      src: string;
      play = vi.fn().mockResolvedValue(undefined);
      pause = vi.fn();
      onended: (() => void) | null = null;
      onerror: (() => void) | null = null;
      constructor(src: string) {
        this.src = src;
        audioInstances.push(this);
      }
    } as unknown as typeof Audio;
  });

  afterEach(() => {
    globalThis.Audio = originalAudio;
    URL.createObjectURL = originalCreateObjectURL;
    URL.revokeObjectURL = originalRevokeObjectURL;
    vi.clearAllMocks();
  });

  const segments = [
    { start: 0, end: 11, text: 'First line.' },
    { start: 12, end: 24, text: 'Second line.' },
  ];

  it('plays neural audio on initial play() and advances onended', async () => {
    const { result } = renderHook(() =>
      useTTS({
        segments,
        engine: 'neural',
        voiceURI: null,
        neuralVoice: 'af_heart',
        rate: 1.0,
      }),
    );

    await act(async () => {
      result.current.play();
      await Promise.resolve();
      await Promise.resolve();
    });

    expect(dataService.speakTts).toHaveBeenCalledWith({
      text: 'First line.',
      voice: 'af_heart',
      rate: 1.0,
    });
    expect(audioInstances).toHaveLength(1);
    expect(audioInstances[0].play).toHaveBeenCalledTimes(1);
    expect(result.current.speaking).toBe(true);
    expect(result.current.activeStart).toBe(0);

    await act(async () => {
      audioInstances[0].onended?.();
      await Promise.resolve();
      await Promise.resolve();
    });

    expect(audioInstances).toHaveLength(2);
    expect(audioInstances[1].play).toHaveBeenCalledTimes(1);
    expect(result.current.activeStart).toBe(12);
  });

  it('cancels in-flight synthesis if stop() is called before speakTts resolves', async () => {
    let resolveSpeak!: (blob: Blob) => void;
    vi.mocked(dataService.speakTts).mockImplementation(
      () =>
        new Promise((res) => {
          resolveSpeak = res;
        }),
    );

    const { result } = renderHook(() =>
      useTTS({
        segments,
        engine: 'neural',
        voiceURI: null,
        neuralVoice: 'af_heart',
        rate: 1.0,
      }),
    );

    act(() => {
      result.current.play();
    });
    expect(result.current.speaking).toBe(true);

    act(() => {
      result.current.stop();
    });
    expect(result.current.speaking).toBe(false);

    await act(async () => {
      resolveSpeak(new Blob(['wav'], { type: 'audio/wav' }));
      await Promise.resolve();
      await Promise.resolve();
    });

    expect(audioInstances).toHaveLength(0);
  });

  it('skips whitespace-only segments without calling speakTts', async () => {
    const { result } = renderHook(() =>
      useTTS({
        segments: [
          { start: 0, end: 3, text: '   ' },
          { start: 4, end: 15, text: 'Real text.' },
        ],
        engine: 'neural',
        voiceURI: null,
        neuralVoice: 'af_heart',
        rate: 1.0,
      }),
    );

    await act(async () => {
      result.current.play();
      await Promise.resolve();
      await Promise.resolve();
    });

    expect(dataService.speakTts).toHaveBeenCalledTimes(1);
    expect(dataService.speakTts).toHaveBeenCalledWith({
      text: 'Real text.',
      voice: 'af_heart',
      rate: 1.0,
    });
    expect(audioInstances).toHaveLength(1);
  });

  it('reuses cached audio for identical sentence text (content-keyed prefetch)', async () => {
    const repeated = [
      { start: 0, end: 6, text: 'Yes.' },
      { start: 7, end: 13, text: 'Yes.' },
    ];
    const { result } = renderHook(() =>
      useTTS({
        segments: repeated,
        engine: 'neural',
        voiceURI: null,
        neuralVoice: 'af_heart',
        rate: 1.0,
      }),
    );

    await act(async () => {
      result.current.play();
      await Promise.resolve();
      await Promise.resolve();
    });
    expect(dataService.speakTts).toHaveBeenCalledTimes(1);

    await act(async () => {
      audioInstances[0].onended?.();
      await Promise.resolve();
      await Promise.resolve();
    });
    // Second "Yes." must reuse the prefetched clip, not re-request it.
    expect(dataService.speakTts).toHaveBeenCalledTimes(1);
    expect(audioInstances).toHaveLength(2);
  });
});

describe('useTTS engine integrity', () => {
  const originalAudio = globalThis.Audio;
  const originalCreateObjectURL = URL.createObjectURL;
  const originalRevokeObjectURL = URL.revokeObjectURL;

  interface MockUtteranceShape {
    text: string;
    onend: (() => void) | null;
    onerror: ((ev: { error: string }) => void) | null;
  }

  let utterances: MockUtteranceShape[];
  let synth: {
    speak: ReturnType<typeof vi.fn>;
    cancel: ReturnType<typeof vi.fn>;
    pause: ReturnType<typeof vi.fn>;
    resume: ReturnType<typeof vi.fn>;
    paused: boolean;
    getVoices: ReturnType<typeof vi.fn>;
    addEventListener: ReturnType<typeof vi.fn>;
    removeEventListener: ReturnType<typeof vi.fn>;
  };

  const installSpeechSynthesis = () => {
    utterances = [];
    synth = {
      speak: vi.fn((u: MockUtteranceShape) => utterances.push(u)),
      cancel: vi.fn(),
      pause: vi.fn(),
      resume: vi.fn(),
      paused: false,
      getVoices: vi.fn(() => []),
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
    };
    Object.defineProperty(window, 'speechSynthesis', {
      configurable: true,
      value: synth,
    });
    Object.defineProperty(window, 'SpeechSynthesisUtterance', {
      configurable: true,
      value: class {
        text: string;
        rate = 1;
        pitch = 1;
        voice: unknown = null;
        onend: (() => void) | null = null;
        onerror: ((ev: { error: string }) => void) | null = null;
        constructor(text: string) {
          this.text = text;
        }
      },
    });
  };

  beforeEach(() => {
    vi.mocked(dataService.speakTts).mockResolvedValue(new Blob(['wav'], { type: 'audio/wav' }));
    URL.createObjectURL = vi.fn(() => `blob:mock-${Math.random()}`);
    URL.revokeObjectURL = vi.fn();
    globalThis.Audio = class MockAudio {
      src: string;
      play = vi.fn().mockResolvedValue(undefined);
      pause = vi.fn();
      onended: (() => void) | null = null;
      onerror: (() => void) | null = null;
      constructor(src: string) {
        this.src = src;
      }
    } as unknown as typeof Audio;
    installSpeechSynthesis();
  });

  afterEach(() => {
    globalThis.Audio = originalAudio;
    URL.createObjectURL = originalCreateObjectURL;
    URL.revokeObjectURL = originalRevokeObjectURL;
    delete (window as { speechSynthesis?: unknown }).speechSynthesis;
    delete (window as { SpeechSynthesisUtterance?: unknown }).SpeechSynthesisUtterance;
    vi.clearAllMocks();
  });

  const systemSegments = [
    { start: 0, end: 11, text: 'First line.' },
    { start: 12, end: 24, text: 'Second line.' },
    { start: 25, end: 37, text: 'Third line.' },
  ];

  it('ignores onend of an utterance cancelled by nextSentence (no cascade)', async () => {
    const onEndOfText = vi.fn();
    const { result } = renderHook(() =>
      useTTS({
        segments: systemSegments,
        engine: 'system',
        voiceURI: null,
        neuralVoice: null,
        rate: 1.0,
        onEndOfText,
      }),
    );

    await act(async () => {
      result.current.play();
    });
    expect(synth.speak).toHaveBeenCalledTimes(1);
    expect(result.current.activeStart).toBe(0);

    act(() => {
      result.current.nextSentence();
    });
    // cancel() fires the old utterance's onend asynchronously in Chromium.
    expect(synth.speak).toHaveBeenCalledTimes(2);
    expect(result.current.activeStart).toBe(12);

    act(() => {
      utterances[0].onend?.();
    });
    // The stale callback must NOT re-enter speakSystem: no new speak() call,
    // no jumped position. (Pre-fix this spoke segment 1 a second time and
    // cascaded forward through the chapter.)
    expect(synth.speak).toHaveBeenCalledTimes(2);
    expect(result.current.activeStart).toBe(12);
    expect(onEndOfText).not.toHaveBeenCalled();

    act(() => {
      utterances[1].onend?.();
    });
    expect(synth.speak).toHaveBeenCalledTimes(3);
    expect(result.current.activeStart).toBe(25);
  });

  it('onerror from our own cancel does not advance the sentence', async () => {
    const { result } = renderHook(() =>
      useTTS({
        segments: systemSegments,
        engine: 'system',
        voiceURI: null,
        neuralVoice: null,
        rate: 1.0,
      }),
    );

    await act(async () => {
      result.current.play();
    });
    act(() => {
      result.current.nextSentence();
    });
    const speakCallsBefore = synth.speak.mock.calls.length;

    act(() => {
      utterances[0].onerror?.({ error: 'canceled' });
      utterances[0].onerror?.({ error: 'interrupted' });
    });
    expect(synth.speak.mock.calls.length).toBe(speakCallsBefore);
    expect(result.current.activeStart).toBe(12);
  });

  it('falls back to system for one sentence, then returns to neural', async () => {
    const onNeuralFallback = vi.fn();
    const { result } = renderHook(() =>
      useTTS({
        segments: systemSegments,
        engine: 'neural',
        voiceURI: null,
        neuralVoice: 'af_heart',
        rate: 1.0,
        onNeuralFallback,
      }),
    );

    vi.mocked(dataService.speakTts).mockRejectedValueOnce(new Error('the neural voice service timed out'));

    await act(async () => {
      result.current.play();
      await Promise.resolve();
      await Promise.resolve();
    });

    // Sentence 0 fell back to the system engine with the failure reason.
    expect(onNeuralFallback).toHaveBeenCalledTimes(1);
    expect(onNeuralFallback).toHaveBeenCalledWith('the neural voice service timed out');
    expect(synth.speak).toHaveBeenCalledTimes(1);
    expect(dataService.speakTts).toHaveBeenCalledTimes(1);

    await act(async () => {
      utterances[0].onend?.();
      await Promise.resolve();
      await Promise.resolve();
    });

    // Sentence 1 must NOT retry neural during the cooldown, and must not
    // call speakTts again — but the engine stays neural for later chapters.
    expect(dataService.speakTts).toHaveBeenCalledTimes(1);
    expect(synth.speak).toHaveBeenCalledTimes(2);
    expect(result.current.activeStart).toBe(12);
  });

  it('runKey change resets position to sentence 0 and clears the cooldown', async () => {
    const baseProps = {
      segments: systemSegments,
      engine: 'neural' as const,
      voiceURI: null,
      neuralVoice: 'af_heart',
      rate: 1.0,
      runKey: 'novel:1:summary',
    };
    const { result, rerender } = renderHook((props: typeof baseProps) => useTTS(props), {
      initialProps: baseProps,
    });

    vi.mocked(dataService.speakTts).mockRejectedValueOnce(new Error('offline'));

    await act(async () => {
      result.current.play();
      await Promise.resolve();
      await Promise.resolve();
    });
    expect(synth.speak).toHaveBeenCalledTimes(1); // fell back to system

    await act(async () => {
      utterances[0].onend?.();
      await Promise.resolve();
      await Promise.resolve();
    });
    expect(result.current.activeStart).toBe(12);

    rerender({ ...baseProps, runKey: 'novel:2:summary' });
    expect(result.current.speaking).toBe(false);
    // The old chapter's range must never paint on the new one.
    expect(result.current.activeStart).toBeNull();
    expect(result.current.activeEnd).toBeNull();

    // Cooldown was cleared: neural is attempted again for the new chapter.
    await act(async () => {
      result.current.play();
      await Promise.resolve();
      await Promise.resolve();
    });
    expect(dataService.speakTts).toHaveBeenNthCalledWith(2, {
      text: 'First line.',
      voice: 'af_heart',
      rate: 1.0,
    });
    expect(result.current.activeStart).toBe(0);
  });

  it('nextSentence at the last sentence ends the run (fires onEndOfText)', async () => {
    const onEndOfText = vi.fn();
    const { result } = renderHook(() =>
      useTTS({
        segments: systemSegments,
        engine: 'system',
        voiceURI: null,
        neuralVoice: null,
        rate: 1.0,
        onEndOfText,
      }),
    );

    await act(async () => {
      result.current.play();
    });
    act(() => {
      result.current.nextSentence();
    });
    act(() => {
      utterances[1].onend?.();
    });
    // Now on the last sentence (index 2); pressing next again ends the run.
    act(() => {
      result.current.nextSentence();
    });
    expect(onEndOfText).toHaveBeenCalledTimes(1);
    expect(result.current.speaking).toBe(false);
    expect(result.current.activeStart).toBeNull();
  });
});
