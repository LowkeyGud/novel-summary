"""Installed-browser detection + per-purpose browser choice (Round 1, Task 2).

The app drives the USER'S installed browsers — nothing is ever downloaded.
Two purposes configure a browser independently:

* ``scraper``        — the webnovel site scraper (and PDF export);
* ``ai_automation``  — the headed AI chat automation.

Each purpose stores a JSON choice in the settings table:

* ``browser.scraper_choice`` / ``browser.ai_choice``

    ``{"mode": "auto"}``                              — Edge first, then Chrome
    ``{"mode": "browser", "id": "chrome-stable"}``    — a detected install
    ``{"mode": "custom", "path": "C:\\...\\bin.exe"}` — any Chromium exe

Detection combines well-known Windows install paths with a
``StartMenuInternet`` registry sweep; versions come from the exe's version
resource via ctypes (no extra dependency, no PowerShell spawn). A chosen
browser is validated by LAUNCHING it (``validate_browser``) — file
existence alone proves nothing about a working install.

Persistent profiles are per browser: an explicit (non-auto) choice gets a
suffixed profile dir so switching browsers never loses a site's login.

Edge vs Chrome is not expected to change selector behavior — the same
selectors drive every Chromium-family browser.
"""

from __future__ import annotations

import ctypes
import inspect
import json
import os
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from logging_config import get_logger
from scraper.paths import data_dir

logger = get_logger("sidecar.browser_registry")

#: Settings keys (JSON-encoded choice objects).
SCRAPER_CHOICE_KEY = "browser.scraper_choice"
AI_CHOICE_KEY = "browser.ai_choice"

#: Playwright channel map — Brave has no Playwright channel and is driven
#: by ``executable_path`` instead.
PLAYWRIGHT_CHANNELS: Dict[str, str] = {
    "msedge-stable": "msedge",
    "msedge-beta": "msedge-beta",
    "msedge-dev": "msedge-dev",
    "chrome-stable": "chrome",
    "chrome-beta": "chrome-beta",
    "chrome-dev": "chrome-dev",
    "chrome-canary": "chrome-canary",
}

