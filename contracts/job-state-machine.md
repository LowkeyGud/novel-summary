# Job State Machine — FROZEN contract (Phase 0)

Owner: Phase 0 Agent 0B. Governs the `jobs` table (`status`,
`current_chapter_index`, `current_phase`, `error_message`, `updated_at`) and
the `POST /api/jobs/{id}/pause|resume|cancel|retry-failed` control surface.
Implementations: Phase 1 runner (sidecar) consumes this document verbatim.

Status values are the frozen `JobStatus` enum from `contracts/entities.py`:

| State | Kind | Meaning |
|---|---|---|
| `QUEUED` | pre-run (non-terminal) | Row created via `POST /api/jobs`; waiting for the runner to pick it up. |
| `SCRAPING` | running | Runner is fetching chapter HTML/text for the requested range. |
| `SUMMARIZING` | running | Runner is sending chapter batches to the AI chat (see contracts/batching-state-machine.md). |
| `EXPORTING` | running | Runner is generating the EPUB/PDF/TXT artifact. |
| `DONE` | terminal | Pipeline finished successfully. |
| `PAUSED` | non-terminal, stopped | User-paused or daily-quota-paused; resume point preserved. |
| `FAILED` | terminal, **retryable** | Fatal failure recorded; only `retry-failed` leaves this state. |
| `CANCELLED` | terminal | User cancelled; no restart. |

Terminal states: `DONE`, `CANCELLED`, `FAILED` (the only terminal state with
an outgoing transition, via `retry-failed`).
Non-terminal states: `QUEUED`, `SCRAPING`, `SUMMARIZING`, `EXPORTING`,
`PAUSED`.

## Legal transitions

Happy path (the only forward path):

```
QUEUED → SCRAPING → SUMMARIZING → EXPORTING → DONE
```

`output_mode = ORIGINAL` still traverses `SUMMARIZING`: the runner enters it
and immediately completes the phase (every in-range chapter's
`summary_status` is set to `SKIPPED`, zero chats are opened), so the
transition table below stays exact with no extra edges.

Exhaustive table ("—" = illegal / impossible). Events:

* **START** — runner dequeues an eligible `QUEUED` job.
* **PHASE COMPLETE** — every in-range chapter reached a terminal status for
  the phase (see "Phase completion" below), or the export artifact exists.
* **PAUSE** — cooperative control intent from `POST /api/jobs/{id}/pause`.
* **RESUME** — `POST /api/jobs/{id}/resume` (from `PAUSED` only).
* **FAIL** — fatal condition (see "Job-level failure" below).
* **CANCEL** — `POST /api/jobs/{id}/cancel`.
* **RETRY** — `POST /api/jobs/{id}/retry-failed` (from `FAILED` only).

| From \ Event | START | PHASE COMPLETE | PAUSE | RESUME | FAIL | CANCEL | RETRY |
|---|---|---|---|---|---|---|---|
| QUEUED | SCRAPING | — | PAUSED | — | FAILED | CANCELLED | — |
| SCRAPING | — | SUMMARIZING | PAUSED | — | FAILED | CANCELLED | — |
| SUMMARIZING | — | EXPORTING | PAUSED | — | FAILED | CANCELLED | — |
| EXPORTING | — | DONE | PAUSED | — | FAILED | CANCELLED | — |
| PAUSED | — | — | — | SCRAPING / SUMMARIZING / EXPORTING (pre-pause phase) | FAILED | CANCELLED | — |
| FAILED | — | — | — | — | — | — | SCRAPING or SUMMARIZING |
| DONE | — | — | — | — | — | — | — |
| CANCELLED | — | — | — | — | — | — | — |

Anything not reachable through this table is illegal and must be rejected
(409 on the control endpoints for wrong states).

### Notes on specific rows

* `QUEUED → PAUSED`: pausing a job the runner has not started yet is legal;
  no in-flight chapter exists, so the transition happens immediately.
  Resuming such a job re-enters `SCRAPING` (there is no previous phase to
  restore).
* `PAUSED → FAILED`: legal per the blanket "any non-terminal → FAILED" rule
  (e.g. a fatal inconsistency detected on resume); rare.
