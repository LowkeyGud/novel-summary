"""Tests for the Phase 1-A scraping engine core: scraper.cache,
scraper.runner.scrape_range and the POST /api/scrape endpoint.

NO network and NO browser: adapters are fakes; the site adapter is injected
either directly (adapter=...) or through a faked ``scraper.registry`` so the
suite never depends on A1's registry/adapters having landed.
"""

from __future__ import annotations

import asyncio
import sys
import types

import pytest
from fastapi.testclient import TestClient

from contracts.entities import (
    Chapter,
    JobLogLevel,
    OutputMode,
    ScrapeStatus,
)

from scraper import cache as scraper_cache
from scraper import runner as scraper_runner
from scraper.base import ChapterContent, NovelAdapter
from scraper.errors import ScrapeError, ScrapeErrorCode

AUTH = {"Authorization": "Bearer test-token"}

BASE = "https://fake.test/ch"


# ---------------------------------------------------------------------------
# Fakes + helpers
# ---------------------------------------------------------------------------


class FakeAdapter(NovelAdapter):
    """Canned adapter: per-URL ChapterContent and/or per-URL exception,
    with a call counter used to prove cached chapters never hit the
    network."""

    name = "fake"
    sites = ("fake.test",)

    def __init__(self, contents=None, failures=None, toc=None):
        self.contents: dict[str, ChapterContent] = dict(contents or {})
        self.failures: dict[str, Exception] = dict(failures or {})
        self.toc = list(toc or [])
        self.calls: list[str] = []

    def can_handle(self, url: str) -> bool:
        return True

    async def fetch_toc(self, url: str):
        return list(self.toc)

    async def fetch_chapter(self, url: str) -> ChapterContent:
        self.calls.append(url)
        if url in self.failures:
            raise self.failures[url]
        return self.contents[url]

    async def fetch_metadata(self, url: str):
        return None


def install_fake_registry(monkeypatch, adapter):
    """Point ``scraper.registry.resolve`` at ``adapter`` regardless of
    whether A1's real registry module has landed: both the ``sys.modules``
    entry and the ``scraper`` package attribute are faked (monkeypatch
    restores both afterwards)."""
    import scraper

    fake = types.ModuleType("scraper.registry")
    fake.resolve = lambda url: adapter
    monkeypatch.setitem(sys.modules, "scraper.registry", fake)
    monkeypatch.setattr(scraper, "registry", fake, raising=False)
    return fake


@pytest.fixture()
def instant_rate_limiter():
    """Zero-interval process-wide limiter, restored after the test (the
    frozen modules must be usable at their defaults outside this file)."""
    from scraper.rate_limiter import RateLimiter, get_rate_limiter, set_rate_limiter

    previous = get_rate_limiter()
    set_rate_limiter(RateLimiter(min_interval=0))
    yield
    set_rate_limiter(previous)


def seed_novel(repo, n_chapters: int = 5):
    novel = repo.create_novel("https://fake.test/novel/demo", title="Demo Novel")
    for i in range(1, n_chapters + 1):
        repo.upsert_chapter(novel.id, i, title=f"Chapter {i}", source_url=f"{BASE}/{i}")
    return novel


def make_contents(n_chapters: int = 5) -> dict[str, ChapterContent]:
    return {
        f"{BASE}/{i}": ChapterContent(
            url=f"{BASE}/{i}",
            title=f"Chapter {i}",
            raw_html=f"<html><body>raw {i}</body></html>",
            cleaned_text=f"cleaned text of chapter {i} with words",
        )
        for i in range(1, n_chapters + 1)
    }


def run(coro):
    """Run a scrape_range coroutine from a sync test (no pytest-asyncio
    config dependency)."""
    return asyncio.run(coro)


# ---------------------------------------------------------------------------
# scraper.cache
# ---------------------------------------------------------------------------


def test_is_cached_requires_scraped_status_and_text(repo):
    novel = repo.create_novel("https://fake.test/novel/cache", title="Cache")
    repo.upsert_chapter(novel.id, 1, title="One")

    chapter = repo.get_chapters(novel.id)[0]
    assert chapter.scrape_status == ScrapeStatus.PENDING
    assert scraper_cache.is_cached(chapter) is False

    repo.update_chapter_scrape_status(novel.id, 1, ScrapeStatus.SCRAPED)
    chapter = repo.get_chapters(novel.id)[0]
    assert scraper_cache.is_cached(chapter) is False  # SCRAPED but no text

    repo.upsert_chapter(novel.id, 1, cleaned_text="once upon a time")
    chapter = repo.get_chapters(novel.id)[0]
    assert scraper_cache.is_cached(chapter) is True