#: (id, browser, channel, label, candidate paths).
_WELL_KNOWN: List[tuple[str, str, str, str, List[str]]] = [
    (
        "msedge-stable",
        "msedge",
        "stable",
        "Microsoft Edge",
        [
            rf"{os.environ.get('ProgramFiles(x86)', r'C:\Program Files (x86)')}\Microsoft\Edge\Application\msedge.exe",
            rf"{os.environ.get('ProgramFiles', r'C:\Program Files')}\Microsoft\Edge\Application\msedge.exe",
            rf"{os.environ.get('LOCALAPPDATA', '')}\Microsoft\Edge\Application\msedge.exe",
        ],
    ),
    (
        "msedge-beta",
        "msedge",
        "beta",
        "Microsoft Edge Beta",
        [
            rf"{os.environ.get('ProgramFiles(x86)', r'C:\Program Files (x86)')}\Microsoft\Edge Beta\Application\msedge.exe",
            rf"{os.environ.get('ProgramFiles', r'C:\Program Files')}\Microsoft\Edge Beta\Application\msedge.exe",
        ],
    ),
    (
        "msedge-dev",
        "msedge",
        "dev",
        "Microsoft Edge Dev",
        [
            rf"{os.environ.get('ProgramFiles(x86)', r'C:\Program Files (x86)')}\Microsoft\Edge Dev\Application\msedge.exe",
            rf"{os.environ.get('ProgramFiles', r'C:\Program Files')}\Microsoft\Edge Dev\Application\msedge.exe",
        ],
    ),
    (
        "chrome-stable",
        "chrome",
        "stable",
        "Google Chrome",
        [
            rf"{os.environ.get('ProgramFiles', r'C:\Program Files')}\Google\Chrome\Application\chrome.exe",
            rf"{os.environ.get('ProgramFiles(x86)', r'C:\Program Files (x86)')}\Google\Chrome\Application\chrome.exe",
            rf"{os.environ.get('LOCALAPPDATA', '')}\Google\Chrome\Application\chrome.exe",
        ],
    ),
    (
        "chrome-beta",
        "chrome",
        "beta",
        "Google Chrome Beta",
        [
            rf"{os.environ.get('ProgramFiles', r'C:\Program Files')}\Google\Chrome Beta\Application\chrome.exe",
            rf"{os.environ.get('LOCALAPPDATA', '')}\Google\Chrome Beta\Application\chrome.exe",
        ],
    ),
    (
        "chrome-dev",
        "chrome",
        "dev",
        "Google Chrome Dev",
        [
            rf"{os.environ.get('ProgramFiles', r'C:\Program Files')}\Google\Chrome Dev\Application\chrome.exe",
            rf"{os.environ.get('LOCALAPPDATA', '')}\Google\Chrome Dev\Application\chrome.exe",
        ],
    ),
    (
        "chrome-canary",
        "chrome",
        "canary",
        "Google Chrome Canary",
        [rf"{os.environ.get('LOCALAPPDATA', '')}\Google\Chrome SxS\Application\chrome.exe"],
    ),
    (
        "brave-stable",
        "brave",
        "stable",
        "Brave",
        [
            rf"{os.environ.get('ProgramFiles', r'C:\Program Files')}\BraveSoftware\Brave-Browser\Application\brave.exe",
            rf"{os.environ.get('ProgramFiles(x86)', r'C:\Program Files (x86)')}\BraveSoftware\Brave-Browser\Application\brave.exe",
            rf"{os.environ.get('LOCALAPPDATA', '')}\BraveSoftware\Brave-Browser\Application\brave.exe",
        ],
    ),
    (
        "brave-beta",
        "brave",
        "beta",
        "Brave Beta",
        [
            rf"{os.environ.get('ProgramFiles', r'C:\Program Files')}\BraveSoftware\Brave-Browser-Beta\Application\brave.exe",
        ],
    ),
]

#: Registry sweep fallback (user-level installs that miss the well-known
#: paths): StartMenuInternet client keys name the browser and carry the exe.
_START_MENU_INTERNET: str = (
    r"SOFTWARE\Clients\StartMenuInternet"
)
_START_MENU_BROWSER_NAMES: Dict[str, str] = {
    "msedge": "msedge",
    "edge": "msedge",
    "chrome": "chrome",
    "brave": "brave",
}


@dataclass
class BrowserInstall:
    """One detected Chromium-family browser installation."""

    id: str           # "msedge-stable", "chrome-beta", "brave-stable", "custom"
    browser: str      # "msedge" | "chrome" | "brave" | "custom"
    channel: str      # "stable" | "beta" | "dev" | "canary" | "custom"
    path: str
    version: Optional[str] = None
    label: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "browser": self.browser,
            "channel": self.channel,
            "path": self.path,
            "version": self.version,
            "label": self.label or f"{self.browser} ({self.channel})",
        }


@dataclass
class ResolvedBrowser:
    """What a purpose's choice resolves to for Playwright."""

    channel: Optional[str] = None            # Playwright channel or None
    executable_path: Optional[str] = None    # custom/brave exe or None
    label: str = "Auto (Edge or Chrome)"
    #: Profile-dir suffix; "" keeps the legacy default profile. Explicit
    #: browsers isolate their persistent profile per browser so logins
    #: survive switches.
    profile_suffix: str = ""
    install_id: Optional[str] = None
    source: str = "auto"                     # "auto" | "browser" | "custom"

    def to_dict(self) -> Dict[str, Any]:
        return {
            "channel": self.channel,
            "executable_path": self.executable_path,
            "label": self.label,
            "profile_suffix": self.profile_suffix,
            "install_id": self.install_id,
            "source": self.source,
        }


