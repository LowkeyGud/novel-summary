"""Playwright persistent-context lifecycle over the SYSTEM Edge/Chrome (B1).

Rules frozen by the B1 spec:

* Reuse the system browser — ``channel="msedge"`` (preferred) or ``"chrome"``.
  Playwright NEVER downloads Chromium; no ``playwright install`` is ever run.
* A dedicated persistent profile at ``%APPDATA%/NovelSummary/ai-profile``
  keeps the AI site's login cookies isolated from the user's daily browser.
* ``headless=False`` — the visible window is the point: the user logs in
  once, solves a CAPTCHA if one appears, and can watch automation work.
* ``check_browser()`` reports Edge/Chrome availability before anything
  launches.

Playwright is imported lazily inside functions (import statements stay
literal so PyInstaller's static scan bundles the package) and the launch
machinery is injectable for tests (``playwright_factory``).
"""

from __future__ import annotations

import asyncio
import inspect
import os
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from browser_compat import AI_BROWSER_FLAGS
from browser_registry import resolve_browser
from logging_config import get_logger
from summarizer.errors import BrowserUnavailableError, ProfileLockedError


def is_profile_lock_error(exc: BaseException) -> bool:
    """Return True when a Playwright launch failure indicates a locked profile."""
    msg = str(exc).lower()
    return any(
        marker in msg
        for marker in (
            "singletonlock",
            "processsingleton",
            "profile is already in use",
            "user data directory is already in use",
        )
    )

logger = get_logger("sidecar.summarizer.browser")

#: Persistent profile directory name under the app data dir.
AI_PROFILE_DIRNAME = "ai-profile"

CHANNEL_PREFERENCE = ("msedge", "chrome")

_GOTO_DEFAULT_TIMEOUT_MS = 60_000


@dataclass
class BrowserCheck:
    """Result of :func:`check_browser`."""

    available: bool = False
    channel: Optional[str] = None        # "msedge" | "chrome" | None
    edge_path: Optional[str] = None
    chrome_path: Optional[str] = None
    profile_dir: Optional[str] = None
    message: str = ""

    def summary(self) -> str:
        if not self.available:
            return self.message or "no system Edge/Chrome installation found"
        return f"{self.channel} available at {self.edge_path or self.chrome_path}"


def get_data_dir() -> Path:
    """The app data dir — mirrors ``sidecar.main._data_dir``.

    (Duplicated rather than imported: ``main`` imports the router stack,
    which imports this package; importing main here would be circular.)
    """
    override = os.environ.get("NOVEL_SUMMARY_DATA_DIR")
    if override:
        return Path(override)
    appdata = os.environ.get("APPDATA")
    base = Path(appdata) if appdata else Path.home() / ".novel-summary"
    return base / "NovelSummary"


def get_ai_profile_dir(profile_id: Optional[str] = None) -> Path:
    """Dedicated browser profile, isolated from the user's daily browser.

    When ``profile_id`` is omitted (or ``"default"`` / ``"user-custom-chat"``),
    returns ``<data_dir>/ai-profile`` for backwards compatibility. Named
    provider profiles get isolated directories under
    ``<data_dir>/ai-profiles/<sanitized_id>`` so multi-provider failover never
    mixes cookies or login state across sites.
    """
    if not profile_id or profile_id in ("default", "custom", "user-custom-chat"):
        profile = get_data_dir() / AI_PROFILE_DIRNAME
    else:
        safe = "".join(ch if ch.isalnum() or ch in "-_" else "-" for ch in profile_id.lower()).strip("-")
        profile = get_data_dir() / "ai-profiles" / (safe or "default")
    profile.mkdir(parents=True, exist_ok=True)
    return profile


def is_target_closed_error(exc: BaseException) -> bool:
    """True when Playwright reports that the user closed the browser or tab."""
    msg = str(exc).lower()
    return (
        "target page, context or browser has been closed" in msg
        or "browser has been closed" in msg
        or "context has been closed" in msg
        or "page has been closed" in msg
    )