def test_save_scraped_content_writes_raw_and_clears_stale_errors(repo, tmp_path, monkeypatch):
    monkeypatch.setenv("NOVEL_SUMMARY_DATA_DIR", str(tmp_path))
    novel = repo.create_novel("https://fake.test/novel/save", title="Save")
    repo.upsert_chapter(novel.id, 1, title="One", source_url=f"{BASE}/1")
    # Simulate a previous failed attempt with stale error fields.
    repo.update_chapter_scrape_status(
        novel.id, 1, ScrapeStatus.FAILED, error_code="TIMEOUT", error_message="old failure"
    )

    content = ChapterContent(
        url=f"{BASE}/1", title="One", raw_html="<html>raw 1</html>", cleaned_text="hello brave world"
    )
    chapter = scraper_cache.save_scraped_content(repo, novel.id, 1, content)

    assert chapter.scrape_status == ScrapeStatus.SCRAPED
    assert chapter.cleaned_text == "hello brave world"
    assert chapter.word_count == 3
    assert chapter.raw_html_path == f"raw/{novel.id}/1.html"  # relative posix, portable
    assert chapter.error_code is None and chapter.error_message is None  # plain SET cleared them

    raw_file = tmp_path / "raw" / str(novel.id) / "1.html"
    assert raw_file.is_file()
    assert raw_file.read_text(encoding="utf-8") == "<html>raw 1</html>"


def test_save_scraped_content_store_raw_false_skips_file(repo, tmp_path, monkeypatch):
    monkeypatch.setenv("NOVEL_SUMMARY_DATA_DIR", str(tmp_path))
    novel = repo.create_novel("https://fake.test/novel/noraw", title="NoRaw")
    repo.upsert_chapter(novel.id, 2, title="Two", source_url=f"{BASE}/2")

    content = ChapterContent(url=f"{BASE}/2", raw_html="<html/>", cleaned_text="two words here")
    chapter = scraper_cache.save_scraped_content(repo, novel.id, 2, content, store_raw=False)

    assert chapter.scrape_status == ScrapeStatus.SCRAPED
    assert chapter.raw_html_path is None
    assert chapter.word_count == 3
    assert not (tmp_path / "raw").exists()


def test_resolve_raw_path_joins_data_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("NOVEL_SUMMARY_DATA_DIR", str(tmp_path))
    resolved = scraper_cache.resolve_raw_path("raw/3/7.html")
    assert resolved == tmp_path / "raw" / "3" / "7.html"


# ---------------------------------------------------------------------------
# scraper.runner.scrape_range — happy path
# ---------------------------------------------------------------------------


def test_scrape_range_scrapes_all_and_writes_raw_files(repo, tmp_path, monkeypatch, instant_rate_limiter):
    monkeypatch.setenv("NOVEL_SUMMARY_DATA_DIR", str(tmp_path))
    novel = seed_novel(repo, 5)
    adapter = FakeAdapter(make_contents(5))

    response = run(scraper_runner.scrape_range(repo, novel.id, adapter=adapter))

    assert (response.requested, response.scraped, response.skipped, response.failed) == (5, 5, 0, 0)
    assert response.failures == []
    assert response.novel_id == novel.id

    chapters = repo.get_chapters(novel.id)
    assert [c.scrape_status for c in chapters] == [ScrapeStatus.SCRAPED] * 5
    for c in chapters:
        assert isinstance(c, Chapter)
        assert c.cleaned_text == f"cleaned text of chapter {c.chapter_index} with words"
        assert c.word_count == len(c.cleaned_text.split())
        assert c.raw_html_path == f"raw/{novel.id}/{c.chapter_index}.html"
        raw_file = tmp_path / "raw" / str(novel.id) / f"{c.chapter_index}.html"
        assert raw_file.is_file()
        assert raw_file.read_text(encoding="utf-8") == f"<html><body>raw {c.chapter_index}</body></html>"


