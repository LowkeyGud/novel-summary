"""NovelSummary scraping engine (Phase 1, Agent A).

Submodules:

* ``base``           — frozen ``NovelAdapter`` interface + DTOs
* ``http``           — shared rate-limited httpx fetching
* ``rate_limiter``   — per-domain minimum-interval limiter
* ``errors``         — error classification (chapters.error_code vocabulary)
* ``paths``          — data-dir helpers (raw HTML storage, browser profile)
* ``browser``        — Playwright persistent-context manager (system Edge, headed)
* ``toc``            — generic TOC parser for unsupported sites
* ``registry``       — adapter selection (first ``can_handle`` match, generic fallback)
* ``generic``        — trafilatura-based chapter extraction
* ``cleaner``        — text post-processing (nav/ads/author-notes stripping)
* ``playwright_scraper`` — JS-rendered chapter extraction fallback
* ``cache``          — incremental skip/store logic
* ``runner``         — ``scrape_range`` orchestrator
* ``adapters``       — site-specific ``NovelAdapter`` implementations
"""

from __future__ import annotations
