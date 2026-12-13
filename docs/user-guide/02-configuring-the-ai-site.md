# Configuring the AI site

NovelSummary drives a **free web AI chat site** in a visible browser window instead of calling a
paid API. Which site, and how to operate it, is entirely configuration — the code hardcodes no
site names. All of it lives in **Settings**, in the **Summarizer provider** section.

The automation uses your installed Microsoft Edge or Chrome in a real, headed window with a
dedicated profile at `%APPDATA%\NovelSummary\ai-profile\`. Sign in to the AI site inside that
window once; the session persists across runs. Headless mode is deliberately not used — free
chat sites show bot checks to headless browsers.

## The "Summarizer provider" form

| Field | Meaning |
| --- | --- |
| `Name` | A label for this provider, for display in logs and the usage panel. Any non-empty name. |
| `Provider URL` | The chat page the automation opens, e.g. `https://your-ai-chat.example.com`. Must be a non-empty URL. |
| `Selectors (JSON)` | A JSON object mapping selector keys to CSS selectors (below). |
| Timing fields | The five rate-limit knobs (below). |

The form is stored as one JSON settings row named `summarizer.provider`. The sidecar deep-merges
your value over the frozen defaults in `contracts/summarizer-config.json`, so **you only need to
set what you change** — omitting a key keeps the default. Corrupt JSON degrades to the defaults
rather than crashing a run.

## The selectors JSON — every key

Each value is a **comma-separated list of alternatives**, tried left to right, first match wins.
Commas inside quotes or brackets do not split (e.g. `[aria-label*='a,b']` stays one selector).

| Key | What it points at | Default (from `contracts/summarizer-config.json`) |
| --- | --- | --- |
| `input` | The message input box | `textarea, [contenteditable='true']` |
| `send_button` | The send button | `button[type='submit'], button[aria-label*='Send']` |
| `response_container` | The assistant's reply block | `[data-message-author-role='assistant'], .assistant-message` |
| `stop_button` | The stop-generation button (visible only mid-answer) | `button[aria-label*='Stop']` |
| `completion_indicator` | An action rendered only on a FINISHED answer (copy/regenerate), searched inside the last reply | `[data-testid='copy-turn-action-button'], button[aria-label*='Copy']` |
| `new_chat_button` | The "new chat" control | `a[href='/new'], button[aria-label*='New chat']` |
| `login_indicator` | An element only visible when signed in | `.user-avatar, [data-testid='profile']` |
| `limit_regions` | Where limit/cooldown banners may appear (toasts, alerts, dialogs, banners). Empty = conservative defaults (`[role='alert']`, `[role='dialog']`, toasts, banners). | *(empty)* |
| `message_container` | User + assistant message containers, always excluded from every wall scan | `[data-message-author-role='user'], .user-message` |

## Limit-banner detection (false-alarm safe)

The engine pauses a job with `quota_exceeded` only when a limit banner is
**confirmed**, never because a phrase appeared on the page:

1. **Regions, not the page.** Limit/cooldown text is read only inside
   `limit_regions` elements (plus any `quota_indicator` / `error_banner`
   selectors you configured). Text inside `response_container` and
   `message_container` — i.e. the pasted chapter and the AI's reply — can
   never trigger a detector, so a story that says "slow down" cannot pause
   a healthy job.
2. **Word-boundary markers.** Markers match as whole words (configurable
   per profile in `quota_detect.text_markers`; a `re:` prefix switches a
   marker to raw regex). `quota_detect.ignore_patterns` suppresses
   region text entirely.
3. **Corroboration.** A region hit only counts when the composer is
   disabled/replaced, the hit sits in a modal dialog, or the response
   failed to complete (no assistant output growth across the corroboration
   window). A finished reply falsifies any banner match.
4. **Evidence.** A confirmed hit logs the matched selector, a 200-character
   snippet and a screenshot into the job's timeline (`limit_banner` step)
   before the job pauses.

When a pause turns out to be a false alarm, the AI usage panel's
**"Ignore pattern and resume"** action (`POST /api/summarizer/false-alarm`)
adds the matched marker to `quota_detect.ignore_patterns` and resumes the
job in one click. The per-provider **treat limit banners as fatal** toggle
(`treat_limit_as_fatal` in the provider row) decides whether a confirmed
banner pauses the job (default) or only fails the current chapter attempt
as retryable.