def test_scrape_range_respects_index_range(repo, tmp_path, monkeypatch, instant_rate_limiter):
    monkeypatch.setenv("NOVEL_SUMMARY_DATA_DIR", str(tmp_path))
    novel = seed_novel(repo, 5)
    adapter = FakeAdapter(make_contents(5))

    response = run(scraper_runner.scrape_range(repo, novel.id, 2, 4, adapter=adapter))

    assert (response.requested, response.scraped, response.failed) == (3, 3, 0)
    assert sorted(adapter.calls) == [f"{BASE}/2", f"{BASE}/3", f"{BASE}/4"]
    statuses = {c.chapter_index: c.scrape_status for c in repo.get_chapters(novel.id)}
    assert statuses == {
        1: ScrapeStatus.PENDING,
        2: ScrapeStatus.SCRAPED,
        3: ScrapeStatus.SCRAPED,
        4: ScrapeStatus.SCRAPED,
        5: ScrapeStatus.PENDING,
    }


def test_scrape_range_rerun_skips_cached_with_zero_network(repo, tmp_path, monkeypatch, instant_rate_limiter):
    monkeypatch.setenv("NOVEL_SUMMARY_DATA_DIR", str(tmp_path))
    novel = seed_novel(repo, 5)
    adapter = FakeAdapter(make_contents(5))

    first = run(scraper_runner.scrape_range(repo, novel.id, adapter=adapter))
    assert first.scraped == 5
    calls_after_first = list(adapter.calls)
    assert len(calls_after_first) == 5

    # Re-run: every chapter is cached -> skipped, adapter never called again.
    second = run(scraper_runner.scrape_range(repo, novel.id, adapter=adapter))
    assert (second.requested, second.scraped, second.skipped, second.failed) == (5, 0, 5, 0)
    assert second.failures == []
    assert adapter.calls == calls_after_first  # zero network on the re-run


def test_scrape_range_progress_callbacks_in_order(repo, tmp_path, monkeypatch, instant_rate_limiter):
    monkeypatch.setenv("NOVEL_SUMMARY_DATA_DIR", str(tmp_path))
    novel = seed_novel(repo, 3)
    adapter = FakeAdapter(make_contents(3))

    events: list[tuple[int, str, str | None]] = []
    run(
        scraper_runner.scrape_range(
            repo, novel.id, adapter=adapter, on_progress=lambda idx, kind, code: events.append((idx, kind, code))
        )
    )
    assert events == [(1, "scraped", None), (2, "scraped", None), (3, "scraped", None)]

    # Progress is in chapter order even when some chapters fail. Chapter 2
    # is reset to PENDING (simulating an interrupted run) so it is re-fetched.
    repo.update_chapter_scrape_status(novel.id, 2, ScrapeStatus.PENDING)
    adapter2 = FakeAdapter(
        make_contents(3), failures={f"{BASE}/2": ScrapeError(ScrapeErrorCode.TIMEOUT, "slow site")}
    )
    events2: list[tuple[int, str, str | None]] = []
    run(
        scraper_runner.scrape_range(
            repo, novel.id, adapter=adapter2, on_progress=lambda idx, kind, code: events2.append((idx, kind, code))
        )
    )
    # Chapters 1 and 3 are cached now -> skipped; 2 fails again.
    assert events2 == [(1, "skipped", None), (2, "failed", "TIMEOUT"), (3, "skipped", None)]


# ---------------------------------------------------------------------------
# scraper.runner.scrape_range — failure handling
# ---------------------------------------------------------------------------


