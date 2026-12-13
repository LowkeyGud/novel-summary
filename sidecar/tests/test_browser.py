"""Tests for the browser lifecycle (B1) — mock Playwright throughout.

Browser detection is isolated from the real machine: PATH lookup is stubbed
and the standard install directories are redirected into tmp_path, so these
tests pass identically on a machine with or without Edge/Chrome.
"""

from __future__ import annotations

import shutil
from types import SimpleNamespace

import pytest

import summarizer.browser as browser_mod
from summarizer.browser import (
    BrowserManager,
    check_browser,
    get_ai_profile_dir,
    get_browser_context,
)
from summarizer.errors import BrowserUnavailableError
from tests.fake_browser import FakeContext, FakePage, FakePlaywright


@pytest.fixture()
def browser_env(tmp_path, monkeypatch):
    """Redirect every browser/profile location into tmp_path; no PATH lookup."""
    env = SimpleNamespace(
        data=tmp_path / "data",
        pf=tmp_path / "pf",
        pf86=tmp_path / "pf86",
        la=tmp_path / "la",
    )
    for d in (env.data, env.pf, env.pf86, env.la):
        d.mkdir()
    monkeypatch.setenv("NOVEL_SUMMARY_DATA_DIR", str(env.data))
    monkeypatch.setenv("ProgramFiles", str(env.pf))
    monkeypatch.setenv("ProgramFiles(x86)", str(env.pf86))
    monkeypatch.setenv("LOCALAPPDATA", str(env.la))
    monkeypatch.setattr(shutil, "which", lambda name: None)
    return env


def install_browser(root, sub, exe):
    path = root / sub / exe
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"MZ")
    return path


# ---------------------------------------------------------------------------
# check_browser — Edge preferred, Chrome fallback, honest absence
# ---------------------------------------------------------------------------


def test_check_browser_prefers_edge(browser_env):
    edge = install_browser(browser_env.pf86, "Microsoft/Edge/Application", "msedge.exe")
    check = check_browser()
    assert check.available is True
    assert check.channel == "msedge"
    assert check.edge_path == str(edge)
    assert check.chrome_path is None


def test_check_browser_falls_back_to_chrome(browser_env):
    chrome = install_browser(browser_env.pf, "Google/Chrome/Application", "chrome.exe")
    check = check_browser()
    assert check.available is True
    assert check.channel == "chrome"
    assert check.chrome_path == str(chrome)


def test_check_browser_none_available(browser_env):
    check = check_browser()
    assert check.available is False
    assert check.channel is None
    assert "Edge" in check.message and "Chrome" in check.message


def test_profile_dir_isolated_from_daily_browser(browser_env):
    profile = get_ai_profile_dir()
    assert profile == browser_env.data / "ai-profile"
    assert profile.is_dir()


# ---------------------------------------------------------------------------
# Persistent context lifecycle
# ---------------------------------------------------------------------------


async def test_launches_persistent_context_with_dedicated_profile(browser_env):
    install_browser(browser_env.pf86, "Microsoft/Edge/Application", "msedge.exe")
    pw = FakePlaywright()
    manager = BrowserManager()
    session = await manager.get_session(playwright_factory=lambda: pw)

    kwargs = pw.chromium.launch_kwargs
    assert kwargs["channel"] == "msedge"
    assert kwargs["headless"] is False  # visible window — the user must see it
    assert kwargs["user_data_dir"] == str(browser_env.data / "ai-profile")
    assert session.context is pw.chromium.context
    await manager.close()


async def test_session_reused_across_calls(browser_env):
    install_browser(browser_env.pf86, "Microsoft/Edge/Application", "msedge.exe")
    launches = []
    pw = FakePlaywright()

    original = pw.chromium.launch_persistent_context

    async def counting_launch(**kwargs):
        launches.append(kwargs)
        return await original(**kwargs)

    pw.chromium.launch_persistent_context = counting_launch

    manager = BrowserManager()
    first = await manager.get_session(playwright_factory=lambda: pw)
    second = await manager.get_session(playwright_factory=lambda: pw)
    assert first is second
    assert len(launches) == 1  # one context for the whole process
    await manager.close()


async def test_close_event_marks_session_closed(browser_env):
    """The context 'close' event (window closed / crash) flags the session."""
    install_browser(browser_env.pf86, "Microsoft/Edge/Application", "msedge.exe")
    pw = FakePlaywright()
    manager = BrowserManager()
    session = await manager.get_session(playwright_factory=lambda: pw)
    assert session.closed is False
    await pw.chromium.context.close()  # fires the 'close' event
    assert session.closed is True
    await manager.close()


async def test_user_closed_window_triggers_relaunch(browser_env):
    """A dead cached session is dropped and a fresh context launched.

    Regression: get_session() used to reuse the cached context forever, so
    after the user closed the visible window every doctor/health/summarizer
    call failed with Playwright's "Target page, context or browser has been
    closed".
    """
    install_browser(browser_env.pf86, "Microsoft/Edge/Application", "msedge.exe")

    launched: list[FakeContext] = []

    async def fresh_launch(**kwargs):
        context = FakeContext()
        launched.append(context)
        return context

    pw = FakePlaywright()
    pw.chromium.launch_persistent_context = fresh_launch

    manager = BrowserManager()
    first = await manager.get_session(playwright_factory=lambda: pw)
    launched[0].fire_close()  # user closes the visible window
    assert first.closed is True

    second = await manager.get_session(playwright_factory=lambda: pw)
    assert second is not first
    assert second.context is launched[1]
    assert len(launched) == 2  # one relaunch, not one per failed call
    await manager.close()


