# Updating selectors when the AI site changes its layout

The app drives your AI chat site with CSS selectors stored in
**Settings → Summarizer provider → Selectors (JSON)**. When the site ships a
redesign, those selectors stop matching and runs stop with `selectors_stale`.

**Phase 2 fast path (recommended):** Click **Run Doctor v2 (live test)** → proposed selectors
appear from the live DOM → click **Accept all proposed selectors** → done. Verify with another
Doctor v2 run.

**Manual repair loop (fallback):**

**doctor → open the artifacts → edit the selectors → doctor again → resume.**

## Recognize the symptom

| Where | What you see |
| --- | --- |
| Queue job row / log drawer | The run pauses or fails with `selectors_stale` and the message *"The AI site layout changed. Run the selector doctor and update the selectors in Settings."* |
| Novel page chapter table | Per-chapter error badges `EXTRACT_TIMEOUT` / `EXTRACT_EMPTY` whose error message starts with `selectors_stale:` |
| Settings → AI usage & rate limits | Consecutive-failure counter climbing, circuit possibly tripped after 3 failures |

One chapter failing is usually site noise — retry it first (`04-troubleshooting.md`). Every chapter failing is configuration: selectors, login, or quota. The doctor tells you which.

## Step 1 — Run Doctor v2 for self-healing (Phase 2 fast path)

**Settings → Summarizer provider → Run Doctor v2 (live test).** This performs the full staged
mini end-to-end test:

1. Opens the provider URL in a visible browser window (10–30 s).
2. Runs stage-by-stage probes: `page_load`, `input_found`, `send_input`, `response_captured`.
3. For each stage, shows pass/fail and a **suggested fix** when it fails.
4. If any required selector is missing, the **Candidate Finder** scores elements from the live
   DOM (by bounding-box, `role`, aria-label, proximity to the input area) and shows **proposed
   selectors**.
5. For each proposed selector: click **Use** to apply just that key, or click
   **Accept all proposed selectors** to apply all in one step.
6. After accepting, the form reloads with the new selectors. Run Doctor v2 once more to confirm
   `ready`.

> **Tip:** The candidate finder picks the highest-scoring candidate per selector key. If the
> first proposal doesn't work (some sites render multiple composeres), re-run after choosing a
> different value from the JSON manually.

If the fast path gets `ready` and the live-test reply equals `OK`, you are done — go straight
to Step 5.

## Step 2 — Run the basic selector doctor (non-live)

**Settings → Summarizer provider → Run selector doctor.** This opens your
configured Provider URL in a visible browser window (a real page load; it
waits up to 20 s — plus one reload — for a client-rendered app to mount its
composer, so expect 10–30 s, or up to ~70 s on a slow network), probes
**every alternative of every selector key**, and reports one verdict block
under the buttons:

```
Selector doctor — selectors_stale
https://your-ai-chat.example.com
2 required selector key(s) match nothing: input, response_container.
Inspect the saved screenshot/HTML and update the selectors in Settings.
artifacts: <screenshot path>  <html path>
```

The verdict line after `Selector doctor —` is one of:

- `ready` — all required selector keys matched; nothing to fix here (your
  problem is login/quota instead).
