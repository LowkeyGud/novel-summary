/**
 * Mock novels — conforms to the frozen NovelWithProgress contract.
 * Counts line up with the generated chapter sets in mocks/chapters.ts.
 */

import type { NovelWithProgress } from '../../../contracts/entities';

export const mockNovels: NovelWithProgress[] = [
  {
    id: 1,
    title: 'The Eternal Ascendant',
    author: 'Xu Mingluo',
    source_url: 'https://www.webnovel.com/book/the-eternal-ascendant_26391802706138805',
    cover_path: null,
    language: 'en',
    created_at: '2026-09-30T14:05:00Z',
    updated_at: '2026-11-20T21:47:00Z',
    total_chapters: 120,
    summarized_chapters: 42,
    failed_chapters: 1,
  },
  {
    id: 2,
    title: 'Star Odyssey Redux',
    author: 'K. Astraeus',
    source_url: 'https://www.royalroad.com/fiction/51288/star-odyssey-redux',
    cover_path: null,
    language: 'en',
    created_at: '2026-11-18T10:22:00Z',
    updated_at: '2026-11-21T08:30:00Z',
    total_chapters: 85,
    summarized_chapters: 0,
    failed_chapters: 0,
  },
  {
    id: 3,
    title: 'Chronicles of the Nine Realms',
    author: 'Ashen Quill',
    source_url: 'https://novelbin.com/novel/chronicles-of-the-nine-realms',
    cover_path: null,
    language: 'en',
    created_at: '2026-08-12T19:40:00Z',
    updated_at: '2026-11-21T07:15:00Z',
    total_chapters: 240,
    summarized_chapters: 231,
    failed_chapters: 2,
  },
];
