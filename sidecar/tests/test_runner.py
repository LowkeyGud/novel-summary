"""Tests for the Phase 2 job runner (``sidecar/jobs/runner.py``).

Offline only: NO network and NO real browser.

* Scraping runs through the REAL ``scrape_range`` with a FakeAdapter
  installed into a faked ``scraper.registry`` (pattern from
  test_scraper_runner.py).
* Summarization and export are faked by monkeypatching the names AS
  IMPORTED IN ``jobs.runner`` (``jobs.runner.summarize_range`` /
  ``jobs.runner.generate_export``), so the runner's own logic — the
  state machine, transitions, boundary checks and persistence — is what
  is under test.

Tests call ``await run_job(job_id, repo, controls=...)`` directly
(pytest-asyncio auto mode); ``conftest.py`` provides the ``repo`` /
``db_path`` fixtures.
"""

from __future__ import annotations

import asyncio
import sqlite3
import sys
import types
from datetime import datetime
from pathlib import Path

import pytest

import jobs.runner as jobs_runner
from jobs.runner import JobInterrupted, run_job
from scraper.base import ChapterContent, NovelAdapter
from scraper.errors import ScrapeError, ScrapeErrorCode
from summarizer.batcher import BatchRunResult
from summarizer.errors import BrowserUnavailableError

from contracts.entities import (
    ContentMode,
    ExportFormat,
    JobLogLevel,
    JobStatus,
    OutputMode,
    ScrapeStatus,
    SummaryStatus,
)

BASE = "https://fake.test/ch"


# ---------------------------------------------------------------------------
# Fixtures / shared helpers
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _isolated_data_dir(tmp_path, monkeypatch):
    """Raw scrape files must never land in the real user data dir."""
    monkeypatch.setenv("NOVEL_SUMMARY_DATA_DIR", str(tmp_path / "data"))


@pytest.fixture(autouse=True)
def _clean_answer_cache():
    """The summarizer answer cache is process-global — my batcher-level
    test must not see cached responses seeded by test_batcher.py (or seed
    them for it)."""
    from summarizer.guard import AntiAbuseGuard

    AntiAbuseGuard.clear_answer_cache()
    yield
    AntiAbuseGuard.clear_answer_cache()


def install_fake_registry(monkeypatch, adapter):
    """Point ``scraper.registry.resolve`` at ``adapter`` (same pattern as
    test_scraper_runner.py)."""
    import scraper

    fake = types.ModuleType("scraper.registry")
    fake.resolve = lambda url: adapter
    monkeypatch.setitem(sys.modules, "scraper.registry", fake)
    monkeypatch.setattr(scraper, "registry", fake, raising=False)
    return fake


class FakeAdapter(NovelAdapter):
    """Canned adapter: per-URL ChapterContent and/or per-URL exception,
    with a call counter (chapter 1 must have completed before a boundary
    pause — the counter proves which chapters were actually fetched)."""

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


class JobAwareAdapter(FakeAdapter):
    """FakeAdapter that records ``jobs.current_chapter_index`` as seen in
    the DB at fetch time — the write-then-run proof (the runner must write
    the index BEFORE starting work on a chapter)."""

    def __init__(self, repo, job_id, contents=None):
        super().__init__(contents=contents)
        self._repo = repo
        self._job_id = job_id
        self.observed_indexes: list[int | None] = []

    async def fetch_chapter(self, url: str) -> ChapterContent:
        job = self._repo.get_job(self._job_id)
        self.observed_indexes.append(job.current_chapter_index if job else None)
        return await super().fetch_chapter(url)


class FakeControls:
    """Duck-typed ``jobs.runner.RunnerControls`` stand-in.

    ``stop_when`` is an event-based predicate consulted on every
    ``should_stop`` call (e.g. "stop once the first chapter was fetched"),
    which lets tests place the stop at a precise cooperative boundary.
    Default: never stops.
    """

    def __init__(self, stop_when=None, action: str = "pause", summarizer_lock=None):
        self.stop_when = stop_when
        self.action = action
        self.summarizer_lock = summarizer_lock or asyncio.Semaphore(1)
        self.checks = 0

    def should_stop(self, job_id: int) -> bool:
        self.checks += 1
        return bool(self.stop_when()) if self.stop_when is not None else False

    def stop_action(self, job_id: int) -> str:
        return self.action


class FakeSummarizer:
    """Stands in for ``jobs.runner.summarize_range``.

    Records every call (plus the ``should_stop`` callable it received) and
    by default marks scraped chapters SUMMARIZED like the real batcher
    would, returning a matching ``BatchRunResult``.
    """

    def __init__(
        self,
        *,
        mark: bool = True,
        result: BatchRunResult | None = None,
        error: Exception | None = None,
        call_should_stop: bool = False,
        pause_like_batcher: bool = False,
    ):
        self.mark = mark
        self._result = result
        self.error = error
        self.call_should_stop = call_should_stop
        self.pause_like_batcher = pause_like_batcher
        self.calls: list[dict] = []
        self.observed_stop: list[bool] = []

    async def __call__(self, repo, novel_id, job_id, start, end, **kwargs):
        self.calls.append(
            {
                "repo": repo,
                "novel_id": novel_id,
                "job_id": job_id,
                "start": start,
                "end": end,
                "prompt_template": kwargs.get("prompt_template"),
            }
        )
        if self.call_should_stop:
            should_stop = kwargs.get("should_stop")
            self.observed_stop.append(bool(should_stop()) if should_stop else False)
        if self.error is not None:
            raise self.error
        if self.pause_like_batcher:
            # Mirror summarizer.batcher._pause_job: when it returns
            # result.paused the job is ALREADY PAUSED with its notification
            # log line — the runner must not overwrite that.
            repo.append_job_log(job_id, JobLogLevel.WARN, "daily quota exhausted — pausing")
            repo.update_job_status(job_id, JobStatus.PAUSED)
            return BatchRunResult(
                quota_paused=True, pause_reason="daily quota exhausted — pausing"
            )
        saved = 0
        if self.mark:
            for chapter in repo.get_chapters(novel_id, start, end):
                if (
                    chapter.scrape_status == ScrapeStatus.SCRAPED
                    and chapter.summary_status
                    in (SummaryStatus.PENDING, SummaryStatus.FAILED, SummaryStatus.SKIPPED)
                ):
                    repo.update_chapter_summary(
                        novel_id,
                        chapter.chapter_index,
                        f"summary of chapter {chapter.chapter_index} for the test",
                        SummaryStatus.SUMMARIZED,
                    )
                    saved += 1
        if self._result is not None:
            return self._result
        return BatchRunResult(saved=saved, failed=0)