async def keep_alive_page(page: Any) -> bool:
    """Lightweight heartbeat to keep background/idle tabs alive and detect closure."""
    if page is None:
        return False
    is_closed = getattr(page, "is_closed", None)
    if callable(is_closed):
        try:
            if is_closed():
                return False
        except Exception:
            return False
    evaluate = getattr(page, "evaluate", None)
    if callable(evaluate):
        try:
            await evaluate("() => document.visibilityState")
        except Exception as exc:
            if is_target_closed_error(exc):
                return False
    return True


def _windows_browser_candidates() -> list[tuple[str, list[str]]]:
    """(channel, candidate exe paths) for standard Windows installs."""
    program_files = os.environ.get("ProgramFiles", r"C:\Program Files")
    program_files_x86 = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")
    local_appdata = os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local"))
    return [
        (
            "msedge",
            [
                rf"{program_files_x86}\Microsoft\Edge\Application\msedge.exe",
                rf"{program_files}\Microsoft\Edge\Application\msedge.exe",
                rf"{local_appdata}\Microsoft\Edge\Application\msedge.exe",
            ],
        ),
        (
            "chrome",
            [
                rf"{program_files}\Google\Chrome\Application\chrome.exe",
                rf"{program_files_x86}\Google\Chrome\Application\chrome.exe",
                rf"{local_appdata}\Google\Chrome\Application\chrome.exe",
            ],
        ),
    ]


def check_browser() -> BrowserCheck:
    """Detect a usable system Edge or Chrome (Windows paths + PATH lookup).

    Pure filesystem detection — nothing is launched. ``channel`` carries the
    preferred channel for :func:`get_browser_context` (Edge first, per spec).
    """
    result = BrowserCheck(profile_dir=str(get_ai_profile_dir()))
    found: dict = {}
    for channel, candidates in _windows_browser_candidates():
        for candidate in candidates:
            if candidate and Path(candidate).is_file():
                found[channel] = candidate
                break
        else:
            which = shutil.which("msedge" if channel == "msedge" else "chrome")
            if which:
                found[channel] = which
    result.edge_path = found.get("msedge")
    result.chrome_path = found.get("chrome")
    for channel in CHANNEL_PREFERENCE:
        if channel in found:
            result.available = True
            result.channel = channel
            result.message = result.summary()
            return result
    result.message = (
        "Microsoft Edge or Google Chrome is required (the system browser is "
        "driven directly; nothing is downloaded). Install either and retry."
    )
    return result


# ---------------------------------------------------------------------------
# Launch
# ---------------------------------------------------------------------------


async def _default_playwright_factory() -> Any:
    """Real Playwright driver (lazy import keeps startup light)."""
    from playwright.async_api import async_playwright

    return await async_playwright().start()


@dataclass
class BrowserSession:
    """One persistent browser context plus its Playwright driver handle.

    ``closed`` tracks the life of the real browser window: the user can
    close the visible Edge/Chrome window at any time (or the browser can
    crash), which fires the context's ``close`` event. The manager consults
    this flag so a dead session is never handed out again — reusing one
    raises Playwright's "Target page, context or browser has been closed"
    on every subsequent call.
    """

    context: Any
    channel: str
    playwright: Any = None
    headless: bool = False
    check: BrowserCheck = field(default_factory=BrowserCheck)
    closed: bool = False
    profile_dir: Optional[str] = None

    def __post_init__(self) -> None:
        # Real Playwright contexts fire "close"; fakes without .on() keep
        # closed=False and drive the flag directly in tests.
        on_close = getattr(self.context, "on", None)
        if on_close is not None:
            try:
                on_close("close", self._mark_closed)
            except Exception:
                pass

    def _mark_closed(self, *_args: Any) -> None:
        self.closed = True

    async def close(self) -> None:
        self.closed = True
        try:
            await self.context.close()
        except Exception:
            pass
        if self.playwright is not None:
            try:
                await self.playwright.stop()
            except Exception:
                pass


