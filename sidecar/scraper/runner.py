"""``scrape_range`` — incremental scrape orchestrator with quality & challenge handling."""

from __future__ import annotations

from typing import Callable, Dict, List, Optional, Sequence

from contracts.entities import JobLogLevel, ScrapeFailure, ScrapeResponse, ScrapeStatus

from logging_config import get_logger, log_context
from scraper import cache
from scraper.base import NovelAdapter
from scraper.errors import ScrapeError, ScrapeErrorCode, classify_exception
from scraper.quality import assess_chapter_quality, content_hash

logger = get_logger("sidecar.scraper.runner")

#: ``on_progress(chapter_index, kind, error_code)`` where kind is one of
#: ``"scraped" | "skipped" | "failed"`` and ``error_code`` is non-None only
#: for failures (a ``ScrapeErrorCode`` value string).
ProgressFn = Callable[[int, str, Optional[str]], None]

__all__ = ["ProgressFn", "ScrapeChallengePaused", "scrape_range"]


class ScrapeChallengePaused(Exception):
    """Raised when ``pause_on_challenge=True`` and Cloudflare/CAPTCHA is hit."""

    def __init__(self, chapter_index: int, error: ScrapeError) -> None:
        self.chapter_index = chapter_index
        self.error = error
        super().__init__(error.message)


async def _fetch_chapter(
    adapter: NovelAdapter,
    url: str,
    *,
    pause_on_challenge: bool,
):
    """Fetch one chapter, handing a Cloudflare wall to the visible browser.

    The wall usually surfaces from the plain HTTP fetch, where no browser
    window exists yet — so the "solve it in the visible browser window" pause
    used to promise a window that was never opened. Retrying through
    :func:`scraper.playwright_scraper.render_and_extract` uses the shared
    session: it escalates a headless scrape, opens the blocked URL in the
    system Edge/Chrome window and waits for the check to clear. Solved → the
    chapter comes back from the rendered DOM and scraping carries on.
    Still blocked → the browser leaves the tab open and the raised error pauses
    the job.
    """
    try:
        return await adapter.fetch_chapter(url)
    except ScrapeError as exc:
        if not pause_on_challenge or exc.code != ScrapeErrorCode.CLOUDFLARE_BLOCK:
            raise
        logger.warning(
            "chapter blocked by %s — retrying in the visible browser",
            exc.challenge_kind or "challenge",
        )
        from scraper.playwright_scraper import render_and_extract  # lazy: playwright

        try:
            return await render_and_extract(url)
        except ScrapeError as browser_exc:
            if browser_exc.code == ScrapeErrorCode.CLOUDFLARE_BLOCK:
                raise  # tab left open by the browser; the caller pauses the job
            logger.warning("visible-browser retry failed: %s", browser_exc.message)
            raise exc from browser_exc