def _file_version(path: str) -> Optional[str]:
    """Product version from the exe's version resource (ctypes, no deps)."""
    try:
        size = ctypes.windll.version.GetFileVersionInfoSizeW(path, None)
        if not size:
            return None
        data = ctypes.create_string_buffer(size)
        if not ctypes.windll.version.GetFileVersionInfoW(path, 0, size, data):
            return None
        value = ctypes.c_void_p()
        length = ctypes.c_uint()
        if not ctypes.windll.version.VerQueryValueW(
            data, "\\VarFileInfo\\Translation", ctypes.byref(value), ctypes.byref(length)
        ):
            return None
        codepage = ctypes.cast(value, ctypes.POINTER(ctypes.c_uint16 * 2)).contents
        lang = f"{codepage[0]:04x}{codepage[1]:04x}"
        query = f"\\StringFileInfo\\{lang}\\ProductVersion"
        if not ctypes.windll.version.VerQueryValueW(
            data, query, ctypes.byref(value), ctypes.byref(length)
        ):
            return None
        return ctypes.wstring_at(value.value)
    except Exception:
        return None


def _registry_sweep() -> List[BrowserInstall]:
    """User-level installs from StartMenuInternet (best-effort, Windows only)."""
    found: List[BrowserInstall] = []
    try:
        import winreg

        for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
            try:
                key = winreg.OpenKey(hive, _START_MENU_INTERNET)
            except OSError:
                continue
            with key:
                index = 0
                while True:
                    try:
                        client = winreg.EnumKey(key, index)
                        index += 1
                    except OSError:
                        break
                    lowered = client.lower()
                    browser = next(
                        (b for needle, b in _START_MENU_BROWSER_NAMES.items() if needle in lowered),
                        None,
                    )
                    if browser is None:
                        continue
                    try:
                        with winreg.OpenKey(
                            key, rf"{client}\shell\open\command"
                        ) as cmd_key:
                            command = winreg.QueryValueEx(cmd_key, "")[0]
                    except OSError:
                        continue
                    exe = _exe_from_command(command)
                    if exe and Path(exe).is_file():
                        channel = "stable"
                        for probe in ("beta", "dev", "canary", "sxs"):
                            if probe in lowered:
                                channel = "canary" if probe == "sxs" else probe
                                break
                        install_id = f"{browser}-{channel}"
                        if any(i.id == install_id for i in found):
                            continue
                        found.append(
                            BrowserInstall(
                                id=install_id,
                                browser=browser,
                                channel=channel,
                                path=exe,
                                version=_file_version(exe),
                                label=_label_for(browser, channel),
                            )
                        )
    except Exception as exc:  # registry probing must never break detection
        logger.debug("registry browser sweep skipped: %s", exc)
    return found


def _label_for(browser: str, channel: str) -> str:
    names = {
        "msedge": "Microsoft Edge",
        "chrome": "Google Chrome",
        "brave": "Brave",
        "custom": "Custom browser",
    }
    base = names.get(browser, browser)
    return base if channel == "stable" else f"{base} ({channel})"


def _exe_from_command(command: str) -> Optional[str]:
    """Extract the exe path from a registry command line like
    ``"C:\\...\\chrome.exe" --open-window``."""
    command = (command or "").strip()
    if command.startswith('"'):
        end = command.find('"', 1)
        return command[1:end] if end > 0 else None
    parts = command.split(" ", 1)
    return parts[0] or None


def detect_installed_browsers() -> List[BrowserInstall]:
    """Detected installs (well-known paths first, registry sweep as backup).

    Stable channels come first, then prereleases; duplicates by install id
    keep the first (well-known paths beat the registry sweep).
    """
    found: List[BrowserInstall] = []
    seen_paths: set[str] = set()
    for install_id, browser, channel, label, candidates in _WELL_KNOWN:
        for candidate in candidates:
            if not candidate or not Path(candidate).is_file():
                continue
            if candidate.lower() in seen_paths:
                break
            seen_paths.add(candidate.lower())
            found.append(
                BrowserInstall(
                    id=install_id,
                    browser=browser,
                    channel=channel,
                    path=candidate,
                    version=_file_version(candidate),
                    label=label,
                )
            )
            break
    for extra in _registry_sweep():
        if extra.id in {i.id for i in found} or extra.path.lower() in seen_paths:
            continue
        seen_paths.add(extra.path.lower())
        found.append(extra)
    return found