class BrowserManager:
    """Process-wide lazy singleton over one persistent context.

    Health checks, the selector doctor and the summarizer all open PAGES on
    the same context; the visible window stays up for the sidecar's
    lifetime (the user can always see and rescue the automation).

    Parallel summarization makes get_session() CONCURRENT: N lanes hit it at
    once. The launch is therefore joinable — the first caller launches, the
    rest await the same in-flight future. Without this, every lane raced a
    second ``launch_persistent_context`` against the SAME profile dir, and
    Chromium handed the new process off to the running window ("Opening in
    existing browser session"), failing every launch after the first.
    """

    def __init__(self) -> None:
        self._session: Optional[BrowserSession] = None
        self._sessions: dict[str, BrowserSession] = {}
        #: Set while a launch is in flight; concurrent callers join it.
        #: Kept after completion (done) so late joiners get the outcome; a
        #: failed launch is simply retried by the next caller (new future).
        self._launch_future: Optional[asyncio.Future] = None
        self._launch_futures: dict[str, asyncio.Future] = {}

    async def get_session(
        self,
        *,
        headless: bool = False,
        channel: Optional[str] = None,
        profile_dir: Optional[Path] = None,
        profile_id: Optional[str] = None,
        playwright_factory: Any = None,
        executable_path: Optional[str] = None,
    ) -> BrowserSession:
        """Resolve the AI-automation browser choice (Round 1) and launch.

        When no explicit ``channel``/``executable_path`` is passed, the
        stored ``browser.ai_choice`` decides (auto → Edge first, Chrome
        second; explicit installs isolate their persistent profile per
        browser so logins survive switches)."""
        resolved_suffix = ""
        if channel is None and executable_path is None:
            resolved = resolve_browser("ai_automation")
            channel = resolved.channel
            executable_path = resolved.executable_path
            resolved_suffix = resolved.profile_suffix
            if resolved.source != "auto":
                logger.info("AI automation browser: %s", resolved.label)
        if profile_dir is None and resolved_suffix:
            if profile_id and profile_id not in ("default", "custom", "user-custom-chat"):
                base = get_ai_profile_dir(profile_id)
                profile_dir = base.parent / f"{base.name}-{resolved_suffix}"
            else:
                profile_dir = get_data_dir() / f"ai-profile-{resolved_suffix}"

        resolved_dir = Path(profile_dir) if profile_dir else get_ai_profile_dir(profile_id)
        key = str(resolved_dir)
        is_default_key = profile_dir is None and (not profile_id or profile_id in ("default", "custom", "user-custom-chat"))

        session = self._session if is_default_key else self._sessions.get(key)
        if session is not None and session.context is not None and not session.closed:
            return session

        in_flight = self._launch_future if is_default_key else self._launch_futures.get(key)
        if in_flight is not None and not in_flight.done():
            return await asyncio.shield(in_flight)

        fut = asyncio.get_running_loop().create_future()
        if is_default_key:
            self._launch_future = fut
        else:
            self._launch_futures[key] = fut
        try:
            session = await self._launch(
                headless=headless,
                channel=channel,
                profile_dir=resolved_dir,
                playwright_factory=playwright_factory,
                executable_path=executable_path,
            )
        except BaseException as exc:
            if not fut.done():
                fut.set_exception(exc)
            raise
        self._sessions[key] = session
        if is_default_key:
            self._session = session
        fut.set_result(session)
        return session

    async def _launch(
        self,
        *,
        headless: bool = False,
        channel: Optional[str] = None,
        profile_dir: Optional[Path] = None,
        playwright_factory: Any = None,
        executable_path: Optional[str] = None,
    ) -> BrowserSession:
        resolved_dir = Path(profile_dir) if profile_dir else get_ai_profile_dir()
        key = str(resolved_dir)
        existing = self._sessions.get(key)
        if existing is None and key == str(get_ai_profile_dir()):
            existing = self._session
        if existing is not None:
            if existing.context is not None and not existing.closed:
                return existing
            await existing.close()
            if existing is self._session:
                self._session = None
            self._sessions.pop(key, None)

        if executable_path:
            # Custom/Brave launch: the Edge/Chrome presence gate does not
            # apply, but the exe must exist (validated at selection time).
            check = BrowserCheck(available=True, channel=None)
            selected = None
            if not Path(executable_path).is_file():
                raise BrowserUnavailableError(
                    f"the configured browser executable does not exist: {executable_path}",
                    details={"executable_path": executable_path},
                )
        else:
            check = check_browser()
            if not check.available:
                raise BrowserUnavailableError(check.message, details={"profile_dir": check.profile_dir})
            selected = channel if channel in CHANNEL_PREFERENCE else check.channel

        factory = playwright_factory or _default_playwright_factory
        try:
            playwright = factory()
            if inspect.isawaitable(playwright):  # sync factories are welcome
                playwright = await playwright
        except Exception as exc:
            raise BrowserUnavailableError(
                f"failed to start the Playwright driver: {exc}",
                details={"channel": selected, "executable_path": executable_path},
            ) from exc

        user_data_dir = Path(profile_dir) if profile_dir else get_ai_profile_dir()
        user_data_dir.mkdir(parents=True, exist_ok=True)
        _prune_profile_bloat(user_data_dir)
        _reset_profile_exit_state(user_data_dir)
        launch_kwargs: dict[str, Any] = {
            "headless": headless,
            # A viewport close to the Tauri window keeps selectors
            # stable; sites collapse menus at narrow widths.
            "viewport": {"width": 1280, "height": 900},
            "no_viewport": False,
            # Parallel summarization keeps N-1 of the run's tabs in the
            # background. Chromium throttles (and, on Energy Saver, can
            # freeze) hidden renderers — which stalls in-page polling
            # while a stream is supposedly arriving. Keep every renderer
            # live; the provider also foregrounds a tab before sending.
            "args": list(AI_BROWSER_FLAGS),
        }
        if selected:
            launch_kwargs["channel"] = selected
        if executable_path:
            launch_kwargs["executable_path"] = executable_path
        try:
            context = await playwright.chromium.launch_persistent_context(
                user_data_dir=str(user_data_dir),
                **launch_kwargs,
            )
            await close_stale_pages(context)
        except Exception as exc:
            try:
                await playwright.stop()
            except Exception:
                pass
            if is_profile_lock_error(exc):
                raise ProfileLockedError(
                    f"Browser profile '{user_data_dir}' is locked by another instance.",
                    details={
                        "channel": selected,
                        "executable_path": executable_path,
                        "user_data_dir": str(user_data_dir),
                    },
                ) from exc
            raise BrowserUnavailableError(
                f"failed to launch {selected or executable_path} with the "
                f"dedicated profile: {exc}",
                details={
                    "channel": selected,
                    "executable_path": executable_path,
                    "user_data_dir": str(user_data_dir),
                },
            ) from exc

        return BrowserSession(
            context=context,
            channel=selected or executable_path or "msedge",
            playwright=playwright,
            headless=headless,
            check=check,
            profile_dir=str(user_data_dir),
        )

    async def cleanup_stale_tabs(self, profile_ids: Any = None) -> int:
        """Close leftover tabs across active browser sessions before a new run.

        ``profile_ids`` optionally scopes cleanup to those providers'
        profile dirs (multi-provider runs must not close a concurrent
        job's tabs on other sites). A session matches when its profile
        dir name equals the provider's base name or carries a browser
        suffix (``chatgpt-msedge``).
        """
        allowed_names: Optional[set] = None
        if profile_ids is not None:
            allowed_names = set()
            for pid in profile_ids:
                if pid:
                    allowed_names.add(get_ai_profile_dir(str(pid)).name)
        total = 0
        seen: set[int] = set()
        for sess in list(self._sessions.values()) + ([self._session] if self._session else []):
            if sess is None or sess.closed or sess.context is None or id(sess) in seen:
                continue
            seen.add(id(sess))
            if allowed_names is not None:
                dir_name = Path(sess.profile_dir).name if sess.profile_dir else ""
                if not any(
                    dir_name == name or dir_name.startswith(f"{name}-")
                    for name in allowed_names
                ):
                    continue
            total += await close_stale_pages(sess.context)
        return total

    async def close(self) -> None:
        seen: set[int] = set()
        for sess in list(self._sessions.values()) + ([self._session] if self._session else []):
            if sess is not None and id(sess) not in seen:
                seen.add(id(sess))
                await sess.close()
        self._sessions.clear()
        self._session = None
        self._launch_future = None
        self._launch_futures.clear()