def test_scrape_range_failure_continues_and_retry_fetches_only_failed(
    repo, tmp_path, monkeypatch, instant_rate_limiter
):
    monkeypatch.setenv("NOVEL_SUMMARY_DATA_DIR", str(tmp_path))
    novel = seed_novel(repo, 5)
    contents = make_contents(5)
    fail_url = f"{BASE}/3"
    adapter = FakeAdapter(
        contents, failures={fail_url: ScrapeError(ScrapeErrorCode.HTTP_404, "chapter page missing")}
    )

    events: list[tuple[int, str, str | None]] = []
    response = run(
        scraper_runner.scrape_range(
            repo, novel.id, adapter=adapter, on_progress=lambda idx, kind, code: events.append((idx, kind, code))
        )
    )

    # The run CONTINUED past the failed chapter (order proves it).
    assert adapter.calls == [f"{BASE}/{i}" for i in range(1, 6)]
    assert (response.scraped, response.skipped, response.failed) == (4, 0, 1)
    assert response.requested == 5
    assert [f.chapter_index for f in response.failures] == [3]
    assert response.failures[0].error_code == "HTTP_404"
    assert "chapter page missing" in response.failures[0].error_message
    assert events == [
        (1, "scraped", None),
        (2, "scraped", None),
        (3, "failed", "HTTP_404"),
        (4, "scraped", None),
        (5, "scraped", None),
    ]

    rows = {c.chapter_index: c for c in repo.get_chapters(novel.id)}
    assert rows[3].scrape_status == ScrapeStatus.FAILED
    assert rows[3].error_code == "HTTP_404"
    assert "chapter page missing" in rows[3].error_message
    assert rows[1].scrape_status == ScrapeStatus.SCRAPED

    # Retry run with a fixed adapter: ONLY the failed chapter is fetched;
    # the rest come from cache.
    retry_adapter = FakeAdapter(contents)
    retry = run(scraper_runner.scrape_range(repo, novel.id, adapter=retry_adapter))
    assert retry_adapter.calls == [fail_url]
    assert (retry.scraped, retry.skipped, retry.failed) == (1, 4, 0)
    rows = {c.chapter_index: c for c in repo.get_chapters(novel.id)}
    assert rows[3].scrape_status == ScrapeStatus.SCRAPED
    assert rows[3].error_code is None and rows[3].error_message is None  # stale errors cleared


def test_scrape_range_classifies_unexpected_exceptions(repo, tmp_path, monkeypatch, instant_rate_limiter):
    monkeypatch.setenv("NOVEL_SUMMARY_DATA_DIR", str(tmp_path))
    novel = seed_novel(repo, 2)
    adapter = FakeAdapter(make_contents(2), failures={f"{BASE}/2": ValueError("boom")})

    response = run(scraper_runner.scrape_range(repo, novel.id, adapter=adapter))

    assert (response.scraped, response.failed) == (1, 1)
    assert response.failures[0].chapter_index == 2
    assert response.failures[0].error_code == "UNKNOWN"  # classify_exception(ValueError)
    assert response.failures[0].error_message == "boom"

    row = repo.get_chapters(novel.id, 2, 2)[0]
    assert row.scrape_status == ScrapeStatus.FAILED
    assert row.error_code == "UNKNOWN"
    assert row.error_message == "boom"


def test_scrape_range_missing_source_url_marks_failed_without_fetching(
    repo, tmp_path, monkeypatch, instant_rate_limiter
):
    monkeypatch.setenv("NOVEL_SUMMARY_DATA_DIR", str(tmp_path))
    novel = repo.create_novel("https://fake.test/novel/nourl", title="NoUrl")
    repo.upsert_chapter(novel.id, 1, title="Orphan")  # no source_url
    adapter = FakeAdapter()  # would KeyError on fetch — must never be called

    response = run(scraper_runner.scrape_range(repo, novel.id, adapter=adapter))

    assert adapter.calls == []  # no network attempted
    assert response.failed == 1
    assert response.failures[0].error_code == "UNKNOWN"
    assert response.failures[0].error_message == "chapter has no source_url"
    row = repo.get_chapters(novel.id)[0]
    assert row.scrape_status == ScrapeStatus.FAILED


def test_scrape_range_unknown_novel_raises_value_error(repo):
    with pytest.raises(ValueError, match="novel not found"):
        run(scraper_runner.scrape_range(repo, 999_999, adapter=FakeAdapter()))


# ---------------------------------------------------------------------------
# scraper.runner.scrape_range — job logs (Phase 2 wiring)
# ---------------------------------------------------------------------------


