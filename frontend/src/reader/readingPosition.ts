export interface CanonicalPosition {
  chapterId: number;
  paragraphIdx: number;
  charOffset: number;
  fraction: number;
  sourcePane: 'summary' | 'original';
  ts: number;
}

const CANONICAL_POS_KEY = 'ns.reader.canonical-pos.v1';

export function mapPositionToPane(
  canonical: CanonicalPosition,
  targetPane: 'summary' | 'original',
  sourceParagraphCount: number,
  targetParagraphCount: number,
): { paragraphIdx: number; fraction: number } {
  const clampedFraction = Math.max(0, Math.min(1, canonical.fraction));
  if (canonical.sourcePane === targetPane) {
    return {
      paragraphIdx: Math.max(0, canonical.paragraphIdx),
      fraction: clampedFraction,
    };
  }
  if (sourceParagraphCount > 1 && targetParagraphCount > 1) {
    const ratio = canonical.paragraphIdx / (sourceParagraphCount - 1);
    const mappedIdx = Math.round(ratio * (targetParagraphCount - 1));
    return {
      paragraphIdx: Math.max(0, Math.min(targetParagraphCount - 1, mappedIdx)),
      fraction: clampedFraction,
    };
  }
  const fallbackIdx =
    targetParagraphCount > 1
      ? Math.round(clampedFraction * (targetParagraphCount - 1))
      : 0;
  return {
    paragraphIdx: Math.max(0, fallbackIdx),
    fraction: clampedFraction,
  };
}

export function loadCanonicalPosition(
  novelId: number,
  chapterIndex: number,
): CanonicalPosition | null {
  try {
    const raw = window.localStorage.getItem(CANONICAL_POS_KEY);
    if (!raw) return null;
    const map = JSON.parse(raw) as Record<string, CanonicalPosition>;
    return map[`${novelId}:${chapterIndex}`] ?? null;
  } catch {
    return null;
  }
}

export function saveCanonicalPosition(
  novelId: number,
  chapterIndex: number,
  pos: CanonicalPosition,
): void {
  try {
    const raw = window.localStorage.getItem(CANONICAL_POS_KEY);
    const map: Record<string, CanonicalPosition> = raw ? JSON.parse(raw) : {};
    map[`${novelId}:${chapterIndex}`] = pos;
    window.localStorage.setItem(CANONICAL_POS_KEY, JSON.stringify(map));
  } catch {
    // ignore storage quota errors
  }
}