class FakeExporter:
    """Stands in for ``jobs.runner.generate_export``: writes a REAL file
    into output_dir using the real filename scheme (``{slug}-j{job_id}-
    {yyyymmdd-HHMMSS}-{ffffff}.{ext}`` — microsecond stamps per the Phase
    4-B uniqueness fix), records each call."""

    def __init__(self, *, error: Exception | None = None):
        self.error = error
        self.calls: list[dict] = []

    def __call__(self, novel, job_id, export_chapters, fmt, output_dir):
        self.calls.append(
            {
                "novel_id": novel.id,
                "job_id": job_id,
                "fmt": fmt,
                "indexes": [c.index for c in export_chapters],
                "bodies": [c.body for c in export_chapters],
            }
        )
        if self.error is not None:
            raise self.error
        output_dir = Path(output_dir)
        output_dir.mkdir(parents=True, exist_ok=True)
        timestamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        slug = novel.title.lower().replace(" ", "-")
        path = output_dir / f"{slug}-j{job_id}-{timestamp}.{fmt.value.lower()}"
        path.write_text("fake export", encoding="utf-8")
        return path


def install(monkeypatch, summarizer=None, exporter=None) -> None:
    """Patch the engines' SOURCE modules (Round 1 lazy imports: jobs.runner
    imports them function-locally at phase time, so the patch must land on
    ``summarizer.batcher`` / ``exporter`` for the fakes to apply)."""
    if summarizer is not None:
        monkeypatch.setattr("summarizer.batcher.summarize_range", summarizer)
    if exporter is not None:
        monkeypatch.setattr("exporter.generate_export", exporter)


def seed_novel(repo, n_chapters: int = 3):
    novel = repo.create_novel(f"{BASE}/novel/demo", title="Demo Novel")
    for i in range(1, n_chapters + 1):
        repo.upsert_chapter(novel.id, i, title=f"Chapter {i}", source_url=f"{BASE}/{i}")
    return novel


def make_contents(n_chapters: int = 3) -> dict[str, ChapterContent]:
    return {
        f"{BASE}/{i}": ChapterContent(
            url=f"{BASE}/{i}",
            title=f"Chapter {i}",
            raw_html=f"<html><body>raw {i}</body></html>",
            cleaned_text=f"cleaned text of chapter {i} with words",
        )
        for i in range(1, n_chapters + 1)
    }


def mark_scraped(repo, novel_id: int, indexes) -> None:
    """Seed chapters as already scraped (cache short-circuit: zero
    network) without going through the scraper."""
    for i in indexes:
        repo.upsert_chapter(novel_id, i, cleaned_text=f"cleaned text of chapter {i} with words")
        repo.update_chapter_scrape_status(novel_id, i, ScrapeStatus.SCRAPED)


def read_exports(repo) -> list[dict]:
    """Read ``exports`` rows directly — Repository has no exports reader
    (test-only raw read; routers never do this)."""
    conn = sqlite3.connect(str(repo.db_path))
    try:
        conn.row_factory = sqlite3.Row
        return [dict(row) for row in conn.execute("SELECT * FROM exports ORDER BY id")]
    finally:
        conn.close()


def log_entries(repo, job_id) -> list:
    """job_logs oldest-first (``list_job_logs`` returns newest-first)."""
    return list(reversed(repo.list_job_logs(job_id)))


def error_logs(repo, job_id) -> list:
    return [e for e in log_entries(repo, job_id) if e.level == JobLogLevel.ERROR]


# ---------------------------------------------------------------------------
# Happy paths
# ---------------------------------------------------------------------------


async def test_happy_path_summary_mode_reaches_done(repo, monkeypatch):
    novel = seed_novel(repo, 3)
    adapter = FakeAdapter(make_contents(3))
    install_fake_registry(monkeypatch, adapter)
    job = repo.create_job(novel.id, 1, 3, OutputMode.SUMMARY)

    summarizer = FakeSummarizer()
    exporter = FakeExporter()
    install(monkeypatch, summarizer, exporter)

    await run_job(job.id, repo)

    row = repo.get_job(job.id)
    assert row.status == JobStatus.DONE
    assert row.current_phase == "EXPORTING"  # DONE write is status-only
    assert row.error_message is None

    exports = read_exports(repo)
    assert len(exports) == 1
    assert exports[0]["job_id"] == job.id
    assert exports[0]["content_mode"] == "SUMMARY"
    assert exports[0]["format"] == "EPUB"  # settings default
    assert Path(exports[0]["file_path"]).is_file()

    entries = log_entries(repo, job.id)
    transitions = [
        e.message
        for e in entries
        if e.level == JobLogLevel.INFO
        and any(word in e.message for word in ("SCRAPING", "SUMMARIZING", "EXPORTING"))
        and e.message.startswith(("job", "phase"))
    ]
    assert transitions == [
        "job started -> SCRAPING",
        "phase SUMMARIZING entered",
        "phase EXPORTING entered",
    ]
    assert "job completed" in [e.message for e in entries]

    assert len(adapter.calls) == 3
    assert summarizer.calls[0]["job_id"] == job.id
    assert summarizer.calls[0]["start"] == 1 and summarizer.calls[0]["end"] == 3
    assert exporter.calls[0]["indexes"] == [1, 2, 3]
    assert exporter.calls[0]["fmt"] == ExportFormat.EPUB