async def test_chrome_channel_fallback(browser_env):
    install_browser(browser_env.pf, "Google/Chrome/Application", "chrome.exe")
    pw = FakePlaywright()
    manager = BrowserManager()
    session = await manager.get_session(playwright_factory=lambda: pw)
    assert pw.chromium.launch_kwargs["channel"] == "chrome"
    assert session.channel == "chrome"
    await manager.close()


async def test_explicit_channel_overrides_detection(browser_env):
    install_browser(browser_env.pf86, "Microsoft/Edge/Application", "msedge.exe")
    install_browser(browser_env.pf, "Google/Chrome/Application", "chrome.exe")
    pw = FakePlaywright()
    manager = BrowserManager()
    await manager.get_session(channel="chrome", playwright_factory=lambda: pw)
    assert pw.chromium.launch_kwargs["channel"] == "chrome"
    await manager.close()


async def test_no_system_browser_raises(browser_env):
    manager = BrowserManager()
    with pytest.raises(BrowserUnavailableError):
        await manager.get_session(playwright_factory=lambda: FakePlaywright())


async def test_playwright_driver_failure_raises(browser_env):
    install_browser(browser_env.pf86, "Microsoft/Edge/Application", "msedge.exe")

    async def broken_factory():
        raise RuntimeError("driver exploded")

    manager = BrowserManager()
    with pytest.raises(BrowserUnavailableError):
        await manager.get_session(playwright_factory=broken_factory)


async def test_get_browser_context_uses_shared_manager(browser_env, monkeypatch):
    install_browser(browser_env.pf86, "Microsoft/Edge/Application", "msedge.exe")
    fresh = BrowserManager()
    monkeypatch.setattr(browser_mod, "browser_manager", fresh)
    pw = FakePlaywright()

    context = await get_browser_context(playwright_factory=lambda: pw)
    assert context is pw.chromium.context
    assert fresh._session is not None
    await fresh.close()
    assert fresh._session is None


async def test_close_is_safe_when_nothing_launched():
    manager = BrowserManager()
    await manager.close()  # no raise


# ---------------------------------------------------------------------------
# FakeContext sanity (used by provider/doctor tests)
# ---------------------------------------------------------------------------


async def test_fake_context_hands_out_scripted_pages():
    pages = [FakePage(), FakePage()]
    context = FakeContext(pages)
    first = await context.new_page()
    second = await context.new_page()
    third = await context.new_page()  # auto-created beyond the script
    assert first is pages[0] and second is pages[1]
    assert isinstance(third, FakePage)


# ---------------------------------------------------------------------------
# Parallel-launch races (summarizer.parallel_tabs > 1)
# ---------------------------------------------------------------------------


async def test_concurrent_get_session_launches_once(browser_env):
    """Parallel lanes hit get_session simultaneously: ONE launch, all lanes
    share the session.

    Regression: every lane raced its own launch_persistent_context against
    the SAME profile dir; Chromium handed the new process off to the running
    window ("Opening in existing browser session") and every lane after the
    first failed the job.
    """
    import asyncio

    install_browser(browser_env.pf86, "Microsoft/Edge/Application", "msedge.exe")
    launches = []
    pw = FakePlaywright()
    original = pw.chromium.launch_persistent_context

    async def slow_launch(**kwargs):
        await asyncio.sleep(0.05)  # a real launch takes seconds
        launches.append(kwargs)
        return await original(**kwargs)

    pw.chromium.launch_persistent_context = slow_launch

    manager = BrowserManager()
    sessions = await asyncio.gather(
        *[manager.get_session(playwright_factory=lambda: pw) for _ in range(15)]
    )
    assert len({id(s) for s in sessions}) == 1  # every lane shares ONE session
    assert len(launches) == 1  # exactly one browser launch, not fifteen
    await manager.close()


async def test_failed_launch_is_shared_then_retryable(browser_env):
    """Callers joining an in-flight launch receive the SAME failure, and a
    later get_session retries with a fresh launch (no poisoned state)."""
    import asyncio

    install_browser(browser_env.pf86, "Microsoft/Edge/Application", "msedge.exe")
    calls = []

    async def broken_factory():
        await asyncio.sleep(0.05)  # yield so the other callers JOIN the launch
        calls.append(1)
        raise RuntimeError("driver boom")

    manager = BrowserManager()
    results = await asyncio.gather(
        *[manager.get_session(playwright_factory=broken_factory) for _ in range(5)],
        return_exceptions=True,
    )
    assert len(calls) == 1  # one launch attempt, the failure shared by all
    for result in results:
        assert isinstance(result, BrowserUnavailableError)
        assert "driver boom" in str(result)

    # A later caller retries: the failed future is not a permanent poison.
    pw = FakePlaywright()
    session = await manager.get_session(playwright_factory=lambda: pw)
    assert session.context is pw.chromium.context
    assert len(calls) == 1  # broken factory not invoked again
    await manager.close()
