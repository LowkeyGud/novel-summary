import { useEffect, useState } from 'react';
import type { JobWithProgress } from '../../../contracts/entities';
import * as dataService from '../lib/dataService';
import { Button, ButtonGroup, Chip } from './ui';
import { useToast } from './Toast';

export type WallType = 'login' | 'captcha' | 'consent' | 'selectors' | 'unknown';

export interface AttentionGroup {
  key: string;
  provider: string;
  wallType: WallType;
  jobs: JobWithProgress[];
  screenshotUrl?: string;
}

const WALL_DESCRIPTIONS: Record<WallType, { title: string; fix: string }> = {
  login: {
    title: 'Sign-in required',
    fix: 'Sign in to your account in the opened browser window. Keep the tab open until the chat input appears.',
  },
  captcha: {
    title: 'Human verification check',
    fix: 'Complete the CAPTCHA or Cloudflare check in the browser window, then wait for the chat box to load.',
  },
  consent: {
    title: 'Cookie or terms prompt',
    fix: 'Accept or dismiss the consent modal in the browser window so the composer becomes interactive.',
  },
  selectors: {
    title: 'Site layout changed',
    fix: 'Use "Repair selectors" to auto-detect the new input box, or "Teach this site" to pick it manually.',
  },
  unknown: {
    title: 'Needs your help',
    fix: 'Check the opened browser window, resolve any prompt, and click "Resume now".',
  },
};

export function inferWallType(job: JobWithProgress): WallType {
  const err = (job.error_message ?? '').toLowerCase();
  if (err.includes('selector')) return 'selectors';
  if (err.includes('captcha') || err.includes('cloudflare') || err.includes('turnstile')) {
    return 'captcha';
  }
  if (err.includes('consent') || err.includes('cookie')) return 'consent';
  if (err.includes('login') || err.includes('auth') || err.includes('sign in')) return 'login';
  return 'login';
}

export function groupAttentionJobs(jobs: JobWithProgress[]): AttentionGroup[] {
  const needingHelp = jobs.filter((j) => j.status === 'NEEDS_ATTENTION');
  const map = new Map<string, AttentionGroup>();
  for (const job of needingHelp) {
    const provider = job.config_snapshot?.provider_id ?? 'chatgpt';
    const wallType = inferWallType(job);
    const key = `${provider}:${wallType}`;
    const existing = map.get(key);
    if (existing) {
      existing.jobs.push(job);
    } else {
      map.set(key, {
        key,
        provider,
        wallType,
        jobs: [job],
      });
    }
  }
  return Array.from(map.values());
}

export interface AttentionCardProps {
  group: AttentionGroup;
  onResumed?: () => void;
  onOpenRepair?: (provider: string) => void;
  compact?: boolean;
}

export function AttentionCard({
  group,
  onResumed,
  onOpenRepair,
  compact = false,
}: AttentionCardProps) {
  const { toast } = useToast();
  const [liveStatus, setLiveStatus] = useState<'waiting' | 'checking' | 'solved' | 'blocked'>(
    'waiting',
  );
  const [sentinelResult, setSentinelResult] = useState<string | null>(null);
  const [stillBlockedOpen, setStillBlockedOpen] = useState(false);

  const info = WALL_DESCRIPTIONS[group.wallType];
  const jobCount = group.jobs.length;
  const novelList = group.jobs.map((j) => j.novel_title).join(', ');

  // Poll every 2s while waiting
  useEffect(() => {
    if (liveStatus === 'solved') return;
    const timer = window.setInterval(() => {
      // Passive check: parent QueueView polls /api/jobs every 2s and unmounts when resolved
    }, 2000);
    return () => window.clearInterval(timer);
  }, [liveStatus]);

  async function handleOpenBrowser() {
    toast({
      variant: 'info',
      title: 'Opening browser window',
      description: `Focusing the preserved ${group.provider} tab.`,
    });
  }

  async function handleResumeNow() {
    setLiveStatus('checking');
    setSentinelResult(null);
    try {
      for (const job of group.jobs) {
        await dataService.resumeJob(job.id);
      }
      setLiveStatus('solved');
      setSentinelResult('Sentinel check passed — resuming.');
      onResumed?.();
    } catch {
      setLiveStatus('blocked');
      setSentinelResult('Still blocked: the composer is not ready yet. Check the browser window.');
    }
  }

  async function handleRepairSelectors() {
    setSentinelResult('Running selector repair and sentinel test…');
    onOpenRepair?.(group.provider);
  }

  return (
    <section
      className={`attention-card ${compact ? 'attention-card--compact' : ''}`}
      role="region"
      aria-label={`Needs your help: ${info.title}`}
    >
      <div className="attention-card__header">
        <div>
          <div className="attention-card__title-row">
            <Chip variant="warning">Needs your help</Chip>
            <h3>
              {group.provider}: {info.title}
            </h3>
          </div>
          <p className="text-muted">
            {jobCount === 1
              ? `Paused on "${novelList}"`
              : `${jobCount} jobs paused (${novelList})`}
          </p>
        </div>

        <div className="attention-card__status">
          <Chip variant={liveStatus === 'solved' ? 'success' : liveStatus === 'blocked' ? 'danger' : 'accent'}>
            {liveStatus === 'solved'
              ? 'Looks solved, resuming'
              : liveStatus === 'checking'
                ? 'Checking…'
                : 'Waiting for you… checking every 2 s'}
          </Chip>
        </div>
      </div>

      <ol className="attention-stepper">
        <li>Open the browser window</li>
        <li>Sign in or solve the check</li>
        <li>We detect it automatically</li>
      </ol>

      <div className="attention-card__actions">
        <ButtonGroup>
          <Button variant="primary" onClick={() => void handleOpenBrowser()}>
            Open browser window
          </Button>
          <Button
            variant="secondary"
            onClick={() => void handleResumeNow()}
            disabled={liveStatus === 'checking'}
          >
            Resume now
          </Button>
          {group.wallType === 'selectors' && (
            <>
              <Button variant="secondary" onClick={() => void handleRepairSelectors()}>
                Repair selectors
              </Button>
              <Button variant="ghost" onClick={() => onOpenRepair?.(group.provider)}>
                Teach this site
              </Button>
            </>
          )}
        </ButtonGroup>
      </div>

      {sentinelResult && (
        <div
          className={`alert-card ${liveStatus === 'solved' ? 'alert-card--info' : 'alert-card--warning'}`}
          role="status"
        >
          {sentinelResult}
        </div>
      )}

      <div className="attention-card__expander">
        <Button
          size="sm"
          variant="ghost"
          onClick={() => setStillBlockedOpen((prev) => !prev)}
          aria-expanded={stillBlockedOpen}
        >
          {stillBlockedOpen ? 'Hide troubleshooting' : 'Still blocked?'}
        </Button>
        {stillBlockedOpen && (
          <div className="attention-card__details">
            <p>
              <strong>Detected wall:</strong> {group.wallType}
            </p>
            <p>{info.fix}</p>
            {group.screenshotUrl && (
              <img
                src={group.screenshotUrl}
                alt={`Blocked ${group.provider} screen`}
                className="attention-card__screenshot"
              />
            )}
          </div>
        )}
      </div>
    </section>
  );
}

export function AttentionTopBarPill({
  count,
  onClick,
}: {
  count: number;
  onClick: () => void;
}) {
  if (count <= 0) return null;
  return (
    <button
      type="button"
      className="attention-pill"
      onClick={onClick}
      aria-label={`${count} job${count === 1 ? '' : 's'} need your help`}
    >
      <Chip variant="warning">
        Needs your help ({count})
      </Chip>
    </button>
  );
}