# ---------------------------------------------------------------------------
# Summary style preset (Phase 3 hand-off — Agent C item 1)
# ---------------------------------------------------------------------------


async def test_prompt_template_setting_reaches_batcher(repo, monkeypatch):
    """The runner reads the ``summarizer.prompt_template`` setting and
    passes it to ``summarize_range`` — the style preset travels via
    settings because ``CreateJobRequest`` is frozen."""
    novel = seed_novel(repo, 2)
    adapter = FakeAdapter(make_contents(2))
    install_fake_registry(monkeypatch, adapter)
    repo.set_setting("summarizer.prompt_template", '"bullet_points"')
    job = repo.create_job(novel.id, 1, 2, OutputMode.SUMMARY)

    summarizer = FakeSummarizer()
    install(monkeypatch, summarizer, FakeExporter())

    await run_job(job.id, repo)

    assert repo.get_job(job.id).status == JobStatus.DONE
    assert summarizer.calls[0]["prompt_template"] == "bullet_points"
    assert any(
        e.message.startswith("prompt preset bullet_points")
        for e in log_entries(repo, job.id)
    )


async def test_prompt_template_missing_falls_back_to_detailed_prose(repo, monkeypatch):
    """No ``summarizer.prompt_template`` row → the frozen default
    ``detailed_prose`` reaches the batcher."""
    novel = seed_novel(repo, 2)
    adapter = FakeAdapter(make_contents(2))
    install_fake_registry(monkeypatch, adapter)
    job = repo.create_job(novel.id, 1, 2, OutputMode.SUMMARY)

    summarizer = FakeSummarizer()
    install(monkeypatch, summarizer, FakeExporter())

    await run_job(job.id, repo)

    assert repo.get_job(job.id).status == JobStatus.DONE
    assert summarizer.calls[0]["prompt_template"] == "detailed_prose"


async def test_runner_honors_requested_lanes_even_when_ram_estimate_is_lower(repo, monkeypatch):
    """The settings value is used verbatim; the RAM estimate only warns.

    Owner decision: warn, don't cap. Even if ``effective_lanes_for`` reports a
    lower safe number, ``parallel_tabs`` passed to the batcher equals the
    requested value.
    """
    from jobs.scheduler import SCHEDULER
    from summarizer.lanes import LANE_REGISTRY

    novel = seed_novel(repo, 4)
    adapter = FakeAdapter(make_contents(4))
    install_fake_registry(monkeypatch, adapter)
    repo.set_setting("summarizer.parallel_lanes", "20")
    job = repo.create_job(novel.id, 1, 4, OutputMode.SUMMARY)

    captured: dict = {}

    async def fake_summarize_range(repo_, novel_id, job_id_, start, end, **kwargs):
        captured.update(kwargs)
        for chapter in repo_.get_chapters(novel_id, start, end):
            if (
                chapter.scrape_status == ScrapeStatus.SCRAPED
                and chapter.summary_status == SummaryStatus.PENDING
            ):
                repo_.update_chapter_summary(
                    novel_id, chapter.chapter_index, "summary", SummaryStatus.SUMMARIZED
                )
        return BatchRunResult(saved=4)

    monkeypatch.setattr(SCHEDULER, "effective_lanes_for", lambda requested: (1, "RAM guard: simulated"))
    install(monkeypatch, fake_summarize_range, FakeExporter())

    await run_job(job.id, repo)

    assert captured["parallel_tabs"] == 20
    assert LANE_REGISTRY.effective_lanes == 20
    assert repo.get_job(job.id).status == JobStatus.DONE
    messages = [e.message for e in log_entries(repo, job.id)]
    assert any("using=20" in m for m in messages)
    assert any("RAM estimate suggests ~1 safe" in m for m in messages)


async def test_original_mode_skips_summaries_and_exports_original(repo, monkeypatch):
    novel = seed_novel(repo, 3)
    # Pre-existing history must NOT be rewritten: chapter 3 was already
    # summarized by an earlier run.
    mark_scraped(repo, novel.id, [1, 2, 3])
    repo.update_chapter_summary(novel.id, 3, "older summary", SummaryStatus.SUMMARIZED)
    adapter = FakeAdapter(make_contents(3))  # cached chapters: zero fetches anyway
    install_fake_registry(monkeypatch, adapter)
    job = repo.create_job(novel.id, 1, 3, OutputMode.ORIGINAL)

    summarizer = FakeSummarizer()
    exporter = FakeExporter()
    install(monkeypatch, summarizer, exporter)

    await run_job(job.id, repo)

    # summarize_range is NEVER called — zero chats are opened.
    assert summarizer.calls == []

    chapters = {c.chapter_index: c for c in repo.get_chapters(novel.id)}
    assert chapters[1].summary_status == SummaryStatus.SKIPPED
    assert chapters[2].summary_status == SummaryStatus.SKIPPED
    assert chapters[3].summary_status == SummaryStatus.SUMMARIZED  # preserved
    assert chapters[3].summary_text == "older summary"

    assert "output_mode ORIGINAL: skipped summarization for 2 chapters" in [
        e.message for e in log_entries(repo, job.id)
    ]

    assert repo.get_job(job.id).status == JobStatus.DONE
    exports = read_exports(repo)
    assert len(exports) == 1
    assert exports[0]["content_mode"] == "ORIGINAL"
    assert exporter.calls[0]["indexes"] == [1, 2, 3]
    assert exporter.calls[0]["bodies"] == [
        "cleaned text of chapter 1 with words",
        "cleaned text of chapter 2 with words",
        "cleaned text of chapter 3 with words",
    ]


