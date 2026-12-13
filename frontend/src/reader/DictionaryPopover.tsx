/**
 * DictionaryPopover — word lookup from a text selection (reader
 * productivity). Free Dictionary API (dictionaryapi.dev, no key, no
 * accounts) with a localStorage cache and graceful offline handling — the
 * popover simply reports that the lookup is unavailable when the request
 * fails, and the reading flow is never interrupted.
 *
 * It is anchored beside the selected word (inside `.reader-pane`) instead of
 * being permanently pinned to the pane's bottom-left, participates in the
 * shared overlay stack, moves focus into itself on open, and dismisses with
 * its × button, Escape or a click outside.
 */

import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { useOverlayManager } from './useOverlayManager';

export interface DictionaryEntry {
  word: string;
  phonetic: string | null;
  meanings: Array<{
    partOfSpeech: string;
    definitions: Array<{ definition: string; example?: string | null }>;
  }>;
}

const CACHE_PREFIX = 'ns.reader.define.';
const CACHE_MAX_ENTRIES = 120;

function cacheGet(word: string): DictionaryEntry | null | undefined {
  try {
    const raw = window.localStorage.getItem(CACHE_PREFIX + word.toLowerCase());
    if (raw === null) return undefined;
    if (raw === 'miss') return null; // negative cache: word not in the dictionary
    const parsed: unknown = JSON.parse(raw);
    return parsed === null || typeof parsed !== 'object' ? null : (parsed as DictionaryEntry);
  } catch {
    return undefined;
  }
}

function cachePut(word: string, entry: DictionaryEntry | null): void {
  try {
    window.localStorage.setItem(CACHE_PREFIX + word.toLowerCase(), JSON.stringify(entry) ?? 'miss');
    // Light size cap: drop the oldest half once the cache grows large.
    const keys = Object.keys(window.localStorage).filter((k) => k.startsWith(CACHE_PREFIX));
    if (keys.length > CACHE_MAX_ENTRIES) {
      for (const key of keys.slice(0, Math.floor(CACHE_MAX_ENTRIES / 2))) {
        window.localStorage.removeItem(key);
      }
    }
  } catch {
    // Cache writes are best-effort.
  }
}

interface ApiResponseWord {
  word?: unknown;
  phonetic?: unknown;
  phonetics?: Array<{ text?: unknown }>;
  meanings?: Array<{
    partOfSpeech?: unknown;
    definitions?: Array<{ definition?: unknown; example?: unknown }>;
  }>;
}

/** Fetch + shape a dictionary entry; null when the word is unknown. */
async function lookup(word: string): Promise<DictionaryEntry | null> {
  const response = await fetch(
    `https://api.dictionaryapi.dev/api/v2/entries/en/${encodeURIComponent(word)}`,
  );
  if (!response.ok) return null;
  const payload: unknown = await response.json();
  if (!Array.isArray(payload) || payload.length === 0) return null;
  const first = payload[0] as ApiResponseWord;
  const meanings = Array.isArray(first.meanings)
    ? first.meanings.slice(0, 3).map((meaning) => ({
        partOfSpeech: typeof meaning.partOfSpeech === 'string' ? meaning.partOfSpeech : '',
        definitions: (Array.isArray(meaning.definitions) ? meaning.definitions : [])
          .slice(0, 3)
          .map((d) => ({
            definition: typeof d.definition === 'string' ? d.definition : '',
            example: typeof d.example === 'string' ? d.example : null,
          }))
          .filter((d) => d.definition.length > 0),
      }))
    : [];
  const phonetic =
    typeof first.phonetic === 'string' && first.phonetic
      ? first.phonetic
      : ((Array.isArray(first.phonetics)
          ? first.phonetics.find((p) => typeof p?.text === 'string')?.text ?? null
          : null) as string | null);
  return {
    word: typeof first.word === 'string' ? first.word : word,
    phonetic,
    meanings: meanings.filter((m) => m.definitions.length > 0),
  };
}

const VIEWPORT_EDGE = 8;

export interface DictionaryPopoverProps {
  /** The selected term to define. */
  word: string | null;
  /** Selection point relative to `.reader-pane` (null = safe fallback). */
  anchor?: { x: number; y: number } | null;
  onDismiss: () => void;
}

