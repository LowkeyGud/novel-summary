/**
 * useTTS — the reader's text-to-speech controller (v5: two engines + media keys + natural voice preference).
 *
 * Sentence granularity is preserved on purpose: it is what makes sentence
 * highlighting, previous/next stepping, the sleep timer and automatic chapter
 * transitions work identically on both engines.
 *
 * Engine A — `system`: `window.speechSynthesis` (OS voices, offline).
 *   - Prefers installed Windows natural voices when available in WebView2
 *   - Supports rate (0.5–3.0) and pitch (0.5–1.5)
 *   - Includes resume-after-interruption watchdog
 *
 * Engine B — `neural`: one MP3 per sentence from the sidecar (`edge-tts`).
 *   - Queue + prefetch for gapless playback
 *   - Automatic fallback to system engine on network error
 *
 * Media keys:
 *   - Integrated with navigator.mediaSession (Play, Pause, Prev Track, Next Track)
 */

import { useCallback, useEffect, useRef, useState } from 'react';
import * as dataService from '../lib/dataService';
import type { SentenceSegment } from './textUtils';

export interface TTSVoiceInfo {
  uri: string;
  name: string;
  lang: string;
  natural?: boolean;
}

export type TtsEngineKind = 'system' | 'neural';

/** How long the neural engine stays bypassed after a synthesis failure. */
const NEURAL_COOLDOWN_MS = 30_000;

export interface UseTTSOptions {
  /** Sentences of the pane currently being listened to. */
  segments: SentenceSegment[];
  engine: TtsEngineKind;
  /** Web Speech voiceURI (system engine). */
  voiceURI: string | null;
  /** Edge short-name (neural engine); null = sidecar default. */
  neuralVoice: string | null;
  rate: number;
  pitch?: number; // 0.5–1.5
  /** Identity of the current listening run (novel+chapter+pane). A change
   * stops playback and resets the position to sentence 0. */
  runKey?: string;
  /** Title for MediaSession notification. */
  title?: string;
  /** Author/Novel name for MediaSession notification. */
  artist?: string;
  /** Fire when the LAST sentence finished (auto chapter transition). */
  onEndOfText?: () => void;
  /** Fire whenever playback halts for any reason (used to stop auto-scroll). */
  onStopped?: () => void;
  /** Fire when the neural engine had to fall back for a sentence. */
  onNeuralFallback?: (reason?: string) => void;
}

export interface TTSController {
  supported: boolean;
  voices: TTSVoiceInfo[];
  speaking: boolean;
  paused: boolean;
  /** Absolute char offset of the sentence currently being read (null = idle). */
  activeStart: number | null;
  activeEnd: number | null;
  play: () => void;
  pause: () => void;
  toggle: () => void;
  stop: () => void;
  nextSentence: () => void;
  prevSentence: () => void;
  /** Begin reading from a specific absolute char offset (TTS from a click). */
  startFromOffset: (offset: number) => void;
  /** Sleep timer: minutes remaining (null = not armed), and a setter. */
  sleepRemainingMinutes: number | null;
  setSleepTimer: (minutes: number | null) => void;
}

