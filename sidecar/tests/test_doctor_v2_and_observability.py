"""Tests for Candidate Finder, Doctor v2, Observability, Chat Hygiene, and Multi-Provider Failover."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from contracts.entities import JobStatus, OutputMode, ScrapeStatus, SummaryStatus
from summarizer.batcher import summarize_chapters, summarize_range
from summarizer.candidate_finder import discover_selector_candidates
from summarizer.config import parse_provider_config
from summarizer.errors import (
    BrowserClosedError,
    QuotaExhaustedError,
    RateLimitCooldownError,
    RecoverableAnomalyError,
)
from summarizer.health import HealthStatus
from summarizer.observability import (
    capture_failure_screenshot,
    prune_failure_screenshots,
)
from summarizer.providers.base import WebAIProvider
from summarizer.selector_doctor import run_selector_doctor
from tests.fake_browser import FakeContext, FakePage, VirtualClock, fixture_selector_counts


@pytest.fixture(autouse=True)
def _clear_answer_cache():
    from summarizer.guard import AntiAbuseGuard

    AntiAbuseGuard.clear_answer_cache()
    yield
    AntiAbuseGuard.clear_answer_cache()


def _seed_novel_with_chapters(repo, count: int = 4):
    novel = repo.create_novel("https://example.com/novel/v2-test", title="V2 Test")
    for idx in range(1, count + 1):
        repo.upsert_chapter(
            novel.id,
            idx,
            title=f"Chapter {idx}",
            cleaned_text=(f"Chapter {idx} story prose at the mountain pass. " * 12).strip(),
        )
        repo.update_chapter_scrape_status(novel.id, idx, ScrapeStatus.SCRAPED)
    job = repo.create_job(novel.id, 1, count, OutputMode.SUMMARY)
    return novel, job


def test_prune_failure_screenshots_respects_file_and_byte_caps(tmp_path: Path) -> None:
    folder = tmp_path / "failures"
    folder.mkdir()
    for i in range(6):
        p = folder / f"fail-{i}.png"
        p.write_bytes(b"X" * 100)
        os.utime(p, (1000 + i, 1000 + i))

    removed = prune_failure_screenshots(folder, max_files=3, max_bytes=1000)
    assert removed == 3
    remaining = sorted(p.name for p in folder.glob("*.png"))
    assert remaining == ["fail-3.png", "fail-4.png", "fail-5.png"]

    # Now byte cap forces further pruning down to 2 files (200 bytes <= 250).
    removed2 = prune_failure_screenshots(folder, max_files=10, max_bytes=250)
    assert removed2 == 1
    assert [p.name for p in sorted(folder.glob("*.png"))] == ["fail-4.png", "fail-5.png"]


async def test_capture_failure_screenshot_writes_and_prunes(tmp_path: Path) -> None:
    class ShotPage:
        async def screenshot(self, path: str, full_page: bool = True) -> None:
            Path(path).write_bytes(b"PNGDATA" * 20)

    saved = await capture_failure_screenshot(
        ShotPage(), data_dir=tmp_path, job_id=7, chapter_index=3, max_files=2
    )
    assert saved is not None and Path(saved).is_file()


async def test_candidate_finder_proposes_broken_selectors_from_html() -> None:
    broken_html = """<!doctype html><html><body>
      <main id="messages">
        <div class="exchange">
          <div class="broken-reply">OK</div>
        </div>
      </main>
      <footer>
        <input type="text" class="broken-input" />
        <button type="button" class="broken-send">Send</button>
      </footer>
    </body></html>"""

    page = FakePage(html=broken_html)
    candidates = await discover_selector_candidates(page)
    assert "input" in candidates
    assert any("broken-input" in c.selector for c in candidates["input"])
    assert "send_button" in candidates
    assert any("broken-send" in c.selector for c in candidates["send_button"])
    assert "response_container" in candidates
    assert any("broken-reply" in c.selector for c in candidates["response_container"])


async def test_doctor_v2_runs_mini_e2e_and_records_provider_health(repo, tmp_path: Path) -> None:
    cfg = parse_provider_config(None)

    class MiniReplyPage(FakePage):
        async def evaluate(self, js, arg=None):
            if self.clicks or self.presses:
                self.current_text = "OK"
            return await super().evaluate(js, arg)

    page = MiniReplyPage(selector_counts=fixture_selector_counts())
    page.primary_behavior = "immediate"
    page.current_text = ""

    async def factory():
        return FakeContext([page])

    report = await run_selector_doctor(
        cfg,
        repo=repo,
        artifacts_dir=tmp_path / "doc",
        context_factory=factory,
        live_test=True,
        ready_timeout_ms=50,
    )
    assert report.status == HealthStatus.READY
    assert report.mini_reply == "OK"
    stage_names = [s.name for s in report.stages]
    assert stage_names == ["browser", "navigate", "readiness", "selectors", "mini_e2e"]
    assert all(s.status in ("pass", "warn") for s in report.stages)

    health_list = repo.list_provider_health()
    assert len(health_list) == 1
    assert health_list[0].last_doctor_status == "ready"


async def test_batcher_rotates_every_n_and_on_anomaly(repo, tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("NOVEL_SUMMARY_DATA_DIR", str(tmp_path))
    novel, job = _seed_novel_with_chapters(repo, count=4)
    cfg = parse_provider_config(json.dumps({"new_chat_every_n": 2}))
    vclock = VirtualClock()
    from summarizer.guard import AntiAbuseGuard

    guard = AntiAbuseGuard(
        cfg, repo, clock=vclock, wall_clock=vclock, sleeper=vclock.virtual_sleeper(), jitter_sampler=lambda: 0.0
    )

    class HygieneProvider(WebAIProvider):
        def __init__(self) -> None:
            self.chats_opened = 0
            self.regenerated = 0
            self.send_count = 0

        async def create_chat(self, page) -> None:
            self.chats_opened += 1

        async def send_message(self, page, text: str) -> None:
            self.send_count += 1

        async def try_regenerate(self, page) -> bool:
            self.regenerated += 1
            return True

        async def wait_for_response(self, page, timeout_ms: int) -> str:
            # First send triggers a recoverable network error; regenerate succeeds!
            if self.send_count == 1 and self.regenerated == 0:
                raise RecoverableAnomalyError("network error", can_regenerate=True)
            return (
                f"Summary response #{self.send_count}: The travelers crossed the mountain pass "
                "and discovered an old watchtower ledger warning of winter storms ahead."
            )

        async def is_logged_in(self, page) -> bool:
            return True

    provider = HygieneProvider()
    chapters = repo.get_chapters(novel.id)
    result = await summarize_chapters(
        chapters,
        repo=repo,
        novel_id=novel.id,
        job_id=job.id,
        config=cfg,
        provider=provider,
        guard=guard,
        context=FakeContext([FakePage() for _ in range(10)]),
    )
    assert result.saved == 4
    assert provider.regenerated == 1
    # Group 1 (ch 1-2) rotated after anomaly on ch 1 -> ch 2 got a fresh chat!
    # Plus Group 2 (ch 3-4) opened its own chat -> at least 3 chats opened.
    assert provider.chats_opened >= 3

    steps = repo.list_automation_steps(job.id, limit=20)
    assert any(s.step == "recover_anomaly" for s in steps)
    assert any(s.step == "chapter_saved" for s in steps)


async def test_batcher_handles_rate_limit_cooldown_sleep(repo, monkeypatch) -> None:
    novel, job = _seed_novel_with_chapters(repo, count=1)
    cfg = parse_provider_config(None)
    vclock = VirtualClock()
    from summarizer.guard import AntiAbuseGuard

    guard = AntiAbuseGuard(
        cfg, repo, clock=vclock, wall_clock=vclock, sleeper=vclock.virtual_sleeper(), jitter_sampler=lambda: 0.0
    )

    sleeps: list[float] = []
    real_sleep = __import__("asyncio").sleep

    async def fast_sleep(sec: float):
        sleeps.append(sec)
        await real_sleep(0)

    monkeypatch.setattr("summarizer.batcher.asyncio.sleep", fast_sleep)

    class CooldownProvider(WebAIProvider):
        def __init__(self) -> None:
            self.calls = 0

        async def create_chat(self, page) -> None:
            return None

        async def send_message(self, page, text: str) -> None:
            self.calls += 1
            if self.calls == 1:
                raise RateLimitCooldownError("try again in 12 seconds", cooldown_seconds=12.0)

        async def wait_for_response(self, page, timeout_ms: int) -> str:
            return (
                "The caravan descended into the valley after the storm cleared and secured "
                "fresh supplies at the western gatehouse before nightfall."
            )

        async def is_logged_in(self, page) -> bool:
            return True

    chapters = repo.get_chapters(novel.id)
    result = await summarize_chapters(
        chapters,
        repo=repo,
        novel_id=novel.id,
        job_id=job.id,
        config=cfg,
        provider=CooldownProvider(),
        guard=guard,
        context=FakeContext([FakePage(), FakePage()]),
    )
    assert result.saved == 1
    assert 12.0 in sleeps


async def test_batcher_pauses_cleanly_on_browser_closed_when_unrecoverable(repo) -> None:
    novel, job = _seed_novel_with_chapters(repo, count=1)
    cfg = parse_provider_config(json.dumps({"reopen_on_browser_close": False}))
    vclock = VirtualClock()
    from summarizer.guard import AntiAbuseGuard

    guard = AntiAbuseGuard(
        cfg, repo, clock=vclock, wall_clock=vclock, sleeper=vclock.virtual_sleeper(), jitter_sampler=lambda: 0.0
    )

    class ClosedProvider(WebAIProvider):
        async def create_chat(self, page) -> None:
            return None

        async def send_message(self, page, text: str) -> None:
            raise BrowserClosedError("user closed browser")

        async def wait_for_response(self, page, timeout_ms: int) -> str:
            return ""

        async def is_logged_in(self, page) -> bool:
            return True

    result = await summarize_chapters(
        repo.get_chapters(novel.id),
        repo=repo,
        novel_id=novel.id,
        job_id=job.id,
        config=cfg,
        provider=ClosedProvider(),
        guard=guard,
        context=FakeContext([FakePage()]),
    )
    assert result.paused is True
    assert repo.get_job(job.id).status == JobStatus.PAUSED


async def test_multi_provider_failover_continues_on_next_provider(repo, monkeypatch) -> None:
    novel, job = _seed_novel_with_chapters(repo, count=2)
    p1 = parse_provider_config(json.dumps({"id": "prov-a", "name": "Provider A", "url": "https://a.example", "profile_dir": "prov-a", "timing": {"min_interval_seconds": 0}}))
    p2 = parse_provider_config(json.dumps({"id": "prov-b", "name": "Provider B", "url": "https://b.example", "profile_dir": "prov-b", "timing": {"min_interval_seconds": 0}}))

    used_profiles: list[str] = []

    class FakeRoutedProvider(WebAIProvider):
        def __init__(self, cfg) -> None:
            self.config = cfg

        async def create_chat(self, page) -> None:
            used_profiles.append(self.config.profile_dir or self.config.id)

        async def send_message(self, page, text: str) -> None:
            if self.config.id == "prov-a":
                raise QuotaExhaustedError("Provider A quota reached")

        async def wait_for_response(self, page, timeout_ms: int) -> str:
            return (
                "Provider B summarized the chapter cleanly: the expedition crossed the "
                "northern bridge and recovered the missing registry seal at dusk."
            )

        async def is_logged_in(self, page) -> bool:
            return True

    monkeypatch.setattr("summarizer.batcher._default_provider", lambda cfg: FakeRoutedProvider(cfg))

    result = await summarize_range(
        repo,
        novel.id,
        job.id,
        1,
        2,
        context=FakeContext([FakePage(), FakePage(), FakePage()]),
        failover_providers=[p1, p2],
    )
    assert result.paused is False
    assert result.saved == 2
    assert used_profiles == ["prov-a", "prov-b"]
    chapters = repo.get_chapters(novel.id)
    assert all(c.summary_status == SummaryStatus.SUMMARIZED for c in chapters)
    steps = repo.list_automation_steps(job.id, limit=20)
    assert any(s.step == "failover_provider" for s in steps)
