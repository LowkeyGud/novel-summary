"""Real headed-browser acceptance tests against the local HTTP fake AI chat site.

Exercises the production ``GenericChatProvider``, ``run_selector_doctor`` (Doctor v2),
and ``summarize_range`` over real Playwright + system Edge/Chrome (never headless,
never ``playwright install``) in all required acceptance modes:
streaming, slow, quota, login wall, selector break (self-healing), truncated paste,
attachment conversion, and network-error regeneration.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from contracts.entities import JobStatus, OutputMode, ScrapeStatus, SummaryStatus
from summarizer.batcher import summarize_range
from summarizer.browser import BrowserManager, check_browser
from summarizer.config import parse_provider_config
from summarizer.health import HealthStatus
from summarizer.providers.generic_chat import GenericChatProvider
from summarizer.selector_doctor import close_human_step_page, run_selector_doctor

pytestmark = pytest.mark.skipif(
    not check_browser().available,
    reason="No system Edge/Chrome available",
)


def _make_config(url: str, **overrides):
    base = {
        "id": "fake-chat",
        "name": "Fake Chat",
        "url": url,
        "selectors": {
            "input": "#chat-input, textarea[aria-label='Chat input']",
            "send_button": "#send-btn, button[aria-label='Send']",
            "response_container": "[data-message-author-role='assistant'], .assistant-message",
            "stop_button": "#stop-btn, button[aria-label='Stop']",
            "completion_indicator": "button[aria-label='Copy response']",
            "new_chat_button": "#new-chat, a[aria-label='New chat']",
            "login_indicator": "#user-avatar, [data-testid='profile']",
            "regenerate_button": "button[aria-label='Regenerate']",
            "attachment_indicator": "[data-testid='attachment-chip']",
            "limit_regions": ".wall, [role='alert']",
            "message_container": "[data-message-author-role='user'], .user-message",
        },
        "timing": {
            "min_interval_seconds": 0,
            "cooldown_calls": 8,
            "cooldown_seconds": 0,
            "daily_quota": 0,
            "response_stability_polls": 2,
            "stall_grace_seconds": 15,
            "stable_for_ms": 200,
            "dom_quiet_ms": 250,
            "response_timeout_ms": 15000,
            "stability_poll_ms": 150,
        },
    }
    for k, v in overrides.items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            base[k].update(v)
        else:
            base[k] = v
    return parse_provider_config(json.dumps(base))


def _seed_chapters(repo, slug: str, count: int = 1, text: str | None = None):
    novel = repo.create_novel(f"https://example.com/novel/{slug}", title=f"PW {slug}")
    body = text or (f"The caravan ({slug}) crossed the northern stone bridge before dusk. " * 10).strip()
    for idx in range(1, count + 1):
        repo.upsert_chapter(novel.id, idx, title=f"Chapter {idx} ({slug})", cleaned_text=body)
        repo.update_chapter_scrape_status(novel.id, idx, ScrapeStatus.SCRAPED)
    job = repo.create_job(novel.id, 1, count, OutputMode.SUMMARY)
    return novel, job


@pytest.fixture(autouse=True)
def _clear_answer_cache():
    from summarizer.guard import AntiAbuseGuard

    AntiAbuseGuard.clear_answer_cache()
    yield
    AntiAbuseGuard.clear_answer_cache()


async def test_fake_chat_all_acceptance_modes_in_real_headed_browser(
    fake_sites_server, repo, tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setenv("NOVEL_SUMMARY_DATA_DIR", str(tmp_path / "appdata"))
    manager = BrowserManager()
    session = await manager.get_session(headless=False, profile_dir=tmp_path / "pw-profile")
    context = session.context

    async def _ctx_factory():
        return context

    try:
        # 1. Streaming mode (chunked replies) + Doctor v2 mini E2E
        cfg_stream = _make_config(fake_sites_server.ai_url("normal", chunk_ms=15))
        doc_ok = await run_selector_doctor(
            cfg_stream,
            repo=repo,
            artifacts_dir=tmp_path / "doc-ok",
            context_factory=_ctx_factory,
            ready_timeout_ms=3000,
            live_test=True,
            mini_timeout_ms=10000,
        )
        assert doc_ok.status == HealthStatus.READY
        assert doc_ok.mini_reply == "OK"
        assert all(s.status in ("pass", "warn") for s in doc_ok.stages)

        novel1, job1 = _seed_chapters(repo, "stream", count=2)
        res1 = await summarize_range(
            repo,
            novel1.id,
            job1.id,
            1,
            2,
            config=cfg_stream,
            provider=GenericChatProvider(cfg_stream, ready_timeout_ms=3000, fast_mode=True),
            context=context,
        )
        assert res1.saved == 2 and res1.failed == 0 and not res1.paused

        # 2. Slow streaming mode
        cfg_slow = _make_config(fake_sites_server.ai_url("slow", chunk_ms=65))
        novel2, job2 = _seed_chapters(repo, "slow", count=1)
        res2 = await summarize_range(
            repo,
            novel2.id,
            job2.id,
            1,
            1,
            config=cfg_slow,
            provider=GenericChatProvider(cfg_slow, ready_timeout_ms=3000, fast_mode=True),
            context=context,
        )
        assert res2.saved == 1

        # 3. Quota exceeded -> pauses cleanly (and failover continues on next provider!)
        cfg_quota = _make_config(fake_sites_server.ai_url("quota_exceeded"))
        novel3, job3 = _seed_chapters(repo, "quota", count=1)
        res3 = await summarize_range(
            repo,
            novel3.id,
            job3.id,
            1,
            1,
            config=cfg_quota,
            provider=GenericChatProvider(cfg_quota, ready_timeout_ms=3000, fast_mode=True),
            context=context,
        )
        assert res3.paused is True and res3.quota_paused is True
        assert repo.get_job(job3.id).status == JobStatus.PAUSED

        # 4. Login wall -> pauses with login_required
        cfg_login = _make_config(fake_sites_server.ai_url("login_wall"))
        novel4, job4 = _seed_chapters(repo, "login", count=1)
        res4 = await summarize_range(
            repo,
            novel4.id,
            job4.id,
            1,
            1,
            config=cfg_login,
            provider=GenericChatProvider(cfg_login, ready_timeout_ms=600, fast_mode=True),
            context=context,
        )
        assert res4.paused is True
        assert repo.get_job(job4.id).status == JobStatus.PAUSED
        await close_human_step_page()

        # 5. Selector break -> Doctor v2 proposes working selectors -> heals and passes!
        broken_url = fake_sites_server.ai_url("selector_break", chunk_ms=15)
        cfg_broken = _make_config(broken_url)
        doc_broken = await run_selector_doctor(
            cfg_broken,
            repo=repo,
            artifacts_dir=tmp_path / "doc-broken1",
            context_factory=_ctx_factory,
            ready_timeout_ms=600,
            live_test=True,
        )
        assert doc_broken.status == HealthStatus.SELECTORS_STALE
        assert "input" in doc_broken.proposed_selectors
        assert "send_button" in doc_broken.proposed_selectors

        healed_input = doc_broken.proposed_selectors["input"][0].selector
        healed_send = doc_broken.proposed_selectors["send_button"][0].selector
        cfg_step2 = _make_config(
            broken_url,
            selectors={"input": healed_input, "send_button": healed_send},
        )
        doc_step2 = await run_selector_doctor(
            cfg_step2,
            repo=repo,
            artifacts_dir=tmp_path / "doc-broken2",
            context_factory=_ctx_factory,
            ready_timeout_ms=3000,
            live_test=True,
            mini_timeout_ms=10000,
        )
        assert "response_container" in doc_step2.proposed_selectors
        healed_resp = doc_step2.proposed_selectors["response_container"][0].selector

        cfg_healed = _make_config(
            broken_url,
            selectors={
                "input": healed_input,
                "send_button": healed_send,
                "response_container": healed_resp,
            },
        )
        doc_healed = await run_selector_doctor(
            cfg_healed,
            repo=repo,
            artifacts_dir=tmp_path / "doc-healed",
            context_factory=_ctx_factory,
            ready_timeout_ms=3000,
            live_test=True,
            mini_timeout_ms=10000,
        )
        assert doc_healed.status == HealthStatus.READY
        assert doc_healed.mini_reply == "OK"

        # 6. Truncated paste (both hard length cap AND attachment chip conversion)
        cfg_trunc = _make_config(
            fake_sites_server.ai_url("truncated_paste", max_input_chars=180, chunk_ms=15)
        )
        novel5, job5 = _seed_chapters(repo, "trunc", count=1, text="Long prose word " * 40)
        res5 = await summarize_range(
            repo,
            novel5.id,
            job5.id,
            1,
            1,
            config=cfg_trunc,
            provider=GenericChatProvider(cfg_trunc, ready_timeout_ms=3000, fast_mode=True),
            context=context,
        )
        assert res5.saved == 1

        cfg_attach = _make_config(
            fake_sites_server.ai_url("truncated_paste", attachment_chars=120, chunk_ms=15)
        )
        novel6, job6 = _seed_chapters(repo, "attach", count=1, text="Attachment prose " * 40)
        res6 = await summarize_range(
            repo,
            novel6.id,
            job6.id,
            1,
            1,
            config=cfg_attach,
            provider=GenericChatProvider(cfg_attach, ready_timeout_ms=3000, fast_mode=True),
            context=context,
        )
        assert res6.saved == 1

        # 7. Network error -> Regenerate recovery
        cfg_net = _make_config(fake_sites_server.ai_url("network_error", chunk_ms=15))
        novel7, job7 = _seed_chapters(repo, "neterr", count=1)
        res7 = await summarize_range(
            repo,
            novel7.id,
            job7.id,
            1,
            1,
            config=cfg_net,
            provider=GenericChatProvider(cfg_net, ready_timeout_ms=3000, fast_mode=True),
            context=context,
        )
        assert res7.saved == 1
        ch7 = repo.get_chapters(novel7.id)[0]
        assert ch7.summary_status == SummaryStatus.SUMMARIZED
    finally:
        await close_human_step_page()
        await manager.close()


async def test_limit_text_inside_messages_never_pauses_the_job(
    fake_sites_server, repo, tmp_path: Path, monkeypatch
) -> None:
    """Acceptance (Round 1 incident regression, real headed browser).

    The chapter text — NOT a banner — contains "slow down", "rate limit"
    and "try again later". The fake site quotes the passage back, so the
    phrases live inside BOTH the user turn and the assistant reply. The
    job must complete normally: no quota_exceeded pause.
    """
    monkeypatch.setenv("NOVEL_SUMMARY_DATA_DIR", str(tmp_path / "appdata"))
    manager = BrowserManager()
    session = await manager.get_session(headless=False, profile_dir=tmp_path / "pw-profile")
    try:
        cfg = _make_config(fake_sites_server.ai_url("echo_prompt", chunk_ms=15))
        incident_text = (
            "The old master warned the recruit: slow down when you cross the "
            "marshes. Their scouts had hit a rate limit on the mountain pass "
            "and were told to try again later, once the fog lifted. " * 3
        ).strip()
        novel, job = _seed_chapters(repo, "limit-echo", count=1, text=incident_text)
        result = await summarize_range(
            repo,
            novel.id,
            job.id,
            1,
            1,
            config=cfg,
            provider=GenericChatProvider(cfg, ready_timeout_ms=3000, fast_mode=True),
            context=session.context,
        )
        assert result.saved == 1 and not result.paused
        chapter = repo.get_chapter(novel.id, 1)
        assert chapter.summary_status == SummaryStatus.SUMMARIZED
        assert "slow down" in (chapter.summary_text or "").lower()
    finally:
        await manager.close()


async def test_corrective_retry_recovers_on_real_fake_site(
    fake_sites_server, repo, tmp_path: Path, monkeypatch
) -> None:
    """Acceptance: the corrective retry works against the fake AI site.

    The fake page answers the FIRST send with an instruction-style refusal
    (``bad_first_reply`` mode); the quality guard must reject it, send a
    corrective prompt in the same chat, and store the second answer.
    """
    monkeypatch.setenv("NOVEL_SUMMARY_DATA_DIR", str(tmp_path / "appdata"))
    manager = BrowserManager()
    session = await manager.get_session(headless=False, profile_dir=tmp_path / "pw-profile")
    try:
        cfg = _make_config(fake_sites_server.ai_url("bad_first_reply", chunk_ms=15))
        novel, job = _seed_chapters(repo, "retry", count=1)
        result = await summarize_range(
            repo,
            novel.id,
            job.id,
            1,
            1,
            config=cfg,
            provider=GenericChatProvider(cfg, ready_timeout_ms=3000, fast_mode=True),
            context=session.context,
        )
        assert result.saved == 1 and result.failed == 0
        chapter = repo.get_chapter(novel.id, 1)
        assert chapter.summary_text is not None
        assert "Summary (v2)" in chapter.summary_text
        assert chapter.quality_flag is None
    finally:
        await manager.close()