# ---------------------------------------------------------------------------
# Choice persistence (direct settings read — no repo dependency)
# ---------------------------------------------------------------------------


def read_choice(scope: str) -> Dict[str, Any]:
    """The stored JSON choice for ``scope`` ("scraper" | "ai_automation").

    Unreadable/missing rows read as ``{"mode": "auto"}`` — a broken choice
    must never take a run down.
    """
    key = SCRAPER_CHOICE_KEY if scope == "scraper" else AI_CHOICE_KEY
    db_path = data_dir() / "novel-summary.db"
    if db_path.is_file():
        try:
            conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=2.0)
            try:
                row = conn.execute(
                    "SELECT value FROM settings WHERE key = ?", (key,)
                ).fetchone()
            finally:
                conn.close()
            if row and row[0]:
                decoded = json.loads(row[0])
                if isinstance(decoded, dict) and decoded.get("mode"):
                    return decoded
        except Exception as exc:
            logger.debug("browser choice read failed for %s: %s", scope, exc)
    return {"mode": "auto"}


def resolve_browser(scope: str) -> ResolvedBrowser:
    """Resolve one purpose's stored choice into Playwright launch args.

    ``auto`` keeps the legacy behavior (channel=None → Edge first, Chrome
    second, shared default profile). Explicit installs map onto Playwright
    channels where one exists (Brave and custom paths launch via
    ``executable_path``) and isolate the persistent profile per browser.
    """
    choice = read_choice(scope)
    mode = choice.get("mode")
    if mode == "browser":
        install_id = str(choice.get("id") or "")
        for install in detect_installed_browsers():
            if install.id == install_id:
                channel = PLAYWRIGHT_CHANNELS.get(install.id)
                executable = None if channel else install.path
                return ResolvedBrowser(
                    channel=channel,
                    executable_path=executable,
                    label=f"{install.label} ({install.version or 'version unknown'})",
                    profile_suffix=install.id,
                    install_id=install.id,
                    source="browser",
                )
        logger.warning(
            "browser choice %r not detected — falling back to auto for %s",
            install_id,
            scope,
        )
        return ResolvedBrowser()
    if mode == "custom":
        path = str(choice.get("path") or "")
        if path and Path(path).is_file():
            return ResolvedBrowser(
                channel=None,
                executable_path=path,
                label="Custom browser",
                profile_suffix="custom",
                source="custom",
            )
        logger.warning("custom browser path missing: %r — falling back to auto", path)
        return ResolvedBrowser()
    return ResolvedBrowser()


# ---------------------------------------------------------------------------
# Launch validation
# ---------------------------------------------------------------------------


def _default_launch_factory(resolved: ResolvedBrowser, profile_dir: Path):
    """Real Playwright launch (lazy import keeps startup light)."""
    from playwright.async_api import async_playwright

    async def launch() -> tuple[str, Any]:
        driver = await async_playwright().start()
        try:
            kwargs: Dict[str, Any] = {"headless": False}
            if resolved.channel:
                kwargs["channel"] = resolved.channel
            if resolved.executable_path:
                kwargs["executable_path"] = resolved.executable_path
            context = await driver.chromium.launch_persistent_context(
                str(profile_dir), **kwargs
            )
            page = await context.new_page()
            ua = await page.evaluate("navigator.userAgent")
            await context.close()
            return str(ua), driver
        except BaseException:
            await driver.stop()
            raise

    return launch


