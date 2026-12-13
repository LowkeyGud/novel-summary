"""Comprehensive Scraper v2 tests against the local HTTP fake novel site.

Covers all Phase 1 tasks:
1. SiteAdapter interface + config-driven JSON/YAML adapter dropped in a folder
   (end-to-end via API + scraper) + trafilatura/readability fallback.
2. TOC robustness: pagination, load-more button, AJAX TOC, reverse ordering,
   duplicate & split chapters, gaps & renumbering detection, volume grouping.
3. Content cleaning pipeline: watermarks, "read at xyz" spam, hidden spans,
   unicode/quotes normalization, scene breaks, paragraphs, *italics*/**bold**,
   and unchanged raw HTML cache semantics.
4. "Check for new chapters": diff against DB, add new, flag changed,
   new_chapters_count badge, ack, check-all, scraper.check_on_launch setting.
5. Politeness & resilience: per-domain rate limiting + jitter, exponential
   backoff (tenacity), resumable per-chapter state, Cloudflare/CAPTCHA
   detection & "solve it in the visible window then resume" flow.
6. Chapter quality checks: TOO_SHORT, EMPTY, DUPLICATE, TEASER_LOCKED.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml

from contracts.entities import JobStatus, OutputMode, ScrapeStatus
from jobs.runner import run_job
from scraper import generic, http
from scraper.adapters import SiteAdapter
from scraper.cleaner import SCENE_BREAK_MARKER, clean_text, html_to_lightweight_markup
from scraper.errors import ScrapeError, ScrapeErrorCode, looks_like_captcha
from scraper.quality import assess_chapter_quality
from scraper.rate_limiter import RateLimiter
from scraper.registry import resolve
from scraper.runner import scrape_range
from scraper.toc import analyze_and_normalize_toc, fetch_toc_robust

AUTH = {"Authorization": "Bearer test-token"}


@pytest.fixture(autouse=True)
def _reset_fake_server(fake_sites_server, monkeypatch):
    from scraper import rate_limiter as rl_mod

    fake_sites_server.reset_state()
    monkeypatch.setattr(rl_mod, "_default_limiter", rl_mod.RateLimiter(min_interval=0, jitter=0))
    yield
    fake_sites_server.reset_state()


# ---------------------------------------------------------------------------
# 1. Config-driven SiteAdapter dropped in folder (no code change) + fallback
# ---------------------------------------------------------------------------


def test_adding_site_via_yaml_config_file_end_to_end(
    fake_sites_server, auth_client, repo, temp_data_dir, monkeypatch
) -> None:
    adapters_dir = temp_data_dir / "adapters"
    adapters_dir.mkdir(parents=True, exist_ok=True)
    cfg = {
        "name": "custom-clockwork",
        "url_patterns": [f"^http://127\\.0\\.0\\.1:{fake_sites_server.port}/custom-site/"],
        "toc": {
            "container_selector": ".custom-toc",
            "link_selector": "a.chap-link",
            "next_page_selector": "a.custom-next",
        },
        "metadata": {
            "title_selector": ".custom-book-title",
            "author_selector": ".custom-author",
        },
        "chapter": {
            "title_selector": "h2.custom-chap-title",
            "content_selector": ".custom-prose",
            "next_page_selector": "a.custom-chap-next",
            "next_page_url_pattern": r"\?part=\d+$",
            "remove_selectors": [".custom-junk"],
        },
    }
    cfg_path = adapters_dir / "custom_clockwork.yaml"
    cfg_path.write_text(yaml.safe_dump(cfg), encoding="utf-8")

    # 1. Adapter is automatically resolved & listed via /api/scraper/adapters.
    book_url = f"{fake_sites_server.base_url}/custom-site/book-1"
    adapter = resolve(book_url)
    assert isinstance(adapter, SiteAdapter)
    assert adapter.detect(book_url) is True

    adapters_res = auth_client.get("/api/scraper/adapters")
    assert adapters_res.status_code == 200
    names = [a["name"] for a in adapters_res.json()["adapters"]]
    assert "custom-clockwork" in names

    # 2. Register novel over real HTTP -> paginated TOC (3 chapters) + metadata.
    add_res = auth_client.post("/api/novels", json={"source_url": book_url})
    assert add_res.status_code == 200
    body = add_res.json()
    novel_id = body["novel"]["id"]
    assert body["novel"]["title"] == "The Clockwork Spire"
    assert body["novel"]["author"] == "Ada Lovelace"
    assert len(body["toc"]) == 3

    # 3. Scrape all 3 chapters -> multi-page chapter 1 merges ?part=2, stops before ch-2,
    #    strips .custom-junk + hidden watermark + spam, keeps italics/bold & scene break.
    scrape_res = auth_client.post("/api/scrape", json={"novel_id": novel_id})
    assert scrape_res.status_code == 200
    s_body = scrape_res.json()
    assert (s_body["scraped"], s_body["failed"]) == (3, 0)

    chapters = repo.get_chapters(novel_id)
    ch1 = chapters[0]
    assert ch1.cleaned_text is not None
    assert "*steady*" in ch1.cleaned_text
    assert "**iron**" in ch1.cleaned_text
    assert SCENE_BREAK_MARKER in ch1.cleaned_text
    assert '"Look at the dial,"' in ch1.cleaned_text  # smart quotes normalized
    assert "second landing" in ch1.cleaned_text  # part=2 merged!
    assert "Promotional banner to strip" not in ch1.cleaned_text
    assert "WATERMARK-HIDDEN-SPAM" not in ch1.cleaned_text
    assert "spam-mirror.xyz" not in ch1.cleaned_text
    assert "quiet courtyard" not in ch1.cleaned_text  # did NOT bleed into ch-2!
    # Raw cache semantics preserved
    assert ch1.raw_html_path == f"raw/{novel_id}/1.html"
    assert (temp_data_dir / ch1.raw_html_path).is_file()


def test_adding_site_via_json_config_file(temp_data_dir) -> None:
    adapters_dir = temp_data_dir / "adapters"
    adapters_dir.mkdir(parents=True, exist_ok=True)
    (adapters_dir / "example_json.json").write_text(
        json.dumps(
            {
                "name": "example-json-site",
                "domains": ["jsonnovel.example"],
                "toc": {"link_selector": ".toc a"},
                "chapter": {"content_selector": "#body"},
            }
        ),
        encoding="utf-8",
    )
    adapter = resolve("https://www.jsonnovel.example/book/42")
    assert adapter.name == "example-json-site"
    assert adapter.detect("https://jsonnovel.example/book/42") is True


async def test_readability_fallback_when_trafilatura_misses(monkeypatch) -> None:
    monkeypatch.setattr(generic.trafilatura, "extract", lambda *a, **kw: None)
    html = (
        "<html><head><title>Fallback Story</title></head><body>"
        "<div id='main'><p>When trafilatura returned nothing, readability stepped in "
        "with clean prose and saved the entire chapter without losing a word.</p></div>"
        "</body></html>"
    )
    text = await generic.extract_text(html)
    assert "readability stepped in" in text
    assert len(text) >= generic.MIN_CLEAN_CHARS


# ---------------------------------------------------------------------------
# 2. TOC robustness
# ---------------------------------------------------------------------------


async def test_ajax_toc_and_reversed_toc_over_http(fake_sites_server) -> None:
    ajax_url = f"{fake_sites_server.base_url}/novel/ajax-novel"
    ajax_entries = await resolve(ajax_url).fetch_toc(ajax_url)
    assert [e.title for e in ajax_entries] == [
        "Chapter 1: Async Dawn",
        "Chapter 2: Async Dusk",
    ]
    assert [e.volume for e in ajax_entries] == ["Vol 1", "Vol 1"]

    rev_url = f"{fake_sites_server.base_url}/novel/reversed-toc"
    rev_adapter = resolve(rev_url)
    rev_entries = await rev_adapter.fetch_toc(rev_url)
    assert [e.title for e in rev_entries] == [
        "Chapter 1: First",
        "Chapter 2: Second",
        "Chapter 3: Third",
        "Chapter 4: Fourth",
    ]
    assert rev_adapter.last_toc_analysis is not None
    assert rev_adapter.last_toc_analysis.reversed_corrected is True


async def test_volumes_split_chapters_gaps_and_renumbering(fake_sites_server) -> None:
    complex_url = f"{fake_sites_server.base_url}/novel/complex-toc"
    adapter = resolve(complex_url)
    entries = await adapter.fetch_toc(complex_url)
    analysis = adapter.last_toc_analysis
    assert analysis is not None

    # Split chapters Chapter 2 (1) and Chapter 2 (2) are BOTH kept in order!
    assert [e.title for e in entries] == [
        "Chapter 1: Start",
        "Chapter 2 (1): Split First",
        "Chapter 2 (2): Split Second",
        "Chapter 4: After Gap",
        "Chapter 1: New Arc",
        "Chapter 2: Ascent",
    ]
    assert [e.chapter_index for e in entries] == [1, 2, 3, 4, 5, 6]
    assert analysis.volumes == ["Volume 1: Origins", "Volume 2: Rise"]
    assert analysis.split_chapters_count == 2
    assert (3, 3) in analysis.gaps
    assert 5 in analysis.renumbering_points  # Vol 2 resets to Chapter 1


async def test_load_more_toc_button_flow() -> None:
    clicks = {"n": 0}

    async def fake_fetch(url: str) -> str:
        return (
            "<html><body><ul class='toc'>"
            "<li><a href='https://lm.test/ch-1'>Chapter 1</a></li>"
            "</ul><button class='load-more'>Load More</button></body></html>"
        )

    async def fake_load_more(url: str, selector: str) -> str:
        assert selector == ".load-more"
        clicks["n"] += 1
        return (
            "<html><body><ul class='toc'>"
            "<li><a href='https://lm.test/ch-1'>Chapter 1</a></li>"
            "<li><a href='https://lm.test/ch-2'>Chapter 2</a></li>"
            "<li><a href='https://lm.test/ch-3'>Chapter 3</a></li>"
            "</ul></body></html>"
        )

    analysis = await fetch_toc_robust(
        "https://lm.test/novel",
        fetch_fn=fake_fetch,
        browser_load_more_fn=fake_load_more,
        load_more_selector=".load-more",
    )
    assert clicks["n"] == 1
    assert [e.title for e in analysis.entries] == ["Chapter 1", "Chapter 2", "Chapter 3"]


def test_toc_analysis_dedupes_urls_and_keeps_better_title() -> None:
    from scraper.base import ChapterPreview

    raw = [
        ChapterPreview(chapter_index=1, title="Read first", url="https://s.test/chapter-1"),
        ChapterPreview(chapter_index=2, title="Chapter 1: Real Title", url="https://s.test/chapter-1"),
        ChapterPreview(chapter_index=3, title="Chapter 2: Second", url="https://s.test/chapter-2"),
    ]
    res = analyze_and_normalize_toc(raw)
    assert res.duplicates_removed == 1
    assert len(res.entries) == 2
    assert res.entries[0].title == "Chapter 1: Real Title"


# ---------------------------------------------------------------------------
# 3. Content cleaning pipeline
# ---------------------------------------------------------------------------


def test_cleaning_pipeline_normalizes_unicode_quotes_spam_and_markup() -> None:
    html = """
    <div>
      <p>\u200b“Wake\u00a0up,” she whispered\u200c.</p>
      <p>He found <i>one</i> clue and <strong>two</strong> keys.</p>
      <hr class="scene-break"/>
      <p>Read latest chapters at fake-aggregator.com right now!</p>
      <div class="comments">Leave a comment</div>
      <span style="font-size:0px">secret watermark</span>
      <p>Leave a comment</p>
      <p>Back on the road, the wind rose.</p>
    </div>
    """
    cleaned = html_to_lightweight_markup(html)
    assert '"Wake up," she whispered.' in cleaned
    assert "*one*" in cleaned
    assert "**two**" in cleaned
    assert SCENE_BREAK_MARKER in cleaned
    assert "fake-aggregator.com" not in cleaned
    assert "Leave a comment" not in cleaned
    assert "secret watermark" not in cleaned
    assert "\u200b" not in cleaned
    assert clean_text(cleaned) == cleaned  # idempotent


# ---------------------------------------------------------------------------
# 4. Check for new chapters + launch check setting
# ---------------------------------------------------------------------------


def test_check_for_new_chapters_end_to_end(fake_sites_server, auth_client, repo) -> None:
    novel_url = f"{fake_sites_server.base_url}/novel/updatable-novel"
    add_res = auth_client.post("/api/novels", json={"source_url": novel_url})
    assert add_res.status_code == 200
    novel_id = add_res.json()["novel"]["id"]
    assert len(repo.get_chapters(novel_id)) == 2

    # Remote site publishes 2 new chapters and renames chapter 1.
    fake_sites_server.set_updatable_chapters(4, rename_first=True)
    chk = auth_client.post(f"/api/novels/{novel_id}/check-chapters")
    assert chk.status_code == 200
    data = chk.json()
    assert data["added_count"] == 2
    assert data["changed_count"] == 1
    assert data["changed_chapters"][0]["reason"] == "title_changed"
    assert [c["chapter_index"] for c in data["new_chapters"]] == [3, 4]

    # Library card reflects "2 new chapters"
    novels = auth_client.get("/api/novels").json()["novels"]
    assert novels[0]["new_chapters_count"] == 2

    # Chapter 1 is flagged toc_changed
    chapters = repo.get_chapters(novel_id)
    assert chapters[0].toc_changed is True
    assert chapters[0].title == "Chapter 1: Revised Title"
    assert len(chapters) == 4

    # Acknowledge clears badge & flag
    ack = auth_client.post(f"/api/novels/{novel_id}/ack-new-chapters")
    assert ack.status_code == 200
    novels_after = auth_client.get("/api/novels").json()["novels"]
    assert novels_after[0]["new_chapters_count"] == 0

    # scraper.check_on_launch setting validation
    put_ok = auth_client.put(
        "/api/settings", json={"key": "scraper.check_on_launch", "value": "true"}
    )
    assert put_ok.status_code == 200
    put_bad = auth_client.put(
        "/api/settings", json={"key": "scraper.check_on_launch", "value": '"yes"'}
    )
    assert put_bad.status_code == 422


# ---------------------------------------------------------------------------
# 5. Politeness, backoff, challenge pause & resume
# ---------------------------------------------------------------------------


async def test_rate_limiter_per_domain_with_jitter_and_backoff() -> None:
    now = [100.0]
    sleeps: list[float] = []

    async def fake_sleep(sec: float) -> None:
        sleeps.append(sec)
        now[0] += sec

    limiter = RateLimiter(min_interval=2.0, jitter=0.5, clock=lambda: now[0], sleep=fake_sleep)
    await limiter.acquire("https://a.example/ch-1")
    assert sleeps == []

    # Different domain does not wait
    await limiter.acquire("https://b.example/ch-1")
    assert sleeps == []

    # Same domain waits >= 2.0s + jitter
    waited = await limiter.acquire("https://a.example/ch-2")
    assert 2.0 <= waited <= 2.5

    # Explicit domain backoff (e.g. Retry-After)
    limiter.backoff_domain("https://a.example/ch-3", 5.0)
    waited2 = await limiter.acquire("https://a.example/ch-3")
    assert waited2 >= 5.0


async def test_http_exponential_backoff_retries_503_and_skips_404(fake_sites_server) -> None:
    sleeps: list[float] = []

    async def no_sleep(sec: float) -> None:
        sleeps.append(sec)

    limiter = RateLimiter(min_interval=0, jitter=0)
    # 503 twice then 200 on 3rd attempt
    html = await http.fetch_html(
        f"{fake_sites_server.base_url}/novel/flaky-novel/chapter-1",
        limiter=limiter,
        max_retries=2,
        retry_sleep=no_sleep,
    )
    assert "Recovered story prose" in html
    assert len(sleeps) == 2

    # 404 fails immediately without retrying
    sleeps.clear()
    with pytest.raises(ScrapeError) as exc_info:
        await http.fetch_html(
            f"{fake_sites_server.base_url}/novel/test-novel/chapter-5",
            limiter=limiter,
            max_retries=2,
            retry_sleep=no_sleep,
        )
    assert exc_info.value.code == ScrapeErrorCode.HTTP_404
    assert sleeps == []


def test_captcha_detection_markers() -> None:
    assert looks_like_captcha("<div class='g-recaptcha'></div>") == "recaptcha"
    assert looks_like_captcha("<div class='h-captcha'></div>") == "hcaptcha"
    assert looks_like_captcha("<div class='cf-turnstile'></div>") == "turnstile"
    assert looks_like_captcha("<html><title>Just a moment...</title></html>") == "cloudflare"
    assert looks_like_captcha("<p>" + ("Normal story words. " * 200) + "</p>") is None
    # Live regression: chapter prose contained "In just a moment, those beasts
    # collapsed" and the whole chapter was misread as a Cloudflare wall.
    prose = (
        "<html><head><title>Chapter 2912</title></head><body>"
        + ("Story prose line. " * 3000)
        + "In just a moment, those beasts collapsed.</body></html>"
    )
    assert looks_like_captcha(prose) is None
    # A real interstitial keeps its challenge <title> no matter how big it is.
    assert (
        looks_like_captcha(
            "<html><title>Just a moment...</title><body>" + "x" * 60000 + "</body></html>"
        )
        == "cloudflare"
    )


async def test_job_pauses_on_challenge_and_resumes_after_solve(
    fake_sites_server, repo, temp_data_dir, monkeypatch
) -> None:
    novel = repo.create_novel(
        f"{fake_sites_server.base_url}/novel/test-novel", title="Challenge Novel"
    )
    repo.upsert_chapter(
        novel.id, 1, title="Ch 1", source_url=fake_sites_server.chapter_url(1)
    )
    repo.upsert_chapter(
        novel.id,
        2,
        title="Ch 2",
        source_url=f"{fake_sites_server.base_url}/novel/challenge-novel/chapter-1",
    )
    job = repo.create_job(novel.id, 1, 2, OutputMode.ORIGINAL)

    # The visible browser is opened for the blocked chapter but the check is
    # never solved there (no real browser in tests) -> the job parks PAUSED.
    async def _still_blocked(url: str):
        raise ScrapeError(
            ScrapeErrorCode.CLOUDFLARE_BLOCK,
            "turnstile challenge detected — solve it in the visible browser window, then resume",
            url=url,
            challenge_kind="turnstile",
        )

    monkeypatch.setattr("scraper.playwright_scraper.render_and_extract", _still_blocked)

    # First run: Ch 1 scrapes & caches; Ch 2 hits Cloudflare Turnstile -> PAUSED.
    await run_job(job.id, repo)
    paused = repo.get_job(job.id)
    assert paused is not None
    assert paused.status == JobStatus.PAUSED
    assert paused.current_phase == "SCRAPING"
    assert paused.current_chapter_index == 2
    assert "solve it in the visible browser window" in (paused.error_message or "").lower()

    ch1 = repo.get_chapter(novel.id, 1)
    assert ch1 is not None and ch1.scrape_status == ScrapeStatus.SCRAPED

    # User solves challenge in visible window -> resume job!
    fake_sites_server.state["challenge_solved"] = True
    repo.update_job_status(job.id, JobStatus.QUEUED)
    await run_job(job.id, repo)

    done = repo.get_job(job.id)
    assert done is not None
    assert done.status == JobStatus.DONE
    ch2 = repo.get_chapter(novel.id, 2)
    assert ch2 is not None and ch2.scrape_status == ScrapeStatus.SCRAPED
    assert "Story resumed cleanly" in (ch2.cleaned_text or "")


async def test_http_challenge_opens_the_visible_browser_instead_of_pausing(
    fake_sites_server, repo, temp_data_dir, monkeypatch
) -> None:
    """An HTTP-fetch wall must be handed to the visible browser, not just paused.

    The promise in the pause message ("solve it in the visible browser window")
    only held for the browser path: a chapter blocked during the plain httpx
    fetch paused the job without any window ever being opened.
    """
    novel = repo.create_novel(
        f"{fake_sites_server.base_url}/novel/test-novel", title="Challenge Novel"
    )
    url = f"{fake_sites_server.base_url}/novel/challenge-novel/chapter-1"
    repo.upsert_chapter(novel.id, 1, title="Ch 1", source_url=url)

    opened: list[str] = []

    async def _render(render_url: str):
        opened.append(render_url)
        fake_sites_server.state["challenge_solved"] = True
        return await generic.fetch_chapter_generic(render_url)

    monkeypatch.setattr("scraper.playwright_scraper.render_and_extract", _render)

    result = await scrape_range(repo, novel.id, pause_on_challenge=True)

    assert opened == [url]
    assert result.scraped == 1
    chapter = repo.get_chapter(novel.id, 1)
    assert chapter is not None and chapter.scrape_status == ScrapeStatus.SCRAPED
    assert "Story resumed cleanly" in (chapter.cleaned_text or "")


# ---------------------------------------------------------------------------
# 6. Chapter quality checks
# ---------------------------------------------------------------------------


async def test_chapter_quality_checks_flag_short_duplicate_teaser_and_empty(
    fake_sites_server, repo, temp_data_dir
) -> None:
    assert assess_chapter_quality("") == "EMPTY"
    assert assess_chapter_quality("tiny") == "EMPTY"

    novel_url = f"{fake_sites_server.base_url}/novel/quality-novel"
    toc = await resolve(novel_url).fetch_toc(novel_url)
    novel = repo.create_novel(novel_url, title="Quality Novel")
    for entry in toc:
        repo.upsert_chapter(novel.id, entry.chapter_index, title=entry.title, source_url=entry.url)

    res = await scrape_range(repo, novel.id)
    assert res.scraped == 4
    chapters = repo.get_chapters(novel.id)
    assert chapters[0].quality_flag is None  # normal long chapter
    assert chapters[1].quality_flag == "TOO_SHORT"
    assert chapters[2].quality_flag == "DUPLICATE: matches chapter 1"
    assert chapters[3].quality_flag == "TEASER_LOCKED"
