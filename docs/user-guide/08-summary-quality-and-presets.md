# 08 — Summary presets, quality tools and the glossary

Phase 4 gives you control over *how* chapters are summarized and *how good* the result
is. Every prompt still contains **only the current chapter** — there is no rolling
memory, and nothing is sent to a cloud service of ours.

## Presets

A preset is a named prompt template. The built-ins are:

| Preset | Best for |
| --- | --- |
| Brief | quick refreshers |
| Standard | the default |
| Detailed | long chapters you want fully recorded |
| Plot beats | following the plot, not the prose |
| Recap for a returning reader | remembering where you stopped |
| Character focused | who changed and why |
| Spoiler-light | hiding late reveals |
| Custom (your own prompt) | anything else |

Edit them in **Settings → Summary presets**:

1. Pick a preset. The textarea shows its current template; the label reads
   *(customized)* when you have an override.
2. Write the template. Available variables: `{title}`, `{index}`, `{text}`, `{novel}`,
   `{language}`, `{length_target}`. If you leave out `{text}`, the chapter body is
   appended automatically — you can write only instructions.
3. **Live preview** renders the exact prompt with a sample chapter. Nothing is sent.
4. **Save template**, or **Reset built-in** to drop your override.

An override applies to every new job that uses that preset. Jobs already running keep
the prompt they started with.

Below the editor, **Which preset works best** lists the local 👍/👎 counts per preset.
Those counts come from the ratings you give in the chapter quality panel (see below);
they never leave your machine.

## Per-novel settings

Open a novel and press **Summary settings**:

- **Preset for this novel** — overrides the global default for this book only.
- **Output language** and **Summary length** — what the model should write.
- **Use the glossary in prompts** — off by default (see below).
- **Batch short chapters** — packs 2–3 short chapters into one message. Off by default.
- **Split very long chapters** — summarizes parts, then merges them into one summary.
  On by default.

These apply to the **next** job; a queued or running job is unaffected.

## The glossary (optional)

The glossary is a short, fixed list of names and terms that you write once. When
*Use the glossary in prompts* is on, every prompt starts with that list, so the model
spells "Lin Feng" the same way every chapter. It is the only thing shared between
chapters, and it is **off by default**.

In **Summary settings → Static glossary**: add a term, an optional definition and a
type (character / place / item / concept), or remove terms you no longer want. Your
terms are injected before any auto-extracted terms, so they always win.

## The quality panel

Every summarized chapter row has a **Quality** button. It opens:

- **Regenerate with preset** — queues a single-chapter job with the preset you pick.
  The existing summary stays active until the job finishes; the button shows the job
  id. Press **Refresh versions** afterwards (regeneration runs in the background).
- **👍 / 👎** — rate the active summary. Press the same thumb again to clear the
  rating. Ratings are local and feed the per-preset stats.
- **Version history** — every stored version with its preset, source
  (`summary` / merge / restore), date, character count and rating.
- **Compare** — shows the active summary and the selected version side by side.
- **Restore** — makes an older version active immediately, with no AI call.

Version history is kept per chapter and survives restarts; deleting the novel deletes
its versions.

## What happens when the model misbehaves

Every reply is checked before it is saved:

| Code | Meaning |
| --- | --- |
| `wrong_chapter:` | the reply is for a different chapter (detected only from an opening heading) |
| `instruction_summary:` | a refusal or the prompt echoed back |
| `continue_stub:` | "continued in the next chapter" instead of a summary |
| `language_mismatch:` | the reply is in the wrong language/script |
| `summary_too_short` / `summary_too_long` | far outside the preset's length target |

A failing reply triggers a **corrective retry in the same chat** (default 2 attempts,
configurable via `summarizer.quality_retries`). If the model still fails, the chapter is
marked failed with one of the usual frozen error codes and the quality flag tells you
why. Retry the chapter from the queue as usual.

## Limits

- Batching is retry-safe at the message level only: a bad block in a packed reply fails
  that chapter without a per-block corrective retry.
- Parallel lanes always use one chapter per message (no batching, no split/merge).
- Regeneration is asynchronous; the panel does not live-update, press *Refresh versions*.