* `PAUSED → CANCELLED`: cancelling a paused job without resuming it first.
* `FAILED → SCRAPING | SUMMARIZING`: exactly the `retry-failed` semantics
  described below; nothing else may leave `FAILED`.

## Phase completion conditions

* **SCRAPING complete**: every in-range chapter has
  `scrape_status ∈ {SCRAPED, FAILED, SKIPPED}` (no `PENDING` left). Then
  `→ SUMMARIZING` **unless** the job-failure rule below fires first.
* **SUMMARIZING complete**: every in-range chapter has
  `summary_status ∈ {SUMMARIZED, FAILED, SKIPPED}` (no `PENDING` left).
  Then `→ EXPORTING`.
* **EXPORTING complete**: the artifact is written and persisted via
  `Repository.create_export(...)` (an `exports` row exists). Then `→ DONE`.

## Chapter-level failure vs job-level failure

A single failed chapter NEVER fails the job.

* **Scrape failure**: the runner writes
  `update_chapter_scrape_status(novel_id, idx, ScrapeStatus.FAILED,
  error_code=..., error_message=...)` and **continues with the next
  chapter** (warn/error `job_logs` entry). The job fails only if, at phase
  end, **every chapter in the range** has `scrape_status = FAILED`
  (nothing scraped, nothing skipped) → `SCRAPING → FAILED`.
  A range containing zero chapter rows is also a fatal condition
  (`→ FAILED`, error "no chapters in range") — a job over an empty range
  must not silently succeed.
* **Summary failure**: same pattern via
  `update_chapter_summary(novel_id, idx, text="", status=FAILED,
  error_code=..., error_message=...)`; the runner proceeds to the next
  chapter. The job fails only if **every** in-range chapter ended
  `summary_status = FAILED` (for `output_mode` `SUMMARY`/`BOTH`; for
  `ORIGINAL` summaries are skipped and this rule never fires).
  Error-code vocabulary for chapters is frozen in
  contracts/batching-state-machine.md.
* **Export failure**: a single fatal event (there is one artifact) →
  `EXPORTING → FAILED` with `error_message` set.
* In all three cases a `job_logs` line with `level = error` is appended and
  `error_message` is written on the job row.

**Sidecar crash recovery.** Runner threads live inside the sidecar process,
so any job found in a running state at sidecar startup was interrupted by a
crash/restart. On startup the sidecar MUST scan `jobs` and, for every row
with `status ∈ {SCRAPING, SUMMARIZING, EXPORTING}`:

1. set `status = FAILED` with
   `error_message = "sidecar restarted mid-run"`,
2. append a `job_logs` entry (`level = error`) naming the interrupted
   chapter (`current_chapter_index`) and phase (`current_phase`).

`QUEUED` rows are left untouched (they never started and will be picked up
by the runner); `PAUSED` rows are left untouched (a paused job survives a
restart — crash recovery must NOT "resume" it automatically).

## Pause / resume semantics

* `POST /api/jobs/{id}/pause` is **cooperative**: the runner finishes the
  current step for the in-flight chapter — i.e. completes the in-flight
  send → wait-for-response → extract → validate → save-to-SQLite sequence —
  and only then writes `status = PAUSED` and stops working. A chapter is
  never left half-processed by a pause.
* **Resume point preservation**: pausing writes ONLY the `status` column.
  `current_phase` and `current_chapter_index` are left exactly as the
  runner last set them, which is why resume can restore the exact previous
  phase.
* `POST /api/jobs/{id}/resume` on a `PAUSED` job re-enters the phase stored
  in `current_phase` (`SCRAPING` / `SUMMARIZING` / `EXPORTING`) and
  continues from `current_chapter_index`. If `current_phase` is `NULL`
  (paused straight out of `QUEUED`), resume behaves like START (`→
  SCRAPING`).
* Daily-quota pause is identical mechanically; see
  contracts/batching-state-machine.md ("daily quota").
* Resuming is legal only from `PAUSED` (409 otherwise). Pausing is legal
  only from a non-terminal state (409 from `DONE`/`FAILED`/`CANCELLED`;
  pausing an already `PAUSED` job is a no-op acknowledgement).

## Cancel semantics

Same cooperative boundary as pause: the in-flight chapter step completes
and its result is saved, then the runner writes `status = CANCELLED` and
exits. Chapters still `PENDING` after a cancel are never processed by this
job; a cancelled job cannot be restarted (create a new job instead).

