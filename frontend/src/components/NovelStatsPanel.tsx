import type { ReadingSession } from '../../../contracts/entities';
import { Card, EmptyState, Skeleton } from './ui';

export interface NovelStatsPanelProps {
  sessions?: ReadingSession[];
  isLoading: boolean;
}

export function NovelStatsPanel({ sessions, isLoading }: NovelStatsPanelProps) {
  if (isLoading) {
    return (
      <Card>
        <Skeleton height="1.25rem" width="35%" />
        <Skeleton height="4rem" />
      </Card>
    );
  }

  if (!sessions || sessions.length === 0) {
    return (
      <EmptyState
        title="No reading sessions yet"
        description="Open a chapter to start tracking reading speed, time per chapter, and streaks."
      />
    );
  }

  const totalSeconds = sessions.reduce((acc, s) => acc + s.duration_seconds, 0);
  const totalWords = sessions.reduce((acc, s) => acc + s.words_read, 0);
  const wpm = totalSeconds > 0 ? Math.round((totalWords / totalSeconds) * 60) : 0;
  const avgSec = Math.round(totalSeconds / sessions.length);

  return (
    <Card>
      <div className="detail__stats-grid">
        <div>
          <div className="detail__stat-value">{wpm}</div>
          <div className="detail__stat-label">Words / min</div>
        </div>
        <div>
          <div className="detail__stat-value">{avgSec}s</div>
          <div className="detail__stat-label">Avg / session</div>
        </div>
        <div>
          <div className="detail__stat-value">{sessions.length}</div>
          <div className="detail__stat-label">Sessions</div>
        </div>
      </div>
    </Card>
  );
}
