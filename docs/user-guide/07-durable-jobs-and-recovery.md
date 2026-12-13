# 07 — Durable jobs, recovery and the job engine panel

Phase 3 makes jobs survive crashes, forced exits and partial failures. This
page explains what you see, what to do when a job stops, and what each error
code means.

## The job engine strip

The strip at the top of the main window is fed by a live event stream from the
sidecar (no polling):

- **● live / ○ reconnecting** — the stream state. Reconnecting retries by
  itself (1 s, 2 s, 4 s … up to 30 s) and reloads a full snapshot on every
  reconnect, so nothing is ever lost.
- **#id Novel** — every active job with its status, `n/m chapters` progress,
  the chapter and work-unit state in flight, and the estimated finish date.
- **Open queue** — jumps to the full queue view.

Because the strip is app-wide, a job keeps reporting progress while you read.

## Job controls

| Control | What it does |
| --- | --- |
| Pause | Stops at the next safe boundary; finished chapters are kept. |
| Resume | Continues at the exact chapter — finished chapters are never redone. |
| Cancel | Ends the job; chapters already summarized stay in your library. |
| Run next | Moves a queued job to the front of the queue. |
| Run when away: on | On a login/CAPTCHA/block/closed-browser pause the job waits (and notifies) instead of failing; press Resume after you handle it. |
| Resume interrupted jobs | Appears after a crash/exit; resumes every interrupted job at its stored chapter. |

Jobs run one at a time, by priority (`Run next` sets that). Auto-resume after a
quota or rate-limit cooldown happens by itself while the app stays open.

## After a crash or forced exit

1. The interrupted job is marked **interrupted**, not **failed**; its finished
   chapters keep their summaries and their scraped text.
2. The strip shows “N jobs interrupted”. Press **Resume interrupted jobs**
   (or **Later** to dismiss).
3. The job continues at the chapter that was in flight. Chapters saved before
   the crash are not fetched or summarized again.

Closing the app normally does the same thing deliberately: the running job is
checkpointed to **interrupted** before exit, so you are never asked to guess
where it stopped.

## Error codes and the one suggested fix

Every pause/failure carries a stable code. The panel shows its title, message
and single suggested fix (the same table is served by
`GET /api/errors/catalog`).

| Code | Meaning | Fix |
| --- | --- | --- |
| `browser_unavailable` | No installed Edge/Chrome found. | Install Microsoft Edge or Chrome, then resume. The app never downloads a browser. |
| `login_required` | The AI site shows its logged-out state. | Sign in in the opened browser window, then resume. |
| `captcha_required` | A CAPTCHA or human check appeared. | Solve it in the visible window, then resume. |
| `access_blocked` | Bot protection / block page. | Clear it manually, then resume. Do not retry in a loop. |
| `selectors_stale` | Input box or reply container no longer matches. | Run the selector doctor, accept the proposed selectors, resume. |
| `quota_exceeded` | Daily chat allowance used up. | Wait for the reset (auto-resume while the app is open) or raise the daily quota. |
| `rate_limited` | The site's own cooldown. | Wait — the job resumes automatically. |
| `circuit_open` | Too many consecutive failures tripped the breaker. | Fix the last error, **Reset circuit** in Settings, resume. |
| `browser_closed` | The automation window/tab was closed. | Resume; it reopens and continues. |
| `network_error` | Connection dropped mid-request. | Check connectivity, resume. |
| `timeout` | A page/browser step timed out. | Resume; if it repeats, check the site and selectors. |
| `empty_response` | Reply container had no text. | Retry; if it repeats, update the reply selector. |
| `validation_failed` | Reply failed length/refusal checks. | Retry; adjust the summary style to fit 80–2000 characters. |
| `interrupted` | The sidecar stopped mid-run. | Resume — continues at the exact chapter. |
| `scrape_failed` | A chapter could not be read from the source site. | Retry failed chapters; check the site/TOC if it repeats. |
| `export_failed` | EPUB/PDF/TXT could not be written. | Check the export folder (GTK3 for PDF), retry the export. |

Circuit-breaker thresholds are configurable in Settings
(`summarizer.circuit_failure_threshold`, default 3;
`summarizer.circuit_trip_on_abuse`, default on), and `jobs.auto_resume`
(default on) controls automatic resuming after time-bound pauses.

## Quota planner

The estimate in the strip comes from your provider profile (average seconds per
chat, daily chat budget, cooldown) and the chapters still outstanding. It is a
planning hint — a wrong profile only skews the date, it never blocks a job.

## Where to look when something goes wrong

- The strip's last warn/error line plus the fix for its code.
- Queue → **View job logs** for the full log and automation steps.
- Settings → Diagnostics for the log folder and startup database backups.
- `04-troubleshooting.md` for selector, failover and PDF issues.

## Reproducing the crash safety yourself

```powershell
.venv\Scripts\python.exe scripts\acceptance-durable.py
```

It runs the real sidecar against the local fake novel site, hard-kills it
(`taskkill /F`) mid-scrape, restarts it, resumes, and checks that no chapter
was lost and none was fetched or summarized twice.
