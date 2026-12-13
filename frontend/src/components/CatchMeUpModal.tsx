import type { Chapter } from '../../../contracts/entities';
import { Button, Card, Chip, EmptyState } from './ui';

export interface CatchMeUpModalProps {
  open: boolean;
  chapters: Chapter[];
  onClose: () => void;
  onMarkPreviousRead?: () => void;
}

export function CatchMeUpModal({
  open,
  chapters,
  onClose,
  onMarkPreviousRead,
}: CatchMeUpModalProps) {
  if (!open) return null;

  const summarized = chapters.filter((c) => Boolean(c.summary_text));

  return (
    <Card>
      <div className="detail__panel-head">
        <h3>Catch me up</h3>
        <Button size="sm" variant="ghost" onClick={onClose}>
          Close
        </Button>
      </div>
      <div className="detail__catchup-actions">
        <p className="detail__muted-hint">
          Stacked view of stored summaries (display only, no AI).
        </p>
        {onMarkPreviousRead && (
          <Button size="sm" variant="secondary" onClick={onMarkPreviousRead}>
            Mark earlier chapters read
          </Button>
        )}
      </div>
      {summarized.length === 0 ? (
        <EmptyState
          title="No stored summaries yet"
          description="Summarize chapters first to build a catch-up digest."
        />
      ) : (
        <div className="detail__catchup-list">
          {summarized.slice(-15).map((ch) => (
            <Card key={ch.id}>
              <div className="detail__catchup-item-head">
                <strong>
                  Ch. {ch.chapter_index}
                  {ch.title ? `: ${ch.title}` : ''}
                </strong>
                {ch.is_starred && <Chip variant="accent">Starred</Chip>}
              </div>
              <p className="detail__catchup-text">{ch.summary_text}</p>
            </Card>
          ))}
        </div>
      )}
    </Card>
  );
}