async def test_original_mode_marks_scraped_units_done_live(repo, monkeypatch):
    """Scrape-only jobs finish a chapter when it is scraped: the queue's unit
    counters must move DURING the scrape phase, not only at phase end."""
    novel = seed_novel(repo, 2)
    adapter = FakeAdapter(make_contents(2))
    install_fake_registry(monkeypatch, adapter)
    install(monkeypatch, FakeSummarizer(), FakeExporter())
    job = repo.create_job(novel.id, 1, 2, OutputMode.ORIGINAL)

    observed: list[tuple[int, str]] = []

    def sink(event: dict) -> None:
        if event.get("event") == "scrape_progress":
            unit = repo.get_job_unit(job.id, event["chapter_index"])
            observed.append((event["chapter_index"], unit.state.value))

    await run_job(job.id, repo, on_progress=sink)

    assert observed == [(1, "done"), (2, "done")]


async def test_summary_mode_keeps_units_scraped_live(repo, monkeypatch):
    """SUMMARY/BOTH still need the summarize step: a scraped chapter is not
    finished work, so its unit stays ``scraped`` during the scrape phase."""
    novel = seed_novel(repo, 2)
    adapter = FakeAdapter(make_contents(2))
    install_fake_registry(monkeypatch, adapter)
    install(monkeypatch, FakeSummarizer(), FakeExporter())
    job = repo.create_job(novel.id, 1, 2, OutputMode.SUMMARY)

    observed: list[tuple[int, str]] = []

    def sink(event: dict) -> None:
        if event.get("event") == "scrape_progress":
            unit = repo.get_job_unit(job.id, event["chapter_index"])
            observed.append((event["chapter_index"], unit.state.value))

    await run_job(job.id, repo, on_progress=sink)

    assert observed == [(1, "scraped"), (2, "scraped")]


async def test_both_mode_produces_two_exports(repo, monkeypatch):
    novel = seed_novel(repo, 3)
    adapter = FakeAdapter(make_contents(3))
    install_fake_registry(monkeypatch, adapter)
    job = repo.create_job(novel.id, 1, 3, OutputMode.BOTH)

    summarizer = FakeSummarizer()
    exporter = FakeExporter()
    install(monkeypatch, summarizer, exporter)

    await run_job(job.id, repo)

    assert repo.get_job(job.id).status == JobStatus.DONE
    exports = read_exports(repo)
    assert [e["content_mode"] for e in exports] == ["SUMMARY", "ORIGINAL"]
    paths = [e["file_path"] for e in exports]
    assert len(set(paths)) == 2  # two DISTINCT paths — microsecond filename stamps
    assert all(Path(p).is_file() for p in paths)
    assert len(exporter.calls) == 2
    assert [c["fmt"] for c in exporter.calls] == [ExportFormat.EPUB, ExportFormat.EPUB]


async def test_resume_from_exporting_skips_finished_exports(repo, monkeypatch):
    """PHASE-2-A-DONE §9.4: a BOTH job paused BETWEEN its exports re-ran the
    finished export on resume (duplicate work + a duplicate-looking row).
    The persisted export history is the source of truth — a mode that
    already has an exports row is skipped, only the missing one is run."""
    novel = seed_novel(repo, 3)
    mark_scraped(repo, novel.id, [1, 2, 3])
    job = repo.create_job(novel.id, 1, 3, OutputMode.BOTH)

    # Simulate the paused-between-exports state: the runner already entered
    # EXPORTING and persisted the SUMMARY artifact, then the job was paused.
    repo.update_job_status(job.id, JobStatus.EXPORTING, current_phase="EXPORTING")
    finished_file = Path(repo.db_path).parent / "exports" / "demo-novel-summary.epub"
    finished_file.parent.mkdir(parents=True, exist_ok=True)
    finished_file.write_text("summary export written before the pause", encoding="utf-8")
    repo.create_export(job.id, ExportFormat.EPUB, ContentMode.SUMMARY, str(finished_file))

    summarizer = FakeSummarizer()  # never called — resume enters EXPORTING directly
    exporter = FakeExporter()
    install(monkeypatch, summarizer, exporter)

    await run_job(job.id, repo)

    assert repo.get_job(job.id).status == JobStatus.DONE
    assert len(exporter.calls) == 1  # ONLY the missing ORIGINAL export ran
    assert exporter.calls[0]["fmt"] == ExportFormat.EPUB
    assert exporter.calls[0]["bodies"] == [
        "cleaned text of chapter 1 with words",
        "cleaned text of chapter 2 with words",
        "cleaned text of chapter 3 with words",
    ]
    exports = read_exports(repo)
    assert [e["content_mode"] for e in exports] == ["SUMMARY", "ORIGINAL"]
    assert exports[0]["file_path"] == str(finished_file)  # pre-pause row untouched
    assert "export SUMMARY already exists for job — skipping" in [
        e.message for e in log_entries(repo, job.id)
    ]


# ---------------------------------------------------------------------------
# Chapter-level vs job-level failure rules
# ---------------------------------------------------------------------------


