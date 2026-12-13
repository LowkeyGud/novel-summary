/**
 * ReadingStatsDialog — modal displaying reading time, chapters per day, streaks,
 * daily goal, and local SVG chart.
 */

import { useState } from 'react';
import {
  calculateStreaks,
  getPastDaysData,
  loadReadingStats,
  saveReadingStats,
  type ReadingStatsData,
} from './readingStats';

export interface ReadingStatsDialogProps {
  open: boolean;
  onClose: () => void;
}

export function ReadingStatsDialog({ open, onClose }: ReadingStatsDialogProps) {
  const [stats, setStats] = useState<ReadingStatsData>(loadReadingStats);
  const [daysCount, setDaysCount] = useState<7 | 14 | 30>(14);

  if (!open) return null;

  const streaks = calculateStreaks(stats.history);
  const chartData = getPastDaysData(stats.history, daysCount);
  const maxMinutes = Math.max(stats.dailyGoalMinutes, ...chartData.map((d) => d.minutes), 10);

  const totalHours = (stats.totalSeconds / 3600).toFixed(1);
  const todayMinutes = chartData[chartData.length - 1]?.minutes ?? 0;
  const todayChapters = chartData[chartData.length - 1]?.chapters ?? 0;
  const goalPercent = Math.min(100, Math.round((todayMinutes / stats.dailyGoalMinutes) * 100));

  function updateGoal(newGoal: number) {
    const updated = { ...stats, dailyGoalMinutes: newGoal };
    setStats(updated);
    saveReadingStats(updated);
  }

  return (
    <div className="reader-dialog-backdrop" onClick={onClose}>
      <div
        className="reader-stats-dialog"
        role="dialog"
        aria-modal="true"
        aria-label="Reading Statistics and Goals"
        onClick={(e) => e.stopPropagation()}
      >
        <header className="reader-stats-dialog__head">
          <h2>Reading Stats & Goals</h2>
          <button type="button" className="reader-stats-dialog__close" onClick={onClose} aria-label="Close">
            ×
          </button>
        </header>

        <div className="reader-stats-dialog__body">
          {/* Summary Cards */}
          <div className="reader-stats-cards">
            <div className="reader-stats-card">
              <span className="reader-stats-card__label">Today's Reading</span>
              <span className="reader-stats-card__val">{todayMinutes}m</span>
              <span className="reader-stats-card__sub">{todayChapters} chapters</span>
            </div>

            <div className="reader-stats-card">
              <span className="reader-stats-card__label">Current Streak</span>
              <span className="reader-stats-card__val">🔥 {streaks.currentStreak}d</span>
              <span className="reader-stats-card__sub">Best: {streaks.longestStreak} days</span>
            </div>

            <div className="reader-stats-card">
              <span className="reader-stats-card__label">Total Time</span>
              <span className="reader-stats-card__val">{totalHours}h</span>
              <span className="reader-stats-card__sub">All novels</span>
            </div>
          </div>

          {/* Daily Goal */}
          <div className="reader-stats-goal">
            <div className="reader-stats-goal__header">
              <span>
                Daily Goal: <strong>{todayMinutes}m</strong> / {stats.dailyGoalMinutes}m ({goalPercent}%)
              </span>
              <div className="reader-stats-goal__presets">
                {[15, 30, 45, 60].map((goal) => (
                  <button
                    key={goal}
                    type="button"
                    className={`reader-stats-goal__btn ${stats.dailyGoalMinutes === goal ? 'active' : ''}`}
                    onClick={() => updateGoal(goal)}
                  >
                    {goal}m
                  </button>
                ))}
              </div>
            </div>
            <div className="reader-stats-goal__bar" role="progressbar" aria-valuenow={goalPercent} aria-valuemin={0} aria-valuemax={100}>
              <div className="reader-stats-goal__fill" style={{ width: `${goalPercent}%` }} />
            </div>
          </div>

          {/* Activity Chart */}
          <div className="reader-stats-chart-section">
            <div className="reader-stats-chart__head">
              <h3>Reading Activity (Minutes)</h3>
              <div className="reader-stats-chart__range">
                {([7, 14, 30] as const).map((count) => (
                  <button
                    key={count}
                    type="button"
                    className={daysCount === count ? 'active' : ''}
                    onClick={() => setDaysCount(count)}
                  >
                    {count}d
                  </button>
                ))}
              </div>
            </div>

            <div className="reader-stats-svg-container">
              <svg viewBox="0 0 500 150" className="reader-stats-svg">
                {/* Goal dashed line */}
                {(() => {
                  const goalY = 130 - (stats.dailyGoalMinutes / maxMinutes) * 110;
                  return (
                    <line
                      x1="0"
                      y1={goalY}
                      x2="500"
                      y2={goalY}
                      stroke="var(--chart-1)"
                      strokeDasharray="4 4"
                      strokeOpacity="0.5"
                      strokeWidth="1.5"
                    />
                  );
                })()}

                {/* Bars */}
                {chartData.map((d, idx) => {
                  const barWidth = 500 / chartData.length - 6;
                  const x = idx * (500 / chartData.length) + 3;
                  const barHeight = Math.max(3, (d.minutes / maxMinutes) * 110);
                  const y = 130 - barHeight;
                  const isGoalMet = d.minutes >= stats.dailyGoalMinutes;

                  return (
                    <g key={d.date} className="reader-stats-bar-group">
                      <title>{`${d.label}: ${d.minutes} min, ${d.chapters} ch`}</title>
                      <rect
                        x={x}
                        y={y}
                        width={Math.max(2, barWidth)}
                        height={barHeight}
                        rx="2"
                        className={isGoalMet ? 'bar-goal-met' : 'bar-normal'}
                      />
                    </g>
                  );
                })}

                {/* Baseline */}
                <line x1="0" y1="130" x2="500" y2="130" stroke="var(--border-subtle)" strokeWidth="1" />
              </svg>

              <div className="reader-stats-chart__labels">
                <span>{chartData[0]?.label}</span>
                <span>{chartData[Math.floor(chartData.length / 2)]?.label}</span>
                <span>Today</span>
              </div>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