export function useTTS(options: UseTTSOptions): TTSController {
  const {
    voiceURI,
    rate,
    pitch = 1.0,
    engine,
    neuralVoice,
    runKey,
    title,
    artist,
    onEndOfText,
    onStopped,
    onNeuralFallback,
  } = options;

  const hasSystem = typeof window !== 'undefined' && 'speechSynthesis' in window;
  const supported = hasSystem || engine === 'neural';

  const segmentsRef = useRef<SentenceSegment[]>(options.segments);
  const engineRef = useRef<TtsEngineKind>(engine);
  const neuralVoiceRef = useRef<string | null>(neuralVoice);
  const [speaking, setSpeaking] = useState(false);
  const [paused, setPaused] = useState(false);
  const [active, setActive] = useState<{ start: number; end: number } | null>(null);
  const [voices, setVoices] = useState<TTSVoiceInfo[]>([]);
  const [sleepRemaining, setSleepRemaining] = useState<number | null>(null);

  const indexRef = useRef<number>(0);
  const stoppedRef = useRef(true);
  const generationRef = useRef(0);
  const sleepDeadlineRef = useRef<number | null>(null);
  const endCallbackRef = useRef(onEndOfText);
  const stoppedCallbackRef = useRef(onStopped);
  const fallbackCallbackRef = useRef(onNeuralFallback);
  endCallbackRef.current = onEndOfText;
  stoppedCallbackRef.current = onStopped;
  fallbackCallbackRef.current = onNeuralFallback;

  // --- neural audio plumbing ------------------------------------------------
  const audioRef = useRef<HTMLAudioElement | null>(null);
  const urlsRef = useRef<Set<string>>(new Set());
  /** Prefetch keyed by voice|rate|text so audio can never leak across
   * chapters or settings changes (an index key could replay stale clips). */
  const prefetchRef = useRef<Map<string, Promise<string>>>(new Map());
  const fallbackNotifiedRef = useRef(false);
  /** While cooling down after a neural failure, sentences route straight to
   * the system engine instead of hammering the failing service. */
  const neuralCooldownUntilRef = useRef<number>(0);
  /** Engine dispatcher for utterance callbacks — set after both engine
   * paths are defined below (they reference each other's continuation). */
  const speakNextRef = useRef<(index: number) => void>(() => undefined);

  engineRef.current = engine;
  neuralVoiceRef.current = neuralVoice;

  const revokeUrls = useCallback(() => {
    for (const url of urlsRef.current) {
      try {
        URL.revokeObjectURL(url);
      } catch {
        // Already revoked.
      }
    }
    urlsRef.current.clear();
    prefetchRef.current.clear();
  }, []);

  const stopAudio = useCallback(() => {
    const audio = audioRef.current;
    if (audio !== null) {
      audio.onended = null;
      audio.onerror = null;
      try {
        audio.pause();
      } catch {
        // Element already discarded.
      }
      audioRef.current = null;
    }
  }, []);

  /** Surface a neural failure once per run; the cooldown still applies
   * per sentence so a flapping service is not hammered. */
  const notifyFallback = useCallback((reason?: string) => {
    if (!fallbackNotifiedRef.current) {
      fallbackNotifiedRef.current = true;
      fallbackCallbackRef.current?.(reason);
    }
  }, []);

  const ensureUrl = useCallback(
    (index: number): Promise<string> => {
      const segment = segmentsRef.current[index];
      if (segment === undefined) return Promise.reject(new Error('no such sentence'));
      const key = `${neuralVoiceRef.current ?? ''}|${rate}|${segment.text}`;
      const existing = prefetchRef.current.get(key);
      if (existing !== undefined) return existing;
      const promise = (async () => {
        const blob = await dataService.speakTts({
          text: segment.text,
          voice: neuralVoiceRef.current,
          rate,
        });
        const url = URL.createObjectURL(blob);
        urlsRef.current.add(url);
        return url;
      })();
      prefetchRef.current.set(key, promise);
      promise.catch(() => prefetchRef.current.delete(key));
      return promise;
    },
    [rate],
  );

  const prefetchFrom = useCallback(
    (index: number) => {
      if (engineRef.current !== 'neural') return;
      for (let i = index; i <= index + 2; i += 1) {
        if (segmentsRef.current[i] !== undefined) {
          void ensureUrl(i).catch(() => undefined);
        }
      }
    },
    [ensureUrl],
  );

  // System voices: read & sort natural voices first
  useEffect(() => {
    if (!hasSystem) return;
    const read = () => {
      const rawVoices = window.speechSynthesis.getVoices();
      const list: TTSVoiceInfo[] = rawVoices.map((v) => {
        const isNatural = /natural|neural|online/i.test(v.name) || /natural/i.test(v.voiceURI);
        return {
          uri: v.voiceURI,
          name: isNatural ? `✨ ${v.name}` : v.name,
          lang: v.lang,
          natural: isNatural,
        };
      });

      // Sort natural voices first, then alphabetically
      list.sort((a, b) => {
        if (a.natural && !b.natural) return -1;
        if (!a.natural && b.natural) return 1;
        return a.name.localeCompare(b.name);
      });

      if (list.length > 0) setVoices(list);
    };
    read();
    window.speechSynthesis.addEventListener('voiceschanged', read);
    return () => window.speechSynthesis.removeEventListener('voiceschanged', read);
  }, [hasSystem]);

  useEffect(() => {
    segmentsRef.current = options.segments;
    // Keep the resume position valid if the text was replaced mid-run
    // (e.g. a re-summarize shortened the chapter).
    if (indexRef.current >= options.segments.length) {
      indexRef.current = Math.max(0, options.segments.length - 1);
    }
  }, [options.segments]);

  /** Segment containing `offset`; falls back to the nearest earlier segment
   * so a stale/rounded offset still lands close to the requested place. */
  const indexForOffset = useCallback((offset: number): number => {
    const segments = segmentsRef.current;
    if (segments.length === 0) return -1;
    let nearest = 0;
    for (let i = 0; i < segments.length; i += 1) {
      if (offset >= segments[i].start && offset < segments[i].end) return i;
      if (segments[i].start <= offset) nearest = i;
    }
    return nearest;
  }, []);

  const haltSystem = useCallback(() => {
    if (!hasSystem) return;
    window.speechSynthesis.cancel();
  }, [hasSystem]);

  // A new listening run (novel/chapter/pane change) always starts from
  // sentence 0: stale positions previously caused mid-chapter resumes and
  // instant end-of-text chain-advances.
  useEffect(() => {
    generationRef.current += 1;
    stoppedRef.current = true;
    indexRef.current = 0;
    setSpeaking(false);
    setPaused(false);
    setActive(null);
    stopAudio();
    haltSystem();
    revokeUrls();
    fallbackNotifiedRef.current = false;
    neuralCooldownUntilRef.current = 0;
  }, [runKey, haltSystem, revokeUrls, stopAudio]);

  const stop = useCallback(() => {
    generationRef.current += 1;
    stoppedRef.current = true;
    setSpeaking(false);
    setPaused(false);
    setActive(null);
    sleepDeadlineRef.current = null;
    setSleepRemaining(null);
    stopAudio();
    revokeUrls();
    haltSystem();
    stoppedCallbackRef.current?.();
  }, [haltSystem, revokeUrls, stopAudio]);

  const finishRun = useCallback(() => {
    stoppedRef.current = true;
    setSpeaking(false);
    setPaused(false);
    setActive(null);
    endCallbackRef.current?.();
  }, []);

  /** System-engine path (also the neural fallback). */
  const speakSystem = useCallback(
    (index: number) => {
      const segments = segmentsRef.current;
      if (index < 0 || index >= segments.length) {
        finishRun();
        return;
      }
      if (!hasSystem) {
        stop();
        return;
      }
      const segment = segments[index];
      if (!segment.text.trim()) {
        speakSystem(index + 1);
        return;
      }
      indexRef.current = index;
      setActive({ start: segment.start, end: segment.end });
      // Invalidate the previous run FIRST: cancel() fires the old utterance's
      // onend asynchronously, and without a generation bump that stale
      // callback re-entered speakSystem, creating a self-advancing cascade
      // that also played over the neural engine.
      generationRef.current += 1;
      const generation = generationRef.current;
      stopAudio();
      // A paused Chromium queue would swallow cancel() + speak() until
      // resumed (previously masked only by the 4 s watchdog).
      if (window.speechSynthesis.paused) window.speechSynthesis.resume();
      haltSystem();

      const utterance = new SpeechSynthesisUtterance(segment.text);
      if (voiceURI) {
        const match = window.speechSynthesis.getVoices().find((v) => v.voiceURI === voiceURI);
        if (match) utterance.voice = match;
      }
      utterance.rate = rate;
      utterance.pitch = pitch;

      utterance.onend = () => {
        if (generation !== generationRef.current || stoppedRef.current) return;
        if (sleepDeadlineRef.current !== null && Date.now() >= sleepDeadlineRef.current) {
          stop();
          return;
        }
        speakNextRef.current(index + 1);
      };
      utterance.onerror = (event) => {
        if (generation !== generationRef.current || stoppedRef.current) return;
        // Our own cancel() surfaces as interrupted/canceled — never advance on it.
        if (event.error === 'interrupted' || event.error === 'canceled') return;
        speakNextRef.current(index + 1);
      };

      stoppedRef.current = false;
      setSpeaking(true);
      setPaused(false);
      window.speechSynthesis.speak(utterance);
    },
    [finishRun, haltSystem, hasSystem, pitch, rate, stop, stopAudio, voiceURI],
  );

  const speakNeural = useCallback(
    async (index: number) => {
      const segments = segmentsRef.current;
      if (index < 0 || index >= segments.length) {
        finishRun();
        return;
      }
      // After a recent failure, skip the HTTP attempt entirely: a failing
      // service used to lock every following sentence into one retry + one
      // fallback each, and the fallback recursion then kept the system voice
      // for the whole chapter.
      if (Date.now() < neuralCooldownUntilRef.current) {
        speakSystem(index);
        return;
      }
      if (sleepDeadlineRef.current !== null && Date.now() >= sleepDeadlineRef.current) {
        stop();
        return;
      }
      const segment = segments[index];
      if (!segment.text.trim()) {
        void speakNeural(index + 1);
        return;
      }
      indexRef.current = index;
      setActive({ start: segment.start, end: segment.end });
      generationRef.current += 1;
      const generation = generationRef.current;
      stoppedRef.current = false;
      setSpeaking(true);
      setPaused(false);
      stopAudio();
      haltSystem();

      try {
        const url = await ensureUrl(index);
        if (generation !== generationRef.current || stoppedRef.current) return;
        const audio = new Audio(url);
        audioRef.current = audio;
        audio.onended = () => {
          if (generation !== generationRef.current || stoppedRef.current) return;
          if (sleepDeadlineRef.current !== null && Date.now() >= sleepDeadlineRef.current) {
            stop();
            return;
          }
          void speakNeural(index + 1);
        };
        audio.onerror = () => {
          if (generation !== generationRef.current || stoppedRef.current) return;
          neuralCooldownUntilRef.current = Date.now() + NEURAL_COOLDOWN_MS;
          notifyFallback('audio playback failed');
          speakSystem(index);
        };
        await audio.play();
        if (generation !== generationRef.current || stoppedRef.current) {
          audio.pause();
          return;
        }
        prefetchFrom(index + 1);
      } catch (err) {
        if (generation !== generationRef.current || stoppedRef.current) return;
        if (err instanceof DOMException && err.name === 'AbortError') return;
        neuralCooldownUntilRef.current = Date.now() + NEURAL_COOLDOWN_MS;
        notifyFallback(err instanceof Error ? err.message : String(err));
        speakSystem(index);
      }
    },
    [ensureUrl, finishRun, haltSystem, notifyFallback, prefetchFrom, speakSystem, stop, stopAudio],
  );

  speakNextRef.current = (index: number) => {
    if (engineRef.current === 'neural') void speakNeural(index);
    else speakSystem(index);
  };

  const speakIndex = useCallback(
    (index: number) => {
      const segments = segmentsRef.current;
      if (index < 0 || index >= segments.length) {
        finishRun();
        return;
      }
      if (engineRef.current === 'neural') void speakNeural(index);
      else speakSystem(index);
    },
    [finishRun, speakNeural, speakSystem],
  );

  const play = useCallback(() => {
    if (!supported || segmentsRef.current.length === 0) return;
    if (engineRef.current === 'neural' && paused && audioRef.current !== null) {
      void audioRef.current.play().catch(() => undefined);
      setPaused(false);
      setSpeaking(true);
      stoppedRef.current = false;
      return;
    }
    if (hasSystem && paused && window.speechSynthesis.paused) {
      window.speechSynthesis.resume();
      setPaused(false);
      setSpeaking(true);
      return;
    }
    if (speaking && !stoppedRef.current) return;
    // Clamp the resume position into bounds: a stale out-of-range index used
    // to finish the run instantly and chain-advance chapters.
    const last = segmentsRef.current.length - 1;
    speakIndex(Math.min(indexRef.current, Math.max(0, last)));
  }, [hasSystem, paused, speakIndex, speaking, supported]);

  const pause = useCallback(() => {
    if (!speaking) return;
    if (engineRef.current === 'neural') {
      // Between sentences there is no audio element to pause; do nothing
      // rather than flipping the UI into a phantom paused state.
      if (audioRef.current === null) return;
      audioRef.current.pause();
      setPaused(true);
      setSpeaking(false);
      return;
    }
    if (hasSystem) {
      window.speechSynthesis.pause();
      setPaused(true);
      setSpeaking(false);
    }
  }, [hasSystem, speaking]);

  const toggle = useCallback(() => {
    if (speaking) pause();
    else play();
  }, [pause, play, speaking]);

  const nextSentence = useCallback(() => {
    const next = indexRef.current + 1;
    if (next < segmentsRef.current.length) {
      speakIndex(next);
    } else {
      // "Next" at the last sentence means the run is over — same as the
      // natural end, so end-of-chapter behavior (auto-advance) applies.
      finishRun();
    }
  }, [finishRun, speakIndex]);

  const prevSentence = useCallback(() => {
    const prev = Math.max(0, indexRef.current - 1);
    speakIndex(prev);
  }, [speakIndex]);

  const startFromOffset = useCallback(
    (offset: number) => {
      const idx = indexForOffset(offset);
      if (idx >= 0) speakIndex(idx);
    },
    [indexForOffset, speakIndex],
  );

  const setSleepTimer = useCallback((minutes: number | null) => {
    if (minutes === null) {
      sleepDeadlineRef.current = null;
      setSleepRemaining(null);
    } else {
      sleepDeadlineRef.current = Date.now() + minutes * 60 * 1000;
      setSleepRemaining(minutes);
    }
  }, []);

  // Invalidate prefetched neural audio when voice, rate, or engine changes;
  // also clear the neural cooldown so a new voice gets a fresh chance.
  useEffect(() => {
    revokeUrls();
    neuralCooldownUntilRef.current = 0;
  }, [engine, neuralVoice, rate, revokeUrls]);

  // Watchdog: resume SpeechSynthesis if silently paused by OS/Chromium
  useEffect(() => {
    if (!speaking || paused || engine !== 'system' || !hasSystem) return;
    const interval = window.setInterval(() => {
      if (window.speechSynthesis.paused) {
        window.speechSynthesis.resume();
      }
    }, 4000);
    return () => window.clearInterval(interval);
  }, [speaking, paused, engine, hasSystem]);

  // MediaSession integration for Windows media keys
  useEffect(() => {
    if (typeof navigator === 'undefined' || !('mediaSession' in navigator)) return;

    if (speaking && title) {
      try {
        navigator.mediaSession.metadata = new MediaMetadata({
          title,
          artist: artist || 'NovelSummary',
          album: 'NovelSummary Reader',
        });
        navigator.mediaSession.playbackState = paused ? 'paused' : 'playing';
      } catch {
        // MediaMetadata creation is best effort
      }
    } else {
      navigator.mediaSession.playbackState = 'none';
    }
  }, [speaking, paused, title, artist]);

  useEffect(() => {
    if (typeof navigator === 'undefined' || !('mediaSession' in navigator)) return;

    try {
      navigator.mediaSession.setActionHandler('play', () => play());
      navigator.mediaSession.setActionHandler('pause', () => pause());
      navigator.mediaSession.setActionHandler('previoustrack', () => prevSentence());
      navigator.mediaSession.setActionHandler('nexttrack', () => nextSentence());
      navigator.mediaSession.setActionHandler('stop', () => stop());
    } catch {
      // Best effort
    }

    return () => {
      try {
        navigator.mediaSession.setActionHandler('play', null);
        navigator.mediaSession.setActionHandler('pause', null);
        navigator.mediaSession.setActionHandler('previoustrack', null);
        navigator.mediaSession.setActionHandler('nexttrack', null);
        navigator.mediaSession.setActionHandler('stop', null);
      } catch {
        // Best effort
      }
    };
  }, [play, pause, prevSentence, nextSentence, stop]);

  return {
    supported,
    voices,
    speaking,
    paused,
    activeStart: active?.start ?? null,
    activeEnd: active?.end ?? null,
    play,
    pause,
    toggle,
    stop,
    nextSentence,
    prevSentence,
    startFromOffset,
    sleepRemainingMinutes: sleepRemaining,
    setSleepTimer,
  };
}