async def scrape_range(
    repo,
    novel_id: int,
    start_index: Optional[int] = None,
    end_index: Optional[int] = None,
    *,
    adapter: Optional[NovelAdapter] = None,
    on_progress: Optional[ProgressFn] = None,
    on_chapter_start: Optional[Callable[[int], None]] = None,
    job_id: Optional[int] = None,
    store_raw: bool = True,
    pause_on_challenge: bool = False,
    chapter_indices: Optional[Sequence[int]] = None,
) -> ScrapeResponse:
    """Scrape the inclusive chapter-index range of one novel, incrementally."""
    novel = repo.get_novel(novel_id)
    if novel is None:
        raise ValueError("novel not found")

    if adapter is None:
        from scraper.registry import resolve

        adapter = resolve(novel.source_url)

    # Precompute content hashes of already-scraped chapters for duplicate detection.
    existing_hashes: Dict[str, int] = {}
    for ch in repo.get_chapters(novel_id):
        if ch.cleaned_text:
            existing_hashes.setdefault(content_hash(ch.cleaned_text), ch.chapter_index)

    chapters = repo.get_chapters(novel_id, start_index, end_index)
    if chapter_indices is not None:
        target_set = set(chapter_indices)
        chapters = [c for c in chapters if c.chapter_index in target_set]

    scraped = skipped = failed = 0
    failures: List[ScrapeFailure] = []

    def _notify(chapter_index: int, kind: str, error_code: Optional[str]) -> None:
        if on_progress is not None:
            on_progress(chapter_index, kind, error_code)

    def _log(level: JobLogLevel, message: str, chapter_index: Optional[int] = None) -> None:
        if job_id is not None:
            repo.append_job_log(job_id, level, message, chapter_index=chapter_index)

    for chapter in chapters:
        idx = chapter.chapter_index
        with log_context(job_id=job_id, chapter_index=idx):
            if on_chapter_start is not None:
                on_chapter_start(idx)

            # 1. Cache short-circuit — zero network for already-scraped text.
            if cache.is_cached(chapter):
                skipped += 1
                _notify(idx, "skipped", None)
                _log(JobLogLevel.INFO, "skipped (cached)", chapter_index=idx)
                logger.info("chapter skipped (cached)")
                continue

            # 2. Fetch + quality check + persist.
            try:
                if not chapter.source_url:
                    raise ScrapeError(ScrapeErrorCode.UNKNOWN, "chapter has no source_url")
                content = await _fetch_chapter(
                    adapter,
                    chapter.source_url,
                    pause_on_challenge=pause_on_challenge,
                )
                quality_flag = content.quality_flag or assess_chapter_quality(
                    content.cleaned_text,
                    existing_hashes=existing_hashes,
                    current_index=idx,
                )
                if content.cleaned_text:
                    existing_hashes.setdefault(content_hash(content.cleaned_text), idx)
                cache.save_scraped_content(
                    repo,
                    novel_id,
                    idx,
                    content,
                    store_raw=store_raw,
                    quality_flag=quality_flag,
                )
            except ScrapeError as exc:
                if pause_on_challenge and exc.code == ScrapeErrorCode.CLOUDFLARE_BLOCK:
                    raise ScrapeChallengePaused(idx, exc) from exc
                code, message = exc.code, exc.message
                if exc.code == ScrapeErrorCode.EMPTY_CONTENT:
                    lowered = message.lower()
                    if "locked" in lowered or "paywall" in lowered or "teaser" in lowered:
                        repo.update_chapter_quality(novel_id, idx, "TEASER_LOCKED")
                    else:
                        repo.update_chapter_quality(novel_id, idx, "EMPTY")
            except Exception as exc:  # classified, recorded, never fatal here
                code, message = classify_exception(exc), str(exc)[:500]
            else:
                scraped += 1
                _notify(idx, "scraped", None)
                if quality_flag:
                    _log(
                        JobLogLevel.INFO,
                        f"chapter {idx} scraped (quality: {quality_flag})",
                        chapter_index=idx,
                    )
                    logger.warning("chapter scraped with quality flag: %s", quality_flag)
                else:
                    _log(JobLogLevel.INFO, f"chapter {idx} scraped", chapter_index=idx)
                    logger.info("chapter scraped")
                continue

            # 3. Failure path.
            failed += 1
            repo.update_chapter_scrape_status(
                novel_id,
                idx,
                ScrapeStatus.FAILED,
                error_code=code.value,
                error_message=message,
            )
            failures.append(
                ScrapeFailure(chapter_index=idx, error_code=code.value, error_message=message)
            )
            _notify(idx, "failed", code.value)
            _log(JobLogLevel.ERROR, f"chapter {idx} failed: {code.value}: {message}", chapter_index=idx)
            logger.warning("chapter scrape failed: %s: %s", code.value, message)

    return ScrapeResponse(
        novel_id=novel_id,
        requested=len(chapters),
        scraped=scraped,
        skipped=skipped,
        failed=failed,
        failures=failures,
    )
