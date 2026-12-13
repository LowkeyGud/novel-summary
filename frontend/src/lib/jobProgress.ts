/**
 * Queue-row progress counters.
 *
 * ``JobWithProgress.chapters_done`` counts SUMMARIZED chapters only. ORIGINAL
 * (scrape-only) jobs never summarize - their chapters end up summary SKIPPED -
 * so that counter stays 0 for the whole job, even after it is DONE. The
 * durable engine's work units are the right source for them: the runner marks
 * a scraped ORIGINAL chapter ``done`` (scraping IS the finished work), so
 * ``units_done``/``units_total`` move live during the scrape phase.
 *
 * Units are synced when the runner starts, so a freshly QUEUED job has none
 * yet; until then the range counters are the only numbers available. SUMMARY
 * and BOTH jobs keep the contract's summarized-chapter counter unchanged.
 */

import type { JobWithProgress } from '../../../contracts/entities';

export interface JobProgress {
  done: number;
  total: number;
  label: string;
}

export function jobProgress(job: JobWithProgress): JobProgress {
  const unitsTotal = job.units_total ?? 0;
  if (job.output_mode === 'ORIGINAL' && unitsTotal > 0) {
    const done = job.units_done ?? 0;
    return { done, total: unitsTotal, label: `${done} / ${unitsTotal} scraped` };
  }
  return {
    done: job.chapters_done,
    total: job.chapters_total,
    label: `${job.chapters_done} / ${job.chapters_total}`,
  };
}