async def test_single_failed_chapter_does_not_fail_job(repo, monkeypatch):
    novel = seed_novel(repo, 3)
    adapter = FakeAdapter(
        make_contents(3), failures={f"{BASE}/2": ScrapeError(ScrapeErrorCode.HTTP_404, "gone")}
    )
    install_fake_registry(monkeypatch, adapter)
    job = repo.create_job(novel.id, 1, 3, OutputMode.SUMMARY)

    summarizer = FakeSummarizer()
    exporter = FakeExporter()
    install(monkeypatch, summarizer, exporter)

    await run_job(job.id, repo)

    row = repo.get_job(job.id)
    assert row.status == JobStatus.DONE  # a single failed chapter NEVER fails the job

    chapters = {c.chapter_index: c for c in repo.get_chapters(novel.id)}
    assert chapters[2].scrape_status == ScrapeStatus.FAILED
    assert chapters[1].scrape_status == ScrapeStatus.SCRAPED
    assert chapters[3].scrape_status == ScrapeStatus.SCRAPED
    # The failed chapter still got its terminal SUMMARY status (SKIPPED),
    # so the summarizing phase could complete.
    assert chapters[2].summary_status == SummaryStatus.SKIPPED
    assert chapters[1].summary_status == SummaryStatus.SUMMARIZED

    assert any(
        e.level == JobLogLevel.ERROR and "HTTP_404" in e.message
        for e in error_logs(repo, job.id)
    )
    assert exporter.calls[0]["indexes"] == [1, 3]


async def test_every_chapter_scrape_failed_fails_job(repo, monkeypatch):
    novel = seed_novel(repo, 3)
    adapter = FakeAdapter(
        make_contents(3),
        failures={f"{BASE}/{i}": ScrapeError(ScrapeErrorCode.TIMEOUT, "slow") for i in (1, 2, 3)},
    )
    install_fake_registry(monkeypatch, adapter)
    job = repo.create_job(novel.id, 1, 3, OutputMode.SUMMARY)

    summarizer = FakeSummarizer()
    install(monkeypatch, summarizer, FakeExporter())

    await run_job(job.id, repo)

    row = repo.get_job(job.id)
    assert row.status == JobStatus.FAILED
    assert row.error_message == "every chapter failed to scrape"
    errors = error_logs(repo, job.id)
    assert any("every chapter failed to scrape" in e.message for e in errors)
    assert summarizer.calls == []  # failed before the SUMMARIZING phase


async def test_empty_range_fails_job(repo, monkeypatch):
    novel = repo.create_novel(f"{BASE}/novel/empty", title="Empty")  # no chapter rows
    job = repo.create_job(novel.id, 1, 3, OutputMode.SUMMARY)

    summarizer = FakeSummarizer()
    install(monkeypatch, summarizer, FakeExporter())

    await run_job(job.id, repo)

    row = repo.get_job(job.id)
    assert row.status == JobStatus.FAILED
    assert row.error_message == "no chapters in range"
    assert any("no chapters in range" in e.message for e in error_logs(repo, job.id))
    assert summarizer.calls == []


async def test_done_completeness_after_summary_failures(repo, monkeypatch):
    novel = seed_novel(repo, 3)
    adapter = FakeAdapter(
        make_contents(3), failures={f"{BASE}/2": ScrapeError(ScrapeErrorCode.HTTP_404, "gone")}
    )
    install_fake_registry(monkeypatch, adapter)
    job = repo.create_job(novel.id, 1, 3, OutputMode.SUMMARY)

    summarizer = FakeSummarizer()  # marks the two SCRAPED chapters SUMMARIZED
    exporter = FakeExporter()
    install(monkeypatch, summarizer, exporter)

    await run_job(job.id, repo)

    row = repo.get_job(job.id)
    assert row.status == JobStatus.DONE  # unsummarizable marking let the phase complete

    chapters = {c.chapter_index: c for c in repo.get_chapters(novel.id)}
    assert chapters[1].summary_status == SummaryStatus.SUMMARIZED
    assert chapters[3].summary_status == SummaryStatus.SUMMARIZED
    assert chapters[2].scrape_status == ScrapeStatus.FAILED
    assert chapters[2].summary_status == SummaryStatus.SKIPPED  # can never be summarized
    assert "marked 1 unsummarizable chapters as summary SKIPPED" in [
        e.message for e in log_entries(repo, job.id)
    ]
    assert exporter.calls[0]["indexes"] == [1, 3]


# ---------------------------------------------------------------------------
# Cooperative boundaries: pause / cancel at chapter + phase boundaries
# ---------------------------------------------------------------------------


async def test_pause_at_scrape_boundary(repo, monkeypatch):
    novel = seed_novel(repo, 3)
    adapter = FakeAdapter(make_contents(3))
    install_fake_registry(monkeypatch, adapter)
    job = repo.create_job(novel.id, 1, 3, OutputMode.SUMMARY)

    # Stop once chapter 1 has been fetched (and completed) — i.e. at the
    # chapter-2 boundary inside the scrape hook.
    controls = FakeControls(stop_when=lambda: len(adapter.calls) >= 1, action="pause")
    summarizer = FakeSummarizer()
    install(monkeypatch, summarizer, FakeExporter())

    await run_job(job.id, repo, controls=controls)

    row = repo.get_job(job.id)
    assert row.status == JobStatus.PAUSED
    assert row.current_phase == "SCRAPING"  # status-only write — resume point kept
    assert row.current_chapter_index == 1  # chapter 1 completed (write-then-run)
    assert adapter.calls == [f"{BASE}/1"]  # remaining chapters never fetched
    assert summarizer.calls == []  # never reached SUMMARIZING
    assert "job paused" in [e.message for e in log_entries(repo, job.id)]


