import type { NovelHealthReport } from '../../../contracts/entities';
import { Button, Card, Chip, EmptyState, Skeleton } from './ui';

export interface NovelHealthPanelProps {
  report?: NovelHealthReport;
  isLoading: boolean;
  onRescrapeChapters?: (chapterIds: number[]) => void;
}

export function NovelHealthPanel({
  report,
  isLoading,
  onRescrapeChapters,
}: NovelHealthPanelProps) {
  if (isLoading) {
    return (
      <Card>
        <Skeleton height="1.25rem" width="40%" />
        <Skeleton height="3rem" />
      </Card>
    );
  }

  if (!report) {
    return (
      <EmptyState
        title="Health check unavailable"
        description="Unable to load chapter health diagnostics."
      />
    );
  }

  const totalIssues =
    report.missing_numbers.length +
    report.duplicate_titles.length +
    report.short_chapters.length +
    report.quality_flagged.length;

  if (totalIssues === 0) {
    return (
      <Card>
        <div className="detail__health-ok">
          <Chip variant="success">Healthy</Chip>
          <span>No missing chapter numbers, duplicate titles, or short chapters detected.</span>
        </div>
      </Card>
    );
  }

  const rescrapeIds = Array.from(
    new Set([
      ...report.short_chapters.map((i) => i.chapter_id),
      ...report.quality_flagged.map((i) => i.chapter_id),
    ]),
  );

  return (
    <Card>
      <div className="detail__health-header">
        <Chip variant="warning">{totalIssues} issues</Chip>
        {rescrapeIds.length > 0 && onRescrapeChapters && (
          <Button
            size="sm"
            variant="secondary"
            onClick={() => onRescrapeChapters(rescrapeIds)}
          >
            Re-scrape {rescrapeIds.length} flagged
          </Button>
        )}
      </div>
      <div className="detail__health-list">
        {report.missing_numbers.length > 0 && (
          <div className="detail__health-row">
            <strong>Missing numbers:</strong>{' '}
            <span>{report.missing_numbers.slice(0, 12).join(', ')}</span>
            {report.missing_numbers.length > 12 && (
              <span> (+{report.missing_numbers.length - 12} more)</span>
            )}
          </div>
        )}
        {report.duplicate_titles.map((d) => (
          <div key={`dup-${d.chapter_id}`} className="detail__health-row">
            <strong>Ch. {d.chapter_index}:</strong> {d.title} — <span>{d.reason}</span>
          </div>
        ))}
        {report.short_chapters.map((s) => (
          <div key={`short-${s.chapter_id}`} className="detail__health-row">
            <strong>Ch. {s.chapter_index}:</strong> {s.title ?? 'Untitled'} —{' '}
            <span>{s.reason}</span>
          </div>
        ))}
        {report.quality_flagged.map((q) => (
          <div key={`qual-${q.chapter_id}`} className="detail__health-row">
            <strong>Ch. {q.chapter_index}:</strong> {q.reason}
          </div>
        ))}
      </div>
    </Card>
  );
}
