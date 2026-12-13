-- v6 -> v7: Phase 2 AI-site automation v2 observability tables.
CREATE TABLE IF NOT EXISTS automation_steps (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  job_id INTEGER NOT NULL REFERENCES jobs(id),
  chapter_index INTEGER,
  provider_id TEXT,
  step TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'info',
  detail TEXT NOT NULL DEFAULT '',
  duration_ms INTEGER,
  screenshot_path TEXT,
  created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_automation_steps_job
  ON automation_steps(job_id, id);

CREATE TABLE IF NOT EXISTS provider_health (
  provider_id TEXT PRIMARY KEY,
  provider_name TEXT NOT NULL,
  url TEXT NOT NULL,
  last_doctor_status TEXT,
  last_doctor_at TEXT,
  last_doctor_message TEXT,
  total_attempts INTEGER NOT NULL DEFAULT 0,
  success_count INTEGER NOT NULL DEFAULT 0,
  failure_count INTEGER NOT NULL DEFAULT 0,
  total_response_ms INTEGER NOT NULL DEFAULT 0,
  last_error TEXT,
  updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);