#: Shared manager — one browser window for the whole sidecar process.
browser_manager = BrowserManager()


async def get_browser_context(
    *,
    headless: bool = False,
    channel: Optional[str] = None,
    profile_dir: Optional[Path] = None,
    profile_id: Optional[str] = None,
    playwright_factory: Any = None,
) -> Any:
    """Return the shared persistent browser context (launching if needed).

    The context stays open for process lifetime; call
    ``browser_manager.close()`` on shutdown. Raises
    :class:`BrowserUnavailableError` when no system Edge/Chrome exists.
    """
    session = await browser_manager.get_session(
        headless=headless,
        channel=channel,
        profile_dir=profile_dir,
        profile_id=profile_id,
        playwright_factory=playwright_factory,
    )
    return session.context


_BLOAT_SUBDIRS = (
    "Crashpad/reports",
    "Default/Cache",
    "Default/Code Cache",
    "Default/GPUCache",
    "Default/DawnCache",
    "Default/Service Worker/CacheStorage",
    "Default/Sessions",
    "GrShaderCache",
    "ShaderCache",
)


def _reset_profile_exit_state(user_data_dir: Path) -> None:
    """Clear Chromium's crashed-session flag so old tabs are never auto-restored."""
    import json

    prefs_path = user_data_dir / "Default" / "Preferences"
    if not prefs_path.is_file():
        return
    try:
        data = json.loads(prefs_path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return
        profile = data.get("profile")
        if not isinstance(profile, dict):
            return
        changed = False
        if profile.get("exit_type") != "Normal":
            profile["exit_type"] = "Normal"
            changed = True
        if profile.get("exited_cleanly") is not True:
            profile["exited_cleanly"] = True
            changed = True
        if changed:
            prefs_path.write_text(json.dumps(data), encoding="utf-8")
    except Exception:
        pass


async def close_stale_pages(context: Any) -> int:
    """Close leftover/restored tabs in ``context``, keeping at most one blank anchor tab."""
    if context is None:
        return 0
    pages = list(getattr(context, "pages", ()) or ())
    if not pages:
        return 0
    closed = 0
    kept_anchor = False
    for page in pages:
        url = ""
        try:
            url = str(getattr(page, "url", "") or "")
        except Exception:
            url = ""
        if not kept_anchor and (not url or url == "about:blank"):
            kept_anchor = True
            continue
        try:
            await page.close()
            closed += 1
        except Exception:
            pass
    # If all pages were closed (e.g., none was about:blank), open one anchor so
    # the browser window stays alive instead of closing the whole persistent context.
    if not kept_anchor and closed == len(pages):
        try:
            await context.new_page()
        except Exception:
            pass
    return closed


def _prune_profile_bloat(user_data_dir: Path) -> None:
    """Remove regenerable caches and crash dumps while preserving login state."""
    import shutil

    for rel in _BLOAT_SUBDIRS:
        target = user_data_dir / rel
        if not target.exists():
            continue
        try:
            shutil.rmtree(target, ignore_errors=True)
        except Exception:
            pass


async def new_page(context: Any, goto_url: Optional[str] = None, *, timeout_ms: int = _GOTO_DEFAULT_TIMEOUT_MS) -> Any:
    """Open a page (optionally navigating to the provider URL)."""
    page = await context.new_page()
    if goto_url:
        await page.goto(goto_url, timeout=timeout_ms, wait_until="domcontentloaded")
    return page