## retry-failed semantics

`POST /api/jobs/{id}/retry-failed` is legal **only from `FAILED`** (409
otherwise):

1. If any in-range chapter still needs scraping
   (`scrape_status ∈ {PENDING, FAILED}`) → `FAILED → SCRAPING`.
2. Else, if the output mode requires summaries and any in-range chapter
   needs summarizing (`summary_status ∈ {PENDING, FAILED}`) →
   `FAILED → SUMMARIZING`.
3. Else → 409 with `detail = "nothing to retry"` (the job is left `FAILED`).

The restarted phase loops over ALL chapters that are not terminal-done —
that includes `FAILED` chapters **and** chapters still `PENDING` (e.g. from
a crash or cancel) — collected into fresh batches of ≤ 10 (see
contracts/batching-state-machine.md). `error_message` on the job row is NOT
cleared (COALESCE contract of `Repository.update_job_status`); the previous
failure stays visible in history alongside new progress.

## Who writes what (single-writer rule)

| Column | Writer | When |
|---|---|---|
| `status` | runner thread only | On every transition in the table above, via `Repository.update_job_status(...)`. API control endpoints never write the row directly — they signal the runner. |
| `current_phase` | runner thread only | Written in the SAME `update_job_status` call that enters a running phase; vocabulary frozen to `SCRAPING` / `SUMMARIZING` / `EXPORTING` (or `NULL` before start). NOT modified when pausing. |
| `current_chapter_index` | runner thread only | Written **before** starting work on a chapter (write-then-run) so crash recovery can name the interrupted chapter. Advance is a separate `update_job_status` call per chapter; pausing does not touch it. |
| `error_message` | runner only | On `FAILED` (non-null) and on retry restart (left as-is). |
| `updated_at` | SQLite via `update_job_status` | Refreshed (`datetime('now')`) on every status/progress update. |

`Repository.update_job_status` uses COALESCE semantics: `None` arguments
preserve stored values, so a caller writes only what changed. Consequence:
fields cannot be cleared back to `NULL` through this method (accepted
trade-off; the state machine never requires clearing — pause preserves by
not writing, and history fields like `error_message` are intentionally
sticky).

## Invariants

1. **Single writer**: exactly one runner thread mutates
   `status`/`current_*` per job; HTTP handlers only enqueue control
   intents. All mutations go through `Repository.update_job_status`.
2. **Terminal closure**: `DONE` and `CANCELLED` have no outgoing
   transitions. `FAILED` is reachable only from non-terminal states and is
   the only terminal state with an outgoing transition (`retry-failed`).
3. **DONE completeness**: `DONE` implies an `exports` row exists for the
   job AND every in-range chapter has a terminal
   `scrape_status`/`summary_status` appropriate to the job's
   `output_mode`.
4. **FAILED diagnosability**: `FAILED` implies a non-empty `error_message`
   and at least one `job_logs` entry with `level = error`.
5. **PAUSED immutability of resume point**: between `→ PAUSED` and resume,
   `current_phase` and `current_chapter_index` are unchanged.
6. **Timestamps**: every transition refreshes `updated_at` (UTC TEXT,
   `datetime('now')`).
7. **Chapter index bounds**: `current_chapter_index` is `NULL` or within
   `[start_chapter_index, end_chapter_index]`.
8. **Phase vocabulary**: `current_phase ∈ {NULL, SCRAPING, SUMMARIZING,
   EXPORTING}`.
9. **Chapter failures are contained**: a chapter with `FAILED`
   scrape/summary status never blocks job progress; the job itself fails
   only under the "every chapter failed" rule, an export failure, or a
   crash.
10. **Crash consistency**: after crash recovery, no job row is left in a
    running state; every previously-running job is `FAILED` with the
    "sidecar restarted mid-run" message and log line.
11. **Cooperative boundaries**: pause/cancel take effect only at
    chapter-step boundaries; a chapter row is never left half-written.
12. **Control-endpoint state rules** (409 violations): pause only from
    non-terminal; resume only from `PAUSED`; retry only from `FAILED`;
    cancel only from non-terminal (`CANCELLED` twice is a no-op ack).