- `login_required` — 🧑 **HUMAN**: a login wall / challenge is actually
  visible. The doctor leaves that tab open; sign in inside it (the session
  persists in `%APPDATA%\NovelSummary\ai-profile\`), then run the doctor
  again. A page that is merely still loading is never reported this way.
- `selectors_stale` — a required key (`input` or `response_container`) matched
  nothing; the message names exactly which keys → this page. It is also the
  verdict when the page never became interactive within the readiness window:
  in that case the message says *"this is not a sign-in problem"* and the
  screenshot shows a loading skeleton — check the URL/network/profile before
  editing selectors.
- `unreachable` — the URL did not answer; check it in a normal browser first.
- `error` — something unexpected; check the sidecar stderr lines in the dev
  terminal.

Optional keys with no match (`stop_button` only exists mid-generation, for
example) are noted but do not block. The doctor only observes: it never
solves CAPTCHAs, never clicks, never edits the page.

## Duck.ai (guest mode)

Duck.ai needs no account. The built-in preset's selectors were verified
against the live hydrated page on 2026-11-26: the composer is
`textarea[name='user-prompt']`, the send control's `aria-label` flips from
`Ask` to `Send` as you type, and assistant turns are the
`[data-activeresponse]` blocks. The doctor reporting `ready` with a guest-mode
note is the expected state. The preset stays flagged “needs verification”
until a real chapter saves, because the answer's final DOM shape inside the
assistant block can only be confirmed on a completed turn.

## Google Gemini

The built-in `gemini` preset opens `https://gemini.google.com/app`. Gemini
requires a Google sign-in, so sign in once inside the automation window before
the first run. Its selectors are a best guess (composer
`rich-textarea .ql-editor`, assistant turns in `<model-response>`, buttons
matched by `aria-label`), so the preset is flagged “needs verification” — run
the doctor and check the saved artifacts against the live page before trusting
a long job to it.

## Step 2 — Open the saved artifacts

At the bottom of the doctor report, the artifact paths are shown as two
`code` chips; on disk they are always under

```
%APPDATA%\NovelSummary\artifacts\doctor-{timestamp}\
```

with one screenshot and one HTML dump per run, e.g.
`doctor-20261122-053000.png` and `doctor-20261122-053000.html`. These files
show **exactly what the automation saw** — the same headed profile, the same
page state. Open them:

- The **screenshot** shows the rendered page (logged-out walls and CAPTCHAs
  are obvious here).
- In the **HTML**, search for known text: the input box's placeholder or
  `aria-label`, the send button's label, the first words of any assistant
  reply. The enclosing element's `class`/`data-*` attributes are your new
  selector material. The site's own devtools (F12 in a normal browser) are the
  other good source.

## Step 3 — Edit the selectors JSON in Settings

In **Selectors (JSON)**, update the keys your evidence points at. Rules that
matter:

- **Values are comma-separated alternative lists, tried left to right, first
  match wins.** Keep the old selector and append the new one — the next site
  tweak then still matches the old shape. Example, before → after:

  ```json
  {
    "input": "textarea, [contenteditable='true']",
    "response_container": "[data-message-author-role='assistant'], .assistant-message"
  }
  ```

  → after the site renames things and wraps replies in a new component:

  ```json
  {
    "input": "textarea#chat-input, textarea, [contenteditable='true']",
    "response_container": ".ai-response-bubble, [data-message-author-role='assistant'], .assistant-message"
  }
  ```

- **Phase 2: role/aria/text selectors** are also supported (not just CSS). The
  candidate finder uses these internally; you can write them manually too:

  | Prefix | Example | Matches |
  | --- | --- | --- |
  | `role=` | `role=textbox` | `page.get_by_role('textbox')` |
  | `label=` | `label=Message` | `get_by_label('Message')` |
  | `placeholder=` | `placeholder=Ask anything` | `get_by_placeholder(…)` |
  | `text=` | `text=Send` | `get_by_text('Send')` |
  | (none) | `.my-class` | CSS selector as before |

  Commas between alternatives work the same way as for CSS selectors.

- You only need to set what you changed: the sidecar deep-merges your JSON
  over the frozen defaults in `contracts/summarizer-config.json`.
- The server requires `input`, `send_button` and `response_container` to be
  non-empty strings; other keys may be omitted or empty.
- **A typo'd key name is silently accepted** (deep merge keeps unknown keys)
  and then does nothing. If a selector "won't take", check the spelling
  against the six keys in `02-configuring-the-ai-site.md` (`input`,
  `send_button`, `response_container`, `stop_button`, `new_chat_button`,
  `login_indicator`).
- Invalid JSON is rejected client-side (`Invalid JSON: …`) before anything is
  saved.

Click **Validate** to save-and-check in one step: expected
`Provider settings are valid — saved.`; on any problem the server's verbatim
422 detail appears under the textarea. For example, saving with `input` only
and empty `send_button`/`response_container` produces exactly:

```
summarizer.provider.selectors requires a non-empty string "send_button"; summarizer.provider.selectors requires a non-empty string "response_container"
```

(Plain **Save settings** also saves the provider row.)

## Step 4 — Doctor again

Run the selector doctor once more. Expected: the verdict block now reads
`Selector doctor — ready` with the message `all required selector keys
matched`. Only continue when
it says `ready` — a run started against stale selectors will pause again.

## Step 5 — Resume the interrupted work

| Situation | Action |
| --- | --- |
| Job row shows **PAUSED** (`selectors_stale` pause or circuit trip) | Click **Resume job** on the queue row — the runner re-enters the phase it was in and continues the range. |
| Job row shows **FAILED**, chapters carry error badges | Open the novel page and click **Retry failed chapters** — only the failed chapters are re-run; scraped chapters come from the local cache with zero network requests. |
| Circuit breaker tripped (`circuit_open`) | Fix the cause (done, above), then **Resume job**; if the circuit stays open, **Settings → AI usage & rate limits** offers a manual reset. |

Nothing is lost by pausing: already-summarized chapters are skipped, the daily
quota counter survives restarts by design, and the answer cache (1 hour)
returns identical prompts without touching the site.

## If the site changed something else

- **New CAPTCHA on every load** — do not script around it. Solve it manually
  in the visible window (`captcha_required` pauses the run for exactly this).
- **The input box became an iframe** — CSS selectors cannot reach into
  another document; this needs a code change, not a selector edit (repository
  territory — file it as an issue).
- **Selectors match in the doctor but the run still fails** — re-run the
  doctor *while a job is paused mid-run*: some sites serve different markup
  after N chats. Compare the new artifacts against the old
  `doctor-{timestamp}` folders side by side.