export function DictionaryPopover({ word, anchor = null, onDismiss }: DictionaryPopoverProps) {
  const overlayManager = useOverlayManager();
  const hostRef = useRef<HTMLDivElement>(null);
  const closeRef = useRef<HTMLButtonElement>(null);
  const [entry, setEntry] = useState<DictionaryEntry | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (word === null) return;
    const term = word.trim().toLowerCase().replace(/[^a-z' -]/g, '');
    if (!term) {
      setError('Nothing to look up.');
      setEntry(null);
      return;
    }
    const cached = cacheGet(term);
    if (cached !== undefined) {
      setEntry(cached);
      setError(cached === null ? 'No definition found for this word.' : null);
      return;
    }
    let cancelled = false;
    setLoading(true);
    setError(null);
    setEntry(null);
    lookup(term)
      .then((result) => {
        if (cancelled) return;
        cachePut(term, result);
        setEntry(result);
        if (result === null) setError('No definition found for this word.');
      })
      .catch(() => {
        if (cancelled) return;
        setError('Dictionary lookup is unavailable right now (offline?).');
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [word]);

  // Join the shared overlay stack: Escape / outside clicks dismiss us.
  useEffect(() => {
    if (word === null) return;
    overlayManager.openOverlay('dictionary');
  }, [word, overlayManager]);

  // Move focus into the popover so its × (and Escape) are reachable.
  useEffect(() => {
    if (word !== null) closeRef.current?.focus();
  }, [word]);

  // The manager closed us (Escape / outside click): unmount through the owner.
  useEffect(() => {
    if (word === null) return;
    if (overlayManager.isOpen('dictionary')) return;
    onDismiss();
  }, [word, overlayManager.activeOverlay, overlayManager, onDismiss]);

  // Clamp inside the pane so the card can never hang off-screen.
  useLayoutEffect(() => {
    const el = hostRef.current;
    const parent = el?.parentElement ?? null;
    if (el === null || parent === null || anchor === null) return;
    const half = el.offsetWidth / 2;
    const maxLeft = Math.max(VIEWPORT_EDGE, parent.clientWidth - el.offsetWidth - VIEWPORT_EDGE);
    const left = Math.min(Math.max(anchor.x - half, VIEWPORT_EDGE), maxLeft);
    const maxTop = Math.max(VIEWPORT_EDGE, parent.clientHeight - el.offsetHeight - VIEWPORT_EDGE);
    const top = Math.min(Math.max(anchor.y + 12, VIEWPORT_EDGE), maxTop);
    el.style.left = `${left}px`;
    el.style.top = `${top}px`;
  }, [word, anchor, entry, loading]);

  if (word === null) return null;

  return (
    <div
      ref={hostRef}
      className="reader-dictionary reader-dictionary--anchored"
      data-positioned={anchor !== null ? 'true' : undefined}
      data-reader-overlay="dictionary"
      role="dialog"
      aria-modal="true"
      aria-label={`Dictionary: ${word}`}
    >
      <div className="reader-dictionary__head">
        <strong>{entry?.word ?? word}</strong>
        {entry !== null && entry.phonetic !== null && (
          <span className="reader-dictionary__phonetic">{entry.phonetic}</span>
        )}
        <button
          ref={closeRef}
          type="button"
          className="reader-dictionary__close"
          onClick={onDismiss}
          aria-label="Close dictionary"
        >
          ×
        </button>
      </div>
      <div className="reader-dictionary__body">
        {loading && <p className="muted">Looking up…</p>}
        {error !== null && !loading && <p className="muted">{error}</p>}
        {entry !== null &&
          !loading &&
          entry.meanings.map((meaning, index) => (
            <div key={index} className="reader-dictionary__meaning">
              <span className="reader-dictionary__pos">{meaning.partOfSpeech}</span>
              {meaning.definitions.map((definition, dIndex) => (
                <p key={dIndex}>
                  {dIndex + 1}. {definition.definition}
                  {definition.example !== null && <em> — “{definition.example}”</em>}
                </p>
              ))}
            </div>
          ))}
      </div>
    </div>
  );
}