def test_scrape_range_appends_job_logs_when_job_id_given(repo, tmp_path, monkeypatch, instant_rate_limiter):
    monkeypatch.setenv("NOVEL_SUMMARY_DATA_DIR", str(tmp_path))
    novel = seed_novel(repo, 3)
    job = repo.create_job(novel.id, 1, 3, OutputMode.SUMMARY)
    adapter = FakeAdapter(
        make_contents(3), failures={f"{BASE}/3": ScrapeError(ScrapeErrorCode.HTTP_404, "gone")}
    )

    response = run(scraper_runner.scrape_range(repo, novel.id, adapter=adapter, job_id=job.id))
    assert response.failed == 1

    logs = repo.list_job_logs(job.id)  # newest first
    assert len(logs) == 3  # 2 scraped (info) + 1 failed (error); no skip lines
    by_chapter = {log.chapter_index: log for log in logs}
    assert set(by_chapter) == {1, 2, 3}
    assert by_chapter[1].level == JobLogLevel.INFO
    assert by_chapter[2].level == JobLogLevel.INFO
    assert by_chapter[3].level == JobLogLevel.ERROR
    assert "HTTP_404" in by_chapter[3].message


def test_scrape_range_no_job_logs_without_job_id(repo, tmp_path, monkeypatch, instant_rate_limiter):
    monkeypatch.setenv("NOVEL_SUMMARY_DATA_DIR", str(tmp_path))
    novel = seed_novel(repo, 2)
    job = repo.create_job(novel.id, 1, 2, OutputMode.SUMMARY)
    adapter = FakeAdapter(make_contents(2))

    run(scraper_runner.scrape_range(repo, novel.id, adapter=adapter, job_id=None))

    assert repo.list_job_logs(job.id) == []


# ---------------------------------------------------------------------------
# POST /api/scrape endpoint
# ---------------------------------------------------------------------------


def test_scrape_endpoint_returns_counts(client: TestClient, repo, tmp_path, monkeypatch, instant_rate_limiter):
    monkeypatch.setenv("NOVEL_SUMMARY_DATA_DIR", str(tmp_path))
    novel = seed_novel(repo, 3)
    adapter = FakeAdapter(make_contents(3))
    install_fake_registry(monkeypatch, adapter)  # runner resolves via registry (adapter=None)

    response = client.post("/api/scrape", headers=AUTH, json={"novel_id": novel.id})

    assert response.status_code == 200
    assert response.headers.get("X-Stub") is None
    assert response.json() == {
        "novel_id": novel.id,
        "requested": 3,
        "scraped": 3,
        "skipped": 0,
        "failed": 0,
        "failures": [],
    }


def test_scrape_endpoint_range_params_and_cached_skips(
    client: TestClient, repo, tmp_path, monkeypatch, instant_rate_limiter
):
    monkeypatch.setenv("NOVEL_SUMMARY_DATA_DIR", str(tmp_path))
    novel = seed_novel(repo, 4)
    adapter = FakeAdapter(make_contents(4))
    install_fake_registry(monkeypatch, adapter)

    first = client.post(
        "/api/scrape", headers=AUTH, json={"novel_id": novel.id, "start_chapter_index": 2, "end_chapter_index": 4}
    )
    assert first.status_code == 200
    assert first.json()["requested"] == 3

    second = client.post("/api/scrape", headers=AUTH, json={"novel_id": novel.id})
    assert second.status_code == 200
    body = second.json()
    # ch2-4 come from cache; ch1 (outside the first range) is fetched now.
    assert (body["requested"], body["scraped"], body["skipped"]) == (4, 1, 3)
    assert adapter.calls == [f"{BASE}/2", f"{BASE}/3", f"{BASE}/4", f"{BASE}/1"]


def test_scrape_endpoint_unknown_novel_404(client: TestClient, repo):
    response = client.post("/api/scrape", headers=AUTH, json={"novel_id": 987_654})
    assert response.status_code == 404
    assert "novel 987654 not found" in response.json()["detail"]


def test_scrape_endpoint_inverted_range_422(client: TestClient, repo):
    novel = seed_novel(repo, 3)
    response = client.post(
        "/api/scrape",
        headers=AUTH,
        json={"novel_id": novel.id, "start_chapter_index": 5, "end_chapter_index": 1},
    )
    assert response.status_code == 422  # ScrapeRequest validator


def test_scrape_endpoint_requires_token(client: TestClient):
    response = client.post("/api/scrape", json={"novel_id": 1})
    assert response.status_code == 401
    assert response.json()["detail"] == "Missing or invalid bearer token"