async def test_cancel_at_scrape_boundary(repo, monkeypatch):
    novel = seed_novel(repo, 3)
    adapter = FakeAdapter(make_contents(3))
    install_fake_registry(monkeypatch, adapter)
    job = repo.create_job(novel.id, 1, 3, OutputMode.SUMMARY)

    controls = FakeControls(stop_when=lambda: len(adapter.calls) >= 1, action="cancel")
    install(monkeypatch, FakeSummarizer(), FakeExporter())

    await run_job(job.id, repo, controls=controls)

    row = repo.get_job(job.id)
    assert row.status == JobStatus.CANCELLED
    assert row.current_phase == "SCRAPING"
    assert adapter.calls == [f"{BASE}/1"]
    assert "job cancelled" in [e.message for e in log_entries(repo, job.id)]


async def test_resume_continues_at_recorded_phase(repo, monkeypatch):
    novel = seed_novel(repo, 3)
    mark_scraped(repo, novel.id, [1, 2, 3])
    job = repo.create_job(novel.id, 1, 3, OutputMode.SUMMARY)
    # The pause left the resume point behind (PAUSED writes ONLY status):
    repo.update_job_status(job.id, JobStatus.PAUSED, current_phase="SUMMARIZING")
    # ... and the resume endpoint's transition (PAUSED → pre-pause phase
    # per the frozen transition table) precedes handing the job to the
    # runner:
    repo.update_job_status(job.id, JobStatus.SUMMARIZING)

    adapter = FakeAdapter(make_contents(3))  # would fetch if scraping re-ran
    install_fake_registry(monkeypatch, adapter)
    summarizer = FakeSummarizer()
    exporter = FakeExporter()
    install(monkeypatch, summarizer, exporter)

    await run_job(job.id, repo)

    row = repo.get_job(job.id)
    assert row.status == JobStatus.DONE
    assert len(summarizer.calls) == 1  # summarize_range called
    assert adapter.calls == []  # scrape NOT re-entered — continued at SUMMARIZING
    assert "continuing in phase SUMMARIZING" in [e.message for e in log_entries(repo, job.id)]


async def test_queued_entry_writes_scraping_phase(repo, monkeypatch):
    novel = seed_novel(repo, 3)
    adapter = FakeAdapter(make_contents(3))
    install_fake_registry(monkeypatch, adapter)
    job = repo.create_job(novel.id, 1, 3, OutputMode.SUMMARY)

    # Capture the row AT the first runner checkpoint (the boundary check
    # before the SUMMARIZING transition): the START transition must have
    # written status=SCRAPING AND current_phase="SCRAPING" in one call.
    captured: dict = {}

    def stop_when() -> bool:
        if len(adapter.calls) >= 3:  # scraping fully done
            captured["row"] = repo.get_job(job.id)
            return True
        return False

    controls = FakeControls(stop_when=stop_when, action="pause")
    summarizer = FakeSummarizer()
    install(monkeypatch, summarizer, FakeExporter())

    await run_job(job.id, repo, controls=controls)

    at_checkpoint = captured["row"]
    assert at_checkpoint.status == JobStatus.SCRAPING
    assert at_checkpoint.current_phase == "SCRAPING"

    row = repo.get_job(job.id)
    assert row.status == JobStatus.PAUSED  # paused at the first checkpoint…
    assert row.current_phase == "SCRAPING"  # …so the phase is preserved for resume
    assert summarizer.calls == []  # the pause won before the SUMMARIZING transition
    started = [e for e in log_entries(repo, job.id) if e.message == "job started -> SCRAPING"]
    assert len(started) == 1 and started[0].level == JobLogLevel.INFO


async def test_pause_during_summarization(repo, monkeypatch):
    novel = seed_novel(repo, 3)
    mark_scraped(repo, novel.id, [1, 2, 3])
    adapter = FakeAdapter(make_contents(3))  # installed: cache skips everything
    install_fake_registry(monkeypatch, adapter)
    job = repo.create_job(novel.id, 1, 3, OutputMode.SUMMARY)

    summarizer_called: list[int] = []

    def stop_when() -> bool:
        return len(summarizer_called) >= 1  # stop observed mid-phase

    controls = FakeControls(stop_when=stop_when)

    observed_flags: list[bool] = []

    async def fake_summarize_range(repo_, novel_id, job_id_, start, end, **kw):
        summarizer_called.append(job_id_)
        observed_flags.append(bool(kw["should_stop"]()))
        return BatchRunResult(saved=0, failed=0)  # paused is False

    install(monkeypatch, summarizer=fake_summarize_range, exporter=FakeExporter())

    await run_job(job.id, repo, controls=controls)

    assert observed_flags == [True]  # the batcher hook saw the stop intent
    row = repo.get_job(job.id)
    assert row.status == JobStatus.PAUSED
    assert row.current_phase == "SUMMARIZING"  # status-only write
    assert row.status != JobStatus.DONE


async def test_user_pause_sets_error_message(repo, monkeypatch):
    """Phase 3 hand-off item 2 (Agent B flag): the Queue view notifies on
    a transition INTO PAUSED only when ``error_message`` is non-null, so
    a user-initiated pause of a RUNNING job must carry a reason."""
    novel = seed_novel(repo, 3)
    mark_scraped(repo, novel.id, [1, 2, 3])
    adapter = FakeAdapter(make_contents(3))
    install_fake_registry(monkeypatch, adapter)
    job = repo.create_job(novel.id, 1, 3, OutputMode.SUMMARY)

    summarizer_called: list[int] = []

    def stop_when() -> bool:
        return len(summarizer_called) >= 1  # user clicked Pause mid-run

    controls = FakeControls(stop_when=stop_when)

    async def fake_summarize_range(repo_, novel_id, job_id_, start, end, **kw):
        summarizer_called.append(job_id_)
        return BatchRunResult(saved=0, failed=0)  # paused is False

    install(monkeypatch, summarizer=fake_summarize_range, exporter=FakeExporter())

    await run_job(job.id, repo, controls=controls)

    row = repo.get_job(job.id)
    assert row.status == JobStatus.PAUSED
    assert row.error_message == "paused by user"