Which keys matter:

- **`input` and `response_container` are required for a run.** If either matches nothing, the
  run reports `selectors_stale`.
- `send_button` falls back to pressing Enter when it matches nothing.
- `stop_button` only appears while an answer is streaming; it is probed opportunistically. If a
  dropped stream leaves it on screen forever, the app's stall guard still finishes the chapter
  once the answer text has been unchanged for `stall_grace_seconds` (see the timing table).
- `completion_indicator` is optional and site-specific: the copy/regenerate row that the site only
  renders on a completed turn. When your stop-button selector is unreliable (icon-only buttons,
  localized labels), pointing this at the site's copy button is the most robust completion signal.
- `new_chat_button` falls back to opening the base URL again when it matches nothing.
- `login_indicator` refines the logged-in heuristic: a visible chat input also counts as usable,
  so this key is a refinement, not a hard requirement. A matched `login_indicator` always means
  signed in. Guest-capable sites (ChatGPT) show **Log in / Sign up** buttons while a working
  composer is on the page — anonymous chat works there, so that state stays `ready` but the
  verdict honestly reports `logged_in: false` with a guest-mode note.

The Settings form's validation (and the server) additionally require `input`, `send_button` and
`response_container` to be non-empty strings when you save, and every timing value to be numeric.

## Timing knobs

All live in the `timing` object of the provider row. Defaults in parentheses.

| Key | Meaning |
| --- | --- |
| `min_interval_seconds` (20) | Minimum seconds between two AI sends. The guard adds a random 0-8 second jitter on top so the rhythm is not robotic. |
| `cooldown_calls` (8) | After this many new chats, the next chat creation waits for the long cooldown (only when more chapters remain). |
| `cooldown_seconds` (180) | Length of that long cooldown, in seconds. |
| `daily_quota` (40) | Maximum newly created chats per UTC calendar day. The counter is persisted in the settings table, so restarting the app cannot bypass it. |
| `response_stability_polls` (3) | Fallback completion check: the number of consecutive 500 ms polls with an unchanged answer before the sidecar accepts it as complete (a DOM mutation observer is the primary signal). |
| `stall_grace_seconds` (40) | Safety valve for a stalled stream: if the answer text has been completely unchanged for this long **while the site still shows its stop button**, the app treats that indicator as stale and accepts the answer (0 disables). Prevents a dropped stream from burning the full 3-minute timeout on a reply that is already complete on screen. |

Edits take effect on the next run; the usage panel picks them up immediately.

## Browser selection

The app drives your installed browsers — nothing is downloaded. Two
purposes are configured independently (Settings → **Browser**):

- **Scraper** — fetches novel pages (and renders PDF exports).
- **AI automation** — the headed browser the summarizer works in.

Each purpose can be **Auto** (Microsoft Edge first, then Google Chrome),
a **detected install** (Edge / Chrome / Brave, stable / beta / dev where
installed — versions are read from each exe), or a **custom executable
path**. **Validate** launches the chosen browser for a moment with a
throwaway profile and reports the real version, so a broken install is
caught in Settings instead of mid-job.

Notes:

- The choice is stored per purpose (`browser.scraper_choice` /
  `browser.ai_choice` in Settings). The active AI browser is shown in the
  Doctor output, in the job log at every run start, and on the
  prerequisites panel.
- **Each explicit browser keeps its own persistent profile**
  (`ai-profile-<browser>` / `scraper-profile-<browser>`), so switching
  between browsers never loses a site's login. Auto keeps the original
  profile directories.
- Edge vs Chrome is not expected to change selector behavior — the same
  selectors drive every Chromium-family browser.

## Parallel summarization

**Settings → Parallel summarization** (stored as `summarizer.parallel_tabs`, JSON number 1–15)
controls how many AI chat tabs run side by side inside one job's SUMMARIZING phase.

- `1` (default) is the classic one-chat-at-a-time machine — chapters proceed in a single chat,
  up to 10 chapters per chat.
- Any value above `1` opens that many tabs in the automation browser and splits the chapters
  evenly between them (round-robin, every tab still working its chapters in ascending order).
  Each tab saves its chapters the moment they finish, so faster chapters never wait on slower
  ones — and exports always come out in chapter order regardless of which tab finished first.