async def validate_browser(
    scope: str,
    *,
    browser_id: Optional[str] = None,
    custom_path: Optional[str] = None,
    launch_factory: Optional[Callable[[ResolvedBrowser, Path], Any]] = None,
    profile_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """Launch the chosen browser headfully and report the real version.

    Validation is a real launch (a file that exists can still fail to
    start); the throwaway profile lives under the temp dir so the user's
    login profiles are never touched. Returns ``{ok, version, label,
    message}``.
    """
    if browser_id:
        choice = {"mode": "browser", "id": browser_id}
    elif custom_path:
        choice = {"mode": "custom", "path": custom_path}
    else:
        choice = read_choice(scope)
    resolved = _resolve_choice(choice)
    if resolved.source != "auto" and resolved.channel is None and not resolved.executable_path:
        return {
            "ok": False,
            "version": None,
            "label": resolved.label,
            "message": f"browser not detected: {resolved.label}",
        }
    factory = launch_factory or _default_launch_factory
    import tempfile

    profile = profile_dir or Path(tempfile.mkdtemp(prefix="ns-browser-validate-"))
    try:
        launch = factory(resolved, profile)
        if inspect.isawaitable(launch):  # tolerate factories that pre-await setup
            launch = await launch
        user_agent, _driver = await launch()
        version = _version_from_user_agent(user_agent)
        return {
            "ok": True,
            "version": version,
            "label": resolved.label,
            "message": f"{resolved.label} launched (Chromium {version or 'unknown'})",
        }
    except Exception as exc:
        logger.warning("browser validation failed for %s: %s", scope, exc)
        return {
            "ok": False,
            "version": None,
            "label": resolved.label,
            "message": f"launch failed: {exc}",
        }


def _resolve_choice(choice: Dict[str, Any]) -> ResolvedBrowser:
    """Resolve an explicit choice dict (shared by validate + tests)."""
    mode = choice.get("mode")
    if mode == "browser":
        install_id = str(choice.get("id") or "")
        for install in detect_installed_browsers():
            if install.id == install_id:
                channel = PLAYWRIGHT_CHANNELS.get(install.id)
                return ResolvedBrowser(
                    channel=channel,
                    executable_path=None if channel else install.path,
                    label=install.label,
                    profile_suffix=install.id,
                    install_id=install.id,
                    source="browser",
                )
        return ResolvedBrowser(label=f"unknown browser {install_id!r}")
    if mode == "custom":
        path = str(choice.get("path") or "")
        if path and Path(path).is_file():
            return ResolvedBrowser(
                channel=None,
                executable_path=path,
                label="Custom browser",
                profile_suffix="custom",
                source="custom",
            )
        return ResolvedBrowser(label="custom path not found")
    return ResolvedBrowser()


def _version_from_user_agent(user_agent: str) -> Optional[str]:
    """``Chrome/<version>`` token from a UA string (Edge reports both)."""
    import re

    match = re.search(r"(?:Chrome|Edg)/([\d.]+)", user_agent or "")
    return match.group(1) if match else None


def choice_from_payload(payload: Any) -> Dict[str, Any]:
    """Normalize a settings PUT payload into a stored choice object.

    Accepts ``{"mode": "auto"}``, ``{"mode": "browser", "id": ...}`` and
    ``{"mode": "custom", "path": ...}``; raises ``ValueError`` with a
    precise message on anything else.
    """
    if not isinstance(payload, dict):
        raise ValueError("browser choice must be a JSON object")
    mode = payload.get("mode")
    if mode == "auto":
        return {"mode": "auto"}
    if mode == "browser":
        browser_id = payload.get("id")
        if not isinstance(browser_id, str) or not browser_id.strip():
            raise ValueError('browser choice mode "browser" requires a non-empty "id"')
        return {"mode": "browser", "id": browser_id.strip()}
    if mode == "custom":
        path = payload.get("path")
        if not isinstance(path, str) or not path.strip():
            raise ValueError('browser choice mode "custom" requires a non-empty "path"')
        return {"mode": "custom", "path": path.strip()}
    raise ValueError('browser choice "mode" must be "auto", "browser" or "custom"')