async def test_batcher_pause_is_not_overridden(repo, monkeypatch):
    novel = seed_novel(repo, 3)
    mark_scraped(repo, novel.id, [1, 2, 3])
    adapter = FakeAdapter(make_contents(3))
    install_fake_registry(monkeypatch, adapter)
    job = repo.create_job(novel.id, 1, 3, OutputMode.SUMMARY)

    summarizer = FakeSummarizer(pause_like_batcher=True)
    install(monkeypatch, summarizer, FakeExporter())

    await run_job(job.id, repo)

    row = repo.get_job(job.id)
    assert row.status == JobStatus.PAUSED  # NOT overwritten with DONE/FAILED
    assert row.error_message is None
    warn_logs = [e for e in log_entries(repo, job.id) if e.level == JobLogLevel.WARN]
    assert any("daily quota exhausted" in e.message for e in warn_logs)


# ---------------------------------------------------------------------------
# Top-level exception safety
# ---------------------------------------------------------------------------


async def test_fatal_browser_error_fails_job(repo, monkeypatch):
    novel = seed_novel(repo, 3)
    mark_scraped(repo, novel.id, [1, 2, 3])
    adapter = FakeAdapter(make_contents(3))
    install_fake_registry(monkeypatch, adapter)
    job = repo.create_job(novel.id, 1, 3, OutputMode.SUMMARY)

    summarizer = FakeSummarizer(error=BrowserUnavailableError("no Edge/Chrome available"))
    install(monkeypatch, summarizer, FakeExporter())

    await run_job(job.id, repo)

    row = repo.get_job(job.id)
    assert row.status == JobStatus.FAILED
    assert "no Edge/Chrome available" in row.error_message
    errors = error_logs(repo, job.id)
    assert any("no Edge/Chrome available" in e.message for e in errors)


async def test_unexpected_exception_fails_job(repo, monkeypatch):
    novel = seed_novel(repo, 3)
    mark_scraped(repo, novel.id, [1, 2, 3])
    adapter = FakeAdapter(make_contents(3))
    install_fake_registry(monkeypatch, adapter)
    job = repo.create_job(novel.id, 1, 3, OutputMode.SUMMARY)

    summarizer = FakeSummarizer(error=RuntimeError("boom"))
    install(monkeypatch, summarizer, FakeExporter())

    await run_job(job.id, repo)

    row = repo.get_job(job.id)
    assert row.status == JobStatus.FAILED
    assert row.error_message == "boom"
    assert any("boom" in e.message for e in error_logs(repo, job.id))


# ---------------------------------------------------------------------------
# EXPORTING details
# ---------------------------------------------------------------------------


async def test_export_failure_fails_job(repo, monkeypatch):
    novel = seed_novel(repo, 3)
    adapter = FakeAdapter(make_contents(3))
    install_fake_registry(monkeypatch, adapter)
    job = repo.create_job(novel.id, 1, 3, OutputMode.BOTH)

    summarizer = FakeSummarizer()
    exporter = FakeExporter(error=RuntimeError("export exploded"))
    install(monkeypatch, summarizer, exporter)

    await run_job(job.id, repo)

    row = repo.get_job(job.id)
    assert row.status == JobStatus.FAILED
    assert row.error_message == "export exploded"
    # Best-effort: with BOTH mode the SECOND export was still attempted
    # before the job failed.
    assert len(exporter.calls) == 2
    errors = error_logs(repo, job.id)
    assert any("export SUMMARY failed" in e.message for e in errors)
    assert any("export ORIGINAL failed" in e.message for e in errors)


async def test_export_format_from_settings(repo, monkeypatch):
    novel = seed_novel(repo, 3)
    adapter = FakeAdapter(make_contents(3))
    install_fake_registry(monkeypatch, adapter)
    repo.set_setting("export.default_format", '"PDF"')
    job = repo.create_job(novel.id, 1, 3, OutputMode.SUMMARY)

    summarizer = FakeSummarizer()
    exporter = FakeExporter()
    install(monkeypatch, summarizer, exporter)

    await run_job(job.id, repo)

    assert repo.get_job(job.id).status == JobStatus.DONE
    assert exporter.calls[0]["fmt"] == ExportFormat.PDF
    exports = read_exports(repo)
    assert exports[0]["format"] == "PDF"
    messages = [e.message for e in log_entries(repo, job.id)]
    assert "export format PDF" in messages
    assert any("export SUMMARY as PDF ->" in m for m in messages)


# ---------------------------------------------------------------------------
# Direct hook tests: scraper on_chapter_start + batcher should_stop
# ---------------------------------------------------------------------------


async def test_write_then_run_current_chapter_index(repo, monkeypatch):
    novel = seed_novel(repo, 3)
    job = repo.create_job(novel.id, 1, 3, OutputMode.SUMMARY)
    # Records jobs.current_chapter_index AT FETCH TIME: the runner must
    # write the chapter index BEFORE starting work on the chapter
    # (write-then-run, "Who writes what" in contracts/job-state-machine.md).
    adapter = JobAwareAdapter(repo, job.id, contents=make_contents(3))
    install_fake_registry(monkeypatch, adapter)
    install(monkeypatch, FakeSummarizer(), FakeExporter())

    await run_job(job.id, repo)

    # The observed index equals the chapter being fetched, every time.
    assert adapter.observed_indexes == [1, 2, 3]
    assert adapter.calls == [f"{BASE}/1", f"{BASE}/2", f"{BASE}/3"]
    assert repo.get_job(job.id).current_chapter_index == 3


