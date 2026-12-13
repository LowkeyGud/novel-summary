"""NovelSummary AI summarization engine (Phase 1 Agent B).

Drives the user's free web AI chat site through Playwright with a dedicated
browser profile — no HTTP API calls to any AI service. Everything the engine
does is steered by the ``summarizer.provider`` settings row (selectors +
timing), seeded from ``contracts/summarizer-config.json``.

Module map (sub-agent deliverables):

* ``errors``        — stable error codes + the ``SummarizerError`` family (B3)
* ``config``        — ProviderConfig model + loading from the settings table
* ``guard``         — anti-abuse guard: intervals, cooldowns, quota, circuit
  breaker, answer cache, ``GET /api/summarizer/limits`` snapshot (B3)
* ``glossary``      — consistency memory extraction + prompt injection (B3)
* ``prompts``       — prompt templates with glossary injection (B2)
* ``validator``     — summary validation + frozen chapter error codes (B2)
* ``extractor``     — response completion detection + text extraction (B2)
* ``batcher``       — the batching state machine of
  ``contracts/batching-state-machine.md`` + ``summarize_range`` (B2)
* ``browser``       — Playwright persistent-context lifecycle over the
  system Edge/Chrome (B1)
* ``providers``     — ``WebAIProvider`` ABC + selector-driven generic chat
  implementation (B1)
* ``health``        — provider health check (B1)
* ``selector_doctor`` — diagnostics + artifact capture (B1)
"""
