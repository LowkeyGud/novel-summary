# AI Batching State Machine — FROZEN contract (Phase 0)

Owner: Phase 0 Agent 0B. Governs the summarizer that runs inside the
`SUMMARIZING` job phase. Implementer: Phase 1 Agent B (Playwright automation
of the user's free AI chat site — no API). Consumes the timing keys of
`contracts/summarizer-config.json`, which the user may edit at runtime via
`GET/PUT /api/settings` (key `summarizer.provider`).

Frozen defaults (seeded into `settings` by `contracts/schema.sql`):

| Key (`timing.*`) | Default | Meaning |
|---|---|---|
| `min_interval_seconds` | 20 | Minimum wall-clock spacing between two consecutive **sends** (global, across chats). |
| `cooldown_calls` | 8 | Number of newly created chats after which a long cooldown applies. |
| `cooldown_seconds` | 180 | Duration of that long cooldown. |
| `daily_quota` | 40 | Maximum newly created chats per UTC calendar day. |
| `response_stability_polls` | 3 | Consecutive polls returning identical extracted text before a response counts as complete. |

Related job-level behaviour (PAUSED/FAILED/resume/crash recovery) is defined
in contracts/job-state-machine.md; this document is the chapter/batch layer.

## States

### A. Group (chat) lifecycle — one chat per group of ≤ 10 chapters

| State | Meaning |
|---|---|
| `IDLE` | No chat open; input queue not exhausted. |
| `CREATING_CHAT` | Opening a new chat on the site (clicks the new-chat control; counts toward `cooldown_calls` and `daily_quota`). |
| `CHAT_ACTIVE` | Chat open; processing its group chapter by chapter (up to 10). |
| `ARCHIVING` | Group finished (10 chapters processed or input exhausted); chat closed/archived. |
| `COOLDOWN` | Waiting before opening the next chat (`cooldown_seconds` after every `cooldown_calls` chats, otherwise just the `min_interval_seconds` gate). |
| `QUOTA_EXHAUSTED` | `daily_quota` reached; current chat closed, no next chat created. Transitions the JOB to `PAUSED`. |

### B. Chapter states within a `CHAT_ACTIVE` group

| State | Meaning |
|---|---|
| `READY` | Chapter selected from the input queue (needs summary; text available). |
| `SENT` | Prompt (chapter text + summary instruction) sent; waiting for completion. |
| `STABLE` | Response considered complete: extracted text identical across `response_stability_polls` consecutive polls. |
| `RETRY_ONCE` | First extract/validate failure recorded; the prompt is resent once in the SAME chat. |
| `SAVED` | Summary extracted, validated and persisted; chapter `summary_status = SUMMARIZED`. Terminal (success). |
| `FAILED` | Second failure; chapter `summary_status = FAILED` + frozen `error_code` + message. Terminal (failure). |

Frozen `error_code` vocabulary for chapters:
`EXTRACT_EMPTY`, `EXTRACT_TIMEOUT`, `VALIDATION_LENGTH`,
`VALIDATION_ERROR_MARKER` (definitions under "Validation" below).

## Transition tables

### Group lifecycle

| From \ Event | To | Condition / action |
|---|---|---|
| IDLE | CREATING_CHAT | More chapters remain AND rate-limit gates pass (see "Rate limiting"). |
| CREATING_CHAT | CHAT_ACTIVE | New chat opened. The chat creation counts +1 toward `cooldown_calls` and `daily_quota`. |
| CHAT_ACTIVE | CHAT_ACTIVE | One chapter processed (table below) — repeat until the group is exhausted. |
| CHAT_ACTIVE | ARCHIVING | 10 chapters **processed** (SAVED or FAILED both count — the group size constraint is chat context length, not success rate) OR input exhausted. |
| ARCHIVING | COOLDOWN | More chapters remain. |
| ARCHIVING | (phase end) | No chapters remain → `SUMMARIZING` phase complete (job machine: `→ EXPORTING`). |
| COOLDOWN | CREATING_CHAT | Cooldown elapsed (`cooldown_seconds` after every `cooldown_calls` chats). |
| CHAT_ACTIVE | ARCHIVING → QUOTA_EXHAUSTED | `daily_quota` reached while the group was running: finish and close the current chat, do NOT open another. |
| QUOTA_EXHAUSTED | (job) PAUSED | Append `job_logs` entry (`level = warn`, message contains "daily quota exhausted"); job → `PAUSED`. Stays `PAUSED` until a user resumes; Phase 2 automation MAY resume automatically after the quota window resets. |

A hard rule: **one chat serves exactly one group** — never reuse an open
chat across groups (context isolation; group size exists because chat
context length is the constraint).

### Chapter pipeline (inside `CHAT_ACTIVE`)

| From \ Event | To | Condition / action |
|---|---|---|
| READY | SENT | Prompt sent after the `min_interval_seconds` gate. |
| SENT | STABLE | Extracted text identical across `response_stability_polls` consecutive polls (measured on a content-only fingerprint, so blinking carets / live timers inside the reply cannot block it). A still-visible stop indicator does not veto completion when it has been visible over text that has not changed for `stall_grace_seconds` (stale indicator after a dropped stream), nor when the site's `completion_indicator` affordance is visible. |
| SENT | RETRY_ONCE | First failure: stability never reached within the max wait (`EXTRACT_TIMEOUT`), or extract/validate failed (`EXTRACT_EMPTY`, `VALIDATION_LENGTH`, `VALIDATION_ERROR_MARKER`). |
| STABLE | SAVED | Extraction + validation passed: `Repository.update_chapter_summary(novel_id, idx, summary_text)` — **persisted IMMEDIATELY**, before any further chapter is started. |
| STABLE | RETRY_ONCE | First failure of a validation rule (same codes as above). |
| RETRY_ONCE | SENT | Resend prompt (once) in the same chat. Exception, for a chat that is provably unusable (hung stream, dead composer): the retry is skipped, the chapter goes to FAILED immediately, and the lane opens a fresh chat for the next chapter instead of reusing a poisoned tab. |
| RETRY_ONCE | FAILED | Second failure: `Repository.update_chapter_summary(novel_id, idx, text="", status=FAILED, error_code=..., error_message=...)` + `job_logs` entry (`level = warn` or `error`) naming the chapter. |
| SAVED / FAILED | READY (next chapter) | Proceed to the next chapter **regardless of the outcome**; the failed chapter already consumed its group slot. |

Notes:

* A `FAILED` chapter never blocks the group, the chat, or the job; the job
  itself fails only under the "every chapter failed" rule in
  contracts/job-state-machine.md.
* The single retry is **in the same chat** — a chapter never moves to a
  second chat (its slot in the group of 10 is already consumed). The one
  exception is the poisoned-chat case above: no second chat is spent on the
  FAILED chapter, and the fresh tab serves the NEXT chapter.
* A completion is only accepted when the conversation actually gained a new
  assistant turn since the prompt was sent (container count or content
  fingerprint changed). A silent send failure can therefore never save the
  previous chapter's answer as this chapter's summary.
* `summarized_at` is stamped by `update_chapter_summary`
  (`datetime('now')`) and the FTS5 index updates via trigger — search sees
  the summary immediately after commit.

## Input collection (start of SUMMARIZING, and on retry-failed)

1. Ordered by ascending `chapter_index`, take every in-range chapter whose
   `summary_status ∈ {PENDING, FAILED}` **and** `scrape_status = SCRAPED`
   (only scraped text can be summarized). Already `SUMMARIZED` and
   `SKIPPED` chapters are skipped.
2. Split into consecutive groups of exactly 10 (the final group may be
   smaller). Group size 10 is a **hard limit** — never exceeded even if the
   site would accept more.
3. Chapters with `summary_status = FAILED` re-enter this pipeline **only**
   through `POST /api/jobs/{id}/retry-failed` (job machine: `FAILED →
   SUMMARIZING`), which collects them (plus anything still `PENDING`) into
   fresh batches. No inline retry beyond the single in-chat resend.

## Rate limiting (wired to summarizer-config.json timing keys)

* **`min_interval_seconds`** — before EVERY send (first send of a chat
  included), wait until at least N seconds have passed since the previous
  send anywhere in this job run. This is a global per-run gate, not a
  per-chat gate.
* **`cooldown_calls` / `cooldown_seconds`** — count newly created chats
  since the last long cooldown; when the count reaches `cooldown_calls`,
  wait `cooldown_seconds` before creating the next chat, then reset the
  counter. Applied only when more chapters actually remain.
* **`daily_quota`** — newly created chats per UTC calendar day. When a
  quota check fails BEFORE creating the next chat: close the current chat
  (if any), append the `job_logs` line (`warn`, "daily quota exhausted"),
  transition the job to `PAUSED`, and stop. The job stays `PAUSED` until
  resumed (manual, or Phase 2 automation after the quota window resets).
* **`response_stability_polls`** — poll the response container until the
  extracted text is byte-identical for N consecutive polls. Poll interval
  and overall max wait are Phase 1 implementation constants (not frozen).
* Rate-limit counters are per job run (reset by retry-failed / resume /
  sidecar restart). RECOMMENDED (not frozen): Phase 1 may persist
  `summarizer.chats_today` + `summarizer.quota_date` settings rows so a
  sidecar restart cannot silently bypass the daily quota.

## Validation of an extracted summary

Applied to the extracted plain text, in order:

1. **Non-empty** after trimming → else `EXTRACT_EMPTY`.
2. **Length bounds 80–2000 characters** (frozen defaults; Phase 1 may make
   them module constants) → else `VALIDATION_LENGTH`.
3. **No error markers**, case-insensitive: model refusals ("I cannot",
   "I can't", ...) and rate-limit/site error text ("too many requests",
   "rate limit", ...) → else `VALIDATION_ERROR_MARKER`. The exact marker
   list is a Phase 1 implementation constant seeded from these examples.
   Stability timeout before a usable response → `EXTRACT_TIMEOUT`.

Passing text is saved verbatim as `summary_text` — no rewriting, no
markdown post-processing in Phase 1.

## Who writes what

| Data | Writer | Mechanism |
|---|---|---|
| `chapters.summary_status/summary_text/summarized_at/error_*` | summarizer thread | `Repository.update_chapter_summary(...)` immediately after validation (or on terminal failure). |
| `jobs.current_chapter_index` | summarizer thread | `Repository.update_job_status(job_id, SUMMARIZING, current_chapter_index=idx)` **before** starting each chapter (write-then-run, crash recovery). |
| `jobs.current_phase` | runner | `SUMMARIZING` on phase entry; untouched while chapters advance. |
| `job_logs` | summarizer thread | Chat opened / group started / chapter failed (`warn`/`error`, with `chapter_index`) / quota pause (`warn`). |

## Invariants

1. **Group size ≤ 10, hard limit**; final group may be smaller.
2. **One chat per group**; chats are never reused across groups.
3. **Immediate persistence**: a validated summary is committed to SQLite
   before the next chapter starts — a crash loses at most the one chapter
   in flight.
4. **Failed chapters never block progress**; they still consume a group
   slot (the constraint is context length, not success rate).
5. **Every chapter outcome is durable**: terminal success or failure is
   written to the chapters row; failures additionally produce a
   `job_logs` line with the frozen `error_code`.
6. **Global send spacing**: `min_interval_seconds` applies between any two
   sends, across chat boundaries.
7. **Cooldowns only between chats** and only when more chapters remain.
8. **Quota → PAUSED, never FAILED**: hitting `daily_quota` pauses the job
   with a "daily quota exhausted" log line; `PAUSED` survives sidecar
   restart (crash recovery must not touch it).
9. **Ordering**: chapters are processed in ascending `chapter_index`;
   groups take the next 10 unsummarized chapters in order.
10. **Skip semantics**: `SUMMARIZED`/`SKIPPED` chapters are never resent;
    `FAILED` chapters are re-sent only via `retry-failed`.
11. **Single in-chat retry**: at most one resend per chapter per job run;
    the second failure is terminal for that chapter.
12. **Error-code vocabulary**: only `EXTRACT_EMPTY`, `EXTRACT_TIMEOUT`,
    `VALIDATION_LENGTH`, `VALIDATION_ERROR_MARKER` are written to
    `chapters.error_code` by the summarizer.