async def test_scrape_range_on_chapter_start_abort(repo):
    from scraper.runner import scrape_range

    novel = seed_novel(repo, 3)
    adapter = FakeAdapter(make_contents(3))

    def on_chapter_start(chapter_index: int) -> None:
        if chapter_index >= 2:
            raise JobInterrupted("pause")

    with pytest.raises(JobInterrupted):
        await scrape_range(repo, novel.id, 1, 3, adapter=adapter, on_chapter_start=on_chapter_start)

    assert adapter.calls == [f"{BASE}/1"]  # chapters 2/3 never attempted
    row1 = repo.get_chapters(novel.id, 1, 1)[0]
    assert row1.scrape_status == ScrapeStatus.SCRAPED  # earlier outcome persisted


async def test_summarize_chapters_should_stop_stops_between_chapters(repo):
    """Direct batcher hook test (fake provider pattern from
    test_batcher.py): should_stop True after chapter 1 stops cleanly
    between chapters — chapters 2-3 stay PENDING, the chat closes exactly
    once, no paused flags, no extra job_log lines."""
    from summarizer.batcher import summarize_chapters
    from summarizer.config import parse_provider_config
    from summarizer.guard import AntiAbuseGuard
    from tests.fake_browser import FakeProvider, VirtualClock

    novel = repo.create_novel(f"{BASE}/novel/stop", title="Stop")
    for i in range(1, 4):
        repo.upsert_chapter(novel.id, i, title=f"Chapter {i}", cleaned_text=chapter_text(i))
        repo.update_chapter_scrape_status(novel.id, i, ScrapeStatus.SCRAPED)
    chapters = repo.get_chapters(novel.id)
    job = repo.create_job(novel.id, 1, 3, OutputMode.SUMMARY)

    config = parse_provider_config(None)
    vclock = VirtualClock()
    guard = AntiAbuseGuard(
        config,
        repo,
        clock=vclock,
        wall_clock=vclock,
        sleeper=vclock.virtual_sleeper(),
        jitter_sampler=lambda: 0.0,
    )
    provider = FakeProvider(responses=[ok_response(i) for i in (1, 2, 3)])

    def should_stop() -> bool:
        # True once chapter 1 has been SENT (and by then also saved) —
        # checked at the group top (False: nothing sent yet) and before
        # chapters 2/3 (True).
        return len(provider.sent) >= 1

    result = await summarize_chapters(
        chapters,
        repo=repo,
        novel_id=novel.id,
        job_id=job.id,
        provider=provider,
        guard=guard,
        should_stop=should_stop,
    )

    assert result.saved == 1
    assert result.paused is False
    assert result.quota_paused is False
    assert result.circuit_paused is False
    assert len(provider.closed_pages) == 1  # chat closed exactly once (the finally)

    statuses = {c.chapter_index: c.summary_status for c in repo.get_chapters(novel.id)}
    assert statuses[1] == SummaryStatus.SUMMARIZED
    assert statuses[2] == SummaryStatus.PENDING
    assert statuses[3] == SummaryStatus.PENDING

    messages = [e.message for e in log_entries(repo, job.id)]
    assert any("chat opened" in m for m in messages)
    assert not any("chat closed" in m for m in messages)  # no extra lines on stop


async def test_summary_job_retries_skipped_chapters(repo, monkeypatch):
    """A SUMMARY job covering chapters previously marked SKIPPED (e.g. from an
    earlier ORIGINAL job) must retry summarizing them instead of immediately
    completing."""
    novel = seed_novel(repo, 2)
    adapter = FakeAdapter(make_contents(2))
    install_fake_registry(monkeypatch, adapter)
    for idx in (1, 2):
        repo.update_chapter_scrape_status(novel.id, idx, ScrapeStatus.SCRAPED)
        repo.update_chapter_summary(novel.id, idx, "", SummaryStatus.SKIPPED)

    job = repo.create_job(novel.id, 1, 2, OutputMode.SUMMARY)
    summarizer = FakeSummarizer()
    exporter = FakeExporter()
    install(monkeypatch, summarizer, exporter)

    await run_job(job.id, repo)

    assert repo.get_job(job.id).status == JobStatus.DONE
    assert len(summarizer.calls) == 1
    chapters = repo.get_chapters(novel.id, 1, 2)
    assert [c.summary_status for c in chapters] == [
        SummaryStatus.SUMMARIZED,
        SummaryStatus.SUMMARIZED,
    ]
    from contracts.entities import JobWorkUnitState

    units = repo.list_job_units(job.id)
    assert [u.state for u in units] == [JobWorkUnitState.DONE, JobWorkUnitState.DONE]


# ---------------------------------------------------------------------------
# Text helpers shared with test_batcher.py (distinct, marker-free shapes)
# ---------------------------------------------------------------------------


def chapter_text(n: int) -> str:
    """Distinct, marker-free chapter text (~400 chars)."""
    return (
        f"Chapter {n} of the ledger begins at dawn. The hero walked north "
        f"through the valley of stone markers, crossed the river at the old "
        f"ford, and traded bread for gossip about the mountain pass. "
        f"Numbers scribbled on the shrine wall pointed toward the estate of "
        f"the grain magistrate, whose servants watched every traveller with "
        f"quiet suspicion this season."
    )


def ok_response(n: int) -> str:
    """A valid summary for chapter n: >80 chars, <2000, no error markers,
    never echoes the chapter text."""
    return (
        f"The protagonist travels north in chapter {n}, trades at the river "
        f"ford and follows shrine markings toward the grain magistrate's "
        f"estate, where watchful servants raise the stakes."
    )
