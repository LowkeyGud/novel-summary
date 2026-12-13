import type { LibraryUpdateEntry } from '../../../contracts/entities';
import { Button, Card, Chip, EmptyState, Skeleton } from './ui';

export interface LibraryUpdatesPanelProps {
  updates?: LibraryUpdateEntry[];
  isLoading: boolean;
  onOpenNovel: (novelId: number) => void;
  onSummarizeNew?: (novelId: number) => void;
}

export function LibraryUpdatesPanel({
  updates,
  isLoading,
  onOpenNovel,
  onSummarizeNew,
}: LibraryUpdatesPanelProps) {
  if (isLoading) {
    return (
      <Card>
        <Skeleton height="1.25rem" width="30%" />
        <Skeleton height="3rem" />
      </Card>
    );
  }

  if (!updates || updates.length === 0) {
    return (
      <EmptyState
        title="All caught up"
        description="No novels have unread or unsummarized chapters."
      />
    );
  }

  return (
    <div className="detail__updates-list">
      {updates.map((u) => (
        <Card key={u.novel_id}>
          <div className="detail__updates-row">
            <div>
              <strong>{u.title}</strong>
              <div className="detail__muted-hint">
                {u.unread_chapters} unread · {u.unsummarized_chapters} unsummarized ·{' '}
                {u.total_chapters} total
              </div>
            </div>
            <div className="detail__action-row">
              {u.unsummarized_chapters > 0 && onSummarizeNew && (
                <Button size="sm" variant="primary" onClick={() => onSummarizeNew(u.novel_id)}>
                  Summarize new
                </Button>
              )}
              <Button size="sm" variant="secondary" onClick={() => onOpenNovel(u.novel_id)}>
                Open
              </Button>
              <Chip variant="accent">+{u.unread_chapters}</Chip>
            </div>
          </div>
        </Card>
      ))}
    </div>
  );
}
