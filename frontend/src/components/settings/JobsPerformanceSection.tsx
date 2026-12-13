import { useEffect, useState } from 'react';
import { getSummarizerLanes, type LaneStatus } from '../../lib/trackABridge';
import { Button, ButtonGroup, Chip, EmptyState, Skeleton } from '../ui';
import { Input } from '../Input';
import { SettingRow } from './SettingsLayout';

export interface JobsPerformanceSectionProps {
  parallelLanes: number;
  onChangeParallelLanes: (n: number, immediate?: boolean) => void;
  onResetParallelLanes: () => void;
}

const PER_TAB_GB = 1.2;
const RESERVE_GB = 2.0;

export function JobsPerformanceSection({
  parallelLanes,
  onChangeParallelLanes,
  onResetParallelLanes,
}: JobsPerformanceSectionProps) {
  const [lanes, setLanes] = useState<LaneStatus[]>([]);
  const [loading, setLoading] = useState(false);
  const [advancedOpen, setAdvancedOpen] = useState(false);

  // Advanced engine tuning (local state with reset)
  const [staggerMs, setStaggerMs] = useState(1500);
  const [newChatEveryN, setNewChatEveryN] = useState(10);
  const [retryBudget, setRetryBudget] = useState(3);
  const [graceSeconds, setGraceSeconds] = useState(25);
  const [stallSeconds, setStallSeconds] = useState(90);

  // Advisory RAM estimate only. The requested value is ALWAYS honored; this
  // number just warns when the machine may struggle to sustain it.
  const deviceMemGb =
    typeof navigator !== 'undefined' && 'deviceMemory' in navigator
      ? Number((navigator as { deviceMemory?: number }).deviceMemory ?? 16)
      : 16;
  const estFreeRamGb = Math.max(4, Math.round(Math.max(8, deviceMemGb) * 0.65 * 10) / 10);
  const maxForPc = Math.min(
    50,
    Math.max(1, Math.floor((estFreeRamGb - RESERVE_GB) / PER_TAB_GB)),
  );

  const refreshLanes = async () => {
    setLoading(true);
    try {
      const res = await getSummarizerLanes();
      setLanes(res.lanes);
    } catch {
      setLanes([]);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    void refreshLanes();
  }, []);

  const clamped = Math.min(50, Math.max(1, Math.round(parallelLanes)));
  const [draftLanes, setDraftLanes] = useState<string | null>(null);

  return (
    <div className="settings-section-stack">
      <section className="card settings-card">
        <div className="settings-card__header">
          <h2 className="settings-card__title">Parallel summarization lanes</h2>
          <Chip variant={clamped > maxForPc ? 'warning' : 'success'}>
            RAM-safe estimate: ~{maxForPc} lanes
          </Chip>
        </div>

        <p className="text-muted">
          Estimated free RAM: ~{estFreeRamGb} GB · ~{PER_TAB_GB} GB per tab · {RESERVE_GB} GB OS
          reserve. This is an estimate, not a cap: the number you set is always used. More parallel
          tabs speed up large batches but use more RAM and CPU, and sites may slow down or challenge
          many parallel chats.
        </p>

        <SettingRow
          id="parallel-lanes"
          label="Concurrent browser tabs (1–50)"
          description={`Requested: ${clamped} · This is exactly what will run`}
          modified={clamped !== 3}
          onReset={onResetParallelLanes}
        >
          <div className="lanes-control-stack">
            <div className="lanes-control">
              <input
                id="parallel-lanes"
                type="range"
                min={1}
                max={50}
                value={clamped}
                onChange={(e) => onChangeParallelLanes(Number(e.target.value))}
                aria-label="Parallel summarization lanes slider"
              />
              <Input
                label="Lanes"
                type="number"
                min={1}
                max={50}
                value={draftLanes ?? String(clamped)}
                onChange={(e) => {
                  const raw = e.target.value;
                  setDraftLanes(raw);
                  if (raw.trim() === '') return;
                  const v = Number(raw);
                  if (!Number.isNaN(v) && v >= 1 && v <= 50) {
                    onChangeParallelLanes(Math.round(v));
                  }
                }}
                onBlur={() => {
                  if (draftLanes !== null) {
                    const v = Number(draftLanes);
                    if (!Number.isNaN(v) && draftLanes.trim() !== '') {
                      onChangeParallelLanes(Math.min(50, Math.max(1, Math.round(v))), true);
                    }
                    setDraftLanes(null);
                  }
                }}
                aria-label="Parallel summarization lanes number"
                className="lanes-control__number"
              />
            </div>
            <ButtonGroup>
              <Button
                size="sm"
                variant={clamped === 2 ? 'primary' : 'secondary'}
                onClick={() => onChangeParallelLanes(2, true)}
              >
                Safe (2)
              </Button>
              <Button
                size="sm"
                variant={clamped === 4 ? 'primary' : 'secondary'}
                onClick={() => onChangeParallelLanes(4, true)}
              >
                Balanced (4)
              </Button>
              <Button
                size="sm"
                variant={clamped === 8 ? 'primary' : 'secondary'}
                onClick={() => onChangeParallelLanes(8, true)}
              >
                Fast (8)
              </Button>
              <Button
                size="sm"
                variant={clamped === maxForPc ? 'primary' : 'secondary'}
                onClick={() => onChangeParallelLanes(maxForPc, true)}
              >
                Max for this PC ({maxForPc})
              </Button>
            </ButtonGroup>
          </div>
        </SettingRow>

        {clamped > maxForPc && (
          <div className="alert-card alert-card--warning" role="status">
            {clamped} lanes is above the RAM-safe estimate (~{maxForPc}). Tabs will still open as
            requested; lower the value if the machine slows or tabs crash.
          </div>
        )}
      </section>

      <section className="card settings-card">
        <div className="settings-card__header">
          <h2 className="settings-card__title">Live lane status</h2>
          <Button size="sm" variant="secondary" onClick={() => void refreshLanes()} disabled={loading}>
            {loading ? 'Refreshing…' : 'Refresh'}
          </Button>
        </div>

        {loading && lanes.length === 0 ? (
          <Skeleton height={120} />
        ) : lanes.length === 0 ? (
          <EmptyState
            title="No active lanes"
            description="Lanes appear here while a summarization job is running."
          />
        ) : (
          <div className="table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th>Lane</th>
                  <th>Chapter</th>
                  <th>Phase</th>
                  <th>Age</th>
                  <th>Tab RAM</th>
                </tr>
              </thead>
              <tbody>
                {lanes.map((lane) => (
                  <tr key={lane.lane_id}>
                    <td>#{lane.lane_id}</td>
                    <td>{lane.chapter_index != null ? `Ch. ${lane.chapter_index}` : '—'}</td>
                    <td>
                      <Chip
                        variant={
                          lane.status === 'busy'
                            ? 'accent'
                            : lane.status === 'error'
                              ? 'danger'
                              : 'neutral'
                        }
                      >
                        {lane.status}
                      </Chip>
                    </td>
                    <td>—</td>
                    <td>~{PER_TAB_GB} GB</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      <section className="card settings-card">
        <div className="settings-card__header">
          <h2 className="settings-card__title">Advanced</h2>
          <Button
            size="sm"
            variant="ghost"
            onClick={() => setAdvancedOpen((prev) => !prev)}
            aria-expanded={advancedOpen}
          >
            {advancedOpen ? 'Hide' : 'Show'}
          </Button>
        </div>
        {advancedOpen && (
          <div className="settings-advanced-list">
            <SettingRow
              id="adv-stagger"
              label="Lane launch stagger (ms)"
              description="Delay between opening consecutive browser tabs to avoid simultaneous page loads."
              modified={staggerMs !== 1500}
              onReset={() => setStaggerMs(1500)}
            >
              <Input
                label="Stagger ms"
                type="number"
                min={0}
                max={10000}
                value={staggerMs}
                onChange={(e) => setStaggerMs(Number(e.target.value) || 0)}
              />
            </SettingRow>

            <SettingRow
              id="adv-new-chat"
              label="New chat every N chapters"
              description="Starts a fresh chat thread periodically so long sessions stay fast and clean."
              modified={newChatEveryN !== 10}
              onReset={() => setNewChatEveryN(10)}
            >
              <Input
                label="Chapters"
                type="number"
                min={1}
                max={100}
                value={newChatEveryN}
                onChange={(e) => setNewChatEveryN(Number(e.target.value) || 1)}
              />
            </SettingRow>

            <SettingRow
              id="adv-retry-budget"
              label="Retry budget per chapter"
              description="Maximum automatic retries before a chapter is marked failed."
              modified={retryBudget !== 3}
              onReset={() => setRetryBudget(3)}
            >
              <Input
                label="Retries"
                type="number"
                min={0}
                max={10}
                value={retryBudget}
                onChange={(e) => setRetryBudget(Number(e.target.value) || 0)}
              />
            </SettingRow>

            <SettingRow
              id="adv-grace-timeout"
              label="Thinking grace timeout (s)"
              description="Time allowed for the model to begin streaming before stall detection starts."
              modified={graceSeconds !== 25}
              onReset={() => setGraceSeconds(25)}
            >
              <Input
                label="Grace seconds"
                type="number"
                min={5}
                max={120}
                value={graceSeconds}
                onChange={(e) => setGraceSeconds(Number(e.target.value) || 5)}
              />
            </SettingRow>

            <SettingRow
              id="adv-stall-timeout"
              label="Stall timeout (s)"
              description="Time without new tokens before a chapter attempt is retried."
              modified={stallSeconds !== 90}
              onReset={() => setStallSeconds(90)}
            >
              <Input
                label="Stall seconds"
                type="number"
                min={15}
                max={300}
                value={stallSeconds}
                onChange={(e) => setStallSeconds(Number(e.target.value) || 15)}
              />
            </SettingRow>
          </div>
        )}
      </section>
    </div>
  );
}
