/**
 * CatchUpPanel — (a) Stacked "Catch up" summaries of the last N chapters
 * (display only), (b) Aggregated Characters view with first-appearance jump,
 * and (c) Event timeline from <key_events>.
 */

import { useMemo, useState } from 'react';
import type { Chapter } from '../../../contracts/entities';

export interface CatchUpPanelProps {
  open: boolean;
  chapters: Chapter[];
  currentChapterIndex: number;
  onJumpToChapter: (chapterIndex: number) => void;
  onClose: () => void;
}

type PanelTab = 'catchup' | 'characters' | 'timeline';

function extractTag(text: string, tag: string): string[] {
  const re = new RegExp(`<${tag}>([\\s\\S]*?)</${tag}>`, 'gi');
  const out: string[] = [];
  let m: RegExpExecArray | null;
  while ((m = re.exec(text)) !== null) {
    out.push(m[1].trim());
  }
  return out;
}

export function CatchUpPanel({
  open,
  chapters,
  currentChapterIndex,
  onJumpToChapter,
  onClose,
}: CatchUpPanelProps) {
  const [tab, setTab] = useState<PanelTab>('catchup');
  const [count, setCount] = useState(5);

  const recentChapters = useMemo(() => {
    const idx = chapters.findIndex((c) => c.chapter_index === currentChapterIndex);
    const end = idx >= 0 ? idx + 1 : chapters.length;
    const start = Math.max(0, end - count);
    return chapters.slice(start, end).filter((c) => Boolean(c.summary_text));
  }, [chapters, currentChapterIndex, count]);

  const characters = useMemo(() => {
    const map = new Map<string, { name: string; firstChapter: number; count: number }>();
    for (const ch of chapters) {
      if (!ch.summary_text) continue;
      for (const block of extractTag(ch.summary_text, 'characters')) {
        for (const line of block.split(/\r?\n/)) {
          const name = line.replace(/^[-*•]\s*/, '').split(/[:—-]/)[0]?.trim();
          if (!name) continue;
          const existing = map.get(name.toLowerCase());
          if (existing) {
            existing.count += 1;
          } else {
            map.set(name.toLowerCase(), { name, firstChapter: ch.chapter_index, count: 1 });
          }
        }
      }
    }
    return Array.from(map.values()).sort((a, b) => a.firstChapter - b.firstChapter);
  }, [chapters]);

  const events = useMemo(() => {
    const list: Array<{ chapterIndex: number; title: string; text: string }> = [];
    for (const ch of chapters) {
      if (!ch.summary_text) continue;
      for (const block of extractTag(ch.summary_text, 'key_events')) {
        for (const line of block.split(/\r?\n/)) {
          const clean = line.replace(/^[-*•]\s*/, '').trim();
          if (clean) list.push({ chapterIndex: ch.chapter_index, title: ch.title ?? `Chapter ${ch.chapter_index}`, text: clean });
        }
      }
    }
    return list;
  }, [chapters]);

  if (!open) return null;

  return (
    <div className="reader-settings-panel" role="dialog" aria-label="Catch up & Story Codex">
      <header className="reader-settings-panel__head">
        <div className="reader-settings-panel__tabs" role="tablist">
          <button type="button" role="tab" aria-selected={tab === 'catchup'} className="reader-settings-panel__tab" onClick={() => setTab('catchup')}>
            Catch up
          </button>
          <button type="button" role="tab" aria-selected={tab === 'characters'} className="reader-settings-panel__tab" onClick={() => setTab('characters')}>
            Characters ({characters.length})
          </button>
          <button type="button" role="tab" aria-selected={tab === 'timeline'} className="reader-settings-panel__tab" onClick={() => setTab('timeline')}>
            Timeline ({events.length})
          </button>
        </div>
        <button type="button" className="reader-settings-panel__close" onClick={onClose} aria-label="Close">
          ×
        </button>
      </header>

      <div className="reader-settings-panel__body">
        {tab === 'catchup' && (
          <div>
            <label style={{ display: 'flex', justifyContent: 'space-between', marginBottom: '10px' }}>
              <span>Last {count} chapters</span>
              <input type="range" min={2} max={20} value={count} onChange={(e) => setCount(Number(e.target.value))} />
            </label>
            {recentChapters.length === 0 ? (
              <p style={{ color: 'var(--text-muted)' }}>No stored summaries in this range.</p>
            ) : (
              recentChapters.map((ch) => (
                <article key={ch.chapter_index} style={{ marginBottom: '12px', padding: '10px', border: '1px solid var(--border-subtle)', borderRadius: '8px', background: 'var(--surface-1)' }}>
                  <div style={{ display: 'flex', justifyContent: 'space-between', marginBottom: '4px' }}>
                    <strong>#{ch.chapter_index} {ch.title ?? ''}</strong>
                    <button type="button" className="reader-btn reader-btn--ghost" onClick={() => onJumpToChapter(ch.chapter_index)}>
                      Jump
                    </button>
                  </div>
                  <p style={{ margin: 0, fontSize: '0.9em', color: 'var(--text-secondary)', whiteSpace: 'pre-wrap' }}>{ch.summary_text}</p>
                </article>
              ))
            )}
          </div>
        )}

        {tab === 'characters' && (
          <div style={{ display: 'flex', flexDirection: 'column', gap: '8px' }}>
            {characters.length === 0 ? (
              <p style={{ color: 'var(--text-muted)' }}>No &lt;characters&gt; sections found in stored summaries.</p>
            ) : (
              characters.map((c) => (
                <div key={c.name} style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', padding: '8px', border: '1px solid var(--border-subtle)', borderRadius: '6px' }}>
                  <div>
                    <strong>{c.name}</strong>
                    <div style={{ fontSize: '12px', color: 'var(--text-muted)' }}>First seen: Ch. {c.firstChapter} · {c.count} mentions</div>
                  </div>
                  <button type="button" className="reader-btn reader-btn--ghost" onClick={() => onJumpToChapter(c.firstChapter)}>
                    Go to Ch. {c.firstChapter}
                  </button>
                </div>
              ))
            )}
          </div>
        )}

        {tab === 'timeline' && (
          <div style={{ display: 'flex', flexDirection: 'column', gap: '8px' }}>
            {events.length === 0 ? (
              <p style={{ color: 'var(--text-muted)' }}>No &lt;key_events&gt; sections found in stored summaries.</p>
            ) : (
              events.map((ev, i) => (
                <div key={i} style={{ padding: '8px', borderLeft: '3px solid var(--accent)', background: 'var(--surface-1)', borderRadius: '4px' }}>
                  <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: '12px', color: 'var(--text-muted)' }}>
                    <span>Ch. {ev.chapterIndex}</span>
                    <button type="button" className="reader-btn reader-btn--ghost" onClick={() => onJumpToChapter(ev.chapterIndex)}>
                      Jump
                    </button>
                  </div>
                  <div>{ev.text}</div>
                </div>
              ))
            )}
          </div>
        )}
      </div>
    </div>
  );
}
