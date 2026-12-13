# Durable Job Engine — additive amendment (Phase 3)

This document is ADDITIVE to `contracts/job-state-machine.md` and
`contracts/batching-state-machine.md`. Nothing in those documents is
renamed or removed; everything below adds vocabulary, tables and endpoints
on top of them. Implementations: `sidecar/jobs/` (runner, queue, work
units, event stream, error taxonomy, quota planner).

## 1. `INTERRUPTED` job status (new enum value)

`JobStatus` gains one value: `INTERRUPTED` — non-terminal and resumable.

* It means: the sidecar stopped while this job was mid-run (crash, kill,
  graceful app exit). The row keeps `current_phase` and
  `current_chapter_index` exactly as the runner last wrote them.
* It **supersedes the "Sidecar crash recovery" paragraph** of
  `job-state-machine.md`, which used to mark such rows `FAILED` with
  `error_message = "sidecar restarted mid-run"`. That behaviour is replaced
  by exact-resume semantics: a restart must never lose or duplicate
  chapters, so the job is parked in `INTERRUPTED` (with that message kept as
  `error_message` for history) and can be resumed.
* Legal transitions (in addition to the frozen table):

| From \ Event | RESUME (`POST /api/jobs/{id}/resume`) | START (scheduler) | CANCEL |
|---|---|---|---|
| INTERRUPTED | QUEUED / SCRAPING / SUMMARIZING / EXPORTING (stored `current_phase`) | — | CANCELLED |

* Resuming an `INTERRUPTED` job re-enters `current_phase` at
  `current_chapter_index`, exactly like resuming `PAUSED`. With no stored
  phase it starts at `SCRAPING` (via `QUEUED`).
* `PAUSED` rows are still never auto-resumed by recovery; `INTERRUPTED`
  rows are offered to the user (`POST /api/jobs/resume-interrupted`, the
  startup prompt in the Queue view) and are NOT resumed without that
  explicit action.

## 2. Per-chapter work units (`job_chapters`)

A durable job owns one work unit per in-range chapter, persisted BEFORE and
AFTER every step (schema v8, additive migration):

| State | Meaning |
|---|---|
| `pending` | No work started for this chapter. |
| `scraping` | A scrape request is in flight (written before the fetch). |
| `scraped` | Chapter text is stored; no summary yet (or ORIGINAL mode). |
| `summarizing` | A prompt for this chapter is in flight (written before the send). |
| `done` | All work requested by the job is complete for this chapter. |
| `failed` | The chapter's last attempt failed (error code/message stored). |
| `skipped` | The chapter needs no work (summary SKIPPED, ORIGINAL mode, cached). |

Transition rules (writes are idempotent and forward-only):

```
pending ──> scraping ──> scraped ──> summarizing ──> done
   │           │            │             │
   └───────────┴────────────┴─────────────┴──> failed
pending ──> skipped
```

* `done` and `skipped` are terminal: no write ever leaves them.
* Re-sending an identical state is a no-op (no `updated_at` churn).
* `failed` may be re-entered by a later retry (`failed -> scraping` and
  `failed -> summarizing` are legal only through a retry-failed job run).
* A crash mid-step leaves the unit in `scraping`/`summarizing`; startup
  recovery resets exactly those units to `pending` so the retry re-runs
  that ONE chapter. Chapters already `done`/`scraped` are never re-sent,
  which is what makes resume exact (zero duplicate summaries, zero lost
  chapters).

## 3. Error taxonomy

Every code the engine can surface maps to one row: `title`, user-facing
`message`, `suggested_fix`, `human_action_required`, `level`. The catalog is
served by `GET /api/errors/catalog` and rendered verbatim by the UI; jobs
and SSE events carry the code so the UI never has to guess. The five
pre-existing codes (`browser_unavailable`, `login_required`,
`selectors_stale`, `quota_exceeded`, `circuit_open`) are extended with
`captcha_required`, `access_blocked`, `browser_closed`, `network_error`,
`rate_limited`, `export_failed`, `scrape_failed` and `unknown`.

Circuit-breaker thresholds are configuration, not code: settings keys
`summarizer.circuit_failure_threshold` (consecutive chapter failures,
default 3) and `summarizer.circuit_trip_on_abuse` (trip immediately on a
captcha/access block, default true).

## 4. Scheduling, priority and "run when I'm away"

* `jobs.priority` (default 0, higher first, ties by id) orders the QUEUED
  jobs the scheduler hands to its concurrency slots. `POST
  /api/jobs/{id}/priority` and `POST /api/jobs/reorder` rewrite it.
* `jobs.run_when_away` (default false) makes human-input pauses
  (`login_required`, `captcha_required`, `access_blocked`,
  `browser_closed`) wait for the user instead of escalating: the job pauses
  with the taxonomy code in `job_logs`, the desktop notification fires and
  the SSE stream emits the pause. Resuming is always a human action.
* `jobs.resume_after` (UTC timestamp) is set when a pause is time-bound
  (`quota_exceeded` → next UTC midnight; `rate_limited` → its cooldown).
  While the app is open, the queue's scheduler resumes such a `PAUSED` job
  once the timestamp passes and the `summarizer.auto_resume` setting (JSON
  boolean, default true) allows it.

## 5. Streaming events (`GET /api/events`)

`text/event-stream` with named events, authenticated by the usual bearer
token (also accepted as `?token=` because `EventSource` cannot set headers):

| Event | Payload |
|---|---|
| `snapshot` | `{jobs: JobWithProgress[]}` — first event of every connection |
| `job_update` | `{job: JobWithProgress}` — one changed job row |
| `job_log` | `{job_id, log: JobLog}` — a newly appended log line |
| `chapter_update` | `{job_id, unit: JobWorkUnit}` — one changed work unit |
| `heartbeat` | `{}` — every 15 s |

Clients reconnect with exponential backoff; the `snapshot` on reconnect is
authoritative, so no event is ever required to be replayed.

## 6. Graceful shutdown

On `POST /api/shutdown`, parent-process loss, or the queue's lifespan
shutdown, running jobs are checkpointed: their work units settle to their
last completed step and the job row becomes `INTERRUPTED` (not `FAILED`).
The next startup offers `POST /api/jobs/resume-interrupted`.
