/**
 * Mock summaries.
 *
 * `mockSummaries` holds a few hand-written, beautifully rendered summaries
 * served verbatim by dataService.getSummary. Chapters marked SUMMARIZED that
 * have no hand-written entry fall back to `fallbackSummaryText` (deterministic
 * per chapter) so the reader panel always has plausible prose to show.
 */

import type { Chapter, SummaryResponse } from '../../../contracts/entities';

/** Shape matches SummaryResponse exactly. */
export const mockSummaries: SummaryResponse[] = [
  {
    novel_id: 1,
    chapter_index: 12,
    title: 'The Three Seals on the Inner Gate',
    summary_text:
      'Meditating on the thirteenth step of the Cloudsoar Stair, Wei Lan discovers that the Inner Gate does not open outward but inward — each of its three seals answers not to strength but to a confession of want. The first seal dissolves when she admits she climbed for vindication rather than truth; the second holds, and its resistance maps the exact shape of her oldest grief. Meanwhile Elder Shao quietly reorders the sect\u2019s lantern rotation, a bureaucratic sentence that reads as mercy and lands like a threat. The chapter closes with the gate humming beneath her palm, patient as a debt, and Wei Lan choosing — deliberately, unglamorously — to sit down and wait for morning.',
    summary_html: null,
    summarized_at: '2026-10-16T21:12:00Z',
  },
  {
    novel_id: 1,
    chapter_index: 42,
    title: 'The Ninth Draft of the Wind',
    summary_text:
      'Nine times the Patriarch of the Hollow Mist has rewritten the treaty between the wind and the loess, and nine times the wind has refused to sign. Wei Lan, sent as the sect\u2019s least expendable scribe, notices that every rejected draft fails at the same clause — the one promising the wind a name. What follows is a quiet, devastating negotiation scene in which the real currency is memory: the wind remembers every farmer who cursed it, every child who flew a kite, and it wants the treaty to say so. By the last page Wei Lan has smuggled the clause back in, in her own hand, and the mountain\u2019s flagpoles all lean south at once.',
    summary_html: null,
    summarized_at: '2026-11-08T19:40:00Z',
  },
  {
    novel_id: 3,
    chapter_index: 200,
    title: 'A Concord of Small Gods',
    summary_text:
      'The war of the Nine Realms pauses, absurdly, for paperwork: to cross the Ashen Bridge an army must be blessed by every small god whose name appears on its banners, and the banners have accumulated two hundred chapters of typography. Maren Qiu spends the chapter interviewing minor deities — a god of unclaimed umbrellas, a god of the second-to-last step — and discovers they remember the war differently than the kings do, in lost luggage and spared villages rather than in territory. The concord she drafts is less a treaty than a shared apology, and the chapter\u2019s last line, quietly, gives the bridge itself a vote.',
    // Rich capture demo (mock mode): shows the reader's rich-HTML rendering.
    summary_html:
      '<p>The war of the Nine Realms pauses, absurdly, for <strong>paperwork</strong>: to cross the Ashen Bridge an army must be blessed by every small god whose name appears on its banners.</p>\n<h3>The small gods interviewed</h3>\n<ul>\n<li>a god of <em>unclaimed umbrellas</em></li>\n<li>a god of the <strong>second-to-last step</strong></li>\n<li>a god of lost luggage</li>\n</ul>\n<p>Maren Qiu discovers they remember the war differently than the kings do — <strong>in lost luggage and spared villages</strong> rather than in territory. The concord she drafts is less a treaty than a shared apology.</p>\n<blockquote><p>The chapter\u2019s last line, quietly, gives the bridge itself a vote.</p></blockquote>',
    summarized_at: '2026-11-15T08:05:00Z',
  },
];

export function findMockSummary(novelId: number, chapterIndex: number): SummaryResponse | undefined {
  return mockSummaries.find(
    (s) => s.novel_id === novelId && s.chapter_index === chapterIndex,
  );
}

/* ---------------------------------------------------------------------------
 * Deterministic fallback prose for SUMMARIZED chapters without a hand-written
 * entry, so every summarized chapter in the mock set can be "read".
 * ------------------------------------------------------------------------- */

const FALLBACK_BEATS: Array<(title: string) => string> = [
  (title) =>
    `"${title}" turns on a single mistake made early and paid for late: an ally is trusted a beat too long, and the cost arrives during a storm that strips every character down to what they actually believe. The midpoint reversal lands cleanly — the thing everyone was chasing turns out to be a warning left by someone who chased it first. What stays with the reader is not the cliffhanger but the small mercy shown to a rival on the way out.`,
  (title) =>
    `In "${title}", the protagonist trades safety for information and immediately understands the price: the price was never danger, it was company. A long overdue confrontation with a mentor-figure reframes the last dozen chapters — not a betrayal, but a slow, reasonable disagreement about what deserves to be protected. The final scene is almost domestic: tea, silence, and a map redrawn in real time while both parties pretend it is not a surrender.`,
  (title) =>
    `"${title}" is a chapter of endings pretending to be middles: the siege lifts, the debt comes due, and the quiet character everyone underestimated is revealed to have been keeping score the whole time. The prose slows down for two interlaced memories that explain, without excusing, the antagonist's final choice. By the last paragraph the price of victory is explicit, itemized, and paid — and one small, ordinary kindness survives it, which is the chapter's whole point.`,
];

export function fallbackSummaryText(chapter: Chapter): string {
  const title = chapter.title ?? `chapter ${chapter.chapter_index}`;
  const beat = FALLBACK_BEATS[chapter.chapter_index % FALLBACK_BEATS.length];
  const words = chapter.word_count ? ` (~${chapter.word_count.toLocaleString('en-US')} words)` : '';
  return `${beat(title)}${words}`;
}