- In parallel mode the minimum send interval (`min_interval_seconds`) applies **per tab** — the
  anti-abuse equivalent of a human working several chats side by side — while the circuit
  breaker and CAPTCHA / login pauses stay global: a wall on any tab pauses the whole job. The
  between-chats cooldown deliberately does not apply between parallel tabs (the N tabs are the
  run's opening move, not sequential churn).
- Each tab brings itself to the front right before it sends, so its renderer stays live (Chromium
  throttles hidden tabs) and you can see which conversation is working. A tab that becomes
  unusable (closed, frozen, or its composer stops matching) is replaced with a fresh chat instead
  of being reused for the rest of its lane.

## Validate, Test Connection, Run selector doctor

- **Validate** checks the selectors JSON and the whole provider row against the sidecar's
  validation: locally it must be a JSON object whose values are all strings; then the form
  values are sent with a settings PUT and the server's precise 422 detail is shown on any
  problem. A valid config is also saved by that PUT — validation and saving are the same
  request by design.
- **Test Connection** is the lightweight check. It validates the provider configuration shape and
  probes the URL with a 3-second timeout (any HTTP response counts as reachable). It never opens
  a browser window. Results appear as green/red checks (`config`, `url_reachable`).
- **Run selector doctor** is the heavyweight check. It opens the configured URL in a real visible
  browser window. A client-rendered page gets up to **20 seconds** to mount its composer (plus
  one reload), so a cold run can take **10-30 seconds and up to ~70 seconds worst case** — the
  wait is what prevents a loading skeleton from being mistaken for a logged-out page. It then
  probes *every alternative of every selector key*, reports match counts per alternative, runs
  the logged-in heuristic, and saves evidence artifacts: a full-page screenshot (`.png`) and the
  page HTML (`.html`) under `%APPDATA%\NovelSummary\artifacts\doctor-{timestamp}\`. Open those
  files to see exactly what the site looks like to the automation.

Verdicts the doctor can report: `ready` (all required selectors match — or the only miss is
`response_container` because the chat is empty and no assistant reply exists in the DOM yet, in
which case the message says so and the run verifies that key after the first reply),
`login_required` (only when a login wall / Log in control or a verification challenge is
actually visible — the doctor leaves that tab open for you), `selectors_stale` (a required key
other than the empty-chat case matches nothing, **or** the page never became interactive within
the readiness window — the message says which), `unreachable`, `error`. The doctor never solves
CAPTCHAs or modifies the page; it only reports.

### Workflow after a site redesign

1. Run the selector doctor.
2. Open the saved screenshot and HTML artifacts and find the new input box / response block
   markup.
3. Update the selectors JSON in Settings (comma-separated alternatives are your friend — list
   several plausible shapes).
4. Run the doctor again until it reports `ready`.

Note for ChatGPT specifically: **guest mode works without signing in.** The automation window
can chat anonymously on the logged-out page — the reply block there is
`[data-message-role='assistant']`, so add it as a `response_container` alternative. The doctor
opens the base URL, which is always a
**fresh empty chat** — so `response_container` can only be verified during a run, after the first
reply arrives; `ready` with that caveat (plus a guest-mode note) is the expected state. Anonymous
conversations reset whenever the base URL is re-opened, which matches the per-chapter new-chat
flow. Guest usage limits are much tighter than a signed-in account — lower `daily_quota` and
raise `min_interval_seconds` if replies start hitting usage walls; if that happens often, sign in
inside the automation window (one click, session persists in the dedicated profile) and everything
keeps working.

## The rate-limit guard and the AI usage & rate limits panel

Between your account and a site ban stands a guard that paces every interaction:

- **Send spacing** — at least `min_interval_seconds` (plus jitter) between sends.
- **Chat cooldown** — a long pause between chats after `cooldown_calls` chats.
- **Daily quota** — `daily_quota` new chats per UTC day, persisted across restarts.
- **Circuit breaker** — after **3 consecutive chapter failures**, or a **single CAPTCHA or block
  page**, the circuit opens and the run pauses. A cleanly saved chapter resets the failure
  streak. The guard never solves CAPTCHAs or retries into a block — it stops and names the human
  step.
- **Answer cache** — an identical prompt within one hour is answered from cache without touching
  the site (only validated successes are cached).

The **AI usage & rate limits** panel (fed by `GET /api/summarizer/limits`) shows the provider
name and URL, chats created today against the daily quota (and the remainder), sends made,
chats since the last cooldown, cooldowns applied, circuit state with the trip reason, consecutive
and total failures, and the number of cached answers. Where your build offers a manual circuit
reset, it appears here; if the reset endpoint is unavailable, starting a fresh job run resets
the run-scoped guard state (the persisted daily quota survives, by design).

## Summary style presets

The engine ships four prompt templates:

| Preset | Style |
| --- | --- |
| `detailed_prose` | Flowing paragraph summary (the default) |
| `bullet_points` | Compact bullet list per chapter |
| `character_focused` | Emphasis on characters, relationships and motives |
| `cliffhanger_aware` | Keeps the ending hook prominent for serialized reading |

You pick the preset in the **Create Job dialog**; the dialog saves your choice to the
`summarizer.prompt_template` settings row (a JSON string naming one of the four presets,
validated on save) before creating the job, and the runner passes that name to every summarize
call it makes. The default is `detailed_prose`. The glossary of names
and places the app has learned from earlier chapters is injected into every prompt, whichever
preset you pick, so summaries stay consistent across hundreds of chapters.

---

## Phase 2 additions — provider profiles, Doctor v2, failover

### Editable provider profiles (JSON)

Each provider is now a **profile JSON** file, not hardcoded logic. Five starter profiles ship
bundled with the app:

| Profile id | Site |
| --- | --- |
| `chatgpt` | ChatGPT free tier |
| `duck-ai` | DuckDuckGo AI Chat |
| `gemini` | Google Gemini |
| `claude` | Claude.ai |
| `deepseek` | DeepSeek Chat |

All are marked `"may_need_selector_updates": true` — the DOM of client-rendered chat sites
changes without warning. Run Doctor v2 after applying a built-in profile.

User profiles live at `%APPDATA%\NovelSummary\profiles\` (shown in Settings under the preset
list). Drop a `.json` file there, or use **Import JSON** in the preset panel, and it appears
immediately in the preset list without restarting the app.

A profile JSON has the same keys as the sidecar's `ProviderConfig` dataclass, plus optional
strategy overrides in a `strategies` block. Export any existing preset as a starting point.

### Quick presets panel — new actions

| Button | What it does |
| --- | --- |
| **Import JSON** | Picks a `.json` file and imports it as a new preset (overwrites if same id) |
| **Duplicate** | Creates an editable user copy of any preset (built-in or user) |
| **Export JSON** | Downloads the preset as a `.json` file for backup or sharing |

### Doctor v2 — staged mini end-to-end test

**Run selector doctor** (the original button) probes the page DOM and proposes replacement
selectors. It does **not** send a prompt.

**Run Doctor v2 (live test)** does everything the original doctor does, plus sends the
prompt `"Reply with only the single word: OK"` and verifies the reply equals `OK`. The panel
shows:

- Stage-by-stage results (`page_load`, `input_found`, `send_input`, `response_captured`) with
  pass/fail and suggested fix on failure.
- **Response time** in ms.
- **Live test reply** (should be `OK`).
- **Proposed selectors** from the live DOM (candidate finder scores by bounding-box, role,
  proximity). Each proposed selector has a **Use** button (applies just that key) and
  **Accept all proposed selectors** applies all of them in one click.

### Chat hygiene

The **Parallel summarization & chat hygiene** section has a new field:

**New chat every N chapters (1–10)** — the batcher opens a fresh chat window every N chapters
(and always after any anomaly: network error, regenerate prompt, rate-limit banner). This prevents
long context from leaking between chapters. Default: 5.

### Multi-provider failover

Enable **Automatically switch to backup providers on quota errors** in the Summarizer provider
section. Pick the backup providers from the preset list (they appear as chip buttons) and reorder
them with **Up / Down**. When the active provider hits a quota error, the job continues on the
next provider in the failover order. Each provider opens in its own isolated browser profile
directory so sessions do not cross-contaminate.

### Provider Health panel

The **Provider health** section in Settings shows per-provider metrics refreshed after every
Doctor v2 run and after every live summarization job:

- Last Doctor v2 status (pass / fail / warn) and timestamp.
- Lifetime success rate (successes / total attempts).
- Average chapter response time.
- Last error seen.

Click **Refresh** to reload metrics from the sidecar without reloading the whole Settings page.
