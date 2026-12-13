/**
 * readingStats — tracks active reading time, chapters per day, streaks, and goals.
 *
 * Persisted in localStorage (`ns.reader.stats.v1`).
 */

export interface DayReadingRecord {
  date: string; // YYYY-MM-DD
  seconds: number;
  chapters: number[]; // unique chapter keys "novelId:chapterIndex"
}

export interface ReadingStatsData {
  dailyGoalMinutes: number;
  totalSeconds: number;
  history: Record<string, DayReadingRecord>; // key: YYYY-MM-DD
  lastActiveDate: string | null;
}

export const READING_STATS_KEY = 'ns.reader.stats.v1';

export function getTodayKey(): string {
  const now = new Date();
  const year = now.getFullYear();
  const month = String(now.getMonth() + 1).padStart(2, '0');
  const day = String(now.getDate()).padStart(2, '0');
  return `${year}-${month}-${day}`;
}

export function loadReadingStats(): ReadingStatsData {
  try {
    const raw = window.localStorage.getItem(READING_STATS_KEY);
    if (!raw) return defaultStats();
    const parsed = JSON.parse(raw);
    return {
      dailyGoalMinutes: typeof parsed.dailyGoalMinutes === 'number' ? parsed.dailyGoalMinutes : 30,
      totalSeconds: typeof parsed.totalSeconds === 'number' ? parsed.totalSeconds : 0,
      history: typeof parsed.history === 'object' && parsed.history !== null ? parsed.history : {},
      lastActiveDate: typeof parsed.lastActiveDate === 'string' ? parsed.lastActiveDate : null,
    };
  } catch {
    return defaultStats();
  }
}

function defaultStats(): ReadingStatsData {
  return {
    dailyGoalMinutes: 30,
    totalSeconds: 0,
    history: {},
    lastActiveDate: null,
  };
}

export function saveReadingStats(stats: ReadingStatsData): void {
  try {
    window.localStorage.setItem(READING_STATS_KEY, JSON.stringify(stats));
  } catch {
    // Best-effort
  }
}

/**
 * Add active reading time for today.
 */
export function recordReadingSeconds(seconds: number): ReadingStatsData {
  if (seconds <= 0) return loadReadingStats();
  const stats = loadReadingStats();
  const today = getTodayKey();

  const dayRecord = stats.history[today] ?? { date: today, seconds: 0, chapters: [] };
  dayRecord.seconds += seconds;
  stats.history[today] = dayRecord;

  stats.totalSeconds += seconds;
  stats.lastActiveDate = today;

  saveReadingStats(stats);
  return stats;
}

/**
 * Record a chapter marked read or finished today.
 */
export function recordChapterCompleted(_novelId: number, chapterIndex: number): ReadingStatsData {
  const stats = loadReadingStats();
  const today = getTodayKey();

  const dayRecord = stats.history[today] ?? { date: today, seconds: 0, chapters: [] };
  if (!dayRecord.chapters.includes(chapterIndex)) {
    dayRecord.chapters.push(chapterIndex);
  }
  stats.history[today] = dayRecord;
  stats.lastActiveDate = today;

  saveReadingStats(stats);
  return stats;
}

/**
 * Calculate consecutive-day streak and longest all-time streak.
 */
export function calculateStreaks(history: Record<string, DayReadingRecord>): {
  currentStreak: number;
  longestStreak: number;
} {
  const activeDates = Object.entries(history)
    .filter(([, rec]) => rec.seconds >= 60 || rec.chapters.length > 0)
    .map(([date]) => date)
    .sort();

  if (activeDates.length === 0) return { currentStreak: 0, longestStreak: 0 };

  const activeSet = new Set(activeDates);
  let longestStreak = 0;
  let tempStreak = 0;

  // Find all streaks chronologically
  const parseDate = (dStr: string) => new Date(`${dStr}T00:00:00`);

  let prevDate: Date | null = null;
  for (const dStr of activeDates) {
    const cur = parseDate(dStr);
    if (prevDate === null) {
      tempStreak = 1;
    } else {
      const diffDays = Math.round((cur.getTime() - prevDate.getTime()) / (1000 * 60 * 60 * 24));
      if (diffDays === 1) {
        tempStreak++;
      } else if (diffDays > 1) {
        tempStreak = 1;
      }
    }
    prevDate = cur;
    if (tempStreak > longestStreak) longestStreak = tempStreak;
  }

  // Calculate current streak relative to today / yesterday
  let currentStreak = 0;
  const now = new Date();
  const checkDate = new Date(now.getFullYear(), now.getMonth(), now.getDate());

  // Check if today is active
  const todayStr = getTodayKey();
  let stepDate = checkDate;
  if (!activeSet.has(todayStr)) {
    // If today hasn't happened yet, check if yesterday was active to keep streak alive
    stepDate = new Date(checkDate.getTime() - 24 * 60 * 60 * 1000);
  }

  while (true) {
    const y = stepDate.getFullYear();
    const m = String(stepDate.getMonth() + 1).padStart(2, '0');
    const d = String(stepDate.getDate()).padStart(2, '0');
    const key = `${y}-${m}-${d}`;
    if (activeSet.has(key)) {
      currentStreak++;
      stepDate = new Date(stepDate.getTime() - 24 * 60 * 60 * 1000);
    } else {
      break;
    }
  }

  return {
    currentStreak,
    longestStreak: Math.max(longestStreak, currentStreak),
  };
}

export interface DayChartPoint {
  date: string;
  label: string;
  minutes: number;
  chapters: number;
}

export function getPastDaysData(history: Record<string, DayReadingRecord>, dayCount = 14): DayChartPoint[] {
  const points: DayChartPoint[] = [];
  const now = new Date();

  for (let i = dayCount - 1; i >= 0; i--) {
    const d = new Date(now.getTime() - i * 24 * 60 * 60 * 1000);
    const y = d.getFullYear();
    const m = String(d.getMonth() + 1).padStart(2, '0');
    const dayNum = String(d.getDate()).padStart(2, '0');
    const key = `${y}-${m}-${dayNum}`;

    const rec = history[key];
    const minutes = rec ? Math.round(rec.seconds / 60) : 0;
    const chapters = rec ? rec.chapters.length : 0;
    const weekday = d.toLocaleDateString(undefined, { weekday: 'short' });
    const label = `${weekday} ${d.getDate()}`;

    points.push({ date: key, label, minutes, chapters });
  }

  return points;
}
